"""/perfil: estatísticas do jogador na temporada, só para quem pediu (efêmero)."""

from typing import Any

from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services
from priestess.handlers.texts import profile_text


def show(interaction: Interaction, services: Services) -> dict[str, Any]:
    if services.profiles is None:
        raise RuntimeError("Perfil não configurado.")
    target = str(interaction.options.get("jogador") or interaction.user_id)
    season = interaction.options.get("temporada")
    profile = services.profiles.profile(
        interaction.guild_id or "", target, str(season) if season else None
    )
    return private_message(profile_text(profile, own=target == interaction.user_id))
