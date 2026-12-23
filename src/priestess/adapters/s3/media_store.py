"""Conferência das mídias no bucket antes de publicar um catálogo que as referencia."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError
from priestess.domain.guess_who import IMAGE_PREFIX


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
