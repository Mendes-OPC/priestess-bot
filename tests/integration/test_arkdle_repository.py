"""Repositório DynamoDB do Arkdle contra o moto (DynamoDB em memória, nunca a tabela real)."""

from datetime import UTC, date, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from priestess.adapters.dynamodb.arkdle_repository import (
    DynamoArkdleRepository,
    ranking_key,
    score_pk,
    session_pk,
)
from priestess.adapters.dynamodb.table import create_table_kwargs
from priestess.domain.arkdle import (
    ArkdleSession,
    Operator,
    OperatorCatalog,
    Participation,
    PlayerStatus,
    RoundNotOpenError,
    SessionStatus,
    submit_guess,
)
from priestess.domain.errors import ConflictError, InfrastructureError
from priestess.domain.selection import Selection, SelectionReason

TABLE = "priestess-test"
GUILD = "111111111111111111"
USER = "222222222222222222"
DAY = date(2026, 12, 22)
OPENED = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)  # 12h em São Paulo
NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
CLOSES = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)  # 22h em São Paulo

ATTRS = {
    "gender": "Mulher",
    "faction": "Lungmen",
    "rarity": "6 estrelas",
    "class": "Guard",
    "subclass": "Swordmaster",
    "nationality": "Lungmen",
    "infection_status": "Infectado",
}
CHEN = Operator("chen", "Ch'en", ATTRS, aliases=("Chen",))
AMIYA = Operator("amiya", "Amiya", ATTRS)
CATALOG = OperatorCatalog([CHEN, AMIYA])
NORMAL = Selection("chen", SelectionReason.NORMAL, None)


@pytest.fixture
def aws(monkeypatch):
    for var, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "sa-east-1",
    }.items():
        monkeypatch.setenv(var, value)
    with mock_aws():
        client = boto3.client("dynamodb", region_name="sa-east-1")
        client.create_table(**create_table_kwargs(TABLE))
        yield client


@pytest.fixture
def repo(aws):
    return DynamoArkdleRepository(aws, TABLE)


def scheduled() -> ArkdleSession:
    return ArkdleSession(GUILD, DAY, CHEN, CLOSES, "season-1")


def open_round(repo: DynamoArkdleRepository) -> ArkdleSession:
    s = scheduled()
    assert repo.create_session(s, NORMAL, OPENED)
    active = s.activate()
    repo.save_transition(s, active, public_message_id="999")
    return active


def score(aws, scope: str, user: str = USER) -> dict:
    item = aws.get_item(
        TableName=TABLE,
        Key={"PK": {"S": score_pk(GUILD, "season-1")}, "SK": {"S": f"{scope}#{user}"}},
    )["Item"]
    return item


def guess(repo, session, user, text, now=NOW):
    before = repo.get_participation(GUILD, DAY, user)
    outcome = submit_guess(session, before or Participation(user), text, CATALOG, now)
    repo.save_guess(session, before, outcome, "Jogador", now)
    return outcome


# --- Sessão ------------------------------------------------------------------------------------


def test_sessao_ida_e_volta_preserva_o_snapshot(repo):
    s = scheduled()
    assert repo.create_session(s, NORMAL, OPENED)
    assert repo.get_session(GUILD, DAY) == s


def test_criar_a_sessao_do_dia_e_idempotente(repo):
    s = scheduled()
    assert repo.create_session(s, NORMAL, OPENED) is True
    outro = ArkdleSession(GUILD, DAY, AMIYA, CLOSES, "season-1")
    assert repo.create_session(outro, NORMAL, OPENED + timedelta(minutes=5)) is False
    assert repo.get_session(GUILD, DAY).answer.id == "chen"
    assert repo.last_used(GUILD) == {"chen": OPENED}


def test_sessao_inexistente_e_none(repo):
    assert repo.get_session(GUILD, DAY) is None


def test_transicao_condicionada_ao_estado_lido(repo):
    active = open_round(repo)
    assert repo.get_session(GUILD, DAY).status is SessionStatus.ACTIVE
    with pytest.raises(ConflictError):
        repo.save_transition(scheduled(), active)  # estado lido já não é o atual


# --- Palpites e pontuação ----------------------------------------------------------------------


def test_primeiro_palpite_errado_cria_participacao_e_placar_zerado(repo, aws):
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")

    p = repo.get_participation(GUILD, DAY, USER)
    assert p.status is PlayerStatus.PLAYING and p.guesses == ("amiya",)
    for scope in ("ARKDLE", "ALL"):
        item = score(aws, scope)
        assert item["score"] == {"N": "0"}
        assert item["matches"] == {"N": "1"}
        assert item["GSI1SK"]["S"] == ranking_key(0, NOW, USER)


