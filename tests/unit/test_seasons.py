"""Temporadas: regras do domínio e os casos de uso do proprietário (seção 6.4)."""

from datetime import UTC, date, datetime

import pytest

from priestess.application.seasons import SeasonCreator, SeasonQueries
from priestess.domain.season import InvalidSeasonError, Season, parse_day, season_from_days

NOW = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)  # 12h em São Paulo
BETA = season_from_days("beta", date(2026, 12, 23), date(2026, 12, 31))
NEXT = season_from_days("2027-t1", date(2027, 1, 1), date(2027, 3, 31))


class Clock:
    def now(self):
        return NOW


class Repo:
    def __init__(self, *seasons):
        self.seasons = list(seasons)

    def list_all(self):
        return list(self.seasons)

    def create(self, season):
        self.seasons.append(season)


class Schedules:
    def __init__(self):
        self.ended = []

    def schedule_end(self, season):
        self.ended.append(season.season_id)


def test_dias_viram_meia_noite_de_sao_paulo_com_fim_exclusivo():
    assert BETA.starts_at.isoformat() == "2026-12-23T00:00:00-03:00"
    assert BETA.ends_at.isoformat() == "2027-01-01T00:00:00-03:00"
    assert (BETA.first_day, BETA.last_day) == (date(2026, 12, 23), date(2026, 12, 31))


def test_ultimo_dia_de_temporada_lida_do_banco_em_utc():
    stored = Season("beta", BETA.starts_at.astimezone(UTC), BETA.ends_at.astimezone(UTC))
    assert stored == BETA and stored.last_day == date(2026, 12, 31)


@pytest.mark.parametrize("text", ["31/12/2026", "2026-12-31", " 31/12/2026 "])
def test_aceita_os_dois_formatos_de_data(text):
    assert parse_day(text) == date(2026, 12, 31)


@pytest.mark.parametrize("text", ["31/13/2026", "amanhã", "2026/12/31", ""])
def test_data_invalida(text):
    with pytest.raises(InvalidSeasonError):
        parse_day(text)


@pytest.mark.parametrize("season_id", ["", "com espaço", "acentuação", "a" * 41, "-x"])
def test_id_de_temporada_vira_nome_de_agendamento(season_id):
    with pytest.raises(InvalidSeasonError):
        season_from_days(season_id, date(2027, 1, 1), date(2027, 1, 2))


def test_situacao_de_cada_temporada():
    views = SeasonQueries(Repo(NEXT, BETA), Clock()).list()
    assert [(v.season.season_id, v.status) for v in views] == [
        ("beta", "vigente"),
        ("2027-t1", "futura"),
    ]


def test_preparar_recusa_dia_passado_e_sobreposicao():
    queries = SeasonQueries(Repo(BETA), Clock())
    with pytest.raises(InvalidSeasonError, match="já passou"):
        queries.prepare("velha", date(2026, 12, 1), date(2026, 12, 10))
    with pytest.raises(InvalidSeasonError, match="sobrepõe"):
        queries.prepare("nova", date(2026, 12, 31), date(2027, 1, 10))
    assert queries.prepare("2027-t1", date(2027, 1, 1), date(2027, 3, 31)) == NEXT


def test_repetir_uma_temporada_existente_so_garante_o_agendamento():
    # A beta começou ontem e veio do script: repetir o pedido não é recusado.
    assert (
        SeasonQueries(Repo(BETA), Clock()).prepare("beta", date(2026, 12, 23), date(2026, 12, 31))
        == BETA
    )


def test_criar_grava_e_agenda_o_fim():
    repo, schedules = Repo(BETA), Schedules()
    assert SeasonCreator(repo, schedules, Clock()).create(NEXT) is True
    assert repo.seasons == [BETA, NEXT] and schedules.ended == ["2027-t1"]


def test_retentativa_nao_duplica_e_agenda_de_novo():
    repo, schedules = Repo(BETA, NEXT), Schedules()
    assert SeasonCreator(repo, schedules, Clock()).create(NEXT) is False
    assert len(repo.seasons) == 2 and schedules.ended == ["2027-t1"]


def test_mesmo_id_com_outras_datas_e_recusado():
    other = season_from_days("2027-t1", date(2027, 2, 1), date(2027, 3, 31))
    schedules = Schedules()
    with pytest.raises(InvalidSeasonError, match="Já existe"):
        SeasonCreator(Repo(NEXT), schedules, Clock()).create(other)
    assert schedules.ended == []
