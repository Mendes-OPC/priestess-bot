"""Trabalho assíncrono: invoca a função agendada com InvocationType=Event (seção 6)."""

import json
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.errors import InfrastructureError


class LambdaAsyncWork:
    def __init__(self, client: Any, function_name: str) -> None:
        self._lambda = client
        self._function = function_name

    def submit(self, job: dict[str, Any]) -> None:
        try:
            self._lambda.invoke(
                FunctionName=self._function,
                InvocationType="Event",
                Payload=json.dumps(job).encode(),
            )
        except (ClientError, BotoCoreError) as exc:
            raise InfrastructureError(f"Falha ao enviar trabalho assíncrono: {exc}") from exc
