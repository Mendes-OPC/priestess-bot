"""Cópia das exportações em `exports/`, apagada pela regra de ciclo de vida do bucket."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError


class S3ExportStore:
    def __init__(self, client: Any, bucket: str) -> None:
        self._s3 = client
        self._bucket = bucket

    def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            self._s3.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"S3 falhou ao gravar {key}: {exc}") from exc

    def read(self, key: str) -> bytes | None:
        try:
            return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise InfrastructureError(f"S3 falhou ao ler {key}: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"S3 falhou ao ler {key}: {exc}") from exc
