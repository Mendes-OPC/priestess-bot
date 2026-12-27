"""Portas da reconciliação: registro dos disparos e conferência dos agendamentos."""

from datetime import date
from typing import Protocol

from priestess.domain.reconcile import TriggerRun


class RunLog(Protocol):
    def record(self, run: TriggerRun) -> None:
        """Grava o resultado mais recente do disparo e soma uma tentativa."""
        ...

    def get(self, day: date, action: str) -> TriggerRun | None: ...

    def mark_alerted(self, day: date, action: str) -> bool:
        """Marca que o proprietário foi avisado; False se já estava marcado (aviso único)."""
        ...


class ScheduleInspector(Protocol):
    def daily_problems(self) -> list[str]:
        """Agendamentos fixos (12h e 22h) ausentes ou desativados, descritos em texto."""
        ...

    def season_end_exists(self, season_id: str) -> bool: ...
