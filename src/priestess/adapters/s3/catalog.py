"""Catálogo do Arkdle lido do S3 com cache em memória (seção 8.3 da arquitetura).

- O catálogo fica na memória do contêiner da Lambda.
- A cada CHECK_EVERY, um GET condicional (If-None-Match com o ETag) verifica se mudou;
  sem mudança, o S3 responde 304 sem corpo.
- Um catálogo novo inválido é recusado por inteiro e o anterior continua valendo.
- Se o S3 falhar, o último catálogo válido serve por até STALE_LIMIT; depois disso, ou sem
  nenhum catálogo carregado, a falha vira InfrastructureError.
"""

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.arkdle import InvalidCatalogError, OperatorCatalog, parse_catalog
from priestess.domain.errors import InfrastructureError
from priestess.ports.clock import Clock

ARKDLE_KEY = "catalogs/arkdle/operators.json"
CHECK_EVERY = timedelta(minutes=5)
STALE_LIMIT = timedelta(hours=24)

logger = logging.getLogger("priestess.catalog")


class S3ArkdleCatalog:
    def __init__(self, client: Any, bucket: str, clock: Clock, key: str = ARKDLE_KEY) -> None:
        self._s3 = client
        self._bucket = bucket
        self._key = key
        self._clock = clock
        self._catalog: OperatorCatalog | None = None
        self._etag: str | None = None
        self._confirmed_at: datetime | None = None  # última vez que o S3 confirmou a versão
        self._checked_at: datetime | None = None

    def get(self) -> OperatorCatalog:
        now = self._clock.now()
        if self._catalog and self._checked_at and now - self._checked_at < CHECK_EVERY:
            return self._catalog
        self._checked_at = now
        try:
            self._refresh(now)
        except (ClientError, BotoCoreError) as exc:
            if self._catalog and self._confirmed_at and now - self._confirmed_at < STALE_LIMIT:
                logger.warning("S3 indisponível; usando o último catálogo válido: %s", exc)
                return self._catalog
            raise InfrastructureError(f"Catálogo do Arkdle indisponível: {exc}") from exc
        if self._catalog is None:
            raise InfrastructureError("Nenhum catálogo válido do Arkdle foi carregado.")
        return self._catalog

    def _refresh(self, now: datetime) -> None:
        params = {"Bucket": self._bucket, "Key": self._key}
        if self._etag:
            params["IfNoneMatch"] = self._etag
        try:
            resp = self._s3.get_object(**params)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("304", "NotModified"):
                self._confirmed_at = now
                return
            raise
        etag = resp.get("ETag")
        try:
            catalog = parse_catalog(json.loads(resp["Body"].read()))
        except (InvalidCatalogError, ValueError) as exc:
            # Versão nova quebrada: mantém a anterior e não marca o ETag como visto,
            # para tentar de novo na próxima verificação (pode ter sido corrigida).
            logger.error("Catálogo %s recusado: %s", etag, exc)
            return
        self._catalog, self._etag, self._confirmed_at = catalog, etag, now
