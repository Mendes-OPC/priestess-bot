"""Mídias dos jogos no bucket: conferência antes de publicar um catálogo e leitura na rodada."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError
from priestess.ports.catalog import StoredMedia

MAX_MEDIA_BYTES = 9 * 1024 * 1024
"""Abaixo do limite de anexo do Discord (10 MB); a maior arte do acervo tem 4,2 MB."""


class S3MediaStore:
    def __init__(self, client: Any, bucket: str) -> None:
        self._s3 = client
        self._bucket = bucket

    def missing(self, keys: set[str]) -> set[str]:
        """Lista os prefixos das chaves (`guess-who/`, `musiquiz/`): uma listagem paginada
        (cerca de 2 mil objetos) custa menos que um HEAD por chave."""
        existing: set[str] = set()
        prefixes = {key.split("/", 1)[0] + "/" for key in keys}
        try:
            paginator = self._s3.get_paginator("list_objects_v2")
            for prefix in sorted(prefixes):
                for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
                    existing.update(obj["Key"] for obj in page.get("Contents", []))
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"S3 falhou ao listar as mídias: {exc}") from exc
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
