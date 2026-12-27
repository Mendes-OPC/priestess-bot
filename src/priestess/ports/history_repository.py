from datetime import date
from typing import Protocol

from priestess.domain.history import HistoryEntry


class HistoryRepository(Protocol):
    def list_entries(
        self, guild_id: str, user_id: str, first_day: date, last_day: date
    ) -> list[HistoryEntry]:
        """Rodadas jogadas no intervalo (dias inclusivos), da mais recente para a mais antiga.

        Uma temporada tem no máximo ~270 linhas por jogador (3 jogos x 90 dias): lida de uma vez.
        """
        ...
