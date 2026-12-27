"""Lambda agendada: rodadas (Scheduler às 12h e 22h) e o trabalho assíncrono (seções 6 e 10.1).

Eventos aceitos:
- {"action": "open_rounds" | "close_rounds", "scheduled_time": "<aws.scheduler.scheduled-time>"}
- {"action": "end_season", "season_id": "...", "scheduled_time": "..."}, agendamento único.
  A abertura das 12h também processa fins pendentes (recuperação, seção 6.4).
- {"action": "setup", "guild_id": "..."}
- {"action": "ranking" | "announce_win" | "create_season" | "upload_catalog"
  | "media_announce", ...}, enviados
  pela função HTTP.
- {"action": "export" | "export_resend", "export_id": "..."}, de /exportacao.
- {"action": "reconcile"}, de hora em hora: refaz o que faltou (application/reconcile.py).
- {"action": "backfill_history"}, invocado à mão pelo operador (docs/operacao.md).

Uma exceção que escapa daqui faz a Lambda retentar a invocação assíncrona e, esgotadas as
tentativas, manda o evento para a fila de destino de falha (ADR-007).
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from priestess.application.catalog_admin import CatalogPublisher
from priestess.application.exports import ExportJob
from priestess.application.media_round import MediaGameRound
from priestess.application.ranking import RankingService
from priestess.application.reconcile import Reconciler, run_from
from priestess.application.rounds import RoundReport, RoundService
from priestess.application.season_end import SeasonEndService
from priestess.application.seasons import SeasonCreator
from priestess.application.setup import GuildSetupService
from priestess.domain.calendar import round_date
from priestess.domain.errors import DomainError, PriestessError
from priestess.domain.season import Season
from priestess.handlers import texts
from priestess.ports.discord import DiscordGateway
from priestess.ports.guild_repository import GuildRepository
from priestess.ports.reconcile import RunLog

logger = logging.getLogger("priestess.scheduled")
logger.setLevel(logging.INFO)


class RoundsFailedError(PriestessError):
    """Alguma Guild falhou: a execução termina com erro para a Lambda retentar."""


@dataclass(frozen=True)
class ScheduledApp:
    rounds: RoundService
    setup: GuildSetupService
    ranking: RankingService
    guilds: GuildRepository
    discord: DiscordGateway
    seasons: SeasonCreator
    season_end: SeasonEndService
    catalog: CatalogPublisher
    media_games: Mapping[str, MediaGameRound] = field(default_factory=dict)
    """Rodada de cada jogo de mídia, pelo nome (para o anúncio do encerramento manual)."""
    backfill_history: Callable[[], int] | None = None
    """Preenche o histórico das participações antigas; idempotente (operação manual)."""
    exports: ExportJob | None = None
    runs: RunLog | None = None
    """Registro de cada disparo das 12h e 22h (seção 10.1)."""
    reconciler: Reconciler | None = None

    def handle(self, event: dict[str, Any]) -> dict[str, Any]:
        action = event.get("action")
        if action == "open_rounds":
            at = _scheduled(event)
            ended = self.season_end.end_due(at)
            opened = self.rounds.open_rounds(at)
            self._record(opened, at, action)  # antes de somar as falhas do fim de temporada
            opened.failed.update({f"fim:{g}": e for g, e in ended.failed.items()})
            return self._report(action, opened)
        if action == "end_season":
            return self._report(action, self.season_end.end_due(_scheduled(event)))
        if action == "close_rounds":
            at = _scheduled(event)
            closed = self.rounds.close_rounds(at)
            self._record(closed, at, action)
            return self._report(action, closed)
        if action == "reconcile" and self.reconciler:
            return self._reconcile()
        if action == "setup":
            config = self.setup.ensure(event["guild_id"])
            return {"action": action, "complete": config.setup_complete}
        if action == "ranking":
            return self._ranking(event)
        if action == "announce_win":
            return self._announce_win(event)
        if action == "create_season":
            return self._create_season(event)
        if action == "upload_catalog":
            return self._upload_catalog(event)
        if action == "media_announce":
            return self._media_announce(event, event["game"])
        if action == "export" and self.exports:
            result = self._export(event["export_id"])
            logger.info(json.dumps(result))
            return result
        if action == "export_resend" and self.exports:
            sent = self.exports.resend(event["export_id"])
            return {"action": action, "export_id": event["export_id"], "sent": sent}
        if action == "backfill_history" and self.backfill_history:
            result = {"action": action, "filled": self.backfill_history()}
            logger.info(json.dumps(result))
            return result
        if action == "guess_who_announce":
            # Formato anterior à generalização (Dia 19); só um evento em voo pode trazê-lo.
            return self._media_announce(event, "guess_who")
        raise ValueError(f"Ação desconhecida: {action!r}")

    def _export(self, export_id: str) -> dict[str, Any]:
        assert self.exports is not None
        request = self.exports.run(export_id)
        status = request.status.value if request else "NOT_FOUND"
        return {"action": "export", "export_id": export_id, "status": status}

    def _record(self, report: RoundReport, scheduled_at: datetime, action: str) -> None:
        """Registro do disparo para a reconciliação. Falhar aqui não pode derrubar a rodada:
        sem registro, a verificação só refaz o que já é idempotente."""
        if self.runs is None:
            return
        run = run_from(report, round_date(scheduled_at), action, "schedule", scheduled_at)
        try:
            self.runs.record(run)
        except PriestessError:
            logger.exception("Não consegui registrar o disparo %s", action)

    def _reconcile(self) -> dict[str, Any]:
        assert self.reconciler is not None
        result = self.reconciler.reconcile()
        summary = {
            "action": "reconcile",
            "actions": result.actions,
            "alerts": result.alerts,
            "failed": result.failed,
        }
        # Falhas ficam no log e no registro; a próxima hora tenta de novo (sem retentativa
        # da Lambda, que só repetiria o mesmo trabalho em minutos).
        logger.info(json.dumps(summary, ensure_ascii=False))
        return summary

    def _report(self, action: str, report: RoundReport) -> dict[str, Any]:
        summary = {
            "action": action,
            "done": len(report.done),
            "skipped": report.skipped,
            "failed": report.failed,
        }
        logger.info(json.dumps(summary, ensure_ascii=False))
        if report.failed:
            raise RoundsFailedError(json.dumps(summary, ensure_ascii=False))
        return summary

    def _ranking(self, event: dict[str, Any]) -> dict[str, Any]:
        try:
            page = self.ranking.page(
                event["guild_id"], event["user_id"], event["scope"], event.get("cursor")
            )
            payload = texts.ranking_message(page)
        except DomainError as exc:
            payload = {"content": str(exc), "components": []}
        self.discord.edit_original(event["application_id"], event["token"], payload)
        return {"action": "ranking", "scope": event["scope"]}

    def _announce_win(self, event: dict[str, Any]) -> dict[str, Any]:
        config = self.guilds.get(event["guild_id"])
        channel = config.channel("arkdle") if config else None
        if channel:
            content = texts.win_announcement(event["display_name"], int(event["attempts"]))
            self.discord.post_message(channel, content)
        return {"action": "announce_win", "posted": bool(channel)}

    def _media_announce(self, event: dict[str, Any], game: str) -> dict[str, Any]:
        """Anúncio do encerramento manual. Idempotente: só publica o que ainda está pendente;
        uma falha escapa e a Lambda retenta (e as 22h ainda cobrem)."""
        round_ = self.media_games.get(game)
        if round_ is None:
            raise ValueError(f"Jogo de mídia desconhecido: {game!r}")
        guild_id = event["guild_id"]
        round_.close_guild(
            self.guilds.get(guild_id), guild_id, date.fromisoformat(event["round_date"])
        )
        return {"action": "media_announce", "game": game, "guild_id": guild_id}

    def _create_season(self, event: dict[str, Any]) -> dict[str, Any]:
        season = Season(
            event["season_id"],
            datetime.fromisoformat(event["starts_at"]),
            datetime.fromisoformat(event["ends_at"]),
        )
        try:
            created = self.seasons.create(season)
            content = texts.season_created(season, created)
        except DomainError as exc:
            created, content = False, str(exc)
        # Falha de infraestrutura escapa: a Lambda retenta, e criar de novo é seguro.
        self.discord.edit_original(event["application_id"], event["token"], {"content": content})
        logger.info(json.dumps({"action": "create_season", "season_id": season.season_id}))
        return {"action": "create_season", "created": created}

    def _upload_catalog(self, event: dict[str, Any]) -> dict[str, Any]:
        try:
            result = self.catalog.publish(event.get("game", "arkdle"), event["url"])
            content, published = texts.catalog_published(result), True
        except DomainError as exc:
            content, published = texts.catalog_rejected(str(exc)), False
        self.discord.edit_original(event["application_id"], event["token"], {"content": content})
        logger.info(json.dumps({"action": "upload_catalog", "published": published}))
        return {"action": "upload_catalog", "published": published}


def _scheduled(event: dict[str, Any]) -> datetime:
    """Horário programado do Scheduler (ISO-8601 com Z), nunca o relógio da execução."""
    return datetime.fromisoformat(event["scheduled_time"].replace("Z", "+00:00"))


_app: ScheduledApp | None = None


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    global _app
    if _app is None:
        from priestess.handlers.wiring import build_scheduled_app

        # O ARN da própria função vem do contexto: no CDK ele criaria uma referência circular.
        _app = build_scheduled_app(unqualified_arn(context.invoked_function_arn))
    return _app.handle(event)


def unqualified_arn(arn: str) -> str:
    """arn:aws:lambda:região:conta:function:nome[:versão] -> sem a versão ou alias."""
    return ":".join(arn.split(":")[:7])
