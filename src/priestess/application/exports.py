"""Exportações do proprietário: pedido na função HTTP, arquivo na função agendada.

Fluxo: /exportacao criar registra o pedido (PENDING) e entrega o trabalho à agendada, que monta a
tabela, grava a cópia em `exports/`, manda o arquivo na DM de quem pediu e marca o pedido como
entregue. Um pedido que já terminou não é refeito: a retentativa da Lambda é segura. Se a gravação
final falhar depois da DM, a retentativa manda a DM de novo (entrega pelo menos uma vez).

A resposta de uma rodada ainda aberta (ativa ou agendada) fica fora da exportação de sorteios.
"""

import secrets
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Protocol

from priestess.application.profile import resolve_season
from priestess.domain.calendar import round_date
from priestess.domain.errors import DomainError
from priestess.domain.exports import (
    CONTENT_TYPES,
    MAX_EXPORT_BYTES,
    ExportRequest,
    ExportStatus,
    InvalidExportError,
    Table,
    render,
)
from priestess.domain.history import GAMES
from priestess.domain.profile import settled
from priestess.domain.season import Season
from priestess.ports.clock import Clock
from priestess.ports.discord import Attachment, DiscordGateway
from priestess.ports.exports import ExportRepository, ExportStore, ParticipationSource
from priestess.ports.guild_repository import GuildRepository
from priestess.ports.ranking_repository import RankingRepository, RankingRow
from priestess.ports.round_lookup import RoundLookup
from priestess.ports.season_repository import SeasonRepository

SCOPES = ("ALL", *GAMES)
OPEN_STATUSES = ("SCHEDULED", "ACTIVE")
RANKING_PAGE = 100


class ExportNotFoundError(DomainError):
    """Não existe pedido com esse ID."""


def new_export_id(now: datetime) -> str:
    """Começa pelo instante (ordem cronológica na chave) e termina com 4 hexas aleatórios."""
    return f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


class ExportRequests:
    """O que a função HTTP faz: validar e registrar, sem gerar o arquivo."""

    def __init__(
        self,
        exports: ExportRepository,
        seasons: SeasonRepository,
        clock: Clock,
        new_id: Callable[[datetime], str] = new_export_id,
    ) -> None:
        self._exports = exports
        self._seasons = seasons
        self._clock = clock
        self._new_id = new_id

    def request(
        self,
        guild_id: str,
        kind: str,
        fmt: str,
        requested_by: str,
        season_id: str | None = None,
    ) -> ExportRequest:
        guild_id = guild_id.strip()
        if not guild_id.isdigit():
            raise InvalidExportError("Informe o ID numérico do servidor.")
        now = self._clock.now()
        season = resolve_season(self._seasons.list_all(), season_id, now)
        request = ExportRequest(
            self._new_id(now), guild_id, season.season_id, kind, fmt, requested_by, now
        )
        self._exports.create(request)
        return request

    def recent(self, limit: int = 10) -> list[tuple[ExportRequest, bool]]:
        """Pedidos mais recentes, cada um com "a cópia ainda pode ser reenviada"."""
        now = self._clock.now()
        return [(r, r.copy_available(now)) for r in self._exports.recent(limit)]

    def resend(self, export_id: str) -> ExportRequest:
        request = self._exports.get(export_id.strip())
        if request is None:
            raise ExportNotFoundError(f"Não existe a exportação {export_id.strip()!r}.")
        if not request.copy_available(self._clock.now()):
            raise InvalidExportError(
                "Essa exportação não tem cópia disponível (só as entregues, por 24 h). "
                "Peça uma nova com /exportacao criar."
            )
        return request


class ExportTexts(Protocol):
    def export_delivered(self, request: ExportRequest) -> str: ...

    def export_failed(self, request: ExportRequest) -> str: ...

    def export_resent(self, request: ExportRequest) -> str: ...

    def export_expired(self, request: ExportRequest) -> str: ...


