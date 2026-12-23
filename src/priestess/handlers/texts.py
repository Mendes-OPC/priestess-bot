"""Textos mostrados no Discord. Ficam aqui para que o domínio não conheça apresentação."""

from typing import Any

from priestess.application.ranking import RankingPage
from priestess.domain.arkdle import ArkdleSession, Hint

HINT_LABELS = {
    "gender": "Gênero",
    "faction": "Facção",
    "rarity": "Raridade",
    "class": "Classe",
    "subclass": "Subclasse",
    "nationality": "Nacionalidade",
    "infection_status": "Status de infecção",
}

SCOPE_LABELS = {"ALL": "Geral", "ARKDLE": "Arkdle"}
RANKING_BUTTON = "rank"


def escape_md(text: str) -> str:
    """Nome de exibição é texto do usuário: não pode quebrar a formatação da mensagem."""
    for ch in "\\*_`~|>":
        text = text.replace(ch, "\\" + ch)
    return text


def format_hint(hint: Hint) -> str:
    return f"**{HINT_LABELS.get(hint.field, hint.field)}:** {hint.value}"


class ArkdleTexts:
    """Implementa a porta RoundTexts do agendador."""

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
