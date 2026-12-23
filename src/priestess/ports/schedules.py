"""Porta dos agendamentos únicos: o fim de cada temporada (seção 6.4)."""

from typing import Protocol

from priestess.domain.season import Season


class SeasonEndSchedules(Protocol):
    def schedule_end(self, season: Season) -> None:
        """Agenda a transição para o fim da temporada. Idempotente: repetir não duplica."""
        ...
