"""Reconciliação (Dia 30): janela da abertura até as 16h, encerramento sempre, avisos únicos."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from priestess.application.reconcile import Reconciler
from priestess.application.rounds import RoundReport
from priestess.domain.errors import InfrastructureError
from priestess.domain.reconcile import (
    CLOSE,
    OPEN,
    SCHEDULES,
    TriggerRun,
    close_days,
    open_window,
)
from priestess.domain.season import season_from_days
from priestess.handlers.scheduled import ScheduledApp
from priestess.handlers.texts import ReconcileMessages

DAY = date(2026, 12, 28)
OPEN_AT = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)  # 12h em São Paulo


def sp(hour, minute=20, day=DAY):
    """Horário de São Paulo (UTC-3) como instante UTC."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC) + timedelta(hours=3)


def test_janela_da_abertura():
    assert open_window(sp(12, 10)) is None  # ainda na idade máxima do disparo original
    scheduled, until = open_window(sp(12, 20))
    assert scheduled == OPEN_AT and until == sp(16, 0)


def test_dias_de_encerramento():
    assert close_days(sp(22, 30)) == [date(2026, 12, 27)]
    assert close_days(sp(23, 20)) == [date(2026, 12, 27), DAY]


def test_disparo_completo():
    run = TriggerRun(DAY, OPEN, "schedule", OPEN_AT)
    assert run.complete
    assert not replace(run, failed={"g": "erro"}).complete
    assert not replace(run, skipped={"*": "abertura tardia"}).complete
    assert replace(run, skipped={"*": "sem temporada"}).complete


class Clock:
    def __init__(self, now):
        self.now_value = now

    def now(self):
        return self.now_value


class Rounds:
    def __init__(self, open_report=None, close_report=None):
        self.open_report = open_report or RoundReport(done=["g"])
        self.close_report = close_report or RoundReport()
        self.calls = []

    def open_rounds(self, at, late_limit=None):
        self.calls.append(("open", at, late_limit))
        return self.open_report

    def close_rounds(self, at):
        self.calls.append(("close", at))
        return self.close_report


class SeasonEnd:
    def __init__(self):
        self.calls = []

    def end_due(self, at):
        self.calls.append(at)
        return RoundReport()


class Runs:
    def __init__(self, *runs):
        self.runs = {(r.day, r.action): r for r in runs}
        self.alerted = set()
        self.recorded = []

    def record(self, run):
        self.recorded.append(run)
        self.runs[(run.day, run.action)] = run

    def get(self, day, action):
        return self.runs.get((day, action))

    def mark_alerted(self, day, action):
        if (day, action) in self.alerted:
            return False
        self.alerted.add((day, action))
        return True


class Inspector:
    def __init__(self, problems=(), seasons_with_end=()):
        self.problems, self.with_end = list(problems), set(seasons_with_end)

    def daily_problems(self):
        return list(self.problems)

    def season_end_exists(self, season_id):
        return season_id in self.with_end


class SeasonSchedules:
    def __init__(self, fail=False):
        self.created, self.fail = [], fail

    def schedule_end(self, season):
        if self.fail:
            raise InfrastructureError("Scheduler fora")
        self.created.append(season.season_id)


SEASON = season_from_days("2027-t1", date(2027, 1, 1), date(2027, 3, 31))


class Seasons:
    def list_all(self):
        return [SEASON]


class Owner:
    def __init__(self):
        self.sent = []

    def notify(self, content):
        self.sent.append(content)
        return True


def done(day, action):
    return TriggerRun(day, action, "schedule", OPEN_AT, done=2)


YESTERDAY_CLOSED = done(date(2026, 12, 27), CLOSE)


def reconciler(now, runs=None, rounds=None, inspector=None, schedules=None):
    parts = {
        "rounds": rounds or Rounds(),
        "runs": runs if runs is not None else Runs(YESTERDAY_CLOSED),
        "inspector": inspector or Inspector(seasons_with_end={"2027-t1"}),
        "schedules": schedules or SeasonSchedules(),
        "owner": Owner(),
    }
    r = Reconciler(
        parts["rounds"],
        SeasonEnd(),
        parts["runs"],
        parts["inspector"],
        parts["schedules"],
        Seasons(),
        parts["owner"],
        ReconcileMessages(),
        Clock(now),
    )
    return r, parts


def test_abertura_registrada_e_completa_nao_e_refeita():
    r, p = reconciler(sp(13), Runs(YESTERDAY_CLOSED, done(DAY, OPEN)))
    report = r.reconcile()
    assert p["rounds"].calls == [] and report.actions == [] and p["owner"].sent == []


