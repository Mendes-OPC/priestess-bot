"""Registro dos disparos no moto e conferência dos agendamentos com um cliente simulado."""

from datetime import UTC, date, datetime

import pytest
from botocore.exceptions import ClientError

from priestess.adapters.aws_scheduler.inspector import SchedulerInspector
from priestess.adapters.dynamodb.run_log import DynamoRunLog
from priestess.domain.errors import InfrastructureError
from priestess.domain.reconcile import CLOSE, OPEN, SCHEDULES, TriggerRun

from .conftest import TABLE

DAY = date(2026, 12, 28)
AT = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)


def test_registro_guarda_o_ultimo_resultado_e_conta_tentativas(dynamodb):
    log = DynamoRunLog(dynamodb, TABLE)
    assert log.get(DAY, OPEN) is None
    log.record(TriggerRun(DAY, OPEN, "schedule", AT, 1, {"g": "erro"}, {}))
    log.record(TriggerRun(DAY, OPEN, "reconcile", AT, 2, {}, {"x": "bot removido"}))
    run = log.get(DAY, OPEN)
    assert (run.source, run.done, run.failed, run.skipped, run.attempts) == (
        "reconcile",
        2,
        {},
        {"x": "bot removido"},
        2,
    )
    assert run.complete and log.get(DAY, CLOSE) is None


def test_aviso_marcado_uma_vez_e_preservado_pelo_registro(dynamodb):
    log = DynamoRunLog(dynamodb, TABLE)
    log.record(TriggerRun(DAY, CLOSE, "schedule", AT, 0, {"g": "erro"}))
    assert log.mark_alerted(DAY, CLOSE) and not log.mark_alerted(DAY, CLOSE)
    log.record(TriggerRun(DAY, CLOSE, "reconcile", AT, 0, {"g": "erro"}))
    assert log.get(DAY, CLOSE).alerted
    # Marca sem disparo registrado (agendamentos): não vira um disparo.
    assert log.mark_alerted(DAY, SCHEDULES) and log.get(DAY, SCHEDULES) is None


class SchedulerClient:
    def __init__(self, states):
        self.states = states

    def get_schedule(self, Name, GroupName):  # noqa: N803 (nomes da API)
        key = (GroupName, Name)
        if key not in self.states:
            raise ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "GetSchedule")
        if self.states[key] == "boom":
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "GetSchedule")
        return {"State": self.states[key]}


def test_inspector_aponta_ausente_e_desativado():
    client = SchedulerClient(
        {
            ("default", "open"): "ENABLED",
            ("default", "close"): "DISABLED",
            ("seasons", "season-end-2027-t1"): "ENABLED",
        }
    )
    daily = {"open": "abertura das 12h", "close": "encerramento das 22h", "gone": "x"}
    inspector = SchedulerInspector(client, daily, "seasons")
    assert inspector.daily_problems() == [
        "encerramento das 22h (close) está DISABLED",
        "x (gone) não existe",
    ]
    assert inspector.season_end_exists("2027-t1")
    assert not inspector.season_end_exists("2027-t2")


def test_inspector_sem_permissao_e_falha_de_infraestrutura():
    inspector = SchedulerInspector(SchedulerClient({("default", "a"): "boom"}), {"a": "A"}, "s")
    with pytest.raises(InfrastructureError):
        inspector.daily_problems()
