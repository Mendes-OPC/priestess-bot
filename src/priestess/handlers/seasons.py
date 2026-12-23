"""/temporada criar|listar: comandos do proprietário (seção 6.4).

Criar responde deferido: gravar e agendar o fim ficam com a função agendada, que é a única com
permissão no Scheduler. A validação acontece antes, aqui, para o erro voltar na hora.
"""

from typing import Any

from priestess.domain.calendar import GAME_TZ
from priestess.domain.season import parse_day
from priestess.handlers import texts
from priestess.handlers.interaction import Interaction, deferred_private, private_message
from priestess.handlers.services import Services


def create(interaction: Interaction, services: Services) -> dict[str, Any]:
    opts = interaction.options
    season = services.seasons.prepare(
        str(opts.get("id", "")), parse_day(str(opts["inicio"])), parse_day(str(opts["fim"]))
    )
    services.async_work.submit(
        {
            "action": "create_season",
            "season_id": season.season_id,
            "starts_at": season.starts_at.astimezone(GAME_TZ).isoformat(),
            "ends_at": season.ends_at.astimezone(GAME_TZ).isoformat(),
            "application_id": interaction.application_id,
            "token": interaction.token,
        }
    )
    return deferred_private()


def list_all(interaction: Interaction, services: Services) -> dict[str, Any]:
    return private_message(texts.season_list(services.seasons.list()))
