"""Porta dos catálogos. A implementação lê do S3 com cache (seção 8.3 da arquitetura)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from priestess.domain.arkdle import OperatorCatalog


class ArkdleCatalogProvider(Protocol):
    def get(self) -> OperatorCatalog:
        """Último catálogo válido. InfrastructureError se não houver nenhum utilizável."""
        ...


@dataclass(frozen=True)
class StoredCatalog:
    version_id: str
    updated_at: datetime
    size: int


class CatalogStore(Protocol):
    """Arquivo do catálogo no bucket versionado: cada envio é uma versão nova."""

    def put(self, game: str, body: bytes) -> str:
        """Grava e devolve o ID da versão."""
        ...

    def describe(self, game: str) -> StoredCatalog | None: ...
