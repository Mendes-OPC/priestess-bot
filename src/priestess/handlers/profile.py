"""/perfil: estatísticas e histórico do jogador, só para quem pediu (efêmero).

O histórico é paginado por botões e cada rodada da página abre num menu de seleção. Tudo responde
na hora pela função HTTP (uma Query e um BatchGetItem), sem trabalho assíncrono.

custom_id (até 100 caracteres): "hist:<jogador>:<temporada>:<página>" nos botões e
"histd:<jogador>:<temporada>" no menu, cujo valor é "<AAAA-MM-DD>#<JOGO>".
"""

from datetime import date
from typing import Any

from priestess.application.history_view import HistoryPage, HistoryService
from priestess.application.profile import ProfileService
from priestess.domain.history import GAMES
from priestess.handlers.interaction import (
    Interaction,
    private_message,
    private_with_components,
    update_message,
)
from priestess.handlers.services import Services
from priestess.handlers.texts import (
    history_option,
    history_text,
    profile_text,
    round_detail_text,
)

PAGE_BUTTON = "hist"
DETAIL_MENU = "histd"


def _profiles(services: Services) -> ProfileService:
    if services.profiles is None:
        raise RuntimeError("Perfil não configurado.")
    return services.profiles


def _histories(services: Services) -> HistoryService:
    if services.histories is None:
        raise RuntimeError("Histórico não configurado.")
    return services.histories


def _target(interaction: Interaction) -> str:
    return str(interaction.options.get("jogador") or interaction.user_id)


def _season_option(interaction: Interaction) -> str | None:
    value = interaction.options.get("temporada")
    return str(value).strip() if value else None


def show(interaction: Interaction, services: Services) -> dict[str, Any]:
    target = _target(interaction)
    profile = _profiles(services).profile(
        interaction.guild_id or "", target, _season_option(interaction)
    )
    return private_message(profile_text(profile, own=target == interaction.user_id))


def history(interaction: Interaction, services: Services) -> dict[str, Any]:
    target = _target(interaction)
    page = _histories(services).page(
        interaction.guild_id or "", target, _season_option(interaction)
    )
    own = target == interaction.user_id
    return private_with_components(history_text(page, own), _components(page))


def history_page(interaction: Interaction, services: Services) -> dict[str, Any]:
    _, target, season_id, number = interaction.custom_id.split(":", 3)
    page = _histories(services).page(interaction.guild_id or "", target, season_id, int(number))
    own = target == interaction.user_id
    return update_message(history_text(page, own), _components(page))


def history_detail(interaction: Interaction, services: Services) -> dict[str, Any]:
    _, target, season_id = interaction.custom_id.split(":", 2)
    day_text, game = (interaction.values or ("",))[0].split("#", 1)
    if game not in GAMES:
        return private_message("Rodada inválida.")
    detail = _histories(services).detail(
        interaction.guild_id or "",
        interaction.user_id,
        target,
        season_id,
        date.fromisoformat(day_text),
        game,
    )
    return private_message(round_detail_text(detail))


def _components(page: HistoryPage) -> list[dict[str, Any]]:
    if not page.rows:
        return []
    base = f"{page.user_id}:{page.season.season_id}"
    menu = {
        "type": 1,
        "components": [
            {
                "type": 3,
                "custom_id": f"{DETAIL_MENU}:{base}",
                "placeholder": "Ver o detalhe de uma rodada",
                "options": [history_option(row) for row in page.rows],
            }
        ],
    }
    if page.pages == 1:
        return [menu]
    buttons = {
        "type": 1,
        "components": [
            {
                "type": 2,
                "style": 2,
                "label": "◀ Anterior",
                "custom_id": f"{PAGE_BUTTON}:{base}:{page.page - 1}",
                "disabled": page.page == 0,
            },
            {
                "type": 2,
                "style": 2,
                "label": "Próxima ▶",
                "custom_id": f"{PAGE_BUTTON}:{base}:{page.page + 1}",
                "disabled": page.page >= page.pages - 1,
            },
        ],
    }
    return [menu, buttons]
