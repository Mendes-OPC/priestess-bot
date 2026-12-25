"""/ranking: resposta deferida e trabalho assíncrono, porque confirmar membros usa o Discord."""

from typing import Any

from priestess.handlers.interaction import Interaction, deferred_private, deferred_update
from priestess.handlers.services import Services
from priestess.handlers.texts import RANKING_BUTTON

SCOPES = {
    "geral": "ALL",
    "arkdle": "ARKDLE",
    "guess-who": "GUESS_WHO",
    "musiquiz": "MUSIQUIZ",
}


def _job(interaction: Interaction, scope: str, cursor: str | None) -> dict[str, Any]:
    return {
        "action": "ranking",
        "guild_id": interaction.guild_id,
        "user_id": interaction.user_id,
        "scope": scope,
        "cursor": cursor,
        "application_id": interaction.application_id,
        "token": interaction.token,
    }


def show(interaction: Interaction, services: Services) -> dict[str, Any]:
    scope = SCOPES.get(str(interaction.options.get("escopo", "geral")), "ALL")
    services.async_work.submit(_job(interaction, scope, None))
    return deferred_private()


def next_page(interaction: Interaction, services: Services) -> dict[str, Any]:
    # custom_id = "rank:<escopo>:<cursor>"; o cursor é o GSI1SK da última linha exibida.
    _, scope, cursor = interaction.custom_id.split(":", 2)
    if scope not in SCOPES.values():
        scope = "ALL"
    services.async_work.submit(_job(interaction, scope, cursor))
    return deferred_update()


BUTTON_PREFIX = RANKING_BUTTON
