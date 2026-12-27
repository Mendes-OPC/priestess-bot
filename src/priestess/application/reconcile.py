"""Reconciliação de hora em hora (seção 10.1): refaz o que faltou e confere os agendamentos.

Cada disparo do Scheduler fica registrado (`RunLog`). A verificação lê o registro do dia e:
1. processa fins de temporada pendentes (o agendamento único pode ter falhado);
2. recupera a abertura das 12h até as 16h; depois disso, avisa o proprietário uma vez;
3. recupera o encerramento das 22h de ontem e, a partir das 23h, o de hoje;
4. confere os agendamentos fixos e recria o fim de uma temporada futura que sumiu.

Tudo o que ela chama já é idempotente, então refazer uma Guild que deu certo não muda nada.
Avisos ao proprietário são únicos por dia e assunto (`mark_alerted`).
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from priestess.application.owner import OwnerAlerts
from priestess.application.rounds import RoundReport, RoundService
from priestess.application.season_end import SeasonEndService
from priestess.domain.calendar import closes_at, round_date
from priestess.domain.errors import PriestessError
from priestess.domain.reconcile import (
    CLOSE,
    OPEN,
    SCHEDULES,
    TriggerRun,
    close_days,
    open_window,
    recovery_limit,
)
from priestess.ports.clock import Clock
from priestess.ports.reconcile import RunLog, ScheduleInspector
from priestess.ports.schedules import SeasonEndSchedules
from priestess.ports.season_repository import SeasonRepository

logger = logging.getLogger("priestess.reconcile")


class ReconcileTexts(Protocol):
    def open_missed(self, day: date, run: TriggerRun | None) -> str: ...

    def close_failing(self, day: date, run: TriggerRun) -> str: ...

    def schedules_broken(self, problems: list[str]) -> str: ...


@dataclass
class ReconcileReport:
    actions: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def run_from(report: RoundReport, day: date, action: str, source: str, at: datetime) -> TriggerRun:
    return TriggerRun(
        day, action, source, at, len(report.done), dict(report.failed), dict(report.skipped)
    )


class Reconciler:
    def __init__(
        self,
        rounds: RoundService,
        season_end: SeasonEndService,
        runs: RunLog,
        inspector: ScheduleInspector,
        season_schedules: SeasonEndSchedules,
        seasons: SeasonRepository,
        owner: OwnerAlerts,
        texts: ReconcileTexts,
        clock: Clock,
    ) -> None:
        self._rounds = rounds
        self._season_end = season_end
        self._runs = runs
        self._inspector = inspector
        self._season_schedules = season_schedules
        self._seasons = seasons
        self._owner = owner
        self._texts = texts
        self._clock = clock

    def reconcile(self) -> ReconcileReport:
        now = self._clock.now()
        report = ReconcileReport()
        ended = self._season_end.end_due(now)
        if ended.done or ended.failed:
            report.actions.append("fim de temporada")
            report.failed.update({f"fim:{g}": e for g, e in ended.failed.items()})
        self._open(now, report)
        for day in close_days(now):
            self._close(day, now, report)
        self._schedules(now, report)
        return report

    def _open(self, now: datetime, report: ReconcileReport) -> None:
        window = open_window(now)
        if window is None:
            return
        scheduled, until = window
        day = round_date(scheduled)
        run = self._runs.get(day, OPEN)
        if run and run.complete:
            return
        if now < until:
            opened = self._rounds.open_rounds(scheduled, recovery_limit(scheduled, until))
            self._runs.record(run_from(opened, day, OPEN, "reconcile", now))
            report.actions.append(f"abertura de {day}")
            report.failed.update({f"abertura:{g}": e for g, e in opened.failed.items()})
            return
        # Passou das 16h: o dia fica sem rodada onde faltou.
        if self._runs.mark_alerted(day, OPEN):
            self._owner.notify(self._texts.open_missed(day, run))
            report.alerts.append(f"abertura de {day} perdida")

    def _close(self, day: date, now: datetime, report: ReconcileReport) -> None:
        run = self._runs.get(day, CLOSE)
        if run and run.complete:
            return
        closed = self._rounds.close_rounds(closes_at(day))
        recovered = run_from(closed, day, CLOSE, "reconcile", now)
        self._runs.record(recovered)
        report.actions.append(f"encerramento de {day}")
        if closed.failed:
            report.failed.update({f"encerramento:{g}": e for g, e in closed.failed.items()})
            if self._runs.mark_alerted(day, CLOSE):
                self._owner.notify(self._texts.close_failing(day, recovered))
                report.alerts.append(f"encerramento de {day} falhando")

    def _schedules(self, now: datetime, report: ReconcileReport) -> None:
        problems = self._inspector.daily_problems()
        for season in self._seasons.list_all():
            if season.ended_at is not None or season.ends_at <= now:
                continue
            if self._inspector.season_end_exists(season.season_id):
                continue
            try:
                self._season_schedules.schedule_end(season)
                problems.append(f"fim da temporada {season.season_id} sumiu e foi recriado")
            except PriestessError as exc:
                problems.append(f"fim da temporada {season.season_id} sumiu: {exc}")
        if problems:
            logger.warning("Agendamentos com problema: %s", problems)
            if self._runs.mark_alerted(round_date(now), SCHEDULES):
                self._owner.notify(self._texts.schedules_broken(problems))
                report.alerts.append("agendamentos")
