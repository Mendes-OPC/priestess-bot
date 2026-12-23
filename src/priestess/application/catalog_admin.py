"""Catálogo pelo proprietário: /catalogo enviar e /catalogo status (seções 8.2 e 8.3).

O envio é validado por inteiro antes de gravar: um arquivo com qualquer problema é recusado e
o catálogo atual continua valendo. Gravar cria uma versão nova no bucket versionado, e as
funções passam a usá-la na próxima verificação do cache. Rodadas em andamento não mudam,
porque guardam o snapshot do operador (ADR-005).
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime

from priestess.domain.arkdle import (
    InvalidCatalogError,
    OperatorCatalog,
    check_publishable,
    parse_catalog,
)
from priestess.domain.errors import InfrastructureError
from priestess.ports.catalog import ArkdleCatalogProvider, CatalogStore
from priestess.ports.discord import AttachmentFetcher

ARKDLE = "arkdle"
MAX_CATALOG_BYTES = 1024 * 1024
"""O catálogo atual tem cerca de 100 KB; 1 MB deixa folga sem aceitar qualquer coisa."""

logger = logging.getLogger("priestess.catalog_admin")


@dataclass(frozen=True)
class CatalogStatus:
    total: int
    available: int
    version_id: str | None
    updated_at: datetime | None


@dataclass(frozen=True)
class PublishResult:
    total: int
    available: int
    version_id: str
    added: tuple[str, ...]
    removed: tuple[str, ...]
    compared: bool
    """False se o catálogo anterior não pôde ser lido para a comparação."""


class CatalogStatusQuery:
    def __init__(self, provider: ArkdleCatalogProvider, store: CatalogStore) -> None:
        self._provider = provider
        self._store = store

    def status(self) -> CatalogStatus:
        catalog = self._provider.get()
        stored = self._store.describe(ARKDLE)
        return CatalogStatus(
            total=len(catalog),
            available=len(catalog.eligible_ids()),
            version_id=stored.version_id if stored else None,
            updated_at=stored.updated_at if stored else None,
        )


class CatalogPublisher:
    def __init__(
        self,
        fetcher: AttachmentFetcher,
        store: CatalogStore,
        provider: ArkdleCatalogProvider,
    ) -> None:
        self._fetcher = fetcher
        self._store = store
        self._provider = provider

    def publish(self, url: str) -> PublishResult:
        body = self._fetcher.fetch_attachment(url, MAX_CATALOG_BYTES)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise InvalidCatalogError(f"O arquivo não é um JSON válido: {exc}") from exc
        catalog = parse_catalog(data)
        check_publishable(catalog)

        previous = self._current()
        version_id = self._store.put(ARKDLE, body)
        new_ids = catalog.ids()
        old_ids = previous.ids() if previous else new_ids
        return PublishResult(
            total=len(catalog),
            available=len(catalog.eligible_ids()),
            version_id=version_id,
            added=tuple(sorted(new_ids - old_ids)),
            removed=tuple(sorted(old_ids - new_ids)),
            compared=previous is not None,
        )

    def _current(self) -> OperatorCatalog | None:
        try:
            return self._provider.get()
        except InfrastructureError:
            logger.warning("Catálogo atual indisponível: o envio segue sem comparação")
            return None