def test_acerto_pontua_no_jogo_e_no_total(repo, aws):
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")
    later = NOW + timedelta(minutes=1)
    guess(repo, session, USER, "Chen", now=later)

    p = repo.get_participation(GUILD, DAY, USER)
    assert p.status is PlayerStatus.WON and p.points == 15
    for scope in ("ARKDLE", "ALL"):
        item = score(aws, scope)
        assert item["score"] == {"N": "15"}
        assert item["wins"] == {"N": "1"}
        assert item["matches"] == {"N": "1"}  # a partida conta uma vez só
        assert item["GSI1SK"]["S"] == ranking_key(15, later, USER)


def test_dois_acertos_simultaneos_pontuam_uma_vez(repo, aws):
    """O bug do legado: duas requisições leem o mesmo estado e as duas pontuam."""
    session = open_round(repo)
    before = repo.get_participation(GUILD, DAY, USER)  # as duas leem "ainda não jogou"
    a = submit_guess(session, Participation(USER), "Chen", CATALOG, NOW)
    b = submit_guess(session, Participation(USER), "Chen", CATALOG, NOW)

    repo.save_guess(session, before, a, "Jogador", NOW)
    with pytest.raises(ConflictError):
        repo.save_guess(session, before, b, "Jogador", NOW)

    assert score(aws, "ARKDLE")["score"] == {"N": "30"}
    assert score(aws, "ALL")["score"] == {"N": "30"}


def test_dois_erros_simultaneos_gastam_uma_tentativa(repo):
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")
    before = repo.get_participation(GUILD, DAY, USER)
    a = submit_guess(session, before, "Amiya", CATALOG, NOW)
    b = submit_guess(session, before, "Amiya", CATALOG, NOW)

    repo.save_guess(session, before, a, "Jogador", NOW)
    with pytest.raises(ConflictError):
        repo.save_guess(session, before, b, "Jogador", NOW)
    assert repo.get_participation(GUILD, DAY, USER).attempts == 2


def test_palpite_em_rodada_encerrada_entre_leitura_e_escrita(repo):
    session = open_round(repo)
    repo.save_transition(session, session.complete())  # o agendador encerrou
    outcome = submit_guess(session, Participation(USER), "Chen", CATALOG, NOW)  # leitura antiga
    with pytest.raises(RoundNotOpenError):
        repo.save_guess(session, None, outcome, "Jogador", NOW)
    assert repo.get_participation(GUILD, DAY, USER) is None


def test_palpite_depois_das_22h_e_barrado_pelo_banco(repo):
    session = open_round(repo)
    stale_clock = CLOSES - timedelta(seconds=1)
    outcome = submit_guess(session, Participation(USER), "Chen", CATALOG, stale_clock)
    with pytest.raises(RoundNotOpenError):
        repo.save_guess(session, None, outcome, "Jogador", CLOSES + timedelta(seconds=1))


def test_placar_alterado_no_meio_e_relido(repo, aws):
    """Outra pontuação do mesmo jogador chega entre a leitura do placar e a transação."""
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")  # placar ALL = 0
    original = repo._read_scores
    calls = {"n": 0}

    def read_then_interfere(s, user_id):
        found = original(s, user_id)
        if calls["n"] == 0:
            aws.update_item(
                TableName=TABLE,
                Key={"PK": {"S": score_pk(GUILD, "season-1")}, "SK": {"S": f"ALL#{USER}"}},
                UpdateExpression="SET score = :v",
                ExpressionAttributeValues={":v": {"N": "15"}},
            )
        calls["n"] += 1
        return found

    repo._read_scores = read_then_interfere
    guess(repo, session, USER, "Chen")

    assert calls["n"] == 2  # uma releitura
    assert score(aws, "ALL")["score"] == {"N": "30"}  # 15 de outro jogo + 15 deste acerto
    assert score(aws, "ARKDLE")["score"] == {"N": "15"}


def test_lista_participantes_da_rodada(repo):
    session = open_round(repo)
    guess(repo, session, USER, "Chen")
    guess(repo, session, "333333333333333333", "Amiya")
    users = {p.user_id: p.status for p in repo.list_participations(GUILD, DAY)}
    assert users == {USER: PlayerStatus.WON, "333333333333333333": PlayerStatus.PLAYING}


# --- Chaves e erros ----------------------------------------------------------------------------


def test_chave_de_ranking_ordena_pelas_regras_de_desempate():
    t = NOW
    keys = [
        ranking_key(10, t, "5"),
        ranking_key(30, t + timedelta(hours=1), "9"),
        ranking_key(30, t, "200000000000000000"),
        ranking_key(30, t, "100000000000000000"),
    ]
    ordered = sorted(keys)
    assert ordered == [keys[3], keys[2], keys[1], keys[0]]


def test_session_pk_isola_guild_jogo_e_dia():
    assert session_pk("1", DAY) == "SESSION#1#ARKDLE#2026-12-22"


def test_falha_do_dynamodb_vira_erro_de_infraestrutura(aws):
    repo = DynamoArkdleRepository(aws, "tabela-que-nao-existe")
    with pytest.raises(InfrastructureError):
        repo.get_session(GUILD, DAY)
