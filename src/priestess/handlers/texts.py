"""Textos mostrados no Discord. Ficam aqui para que o domínio não conheça apresentação."""

from collections.abc import Sequence
from datetime import date
from typing import Any

from priestess.application.catalog_admin import CatalogStatus, PublishResult
from priestess.application.history_view import HistoryPage, HistoryRow, RoundDetail
from priestess.application.profile import Profile
from priestess.application.ranking import RankingPage
from priestess.application.seasons import SeasonView
from priestess.domain import musiquiz
from priestess.domain.arkdle import ArkdleSession, Hint
from priestess.domain.calendar import GAME_TZ
from priestess.domain.exports import ExportRequest, ExportStatus
from priestess.domain.guess_who import POINTS
from priestess.domain.history import RoundResult
from priestess.domain.media_game import MediaParticipation, MediaSession
from priestess.domain.profile import GameStats
from priestess.domain.reconcile import TriggerRun
from priestess.domain.season import Season
from priestess.ports.ranking_repository import RankingRow

HINT_LABELS = {
    "gender": "Gênero",
    "faction": "Facção",
    "rarity": "Raridade",
    "class": "Classe",
    "subclass": "Subclasse",
    "nationality": "Nacionalidade",
    "infection_status": "Status de infecção",
}

SCOPE_LABELS = {
    "ALL": "Geral",
    "ARKDLE": "Arkdle",
    "GUESS_WHO": "Guess Who",
    "MUSIQUIZ": "Musiquiz",
}
RANKING_BUTTON = "rank"


def escape_md(text: str) -> str:
    """Nome de exibição é texto do usuário: não pode quebrar a formatação da mensagem."""
    for ch in "\\*_`~|>":
        text = text.replace(ch, "\\" + ch)
    return text


def format_hint(hint: Hint) -> str:
    return f"**{HINT_LABELS.get(hint.field, hint.field)}:** {hint.value}"


class ArkdleTexts:
    """Textos da rodada do Arkdle e do ciclo diário (portas ArkdleTextsPort e CycleTexts)."""

    def opened(self, session: ArkdleSession) -> str:
        first = session.answer.hints[0]
        return (
            "🔎 **O Arkdle de hoje começou!** Quem é o operador?\n"
            f"Primeira dica: {format_hint(first)}\n"
            f"Você tem {session.max_attempts} tentativas até as 22h. Use `/arkdle palpite`."
        )

    def revealed(self, session: ArkdleSession, winners: int, players: int) -> str:
        who = "ninguém acertou" if winners == 0 else f"{winners} de {players} acertaram"
        return f"⏰ **Arkdle encerrado!** Era **{session.answer.name}**: {who}."

    def no_season(self, day: date) -> str:
        return (
            f"⚠️ Nenhuma rodada abriu em {day:%d/%m/%Y}: não há temporada vigente. "
            "Cadastre uma com `/temporada criar`."
        )


def win_announcement(display_name: str, attempts: int) -> str:
    return f"🎉 **{escape_md(display_name)}** acertou o Arkdle de hoje na tentativa {attempts}!"


def ranking_message(page: RankingPage) -> dict[str, Any]:
    title = (
        f"🏆 **Ranking {SCOPE_LABELS.get(page.scope, page.scope)}** — temporada {page.season_id}"
    )
    lines = [title]
    if not page.rows:
        lines.append("Ninguém pontuou nesta temporada ainda.")
    for position, row in page.rows:
        name = escape_md(row.display_name)
        lines.append(f"`{position:>3}.` **{name}** — {row.score} pts ({row.wins} acertos)")
    if page.own:
        position, row = page.own
        lines.append(f"\nSua posição: **{position}º**, com {row.score} pts.")
    else:
        lines.append("\nVocê ainda não jogou nesta temporada.")
    payload: dict[str, Any] = {"content": "\n".join(lines), "components": []}
    if page.next_cursor:
        payload["components"] = [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "Próxima página",
                        "custom_id": f"{RANKING_BUTTON}:{page.scope}:{page.next_cursor}",
                    }
                ],
            }
        ]
    return payload


