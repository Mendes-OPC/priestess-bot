"""Regras da reconciliação (seção 10.1 da arquitetura): o que refazer e até quando.

A verificação roda de hora em hora. Ela só age depois da idade máxima do evento do Scheduler, para
nunca correr junto com uma retentativa do disparo original:
- abertura das 12h: recuperada até as 16h (ainda sobram 6 h de jogo). Depois disso o dia fica sem
  rodada nas Guilds que faltaram, e o proprietário é avisado uma vez;
- encerramento das 22h: sempre recuperado (revelar tarde é melhor que não revelar), a partir das
  23h do mesmo dia e também no dia seguinte.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from priestess.domain.calendar import GAME_TZ, closes_at, opens_at, round_date

OPEN = "open_rounds"
CLOSE = "close_rounds"
SCHEDULES = "schedules"

OPEN_MAX_AGE = timedelta(minutes=15)
CLOSE_MAX_AGE = timedelta(hours=1)
"""Idades máximas dos agendamentos fixos na stack (RetryPolicy)."""
RECOVER_OPEN_UNTIL = time(16, 0)


@dataclass(frozen=True)
class TriggerRun:
    """Último registro de um disparo (abertura ou encerramento) de um dia."""

    day: date
    action: str
    source: str
    """"schedule" (disparo do Scheduler) ou "reconcile" (recuperado pela verificação)."""
    at: datetime
    done: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    attempts: int = 1
    alerted: bool = False

    @property
    def complete(self) -> bool:
        """Nenhuma Guild falhou e o disparo não foi descartado por atraso."""
        return not self.failed and self.skipped.get("*") != "abertura tardia"


def open_window(now: datetime) -> tuple[datetime, datetime] | None:
    """(horário programado, prazo de recuperação) da abertura de hoje, se a verificação já pode
    agir sobre ela; None antes do fim da idade máxima do disparo original."""
    day = round_date(now)
    scheduled = opens_at(day)
    if now < scheduled + OPEN_MAX_AGE:
        return None
    return scheduled, datetime.combine(day, RECOVER_OPEN_UNTIL, tzinfo=GAME_TZ)


def close_days(now: datetime) -> list[date]:
    """Dias cujo encerramento a verificação confere: ontem e, a partir das 23h, hoje."""
    today = round_date(now)
    days = [today - timedelta(days=1)]
    if now >= closes_at(today) + CLOSE_MAX_AGE:
        days.append(today)
    return days


def recovery_limit(scheduled: datetime, until: datetime) -> timedelta:
    """Atraso aceito pela abertura recuperada: do horário programado até o prazo."""
    return until - scheduled
