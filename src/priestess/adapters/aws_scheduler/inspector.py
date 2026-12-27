"""Conferência dos agendamentos no EventBridge Scheduler (só leitura)."""

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from priestess.adapters.aws_scheduler.season_schedules import schedule_name
from priestess.domain.errors import InfrastructureError


class SchedulerInspector:
    def __init__(self, client: Any, daily: dict[str, str], season_group: str) -> None:
        """`daily`: nome do agendamento fixo -> descrição ("abertura das 12h")."""
        self._client = client
        self._daily = daily
        self._season_group = season_group

    def _state(self, name: str, group: str) -> str | None:
        try:
            return self._client.get_schedule(Name=name, GroupName=group)["State"]
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return None
            raise InfrastructureError(f"Scheduler falhou ao ler {name}: {exc}") from exc
        except BotoCoreError as exc:
            raise InfrastructureError(f"Scheduler falhou ao ler {name}: {exc}") from exc

    def daily_problems(self) -> list[str]:
        problems = []
        for name, label in self._daily.items():
            state = self._state(name, "default")
            if state is None:
                problems.append(f"{label} ({name}) não existe")
            elif state != "ENABLED":
                problems.append(f"{label} ({name}) está {state}")
        return problems

    def season_end_exists(self, season_id: str) -> bool:
        return self._state(schedule_name(season_id), self._season_group) is not None
