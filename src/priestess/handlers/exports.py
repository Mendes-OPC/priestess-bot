"""/exportacao criar|status|reenviar: comandos do proprietário (Mestre, seção 8; recorte da v2).

Criar e reenviar respondem na hora: o pedido é registrado aqui, e a função agendada gera o
arquivo e o manda na DM de quem pediu.
"""

from typing import Any

from priestess.application.exports import ExportRequests
from priestess.handlers import texts
from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services


def _exports(services: Services) -> ExportRequests:
    if services.exports is None:
        raise RuntimeError("Exportações não configuradas.")
    return services.exports


def create(interaction: Interaction, services: Services) -> dict[str, Any]:
    season = interaction.options.get("temporada")
    request = _exports(services).request(
        str(interaction.options.get("servidor") or interaction.guild_id or ""),
        str(interaction.options.get("dados", "")),
        str(interaction.options.get("formato", "csv")),
        interaction.user_id,
        str(season) if season else None,
    )
    services.async_work.submit({"action": "export", "export_id": request.export_id})
    return private_message(texts.export_requested(request))


def status(interaction: Interaction, services: Services) -> dict[str, Any]:
    return private_message(texts.export_status(_exports(services).recent()))


def resend(interaction: Interaction, services: Services) -> dict[str, Any]:
    request = _exports(services).resend(str(interaction.options.get("id", "")))
    services.async_work.submit({"action": "export_resend", "export_id": request.export_id})
    return private_message(texts.export_resend_requested(request))
