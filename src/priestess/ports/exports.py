"""Portas das exportações: registro dos pedidos, cópia do arquivo e participações por rodada."""

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from priestess.domain.exports import ExportRequest
from priestess.domain.history import HistoryEntry


class ExportRepository(Protocol):
    def create(self, request: ExportRequest) -> None: ...

    def get(self, export_id: str) -> ExportRequest | None: ...

    def save(self, request: ExportRequest) -> None:
        """Grava o estado final (entregue ou falhou)."""
        ...

    def recent(self, limit: int) -> list[ExportRequest]:
        """Pedidos mais recentes primeiro."""
        ...


class ExportStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def read(self, key: str) -> bytes | None:
        """Conteúdo da cópia, ou None se ela já foi apagada."""
        ...


@dataclass(frozen=True)
class RoundPlayer:
    user_id: str
    display_name: str
    entry: HistoryEntry


class ParticipationSource(Protocol):
    def players(self, guild_id: str, game: str, day: date) -> list[RoundPlayer]:
        """Participações de uma rodada (todos os jogadores), numa Query pela sessão."""
        ...
