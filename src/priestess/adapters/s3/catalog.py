"""Catálogos dos jogos lidos do S3 com cache em memória (seção 8.3 da arquitetura).

- O catálogo fica na memória do contêiner da Lambda.
- A cada CHECK_EVERY, um GET condicional (If-None-Match com o ETag) verifica se mudou;
  sem mudança, o S3 responde 304 sem corpo.
- Um catálogo novo inválido é recusado por inteiro e o anterior continua valendo.
- Se o S3 falhar, o último catálogo válido serve por até STALE_LIMIT; depois disso, ou sem
  nenhum catálogo carregado, a falha vira InfrastructureError.
"""

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Generic, TypeVar

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain import guess_who, musiquiz
from priestess.domain.arkdle import InvalidCatalogError, OperatorCatalog, parse_catalog
from priestess.domain.errors import CatalogNotPublishedError, InfrastructureError
from priestess.ports.clock import Clock

ARKDLE_KEY = "catalogs/arkdle/operators.json"
GUESS_WHO_KEY = "catalogs/guess-who/operators.json"
MUSIQUIZ_KEY = "catalogs/musiquiz/tracks.json"
CHECK_EVERY = timedelta(minutes=5)
STALE_LIMIT = timedelta(hours=24)

logger = logging.getLogger("priestess.catalog")


C = TypeVar("C")


class S3Catalog(Generic[C]):  # noqa: UP046 (o Python local ainda é 3.11)
    def __init__(
        self,
        client: Any,
        bucket: str,
        clock: Clock,
        key: str,
        parse: Callable[[object], C],
        label: str,
    ) -> None:
        self._s3 = client
        self._bucket = bucket
        self._key = key
        self._clock = clock
        self._parse = parse
        self._label = label
        self._catalog: C | None = None
        self._etag: str | None = None
        self._confirmed_at: datetime | None = None  # última vez que o S3 confirmou a versão
        self._checked_at: datetime | None = None

    def get(self) -> C:
        now = self._clock.now()
        if self._catalog and self._checked_at and now - self._checked_at < CHECK_EVERY:
            return self._catalog
        self._checked_at = now
        try:
            self._refresh(now)
        except (ClientError, BotoCoreError) as exc:
            missing = isinstance(exc, ClientError) and _error_code(exc) == "NoSuchKey"
            if missing and self._catalog is None:
                raise CatalogNotPublishedError(
                    f"O catálogo do {self._label} ainda não foi publicado."
                ) from exc
            if self._catalog and self._confirmed_at and now - self._confirmed_at < STALE_LIMIT:
                logger.warning("S3 indisponível; usando o último catálogo válido: %s", exc)
                return self._catalog
            raise InfrastructureError(f"Catálogo do {self._label} indisponível: {exc}") from exc
        if self._catalog is None:
            raise InfrastructureError(f"Nenhum catálogo válido do {self._label} foi carregado.")
        return self._catalog

    def _refresh(self, now: datetime) -> None:
        params = {"Bucket": self._bucket, "Key": self._key}
        if self._etag:
            params["IfNoneMatch"] = self._etag
        try:
            resp = self._s3.get_object(**params)
        except ClientError as exc:
            if _error_code(exc) in ("304", "NotModified"):
                self._confirmed_at = now
                return
            raise
        etag = resp.get("ETag")
        try:
            catalog = self._parse(json.loads(resp["Body"].read()))
        except (InvalidCatalogError, ValueError) as exc:
            # Versão nova quebrada: mantém a anterior e não marca o ETag como visto,
            # para tentar de novo na próxima verificação (pode ter sido corrigida).
            logger.error("Catálogo %s recusado: %s", etag, exc)
            return
        self._catalog, self._etag, self._confirmed_at = catalog, etag, now


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


class S3ArkdleCatalog(S3Catalog[OperatorCatalog]):
    def __init__(self, client: Any, bucket: str, clock: Clock, key: str = ARKDLE_KEY) -> None:
        super().__init__(client, bucket, clock, key, parse_catalog, "Arkdle")


class S3GuessWhoCatalog(S3Catalog[guess_who.GuessWhoCatalog]):
    def __init__(self, client: Any, bucket: str, clock: Clock, key: str = GUESS_WHO_KEY) -> None:
        super().__init__(client, bucket, clock, key, guess_who.parse_catalog, "Guess Who")


class S3MusiquizCatalog(S3Catalog[musiquiz.MusiquizCatalog]):
    def __init__(self, client: Any, bucket: str, clock: Clock, key: str = MUSIQUIZ_KEY) -> None:
        super().__init__(client, bucket, clock, key, musiquiz.parse_catalog, "Musiquiz")