STATUS_LABELS = {"vigente": "🟢 vigente", "futura": "🕒 futura", "encerrada": "encerrada"}


def season_period(season: Season) -> str:
    return f"{season.first_day:%d/%m/%Y} a {season.last_day:%d/%m/%Y}"


def season_list(views: list[SeasonView]) -> str:
    if not views:
        return "Nenhuma temporada cadastrada. Sem temporada, as rodadas não abrem."
    lines = [
        f"• **{v.season.season_id}**: {season_period(v.season)} ({STATUS_LABELS[v.status]})"
        for v in views
    ]
    return "**Temporadas** (horário de São Paulo)\n" + "\n".join(lines)


def season_created(season: Season, created: bool) -> str:
    head = "✅ Temporada criada" if created else "✅ A temporada já existia"
    return (
        f"{head}: **{season.season_id}**, {season_period(season)}. "
        f"O fim está agendado para {season.ends_at.astimezone(GAME_TZ):%d/%m/%Y} à 0h."
    )


MEDALS = ("🥇", "🥈", "🥉")


class GuessWhoTexts:
    """Implementa a porta MediaTextsPort. Nada aqui pode revelar o operador antes das 22h."""

    def opened(self, session: MediaSession) -> str:
        return (
            "🕵️ **O Guess Who de hoje começou!** Quem é este operador?\n"
            f"Você tem **uma** tentativa até as 22h, e acertar vale {POINTS} pontos. "
            "Use `/guess-who palpite`."
        )

    def revealed(
        self,
        session: MediaSession,
        winners: Sequence[MediaParticipation],
        players: int,
        media_ok: bool,
    ) -> str:
        who = "ninguém acertou" if not winners else f"{len(winners)} de {players} acertaram"
        text = f"⏰ **Guess Who encerrado!** Era **{session.answer.name}**: {who}."
        if not media_ok:
            text += "\nA imagem original está indisponível no momento."
        return text

    def cancelled(self) -> str:
        # Sem o nome: cancelar serve justamente para não revelar (ex.: imagem com problema).
        return (
            "🚫 **O Guess Who de hoje foi cancelado pela moderação.** "
            "A resposta não será revelada; pontos já ganhos continuam valendo."
        )


MAX_WINNER_NAMES = 10
"""Nomes listados na revelação; acima disso, só a contagem do restante."""


def winner_names(winners: Sequence[MediaParticipation]) -> str:
    """Quem acertou, na ordem dos palpites gravados, com escape de Markdown."""
    names = [escape_md(p.display_name or "Jogador") for p in winners[:MAX_WINNER_NAMES]]
    rest = len(winners) - len(names)
    return ", ".join(names) + (f" e mais {rest}" if rest else "")


class MusiquizTexts:
    """Implementa a porta MediaTextsPort. Nada aqui pode revelar a música antes das 22h."""

    def opened(self, session: MediaSession) -> str:
        return (
            "🎵 **O Musiquiz de hoje começou!** Que música é esta?\n"
            f"Você tem **uma** tentativa até as 22h, e acertar vale {musiquiz.POINTS} pontos. "
            "Use `/musiquiz palpite`."
        )

    def revealed(
        self,
        session: MediaSession,
        winners: Sequence[MediaParticipation],
        players: int,
        media_ok: bool,
    ) -> str:
        answer = session.answer
        artist = answer.detail("artist")
        seconds = answer.detail("duration_seconds")
        head = f"⏰ **Musiquiz encerrado!** Era **{escape_md(answer.name)}**"
        if artist:
            head += f", de {escape_md(artist)}"
        if seconds:
            head += f" (trecho de {seconds} s)"
        lines = [head + "."]
        if winners:
            lines.append(f"Acertaram ({len(winners)} de {players}): {winner_names(winners)}.")
        else:
            lines.append("Ninguém acertou." if players else "Ninguém arriscou hoje.")
        return "\n".join(lines)

    def cancelled(self) -> str:
        return (
            "🚫 **O Musiquiz de hoje foi cancelado pela moderação.** "
            "A resposta não será revelada; pontos já ganhos continuam valendo."
        )


