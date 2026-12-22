"""Porta do relógio: o domínio nunca chama datetime.now() diretamente."""

from datetime import datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """Retorna o instante atual, sempre em UTC e com fuso (timezone-aware)."""
        ...
