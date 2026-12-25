"""Porta dos catálogos. A implementação lê do S3 com cache (seção 8.3 da arquitetura)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from priestess.domain.arkdle import OperatorCatalog
from priestess.domain.guess_who import GuessWhoCatalog
from priestess.domain.musiquiz import MusiquizCatalog


class ArkdleCatalogProvider(Protocol):
    def get(self) -> OperatorCatalog:
        """Último catálogo válido. InfrastructureError se não houver nenhum utilizável."""
        ...


class GuessWhoCatalogProvider(Protocol):
    def get(self) -> GuessWhoCatalog:
        """Último catálogo válido. InfrastructureError se não houver nenhum utilizável."""
        ...


class MusiquizCatalogProvider(Protocol):
    def get(self) -> MusiquizCatalog: ...


class MediaStore(Protocol):
    """Arquivos de mídia dos jogos no bucket (imagens do Guess Who)."""

    def missing(self, keys: set[str]) -> set[str]:
        """Quais destas chaves não existem no bucket."""
        ...


@dataclass(frozen=True)
class StoredMedia:
    body: bytes
    version_id: str | None


class MediaReader(Protocol):
    def read(self, key: str, version_id: str | None = None) -> StoredMedia:
        """Lê o arquivo (na versão pedida, se houver). InfrastructureError se não der."""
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
