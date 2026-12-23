"""Adapter do Scheduler para o fim das temporadas, com um cliente falso (sem AWS)."""

import json
from datetime import date

import pytest
from botocore.exceptions import ClientError

from priestess.adapters.aws_scheduler.season_schedules import MAX_EVENT_AGE, SchedulerSeasonEnd
from priestess.domain.errors import InfrastructureError
from priestess.domain.season import season_from_days

SEASON = season_from_days("2027-t1", date(2027, 1, 1), date(2027, 3, 31))


class Client:
    def __init__(self, error_code=None):
        self.calls, self.error_code = [], error_code

    def create_schedule(self, **kwargs):
        self.calls.append(kwargs)
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code}}, "CreateSchedule")


def adapter(client):
    return SchedulerSeasonEnd(client, "priestess-seasons", "arn:fn", "arn:role", "arn:dlq")


def test_agenda_uma_vez_a_0h_do_dia_seguinte_ao_ultimo():
    client = Client()
    adapter(client).schedule_end(SEASON)
    call = client.calls[0]
    assert call["Name"] == "season-end-2027-t1" and call["GroupName"] == "priestess-seasons"
    assert call["ScheduleExpression"] == "at(2027-04-01T00:00:00)"
    assert call["ScheduleExpressionTimezone"] == "America/Sao_Paulo"
    assert call["ActionAfterCompletion"] == "DELETE"
    target = call["Target"]
    assert (target["Arn"], target["RoleArn"]) == ("arn:fn", "arn:role")
    assert target["DeadLetterConfig"] == {"Arn": "arn:dlq"}
    assert target["RetryPolicy"]["MaximumEventAgeInSeconds"] == MAX_EVENT_AGE
    assert json.loads(target["Input"]) == {
        "action": "end_season",
        "season_id": "2027-t1",
        "scheduled_time": "<aws.scheduler.scheduled-time>",
    }


def test_agendamento_existente_e_aceito():
    adapter(Client("ConflictException")).schedule_end(SEASON)


def test_outra_falha_e_de_infraestrutura():
    with pytest.raises(InfrastructureError):
        adapter(Client("AccessDeniedException")).schedule_end(SEASON)
