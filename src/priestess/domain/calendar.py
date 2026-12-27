"""Calendário do jogo: as rodadas seguem o dia em America/Sao_Paulo (Documento Mestre, seção 4)."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

GAME_TZ = ZoneInfo("America/Sao_Paulo")
OPENS_AT = time(12, 0)
CLOSES_AT = time(22, 0)


def round_date(now: datetime) -> date:
    """Dia da rodada para um instante qualquer (timezone-aware)."""
    return now.astimezone(GAME_TZ).date()


def closes_at(day: date) -> datetime:
    """Prazo da rodada do dia: 22h em São Paulo."""
    return datetime.combine(day, CLOSES_AT, tzinfo=GAME_TZ)


def opens_at(day: date) -> datetime:
    """Abertura da rodada do dia: 12h em São Paulo."""
    return datetime.combine(day, OPENS_AT, tzinfo=GAME_TZ)
