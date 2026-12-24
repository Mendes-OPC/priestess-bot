"""Subcomandos /guess-who: palpite (resposta privada, sem anúncio nem dica) e encerrar."""

import json
import logging
from typing import Any

from priestess.domain.errors import InfrastructureError
from priestess.domain.guess_who import POINTS
from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services

logger = logging.getLogger("priestess.guess_who")

NEEDS_MANAGE_GUILD = "Só quem tem a permissão **Gerenciar Servidor** pode encerrar a rodada."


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


def close(interaction: Interaction, services: Services) -> dict[str, Any]:
    """Permissão conferida no backend: o registro do comando não separa subcomandos, e o
    /guess-who palpite precisa continuar visível para todos."""
    if not interaction.can_manage_guild():
        return private_message(NEEDS_MANAGE_GUILD)
    if services.guess_who is None:
        raise InfrastructureError("Guess Who não está configurado.")
    reveal = interaction.options.get("acao") == "revelar"
    session = services.guess_who.close(interaction.guild_id or "", interaction.user_id, reveal)
    logger.info(
        json.dumps(
            {
                "event": "guess_who_closed",
                "guild_id": session.guild_id,
                "closed_by": interaction.user_id,
                "status": session.status.value,
            }
        )
    )
    try:
        services.async_work.submit(
            {
                "action": "guess_who_announce",
                "guild_id": session.guild_id,
                "round_date": session.round_date.isoformat(),
            }
        )
    except InfrastructureError:
        # O estado já mudou; o fechamento das 22h publica o anúncio que ficou pendente.
        logger.exception(json.dumps({"event": "guess_who_announce_not_sent"}))
    if reveal:
        return private_message("✅ Rodada encerrada. A revelação sai em #guess-who em instantes.")
    return private_message("🚫 Rodada cancelada sem revelar. O aviso sai em #guess-who.")
