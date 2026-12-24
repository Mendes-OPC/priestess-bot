"""Conferência das mídias no bucket antes de publicar um catálogo que as referencia."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError
from priestess.domain.guess_who import IMAGE_PREFIX
from priestess.ports.catalog import StoredMedia

MAX_MEDIA_BYTES = 9 * 1024 * 1024
"""Abaixo do limite de anexo do Discord (10 MB); a maior arte do acervo tem 4,2 MB."""


class S3MediaStore:
    def __init__(self, client: Any, bucket: str, prefix: str = IMAGE_PREFIX) -> None:
        self._s3 = client
        self._bucket = bucket
        self._prefix = prefix

    def missing(self, keys: set[str]) -> set[str]:
        """Uma listagem paginada do prefixo (cerca de 2 mil objetos) custa menos que um HEAD
        por chave."""
        existing: set[str] = set()
        try:
            pages = self._s3.get_paginator("list_objects_v2").paginate(
                Bucket=self._bucket, Prefix=self._prefix
            )
            for page in pages:
                existing.update(obj["Key"] for obj in page.get("Contents", []))
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"S3 falhou ao listar as imagens: {exc}") from exc
        return keys - existing

    def read(self, key: str, version_id: str | None = None) -> StoredMedia:
        params = {"Bucket": self._bucket, "Key": key}
        if version_id:
            params["VersionId"] = version_id
        try:
            resp = self._s3.get_object(**params)
            if resp.get("ContentLength", 0) > MAX_MEDIA_BYTES:
                raise InfrastructureError(f"{key} passa do limite de anexo do Discord.")
            body = resp["Body"].read()
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"S3 falhou ao ler {key}: {exc}") from exc
        return StoredMedia(body, resp.get("VersionId"))