class ExportJob:
    """O que a função agendada faz: montar, guardar e entregar."""

    def __init__(
        self,
        exports: ExportRepository,
        store: ExportStore,
        discord: DiscordGateway,
        ranking: RankingRepository,
        players: ParticipationSource,
        rounds: RoundLookup,
        seasons: SeasonRepository,
        guilds: GuildRepository,
        texts: ExportTexts,
        clock: Clock,
    ) -> None:
        self._exports = exports
        self._store = store
        self._discord = discord
        self._ranking = ranking
        self._players = players
        self._rounds = rounds
        self._seasons = seasons
        self._guilds = guilds
        self._texts = texts
        self._clock = clock

    def run(self, export_id: str) -> ExportRequest | None:
        request = self._exports.get(export_id)
        if request is None or request.status is not ExportStatus.PENDING:
            return request  # já terminou: retentativa ou evento repetido
        try:
            table = self.table(request)
            data = render(table, request.fmt)
            if len(data) > MAX_EXPORT_BYTES:
                raise InvalidExportError(
                    f"O arquivo ficou com {len(data) // 1024} KB, acima do limite de anexo."
                )
        except DomainError as exc:
            failed = request.failed(str(exc), self._clock.now())
            self._discord.direct_message(request.requested_by, self._texts.export_failed(failed))
            self._exports.save(failed)
            return failed
        # Falha de infraestrutura daqui em diante escapa: a Lambda retenta o pedido pendente.
        self._store.put(request.key, data, CONTENT_TYPES[request.fmt])
        done = request.done(len(table.rows), len(data), self._clock.now())
        self._deliver(done, self._texts.export_delivered(done), data)
        self._exports.save(done)
        return done

    def resend(self, export_id: str) -> bool:
        request = self._exports.get(export_id)
        if request is None:
            return False
        data = self._store.read(request.key) if request.copy_available(self._clock.now()) else None
        if data is None:
            self._discord.direct_message(request.requested_by, self._texts.export_expired(request))
            return False
        self._deliver(request, self._texts.export_resent(request), data)
        return True

    def _deliver(self, request: ExportRequest, content: str, data: bytes) -> None:
        attachment = Attachment(request.filename, data, CONTENT_TYPES[request.fmt])
        self._discord.direct_message(request.requested_by, content, attachment)

    def table(self, request: ExportRequest) -> Table:
        if self._guilds.get(request.guild_id) is None:
            raise InvalidExportError(f"O servidor {request.guild_id} não tem o bot instalado.")
        season = resolve_season(self._seasons.list_all(), request.season_id, self._clock.now())
        if request.kind == "ranking":
            return self._ranking_table(request.guild_id, season)
        if request.kind == "participacoes":
            return self._participations_table(request.guild_id, season)
        return self._draws_table(request.guild_id, season)

    def _days(self, season: Season) -> list[date]:
        last = min(season.last_day, round_date(self._clock.now()))
        count = (last - season.first_day).days + 1
        return [season.first_day + timedelta(days=i) for i in range(max(count, 0))]

    def _ranking_rows(self, guild_id: str, season_id: str, scope: str) -> list[RankingRow]:
        rows: list[RankingRow] = []
        after: str | None = None
        while True:
            page = self._ranking.page(guild_id, season_id, scope, after, RANKING_PAGE)
            rows += page
            if len(page) < RANKING_PAGE:
                return rows
            after = page[-1].sort_key

    def _ranking_table(self, guild_id: str, season: Season) -> Table:
        rows = []
        for scope in SCOPES:
            for position, r in enumerate(self._ranking_rows(guild_id, season.season_id, scope), 1):
                rows.append(
                    (scope, position, r.user_id, r.display_name, r.score, r.wins, r.matches)
                )
        columns = ("escopo", "posicao", "user_id", "nome", "pontos", "acertos", "partidas")
        return Table(columns, tuple(rows))

    def _participations_table(self, guild_id: str, season: Season) -> Table:
        # A participação do Arkdle não guarda o nome; o do placar geral completa.
        names = {
            r.user_id: r.display_name for r in self._ranking_rows(guild_id, season.season_id, "ALL")
        }
        now = self._clock.now()
        rows = []
        for day in self._days(season):
            for game in GAMES:
                for p in self._players.players(guild_id, game, day):
                    if p.entry.season_id != season.season_id:
                        continue
                    result = settled(p.entry, now) or p.entry.result
                    rows.append(
                        (
                            day.isoformat(),
                            game,
                            p.user_id,
                            p.display_name or names.get(p.user_id, ""),
                            result.value,
                            p.entry.points,
                            "|".join(p.entry.guesses),
                        )
                    )
        columns = ("data", "jogo", "user_id", "nome", "resultado", "pontos", "palpites")
        return Table(columns, tuple(rows))

    def _draws_table(self, guild_id: str, season: Season) -> Table:
        keys = [(day, game) for day in self._days(season) for game in GAMES]
        found = self._rounds.get_many(guild_id, keys)
        rows = []
        for day, game in keys:
            s = found.get((day, game))
            if s is None:
                continue
            hidden = s.status in OPEN_STATUSES
            rows.append(
                (
                    day.isoformat(),
                    game,
                    "" if hidden else s.answer_id,
                    "" if hidden else s.answer_name,
                    s.status,
                )
            )
        return Table(("data", "jogo", "resposta_id", "resposta", "estado"), tuple(rows))