PROFILE_GAMES = ("ARKDLE", "GUESS_WHO", "MUSIQUIZ")


def _stats_line(label: str, s: GameStats) -> str:
    if not s.plays:
        return f"{label}: nenhuma partida"
    rate = f"{round(100 * (s.win_rate or 0))}%"
    plays = "partida" if s.plays == 1 else "partidas"
    wins = "acerto" if s.wins == 1 else "acertos"
    misses = "erro" if s.misses == 1 else "erros"
    return (
        f"{label}: {s.plays} {plays} · {s.wins} {wins} · {s.misses} {misses} · {rate} · "
        f"{s.points} pts"
    )


def profile_text(profile: Profile, own: bool) -> str:
    """Perfil efêmero. A menção mostra o nome sem notificar (allowed_mentions vazio)."""
    who = "Seu perfil" if own else f"Perfil de <@{profile.user_id}>"
    lines = [f"📊 **{who}** · temporada {profile.season.season_id}"]
    total = profile.total
    if not total.plays and not total.in_progress:
        lines.append("Nenhuma partida nesta temporada.")
        return "\n".join(lines)
    lines.append("**" + _stats_line("Geral", total) + "**")
    lines += [_stats_line(SCOPE_LABELS[g], profile.stats[g]) for g in PROFILE_GAMES]
    if total.in_progress:
        n = total.in_progress
        lines.append(f"{n} partida{'s' if n > 1 else ''} do Arkdle em andamento (conta às 22h).")
    return "\n".join(lines)


RESULT_LABELS = {
    RoundResult.WON: "✅ acertou",
    RoundResult.MISSED: "❌ errou",
    RoundResult.PLAYING: "⏳ em andamento",
}


def _answer_label(row: HistoryRow) -> str:
    if row.answer:
        return escape_md(row.answer)
    if row.summary and row.summary.status == "CANCELLED":
        return "rodada cancelada"
    return "resposta às 22h"


def _short_day(day: date) -> str:
    return day.strftime("%d/%m")


def history_text(page: HistoryPage, own: bool) -> str:
    who = "Seu histórico" if own else f"Histórico de <@{page.user_id}>"
    head = f"📜 **{who}** · temporada {page.season.season_id}"
    if not page.rows:
        return head + "\nNenhuma partida nesta temporada."
    lines = [head]
    for row in page.rows:
        e = row.entry
        lines.append(
            f"{_short_day(e.round_date)} · {SCOPE_LABELS[e.game]} · {_answer_label(row)} · "
            f"{RESULT_LABELS[row.result]} · {e.points} pts"
        )
    if page.pages > 1:
        lines.append(f"Página {page.page + 1} de {page.pages} ({page.total} rodadas)")
    return "\n".join(lines)


def history_option(row: HistoryRow) -> dict[str, str]:
    """Opção do menu de detalhe: sem a resposta, que pode ainda não ter sido revelada."""
    e = row.entry
    return {
        "label": f"{_short_day(e.round_date)} · {SCOPE_LABELS[e.game]}",
        "description": RESULT_LABELS[row.result][2:],
        "value": f"{e.round_date.isoformat()}#{e.game}",
    }


