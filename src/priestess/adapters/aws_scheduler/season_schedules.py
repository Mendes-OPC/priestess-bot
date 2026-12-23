"""Agendamento único do fim de cada temporada no EventBridge Scheduler (seção 6.4).

Um `at(...)` por temporada, no grupo próprio do bot, apagado pelo Scheduler depois de disparar.
A retentativa e a fila de falha de entrega são as mesmas dos agendamentos fixos (ADR-007).
"""

import json
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.domain.calendar import GAME_TZ
from priestess.domain.errors import InfrastructureError
from priestess.domain.season import Season

MAX_EVENT_AGE = 24 * 3600
"""A transição atrasada continua correta (seção 6.4), então ela pode esperar até 24 h."""


def schedule_name(season_id: str) -> str:
    return f"season-end-{season_id}"


class SchedulerSeasonEnd:
    def __init__(
        self, client: Any, group: str, function_arn: str, role_arn: str, dlq_arn: str
    ) -> None:
        self._client = client
        self._group = group
        self._function_arn = function_arn
        self._role_arn = role_arn
        self._dlq_arn = dlq_arn

    def schedule_end(self, season: Season) -> None:
        local_end = season.ends_at.astimezone(GAME_TZ)
        event = {
            "action": "end_season",
            "season_id": season.season_id,
            "scheduled_time": "<aws.scheduler.scheduled-time>",
        }
        try:
            self._client.create_schedule(
                Name=schedule_name(season.season_id),
                GroupName=self._group,
                ScheduleExpression=f"at({local_end:%Y-%m-%dT%H:%M:%S})",
                ScheduleExpressionTimezone=str(GAME_TZ),
                FlexibleTimeWindow={"Mode": "OFF"},
                ActionAfterCompletion="DELETE",
                Target={
                    "Arn": self._function_arn,
                    "RoleArn": self._role_arn,
                    "Input": json.dumps(event),
                    "RetryPolicy": {
                        "MaximumEventAgeInSeconds": MAX_EVENT_AGE,
                        "MaximumRetryAttempts": 5,
                    },
                    "DeadLetterConfig": {"Arn": self._dlq_arn},
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConflictException":
                return  # já agendado: retentativa da mesma criação
            raise InfrastructureError(f"Scheduler falhou em schedule_end: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"Scheduler falhou em schedule_end: {exc}") from exc
