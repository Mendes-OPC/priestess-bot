"""Subcomando /guess-who palpite: resposta privada, sem anúncio público nem dica."""

from typing import Any

from priestess.domain.errors import InfrastructureError
from priestess.domain.guess_who import POINTS
from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services


def guess(interaction: Interaction, services: Services) -> dict[str, Any]:
    if services.guess_who is None:
        raise InfrastructureError("Guess Who não está configurado.")
    p = services.guess_who.submit_guess(
        interaction.guild_id or "",
        interaction.user_id,
        interaction.display_name,
        str(interaction.options.get("operador", "")),
    )
    if p.correct:
        return private_message(f"✅ Acertou! +{POINTS} pontos. A resposta sai para todos às 22h.")
    return private_message("❌ Incorreto. Sua tentativa de hoje foi usada; a resposta sai às 22h.")
