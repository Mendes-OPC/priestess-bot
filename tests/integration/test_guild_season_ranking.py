"""Repositórios de Guild, temporada e ranking contra o moto."""

from datetime import UTC, date, datetime, timedelta

import pytest

from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository
from priestess.adapters.dynamodb.guild_repository import DynamoGuildRepository
from priestess.adapters.dynamodb.ranking_repository import DynamoRankingRepository
from priestess.adapters.dynamodb.season_repository import DynamoSeasonRepository
from priestess.domain.arkdle import (
    ArkdleSession,
    Operator,
    OperatorCatalog,
    Participation,
    submit_guess,
)
from priestess.domain.season import InvalidSeasonError, Season
from priestess.domain.selection import Selection, SelectionReason

from .conftest import TABLE

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
DAY = date(2026, 12, 22)
G = "111111111111111111"
ATTRS = {"gender": "Mulher", "class": "Guard"}
CHEN = Operator("chen", "Ch'en", ATTRS, aliases=("Chen",))
AMIYA = Operator("amiya", "Amiya", ATTRS)
CATALOG = OperatorCatalog([CHEN, AMIYA])


# --- Guild -------------------------------------------------------------------------------------


def test_ensure_cria_e_e_idempotente(dynamodb):
    repo = DynamoGuildRepository(dynamodb, TABLE)
    first = repo.ensure(G, NOW)
    assert first.active and not first.setup_complete and first.channels == {}
    repo.save_channel(G, "arkdle", "c1")
    again = repo.ensure(G, NOW + timedelta(days=1))
    assert again.channels == {"arkdle": "c1"}  # não apaga o que já existe
    assert repo.list_active() == [G]


def test_setup_e_desativacao(dynamodb):
    repo = DynamoGuildRepository(dynamodb, TABLE)
    repo.ensure(G, NOW)
    repo.finish_setup(G, False, "sem permissão")
    assert repo.get(G).setup_error == "sem permissão"
    repo.finish_setup(G, True, None)
    assert repo.get(G).setup_complete and repo.get(G).setup_error is None
    repo.deactivate(G, "bot removido")
    assert repo.list_active() == [] and repo.get(G).active is False
    repo.ensure(G, NOW)  # reinstalou: volta ao índice com os canais preservados
    assert repo.list_active() == [G]


# --- Temporada ---------------------------------------------------------------------------------


def test_temporadas_ida_e_volta(dynamodb):
    repo = DynamoSeasonRepository(dynamodb, TABLE)
    s1 = Season("2026-T1", NOW, NOW + timedelta(days=30))
    repo.create(s1)
    assert repo.list_all() == [s1]
    with pytest.raises(InvalidSeasonError):
        repo.create(s1)


def test_fim_de_temporada_marcado_uma_vez_e_anuncio_por_guild(dynamodb):
    repo = DynamoSeasonRepository(dynamodb, TABLE)
    s1 = Season("2026-T1", NOW, NOW + timedelta(days=30))
    repo.create(s1)
    assert repo.mark_ended(s1, NOW) is True
    assert repo.mark_ended(s1, NOW) is False
    assert repo.list_all()[0].ended_at == NOW
    assert repo.announced("2026-T1", G) is False
    repo.mark_announced("2026-T1", G, "m1", NOW)
    assert repo.announced("2026-T1", G) is True and repo.announced("2026-T1", "outra") is False
    # O marcador não aparece como temporada.
    assert [s.season_id for s in repo.list_all()] == ["2026-T1"]


# --- Ranking -----------------------------------------------------------------------------------


def play(arkdle, session, user, text, now):
    before = arkdle.get_participation(G, DAY, user)
    outcome = submit_guess(session, before or Participation(user), text, CATALOG, now)
    arkdle.save_guess(session, before, outcome, f"nome-{user[-1]}", now)


@pytest.fixture
def scored(dynamodb):
    arkdle = DynamoArkdleRepository(dynamodb, TABLE)
    s = ArkdleSession(G, DAY, CHEN, NOW + timedelta(hours=6), "T1")
    arkdle.create_session(s, Selection("chen", SelectionReason.NORMAL, None), NOW)
    arkdle.save_transition(s, s.activate())
    session = s.activate()
    play(arkdle, session, "100000000000000001", "chen", NOW)  # 30 pts
    play(arkdle, session, "100000000000000002", "amiya", NOW)
    play(arkdle, session, "100000000000000002", "chen", NOW + timedelta(minutes=1))  # 15
    play(arkdle, session, "100000000000000003", "amiya", NOW)  # 0 pts
    return arkdle, session, DynamoRankingRepository(dynamodb, TABLE)


def test_pagina_em_ordem_de_pontuacao(scored):
    _, _, ranking = scored
    rows = ranking.page(G, "T1", "ALL", None, 10)
    assert [(r.user_id[-1], r.score) for r in rows] == [("1", 30), ("2", 15), ("3", 0)]
    after = ranking.page(G, "T1", "ALL", rows[0].sort_key, 10)
    assert [r.user_id[-1] for r in after] == ["2", "3"]


def test_posicao_pelo_count(scored):
    _, _, ranking = scored
    row = ranking.get_row(G, "T1", "ARKDLE", "100000000000000003")
    assert ranking.count_ahead(G, "T1", "ARKDLE", row.sort_key) == 2


def test_quem_saiu_some_e_volta_ao_jogar_de_novo(scored):
    arkdle, session, ranking = scored
    ranking.hide(G, "T1", "100000000000000001")
    assert [r.user_id[-1] for r in ranking.page(G, "T1", "ALL", None, 10)] == ["2", "3"]
    assert ranking.get_row(G, "T1", "ALL", "100000000000000001") is None

    # Volta: o primeiro palpite de uma nova rodada regrava as chaves a partir de rank_key.
    next_day = date(2026, 12, 23)
    s2 = ArkdleSession(G, next_day, AMIYA, NOW + timedelta(days=1, hours=6), "T1")
    arkdle.create_session(s2, Selection("amiya", SelectionReason.NORMAL, None), NOW)
    arkdle.save_transition(s2, s2.activate())
    s2 = s2.activate()
    before = arkdle.get_participation(G, next_day, "100000000000000001")
    later = NOW + timedelta(days=1)
    outcome = submit_guess(s2, Participation("100000000000000001"), "chen", CATALOG, later)
    arkdle.save_guess(s2, before, outcome, "nome-1", later)

    rows = ranking.page(G, "T1", "ALL", None, 10)
    assert [(r.user_id[-1], r.score) for r in rows][0] == ("1", 30)  # pontuação preservada


def test_esconder_sem_placar_nao_falha(dynamodb):
    DynamoRankingRepository(dynamodb, TABLE).hide(G, "T1", "999")