def round_detail_text(detail: RoundDetail) -> str:
    row, e = detail.row, detail.row.entry
    lines = [f"🔎 **{SCOPE_LABELS[e.game]} · {e.round_date.strftime('%d/%m/%Y')}**"]
    answer = _answer_label(row)
    if row.answer and row.summary and e.game == "MUSIQUIZ":
        artist, seconds = row.summary.detail("artist"), row.summary.detail("duration_seconds")
        answer += f", de {escape_md(artist)}" if artist else ""
        answer += f" (trecho de {seconds} s)" if seconds else ""
    lines.append(f"Resposta: {answer}")
    result = RESULT_LABELS[row.result]
    if e.game == "ARKDLE" and row.result is RoundResult.WON:
        n = len(e.guesses)
        result += f" em {n} tentativa{'s' if n > 1 else ''}"
    lines.append(f"Resultado: {result} · {e.points} pts")
    if detail.guesses is None:
        lines.append("Palpites: ocultos até a revelação.")
    elif detail.guesses:
        label = "Palpites" if len(detail.guesses) > 1 else "Palpite"
        lines.append(f"{label}: " + ", ".join(escape_md(g) for g in detail.guesses))
    return "\n".join(lines)


EXPORT_KINDS = {"ranking": "Ranking", "participacoes": "Participações", "sorteios": "Sorteios"}
EXPORT_STATUS = {
    ExportStatus.PENDING: "⏳ gerando",
    ExportStatus.DONE: "✅ entregue",
    ExportStatus.FAILED: "❌ falhou",
}


def _export_label(r: ExportRequest) -> str:
    return (
        f"{EXPORT_KINDS[r.kind]} em {r.fmt.upper()} · temporada {r.season_id} · "
        f"servidor {r.guild_id}"
    )


def export_requested(r: ExportRequest) -> str:
    return (
        f"📦 Exportação `{r.export_id}` registrada: {_export_label(r)}.\n"
        "O arquivo chega na sua DM em instantes. Acompanhe com /exportacao status."
    )


def export_resend_requested(r: ExportRequest) -> str:
    return f"📦 Reenvio da exportação `{r.export_id}` pedido; o arquivo chega na sua DM."


def export_status(items: list[tuple[ExportRequest, bool]]) -> str:
    if not items:
        return "Nenhuma exportação pedida ainda."
    lines = ["**Exportações recentes** (horário de São Paulo)"]
    for r, copy in items:
        when = r.requested_at.astimezone(GAME_TZ).strftime("%d/%m %H:%M")
        line = f"`{r.export_id}` · {when} · {_export_label(r)} · {EXPORT_STATUS[r.status]}"
        if r.status is ExportStatus.DONE:
            line += f" · {r.rows} linhas" + (" · cópia disponível" if copy else "")
        if r.error:
            line += f" · {escape_md(r.error)}"
        lines.append(line)
    return "\n".join(lines)


class ExportMessages:
    """Textos das DMs da exportação (ExportTexts da aplicação)."""

    def export_delivered(self, r: ExportRequest) -> str:
        return (
            f"📦 Exportação `{r.export_id}`: {_export_label(r)}, {r.rows} linhas.\n"
            "Uma cópia fica guardada por 24 h para /exportacao reenviar."
        )

    def export_failed(self, r: ExportRequest) -> str:
        return f"❌ A exportação `{r.export_id}` falhou: {escape_md(r.error or '')}"

    def export_resent(self, r: ExportRequest) -> str:
        return f"📦 Reenvio da exportação `{r.export_id}`: {_export_label(r)}."

    def export_expired(self, r: ExportRequest) -> str:
        return (
            f"A cópia da exportação `{r.export_id}` não está mais disponível. "
            "Peça uma nova com /exportacao criar."
        )


def _guild_list(ids: list[str]) -> str:
    shown = ", ".join(ids[:10])
    return shown + (f" e mais {len(ids) - 10}" if len(ids) > 10 else "")