def test_abertura_que_nao_disparou_e_recuperada_ate_as_16h():
    r, p = reconciler(sp(15))
    report = r.reconcile()
    assert p["rounds"].calls == [("open", OPEN_AT, timedelta(hours=4))]
    (run,) = p["runs"].recorded
    assert (
        run.source == "reconcile" and run.complete and report.actions == ["abertura de 2026-12-28"]
    )


def test_abertura_com_falha_e_refeita_e_a_falha_volta_no_relatorio():
    failing = Rounds(open_report=RoundReport(done=["a"], failed={"b": "erro"}))
    partial = replace(done(DAY, OPEN), failed={"b": "erro"})
    r, p = reconciler(sp(14), Runs(YESTERDAY_CLOSED, partial), rounds=failing)
    assert r.reconcile().failed == {"abertura:b": "erro"}


def test_depois_das_16h_o_dia_fica_sem_rodada_e_o_proprietario_e_avisado_uma_vez():
    r, p = reconciler(sp(16))
    report = r.reconcile()
    assert p["rounds"].calls == [] and report.alerts == ["abertura de 2026-12-28 perdida"]
    assert "O disparo das 12h não aconteceu" in p["owner"].sent[0]
    r.reconcile()
    assert len(p["owner"].sent) == 1


def test_aviso_lista_as_guilds_que_falharam():
    partial = replace(done(DAY, OPEN), failed={"111": "x", "222": "y"})
    r, p = reconciler(sp(17), Runs(YESTERDAY_CLOSED, partial))
    r.reconcile()
    assert "falhou em 2 servidor(es): 111, 222" in p["owner"].sent[0]


def test_encerramento_de_ontem_recuperado_sem_janela():
    r, p = reconciler(sp(9), Runs())
    report = r.reconcile()
    assert p["rounds"].calls == [("close", datetime(2026, 12, 28, 1, 0, tzinfo=UTC))]
    assert report.actions == ["encerramento de 2026-12-27"]


def test_encerramento_de_hoje_so_depois_das_23h():
    runs = Runs(YESTERDAY_CLOSED, done(DAY, OPEN))
    r, p = reconciler(sp(22, 30), runs)
    r.reconcile()
    assert p["rounds"].calls == []
    r, p = reconciler(sp(23), runs)
    r.reconcile()
    assert p["rounds"].calls == [("close", datetime(2026, 12, 29, 1, 0, tzinfo=UTC))]


def test_encerramento_que_continua_falhando_avisa_uma_vez():
    failing = Rounds(close_report=RoundReport(failed={"g": "Discord fora"}))
    r, p = reconciler(sp(9), Runs(), rounds=failing)
    r.reconcile()
    r.reconcile()
    assert len(p["owner"].sent) == 1 and "Encerramento de 27/12" in p["owner"].sent[0]


def test_agendamento_do_fim_de_temporada_recriado_e_avisado():
    schedules = SeasonSchedules()
    r, p = reconciler(sp(9), inspector=Inspector(), schedules=schedules)
    report = r.reconcile()
    assert schedules.created == ["2027-t1"] and report.alerts == ["agendamentos"]
    assert "fim da temporada 2027-t1 sumiu e foi recriado" in p["owner"].sent[0]


def test_agendamento_fixo_ausente_avisado_uma_vez_por_dia():
    inspector = Inspector(["abertura das 12h (priestess-open-rounds) não existe"], {"2027-t1"})
    r, p = reconciler(sp(9), inspector=inspector)
    r.reconcile()
    r.reconcile()
    assert len(p["owner"].sent) == 1 and (DAY, SCHEDULES) in p["runs"].alerted


class FakeRounds:
    def __init__(self, report):
        self.report = report

    def open_rounds(self, at):
        return self.report

    def close_rounds(self, at):
        return self.report


class NoEnd:
    def end_due(self, at):
        return RoundReport()


def test_disparo_do_agendador_fica_registrado_mesmo_com_falha_no_registro():
    import pytest

    from priestess.handlers.scheduled import RoundsFailedError

    class BrokenRuns(Runs):
        def record(self, run):
            raise InfrastructureError("DynamoDB fora")

    runs = Runs()
    app = ScheduledApp(
        FakeRounds(RoundReport(done=["g"])), None, None, None, None, None, NoEnd(), None, runs=runs
    )
    app.handle({"action": "open_rounds", "scheduled_time": "2026-12-28T15:00:00Z"})
    (run,) = runs.recorded
    assert (run.day, run.action, run.source, run.done) == (DAY, OPEN, "schedule", 1)

    broken = ScheduledApp(
        FakeRounds(RoundReport(failed={"g": "x"})),
        None,
        None,
        None,
        None,
        None,
        NoEnd(),
        None,
        runs=BrokenRuns(),
    )
    with pytest.raises(RoundsFailedError):  # a falha da rodada continua valendo
        broken.handle({"action": "close_rounds", "scheduled_time": "2026-12-29T01:00:00Z"})
