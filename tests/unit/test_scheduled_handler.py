"""Despacho da Lambda agendada."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from priestess.application.catalog_admin import PublishResult
from priestess.application.ranking import NoSeasonError, RankingPage
from priestess.application.rounds import RoundReport
from priestess.domain.arkdle import InvalidCatalogError
from priestess.domain.guild import GuildConfig
from priestess.domain.season import InvalidSeasonError
from priestess.handlers.scheduled import RoundsFailedError, ScheduledApp, unqualified_arn


class Rounds:
    def __init__(self, report):
        self.report, self.calls = report, []

    def open_rounds(self, at):
        self.calls.append(("open", at))
        return self.report

    def close_rounds(self, at):
        self.calls.append(("close", at))
        return self.report


class Ranking:
    def __init__(self, error=None):
        self.error = error

    def page(self, g, u, scope, cursor):
        if self.error:
            raise self.error
        return RankingPage(scope, "T1", (), None, None)


class Discord:
    def __init__(self):
        self.edits, self.posts = [], []

    def edit_original(self, app, token, payload):
        self.edits.append((app, token, payload))

    def post_message(self, channel, content):
        self.posts.append((channel, content))
        return "m"


class Guilds:
    def get(self, gid):
        return GuildConfig(gid, {"arkdle": "c1"})


class Seasons:
    def __init__(self, error=None):
        self.error, self.created = error, []

    def create(self, season):
        if self.error:
            raise self.error
        self.created.append(season)
        return True


class SeasonEnd:
    def __init__(self, report=None):
        self.report, self.calls = report or RoundReport(), []

    def end_due(self, at):
        self.calls.append(at)
        return self.report


class Publisher:
    def __init__(self, error=None):
        self.error, self.urls = error, []

    def publish(self, game, url):
        if self.error:
            raise self.error
        self.urls.append((game, url))
        return PublishResult("Arkdle", 180, 172, "v4", ("nova",), (), True)


def app(report=None, ranking=None, seasons=None, season_end=None, publisher=None):
    discord = Discord()
    rounds = Rounds(report or RoundReport(done=["g"]))
    scheduled = ScheduledApp(
        rounds,
        None,
        ranking or Ranking(),
        Guilds(),
        discord,
        seasons or Seasons(),
        season_end or SeasonEnd(),
        publisher or Publisher(),
    )
    return scheduled, rounds, discord


def test_usa_o_horario_programado_do_evento():
    a, rounds, _ = app()
    a.handle({"action": "open_rounds", "scheduled_time": "2026-12-22T15:00:00Z"})
    assert rounds.calls == [("open", datetime(2026, 12, 22, 15, 0, tzinfo=UTC))]


def test_falha_em_alguma_guild_faz_a_lambda_retentar():
    a, _, _ = app(RoundReport(done=["a"], failed={"b": "erro"}))
    with pytest.raises(RoundsFailedError):
        a.handle({"action": "close_rounds", "scheduled_time": "2026-12-23T01:00:00Z"})


def test_ranking_edita_a_resposta_deferida():
    a, _, discord = app()
    job = {
        "action": "ranking",
        "guild_id": "g",
        "user_id": "u",
        "scope": "ALL",
        "cursor": None,
        "application_id": "app",
        "token": "tok",
    }
    a.handle(job)
    assert discord.edits[0][:2] == ("app", "tok")


def test_ranking_sem_temporada_mostra_a_mensagem():
    a, _, discord = app(ranking=Ranking(NoSeasonError("Não há temporada em andamento.")))
    a.handle(
        {
            "action": "ranking",
            "guild_id": "g",
            "user_id": "u",
            "scope": "ALL",
            "application_id": "app",
            "token": "tok",
        }
    )
    assert discord.edits[0][2]["content"] == "Não há temporada em andamento."


def test_anuncio_de_acerto_vai_para_o_canal_do_arkdle():
    a, _, discord = app()
    a.handle({"action": "announce_win", "guild_id": "g", "display_name": "**x**", "attempts": 2})
    assert discord.posts[0][0] == "c1" and "\\*\\*x\\*\\*" in discord.posts[0][1]


def test_acao_desconhecida_falha():
    with pytest.raises(ValueError):
        app()[0].handle({"action": "nada"})


SEASON_JOB = {
    "action": "create_season",
    "season_id": "2027-t1",
    "starts_at": "2027-01-01T00:00:00-03:00",
    "ends_at": "2027-04-01T00:00:00-03:00",
    "application_id": "app",
    "token": "tok",
}


def test_criar_temporada_grava_e_responde_ao_proprietario():
    seasons = Seasons()
    a, _, discord = app(seasons=seasons)
    assert a.handle(SEASON_JOB) == {"action": "create_season", "created": True}
    assert seasons.created[0].season_id == "2027-t1"
    _, _, payload = discord.edits[0]
    assert "Temporada criada" in payload["content"] and "01/04/2027" in payload["content"]


def test_criar_temporada_com_conflito_mostra_o_motivo():
    a, _, discord = app(seasons=Seasons(InvalidSeasonError("A temporada se sobrepõe a 'x'.")))
    assert a.handle(SEASON_JOB)["created"] is False
    assert discord.edits[0][2] == {"content": "A temporada se sobrepõe a 'x'."}


def test_arn_sem_versao():
    arn = "arn:aws:lambda:sa-east-1:123:function:Fn"
    assert unqualified_arn(arn + ":7") == arn and unqualified_arn(arn) == arn


def test_fim_de_temporada_usa_o_horario_programado():
    ending = SeasonEnd(RoundReport(done=["g"]))
    a, _, _ = app(season_end=ending)
    result = a.handle({"action": "end_season", "scheduled_time": "2027-01-01T03:00:00Z"})
    assert result["done"] == 1 and ending.calls == [datetime(2027, 1, 1, 3, tzinfo=UTC)]


def test_abertura_processa_fins_pendentes_antes_e_falha_junto():
    ending = SeasonEnd(RoundReport(failed={"g": "Discord fora"}))
    a, rounds, _ = app(season_end=ending)
    with pytest.raises(RoundsFailedError, match="fim:g"):
        a.handle({"action": "open_rounds", "scheduled_time": "2026-12-22T15:00:00Z"})
    assert ending.calls and rounds.calls  # a abertura acontece mesmo com o fim falhando


CATALOG_JOB = {
    "action": "upload_catalog",
    "url": "https://cdn/x.json",
    "application_id": "a",
    "token": "t",
}


def test_catalogo_publicado_responde_com_resumo():
    a, _, discord = app()
    assert a.handle(CATALOG_JOB)["published"] is True
    content = discord.edits[0][2]["content"]
    assert "180 operadores" in content and "Novos (1): `nova`" in content


def test_catalogo_recusado_mostra_o_motivo():
    a, _, discord = app(publisher=Publisher(InvalidCatalogError("ID repetido: 'chen'")))
    assert a.handle(CATALOG_JOB)["published"] is False
    content = discord.edits[0][2]["content"]
    assert "recusado; o atual continua valendo" in content and "ID repetido" in content


def test_catalogo_vai_para_o_jogo_escolhido():
    publisher = Publisher()
    a, _, _ = app(publisher=publisher)
    a.handle({**CATALOG_JOB, "game": "guess_who"})
    a.handle(CATALOG_JOB)  # evento antigo, sem jogo: Arkdle
    assert publisher.urls == [("guess_who", "https://cdn/x.json"), ("arkdle", "https://cdn/x.json")]


def test_anuncio_do_encerramento_manual_vai_para_o_jogo_certo():
    class Game:
        def __init__(self):
            self.calls = []

        def close_guild(self, config, gid, day):
            self.calls.append((config.guild_id, gid, day))
            return True

    game = Game()
    a, _, _ = app()
    a = replace(a, media_games={"guess_who": game})
    event = {"action": "media_announce", "game": "guess_who", "guild_id": "g"}
    result = a.handle({**event, "round_date": "2026-12-24"})
    assert result == {"action": "media_announce", "game": "guess_who", "guild_id": "g"}
    assert game.calls == [("g", "g", date(2026, 12, 24))]

    # Evento no formato anterior à generalização, ainda em voo durante o deploy.
    a.handle({"action": "guess_who_announce", "guild_id": "g", "round_date": "2026-12-24"})
    assert len(game.calls) == 2


def test_anuncio_de_jogo_desconhecido_falha_para_a_lambda_retentar():
    a, _, _ = app()
    with pytest.raises(ValueError, match="musiquiz"):
        a.handle(
            {
                "action": "media_announce",
                "game": "musiquiz",
                "guild_id": "g",
                "round_date": "2026-12-24",
            }
        )
