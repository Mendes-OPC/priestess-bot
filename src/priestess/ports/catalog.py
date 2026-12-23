"""Porta dos catálogos. A implementação lê do S3 com cache (seção 8.3 da arquitetura)."""

from typing import Protocol

from priestess.domain.arkdle import OperatorCatalog


class ArkdleCatalogProvider(Protocol):
    def get(self) -> OperatorCatalog:
        """Último catálogo válido. InfrastructureError se não houver nenhum utilizável."""
        ...
