"""Subcomandos /arkdle: traduzem a interação para o caso de uso e o resultado para texto."""

import json
import logging
from typing import Any

from priestess.domain.arkdle import GuessResult
from priestess.domain.errors import InfrastructureError
from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services
from priestess.handlers.texts import format_hint

logger = logging.getLogger("priestess.arkdle")


def guess(interaction: Interaction, services: Services) -> dict[str, Any]:
    outcome = services.arkdle.submit_guess(
        interaction.guild_id or "",
        interaction.user_id,
        interaction.display_name,
        str(interaction.options.get("operador", "")),
    )
    p = outcome.participation
    if outcome.result is GuessResult.CORRECT:
        _announce_win(interaction, p.attempts, services)
        return private_message(f"✅ Acertou na tentativa {p.attempts}! +{outcome.points} pontos.")
    if outcome.result is GuessResult.FAILED:
        return private_message(
            "❌ Não foi dessa vez e suas tentativas acabaram. A resposta sai às 22h."
        )
    return private_message(
        f"❌ Errou ({p.attempts} tentativa(s)). Nova dica: {format_hint(outcome.next_hint)}"
    )


def hints(interaction: Interaction, services: Services) -> dict[str, Any]:
    view = services.arkdle.hints(interaction.guild_id or "", interaction.user_id)
    lines = [format_hint(h) for h in view.hints]
    lines.append(f"Tentativas: {view.attempts} de {view.max_attempts}.")
    return private_message("\n".join(lines))


def _announce_win(interaction: Interaction, attempts: int, services: Services) -> None:
    """Anúncio público sem revelar o operador (6.1, passo 7). Os pontos já estão gravados:
    se o envio falhar, o jogador não perde nada e só o anúncio deixa de sair."""
    try:
        services.async_work.submit(
            {
                "action": "announce_win",
                "guild_id": interaction.guild_id,
                "display_name": interaction.display_name,
                "attempts": attempts,
            }
        )
    except InfrastructureError:
        logger.exception(json.dumps({"event": "announce_win_not_sent"}))
