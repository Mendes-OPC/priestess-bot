"""Subcomandos dos jogos de mídia (/guess-who, /musiquiz): palpite e encerrar.

Os mesmos handlers servem a todos os jogos de mídia: `subcommands_for` os amarra ao serviço do
jogo e ao nome da opção de resposta. O palpite responde só ao jogador, sem anúncio nem dica.
"""

import json
import logging
from collections.abc import Callable
from typing import Any

from priestess.application.media_game import MediaGameService
from priestess.domain.errors import InfrastructureError
from priestess.handlers.interaction import Interaction, private_message
from priestess.handlers.services import Services

logger = logging.getLogger("priestess.media_game")

NEEDS_MANAGE_GUILD = "Só quem tem a permissão **Gerenciar Servidor** pode encerrar a rodada."

Handler = Callable[[Interaction, Services], dict[str, Any]]


def _service(services: Services, game: str) -> MediaGameService:
    service = services.media_games.get(game)
    if service is None:
        raise InfrastructureError(f"Jogo {game!r} não está configurado.")
    return service


def guess_handler(game: str, answer_option: str) -> Handler:
    def guess(interaction: Interaction, services: Services) -> dict[str, Any]:
        p = _service(services, game).submit_guess(
            interaction.guild_id or "",
            interaction.user_id,
            interaction.display_name,
            str(interaction.options.get(answer_option, "")),
        )
        if p.correct:
            return private_message(
                f"✅ Acertou! +{p.points} pontos. A resposta sai para todos às 22h."
            )
        return private_message(
            "❌ Incorreto. Sua tentativa de hoje foi usada; a resposta sai às 22h."
        )

    return guess


def close_handler(game: str) -> Handler:
    def close(interaction: Interaction, services: Services) -> dict[str, Any]:
        """Permissão conferida no backend: o registro do comando não separa subcomandos, e o
        palpite precisa continuar visível para todos."""
        if not interaction.can_manage_guild():
            return private_message(NEEDS_MANAGE_GUILD)
        reveal = interaction.options.get("acao") == "revelar"
        service = _service(services, game)
        session = service.close(interaction.guild_id or "", interaction.user_id, reveal)
        logger.info(
            json.dumps(
                {
                    "event": "media_game_closed",
                    "game": game,
                    "guild_id": session.guild_id,
                    "closed_by": interaction.user_id,
                    "status": session.status.value,
                }
            )
        )
        try:
            services.async_work.submit(
                {
                    "action": "media_announce",
                    "game": game,
                    "guild_id": session.guild_id,
                    "round_date": session.round_date.isoformat(),
                }
            )
        except InfrastructureError:
            # O estado já mudou; o fechamento das 22h publica o anúncio que ficou pendente.
            logger.exception(json.dumps({"event": "media_announce_not_sent", "game": game}))
        channel = "#" + game.replace("_", "-")
        if reveal:
            return private_message(
                f"✅ Rodada encerrada. A revelação sai em {channel} em instantes."
            )
        return private_message(f"🚫 Rodada cancelada sem revelar. O aviso sai em {channel}.")

    return close