class ReconcileMessages:
    """Avisos da reconciliação ao proprietário (ReconcileTexts da aplicação)."""

    def open_missed(self, day: date, run: TriggerRun | None) -> str:
        when = day.strftime("%d/%m")
        failed = list(run.failed) if run else []
        if run is None:
            what = "O disparo das 12h não aconteceu e nenhuma rodada abriu."
        elif failed:
            what = f"A abertura falhou em {len(failed)} servidor(es): {_guild_list(failed)}."
        else:
            what = "A abertura foi descartada por atraso."
        return (
            f"⚠️ **Rodadas de {when}:** {what} A recuperação vai só até as 16h, então esse dia "
            "fica sem rodada onde faltou. Veja os logs da função agendada."
        )

    def close_failing(self, day: date, run: TriggerRun) -> str:
        failed = list(run.failed)
        return (
            f"⚠️ **Encerramento de {day.strftime('%d/%m')}** ainda falha em "
            f"{len(failed)} servidor(es): {_guild_list(failed)}. A verificação tenta de novo "
            "a cada hora."
        )

    def schedules_broken(self, problems: list[str]) -> str:
        return "⚠️ **Agendamentos com problema:**\n" + "\n".join(f"- {p}" for p in problems)


class SeasonTexts:
    """Implementa a porta SeasonTexts do fim de temporada."""

    def season_ended(
        self, season: Season, podium: tuple[RankingRow, ...], upcoming: Season | None
    ) -> str:
        lines = [f"🏁 **A temporada {season.season_id} terminou!**"]
        if podium:
            lines.append("Pódio geral:")
            lines += [
                f"{medal} {escape_md(row.display_name)}: {row.score} pts"
                for medal, row in zip(MEDALS, podium, strict=False)
            ]
        else:
            lines.append("Ninguém pontuou nesta temporada.")
        lines.append(_next_season(season, upcoming))
        return "\n".join(lines)

    def no_season_after(self, season: Season, upcoming: Season | None) -> str:
        return (
            f"⚠️ A temporada {season.season_id} terminou e não há temporada vigente: "
            f"as rodadas param até a próxima começar. {_next_season(season, upcoming)}"
        )


def _next_season(season: Season, upcoming: Season | None) -> str:
    if upcoming is None:
        return "Ainda não há uma próxima temporada cadastrada."
    if upcoming.starts_at == season.ends_at:
        return f"A temporada **{upcoming.season_id}** começa agora, com o placar zerado."
    return f"A temporada **{upcoming.season_id}** começa em {upcoming.first_day:%d/%m/%Y}."


DISCORD_LIMIT = 2000


def catalog_status(statuses: list[CatalogStatus]) -> str:
    blocks = []
    for status in statuses:
        lines = [f"**Catálogo do {status.label}**"]
        if not status.present:
            lines.append("Nenhum catálogo publicado. Use `/catalogo enviar`.")
            blocks.append("\n".join(lines))
            continue
        lines.append(f"Operadores: {status.total} ({status.available} disponíveis para sorteio)")
        if status.updated_at:
            lines.append(
                f"Versão: `{status.version_id or '-'}`, de "
                f"{status.updated_at.astimezone(GAME_TZ):%d/%m/%Y %H:%M}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def catalog_published(result: PublishResult) -> str:
    lines = [
        f"✅ Catálogo do {result.label} publicado: {result.total} operadores "
        f"({result.available} disponíveis). Versão `{result.version_id or '-'}`.",
    ]
    if not result.compared:
        lines.append("Não consegui ler o catálogo anterior para comparar.")
    else:
        lines.append(_ids_line("Novos", result.added))
        lines.append(_ids_line("Removidos", result.removed))
    lines.append(
        "As funções passam a usar esta versão em até 5 minutos. Rodadas em andamento não mudam."
    )
    return "\n".join(lines)


def catalog_rejected(reason: str) -> str:
    text = f"❌ Catálogo recusado; o atual continua valendo.\n{reason}"
    return text if len(text) <= DISCORD_LIMIT else text[: DISCORD_LIMIT - 1] + "…"


def _ids_line(label: str, ids: tuple[str, ...]) -> str:
    if not ids:
        return f"{label}: nenhum"
    shown = ", ".join(f"`{i}`" for i in ids[:15])
    more = f" e mais {len(ids) - 15}" if len(ids) > 15 else ""
    return f"{label} ({len(ids)}): {shown}{more}"
