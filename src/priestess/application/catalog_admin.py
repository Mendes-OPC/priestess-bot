"""Catálogos pelo proprietário: /catalogo enviar e /catalogo status (seções 8.2 e 8.3).

O envio é validado por inteiro antes de gravar: um arquivo com qualquer problema é recusado e
o catálogo atual continua valendo. Gravar cria uma versão nova no bucket versionado, e as
funções passam a usá-la na próxima verificação do cache. Rodadas em andamento não mudam,
porque guardam o snapshot do operador (ADR-005).

Cada jogo entra como um `GameCatalog` (como ler, como validar, onde está o atual). Nos jogos de
mídia (Guess Who e Musiquiz), o catálogo só é aceito se todos os arquivos que ele cita já
estiverem no bucket.
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from priestess.domain import arkdle, guess_who, musiquiz
from priestess.domain.arkdle import InvalidCatalogError
from priestess.domain.errors import CatalogNotPublishedError, InfrastructureError
from priestess.ports.catalog import (
    ArkdleCatalogProvider,
    CatalogStore,
    GuessWhoCatalogProvider,
    MediaStore,
    MusiquizCatalogProvider,
)
from priestess.ports.discord import AttachmentFetcher

ARKDLE = "arkdle"
GUESS_WHO = "guess_who"
MUSIQUIZ = "musiquiz"
MAX_CATALOG_BYTES = 1024 * 1024
"""O catálogo do Arkdle tem cerca de 100 KB e o do Guess Who cerca de 400 KB; 1 MB deixa folga."""

logger = logging.getLogger("priestess.catalog_admin")


class Catalog(Protocol):
    def __len__(self) -> int: ...

    def ids(self) -> set[str]: ...

    def eligible_ids(self) -> list[str]: ...


class CatalogProvider(Protocol):
    def get(self) -> Catalog: ...


@dataclass(frozen=True)
class GameCatalog:
    game: str
    label: str
    provider: CatalogProvider
    parse: Callable[[object], Catalog]
    check: Callable[[Catalog], None]
    media_keys: Callable[[Catalog], set[str]] | None = None
    """Chaves de mídia que o catálogo cita e que precisam existir no bucket."""
    upload_tool: str = ""
    """Ferramenta que envia essas mídias, para a mensagem de recusa."""


def arkdle_catalog(provider: ArkdleCatalogProvider) -> GameCatalog:
    return GameCatalog(ARKDLE, "Arkdle", provider, arkdle.parse_catalog, arkdle.check_publishable)


def guess_who_catalog(provider: GuessWhoCatalogProvider) -> GameCatalog:
    return GameCatalog(
        GUESS_WHO,
        "Guess Who",
        provider,
        guess_who.parse_catalog,
        guess_who.check_publishable,
        media_keys=lambda c: c.media_keys(),
        upload_tool="tools/sync_guess_who.py",
    )


def musiquiz_catalog(provider: MusiquizCatalogProvider) -> GameCatalog:
    return GameCatalog(
        MUSIQUIZ,
        "Musiquiz",
        provider,
        musiquiz.parse_catalog,
        musiquiz.check_publishable,
        media_keys=lambda c: c.media_keys(),
        upload_tool="tools/sync_musiquiz.py",
    )


@dataclass(frozen=True)
class CatalogStatus:
    label: str
    total: int
    available: int
    version_id: str | None
    updated_at: datetime | None
    present: bool = True
    """False se esse jogo ainda não tem catálogo publicado."""


@dataclass(frozen=True)
class PublishResult:
    label: str
    total: int
    available: int
    version_id: str
    added: tuple[str, ...]
    removed: tuple[str, ...]
    compared: bool
    """False se o catálogo anterior não pôde ser lido para a comparação."""


class CatalogStatusQuery:
    def __init__(self, games: list[GameCatalog], store: CatalogStore) -> None:
        self._games = games
        self._store = store

    def status(self) -> list[CatalogStatus]:
        result = []
        for spec in self._games:
            stored = self._store.describe(spec.game)
            if stored is None:
                result.append(CatalogStatus(spec.label, 0, 0, None, None, present=False))
                continue
            catalog = spec.provider.get()
            result.append(
                CatalogStatus(
                    spec.label,
                    total=len(catalog),
                    available=len(catalog.eligible_ids()),
                    version_id=stored.version_id,
                    updated_at=stored.updated_at,
                )
            )
        return result


class CatalogPublisher:
    def __init__(
        self,
        fetcher: AttachmentFetcher,
        store: CatalogStore,
        games: list[GameCatalog],
        media: MediaStore | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._store = store
        self._games: Mapping[str, GameCatalog] = {g.game: g for g in games}
        self._media = media

    def publish(self, game: str, url: str) -> PublishResult:
        spec = self._games.get(game)
        if spec is None:
            raise InvalidCatalogError(f"Jogo sem catálogo: {game!r}.")
        body = self._fetcher.fetch_attachment(url, MAX_CATALOG_BYTES)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise InvalidCatalogError(f"O arquivo não é um JSON válido: {exc}") from exc
        catalog = spec.parse(data)
        spec.check(catalog)
        if spec.media_keys is not None:
            self._check_media(spec, spec.media_keys(catalog))

        previous = self._current(spec)
        version_id = self._store.put(spec.game, body)
        new_ids = catalog.ids()
        old_ids = previous.ids() if previous else new_ids
        return PublishResult(
            label=spec.label,
            total=len(catalog),
            available=len(catalog.eligible_ids()),
            version_id=version_id,
            added=tuple(sorted(new_ids - old_ids)),
            removed=tuple(sorted(old_ids - new_ids)),
            compared=previous is not None,
        )

    def _check_media(self, spec: GameCatalog, keys: set[str]) -> None:
        if self._media is None:
            raise InfrastructureError("Sem acesso às mídias para conferir o catálogo.")
        missing = sorted(self._media.missing(keys))
        if missing:
            shown = ", ".join(missing[:5])
            more = f" e mais {len(missing) - 5}" if len(missing) > 5 else ""
            raise InvalidCatalogError(
                f"Arquivos citados que não estão no bucket ({len(missing)}): {shown}{more}. "
                f"Envie os arquivos com {spec.upload_tool} antes do catálogo."
            )

    def _current(self, spec: GameCatalog) -> Catalog | None:
        """Catálogo em vigor, só para comparar; nunca impede a publicação."""
        try:
            return spec.provider.get()
        except CatalogNotPublishedError:
            return None  # primeira publicação: não há com o que comparar
        except InfrastructureError:
            logger.warning("Catálogo atual do %s indisponível: segue sem comparação", spec.label)
            return None
