"""Subcomandos /arkdle: traduzem a interação para o caso de uso e o resultado para texto."""

from typing import Any

from priestess.application.arkdle import ArkdleService
from priestess.domain.arkdle import GuessResult, Hint
from priestess.handlers.interaction import Interaction, private_message

HINT_LABELS = {
    "gender": "Gênero",
    "faction": "Facção",
    "rarity": "Raridade",
    "class": "Classe",
    "subclass": "Subclasse",
    "nationality": "Nacionalidade",
    "infection_status": "Status de infecção",
}


def format_hint(hint: Hint) -> str:
    return f"**{HINT_LABELS.get(hint.field, hint.field)}:** {hint.value}"


def guess(interaction: Interaction, arkdle: ArkdleService) -> dict[str, Any]:
    outcome = arkdle.submit_guess(
        interaction.guild_id or "",
        interaction.user_id,
        interaction.display_name,
        str(interaction.options.get("operador", "")),
    )
    p = outcome.participation
    if outcome.result is GuessResult.CORRECT:
        return private_message(f"✅ Acertou na tentativa {p.attempts}! +{outcome.points} pontos.")
    if outcome.result is GuessResult.FAILED:
        return private_message(
            "❌ Não foi dessa vez e suas tentativas acabaram. A resposta sai às 22h."
        )
    return private_message(
        f"❌ Errou ({p.attempts} tentativa(s)). Nova dica: {format_hint(outcome.next_hint)}"
    )


def hints(interaction: Interaction, arkdle: ArkdleService) -> dict[str, Any]:
    view = arkdle.hints(interaction.guild_id or "", interaction.user_id)
    lines = [format_hint(h) for h in view.hints]
    lines.append(f"Tentativas: {view.attempts} de {view.max_attempts}.")
    return private_message("\n".join(lines))
