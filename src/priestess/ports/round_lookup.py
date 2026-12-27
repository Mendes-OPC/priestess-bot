from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class RoundSummary:
    """O que o histórico precisa da sessão (item META) de uma rodada."""

    answer_id: str
    answer_name: str
    status: str
    """Estado da sessão: só COMPLETED revela a resposta (CANCELLED nunca revela)."""
    details: tuple[tuple[str, str], ...] = ()

    @property
    def revealed(self) -> bool:
        return self.status == "COMPLETED"

    def detail(self, key: str) -> str | None:
        return dict(self.details).get(key)


RoundKey = tuple[date, str]
"""(dia, jogo), como no histórico."""


class RoundLookup(Protocol):
    def get_many(self, guild_id: str, keys: Iterable[RoundKey]) -> dict[RoundKey, RoundSummary]:
        """Sessões das rodadas pedidas; uma rodada sem sessão fica de fora."""
        ...


class NameLookup(Protocol):
    def name_of(self, game: str, item_id: str) -> str | None:
        """Nome atual de um item do catálogo do jogo, para mostrar palpites; None se não houver."""
        ...
