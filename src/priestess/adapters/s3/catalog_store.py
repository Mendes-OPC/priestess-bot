"""Gravação e metadados do catálogo no bucket versionado (seção 8.1)."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.s3.catalog import ARKDLE_KEY, GUESS_WHO_KEY, MUSIQUIZ_KEY
from priestess.domain.errors import InfrastructureError
from priestess.ports.catalog import StoredCatalog

KEYS = {"arkdle": ARKDLE_KEY, "guess_who": GUESS_WHO_KEY, "musiquiz": MUSIQUIZ_KEY}


class S3CatalogStore:
    def __init__(self, client: Any, bucket: str) -> None:
        self._s3 = client
        self._bucket = bucket

    def put(self, game: str, body: bytes) -> str:
        try:
            resp = self._s3.put_object(
                Bucket=self._bucket,
                Key=KEYS[game],
                Body=body,
                ContentType="application/json",
            )
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"S3 falhou ao gravar o catálogo: {exc}") from exc
        return resp.get("VersionId", "")

    def describe(self, game: str) -> StoredCatalog | None:
        try:
            resp = self._s3.head_object(Bucket=self._bucket, Key=KEYS[game])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise InfrastructureError(f"S3 falhou ao ler o catálogo: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"S3 falhou ao ler o catálogo: {exc}") from exc
        return StoredCatalog(resp.get("VersionId", ""), resp["LastModified"], resp["ContentLength"])
