"""Instalação do bot num servidor (seção 6.3, passos 1 e 2), vinda do webhook event.

Roda na função HTTP, que não fala com o Discord: grava a Guild como ativa (um update no
DynamoDB) e entrega o setup dos canais à função agendada. Se essa entrega falhar, a Guild já
está no índice de ativas e a abertura das 12h completa o setup pendente.
"""

import logging

from priestess.domain.errors import InfrastructureError
from priestess.ports.clock import Clock
from priestess.ports.discord import AsyncWork
from priestess.ports.guild_repository import GuildRepository

logger = logging.getLogger("priestess.installs")


class GuildInstallService:
    def __init__(self, guilds: GuildRepository, async_work: AsyncWork, clock: Clock) -> None:
        self._guilds = guilds
        self._async_work = async_work
        self._clock = clock

    def installed(self, guild_id: str) -> bool:
        """Registra a instalação. Devolve se o setup imediato foi agendado."""
        self._guilds.ensure(guild_id, self._clock.now())  # também reativa após reinstalação
        try:
            self._async_work.submit({"action": "setup", "guild_id": guild_id})
        except InfrastructureError:
            logger.exception("Setup de %s fica para a abertura das 12h", guild_id)
            return False
        return True
