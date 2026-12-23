"""Avisos ao proprietário do bot por mensagem direta (seção 6.4: sem temporada, sem rodada).

O aviso é complementar aos alarmes: se a mensagem direta falhar, o problema fica no log e a
rotina segue. Ele nunca pode impedir uma transição ou uma rodada.
"""

import logging

from priestess.domain.errors import InfrastructureError
from priestess.ports.discord import DiscordGateway

logger = logging.getLogger("priestess.owner")


class OwnerAlerts:
    def __init__(self, discord: DiscordGateway, owner_id: str) -> None:
        self._discord = discord
        self._owner_id = owner_id

    def notify(self, content: str) -> bool:
        if not self._owner_id:
            logger.warning("Aviso ao proprietário sem ID configurado: %s", content)
            return False
        try:
            self._discord.direct_message(self._owner_id, content)
        except InfrastructureError:
            logger.exception("Não consegui avisar o proprietário: %s", content)
            return False
        return True
