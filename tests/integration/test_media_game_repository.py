"""Repositório DynamoDB dos jogos de mídia (com o Guess Who) contra o moto (nunca a tabela real)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from priestess.adapters.dynamodb.media_game_repository import (
    DynamoMediaGameRepository,
    session_pk,
)
from priestess.adapters.dynamodb.scores import score_pk
from priestess.domain.arkdle import RoundNotOpenError
from priestess.domain.errors import ConflictError, InfrastructureError
from priestess.domain.guess_who import RULES, GuessWhoCatalog, round_media, snapshot
from priestess.domain.media_game import (
    AlreadyGuessedError,
    MediaSession,
    RoundMedia,
    SessionStatus,
)
from priestess.domain.media_game import submit_guess as submit
from priestess.domain.selection import Selection, SelectionReason
from tests.unit.test_guess_who import AMIYA, CHEN

from .conftest import TABLE

GUILD = "111111111111111111"
USER = "222222222222222222"
DAY = date(2026, 12, 24)
OPENED = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
CLOSES = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)
CATALOG = GuessWhoCatalog([CHEN, AMIYA])
NORMAL = Selection("chen", SelectionReason.NORMAL, None)


@pytest.fixture
def repo(dynamodb):
    return DynamoMediaGameRepository(dynamodb, TABLE, "GUESS_WHO", "Guess Who")


def draw(operator, image) -> MediaSession:
    return MediaSession(GUILD, DAY, snapshot(operator), round_media(image), CLOSES, "season-1")


def submit_guess(session, user, previous, guess, catalog, now):
    return submit(session, user, previous, guess, catalog, RULES, now)


def scheduled() -> MediaSession:
    s = draw(CHEN, CHEN.images[1])
    # Na abertura, o VersionId lido do S3 entra no snapshot antes de criar a sessão.
    published = replace(s.media.published, version_id="v-obscured")
    return replace(s, media=replace(s.media, published=published))


def open_round(repo) -> MediaSession:
    s = scheduled()
    assert repo.create_session(s, NORMAL, OPENED)
    active = s.activate()
    repo.save_transition(s, active, public_message_id="999")
    return active


def score(dynamodb, scope: str, user: str = USER) -> dict | None:
    return dynamodb.get_item(
        TableName=TABLE,
        Key={"PK": {"S": score_pk(GUILD, "season-1")}, "SK": {"S": f"{scope}#{user}"}},
    ).get("Item")


def guess(repo, session, user, text, now=NOW):
    before = repo.get_participation(GUILD, DAY, user)
    p = submit_guess(session, user, before, text, CATALOG, now)
    repo.save_guess(session, p, "Jogador", now)
    return p


# --- Sessão ------------------------------------------------------------------------------------


def test_sessao_ida_e_volta_preserva_o_snapshot_das_imagens(repo):
    s = scheduled()
    repo.create_session(s, NORMAL, OPENED)
    loaded = repo.get_session(GUILD, DAY)
    assert loaded == s
    assert loaded.media.published.version_id == "v-obscured"
    assert loaded.media.revealed.version_id is None


def test_criar_a_sessao_do_dia_e_idempotente(repo):
    assert repo.create_session(scheduled(), NORMAL, OPENED)
    other = draw(AMIYA, AMIYA.images[0])
    assert not repo.create_session(other, NORMAL, OPENED)
    assert repo.get_session(GUILD, DAY).answer.id == "chen"  # não sorteou de novo


def test_uso_do_operador_vale_para_a_regra_dos_7_dias(repo):
    repo.create_session(scheduled(), NORMAL, OPENED)
    assert repo.last_used(GUILD) == {"chen": OPENED}


def test_jogos_nao_compartilham_sessao_nem_historico_de_sorteio(repo, dynamodb):
    from priestess.adapters.dynamodb.arkdle_repository import DynamoArkdleRepository

    repo.create_session(scheduled(), NORMAL, OPENED)
    assert DynamoArkdleRepository(dynamodb, TABLE).get_session(GUILD, DAY) is None
    assert DynamoArkdleRepository(dynamodb, TABLE).last_used(GUILD) == {}
    assert session_pk(GUILD, DAY, "GUESS_WHO") == f"SESSION#{GUILD}#GUESS_WHO#2026-12-24"


def test_transicao_condicionada_ao_estado_lido(repo):
    s = scheduled()
    repo.create_session(s, NORMAL, OPENED)
    repo.save_transition(s, s.fail_to_start())
    with pytest.raises(ConflictError):
        repo.save_transition(s, s.activate())  # a leitura antiga dizia SCHEDULED
    assert repo.get_session(GUILD, DAY).status is SessionStatus.FAILED_TO_START


def test_falhas_de_inicio_sao_contadas(repo):
    repo.create_session(scheduled(), NORMAL, OPENED)
    assert repo.record_start_failure(GUILD, DAY, "403 no canal") == 1
    assert repo.record_start_failure(GUILD, DAY, "timeout") == 2


def test_falha_de_inicio_sem_sessao_e_erro_de_infraestrutura(repo):
    with pytest.raises(InfrastructureError):
        repo.record_start_failure(GUILD, DAY, "x")


def test_revelacao_pendente_so_depois_de_concluir(repo):
    active = open_round(repo)
    assert not repo.reveal_pending(GUILD, DAY)
    repo.save_transition(active, active.complete())
    assert repo.reveal_pending(GUILD, DAY)
    repo.mark_revealed(GUILD, DAY, "msg")
    assert not repo.reveal_pending(GUILD, DAY)


# --- Palpite -----------------------------------------------------------------------------------


def test_acerto_pontua_10_no_jogo_e_no_total(repo, dynamodb):
    session = open_round(repo)
    guess(repo, session, USER, "Chen")
    assert repo.get_participation(GUILD, DAY, USER).correct
    for scope in ("GUESS_WHO", "ALL"):
        item = score(dynamodb, scope)
        assert item["score"] == {"N": "10"} and item["wins"] == {"N": "1"}
        assert item["matches"] == {"N": "1"}


def test_erro_conta_partida_sem_pontos(repo, dynamodb):
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")
    item = score(dynamodb, "GUESS_WHO")
    assert item["score"] == {"N": "0"} and item["matches"] == {"N": "1"} and "wins" not in item


def test_segunda_tentativa_e_barrada_pelo_banco(repo):
    """Mesmo com uma leitura antiga ("ainda não jogou"), a gravação condicional barra."""
    session = open_round(repo)
    guess(repo, session, USER, "Amiya")
    stale = submit_guess(session, USER, None, "Chen", CATALOG, NOW)
    with pytest.raises(AlreadyGuessedError):
        repo.save_guess(session, stale, "Jogador", NOW)
    assert not repo.get_participation(GUILD, DAY, USER).correct


def test_duas_tentativas_simultaneas_gravam_uma_so(repo, dynamodb):
    """Várias requisições leem "ainda não jogou" ao mesmo tempo e todas tentam gravar.

    É a corrida do legado. Sem threads: o moto não é seguro para escrita concorrente, então
    a corrida é reproduzida de forma determinística, com todas partindo da mesma leitura.
    """
    session = open_round(repo)
    assert repo.get_participation(GUILD, DAY, USER) is None  # todas leram isto
    attempts = [submit_guess(session, USER, None, "Chen", CATALOG, NOW) for _ in range(5)]

    repo.save_guess(session, attempts[0], "Jogador", NOW)
    for p in attempts[1:]:
        with pytest.raises(AlreadyGuessedError):
            repo.save_guess(session, p, "Jogador", NOW)

    assert score(dynamodb, "GUESS_WHO")["score"] == {"N": "10"}
    assert score(dynamodb, "ALL")["matches"] == {"N": "1"}


def test_soma_com_os_pontos_do_arkdle_no_total(repo, dynamodb):
    dynamodb.put_item(
        TableName=TABLE,
        Item={
            "PK": {"S": score_pk(GUILD, "season-1")},
            "SK": {"S": f"ALL#{USER}"},
            "score": {"N": "30"},
        },
    )
    guess(repo, open_round(repo), USER, "Chen")
    assert score(dynamodb, "ALL")["score"] == {"N": "40"}
    assert score(dynamodb, "GUESS_WHO")["score"] == {"N": "10"}


def test_palpite_em_rodada_encerrada_entre_leitura_e_escrita(repo):
    session = open_round(repo)
    repo.save_transition(session, session.complete())
    p = submit_guess(session, USER, None, "Chen", CATALOG, NOW)  # leitura antiga: ativa
    with pytest.raises(RoundNotOpenError):
        repo.save_guess(session, p, "Jogador", NOW)
    assert repo.get_participation(GUILD, DAY, USER) is None


def test_palpite_depois_das_22h_e_barrado_pelo_banco(repo):
    session = open_round(repo)
    p = submit_guess(session, USER, None, "Chen", CATALOG, CLOSES - timedelta(seconds=1))
    with pytest.raises(RoundNotOpenError):
        repo.save_guess(session, p, "Jogador", CLOSES + timedelta(seconds=1))


def test_lista_participantes_da_rodada(repo):
    session = open_round(repo)
    guess(repo, session, USER, "Chen")
    guess(repo, session, "333", "Amiya")
    players = {p.user_id: p.correct for p in repo.list_participations(GUILD, DAY)}
    assert players == {USER: True, "333": False}
    # O nome de exibição do momento do palpite vai junto, para a revelação listar quem acertou.
    assert {p.display_name for p in repo.list_participations(GUILD, DAY)} == {"Jogador"}


def test_falha_do_dynamodb_vira_erro_de_infraestrutura(dynamodb):
    broken = DynamoMediaGameRepository(dynamodb, "tabela-que-nao-existe", "GUESS_WHO", "GW")
    with pytest.raises(InfrastructureError):
        broken.get_session(GUILD, DAY)


def test_encerramento_manual_registra_o_autor(repo, dynamodb):
    active = open_round(repo)
    repo.save_transition(active, active.cancel(), closed_by="333")
    item = dynamodb.get_item(
        TableName=TABLE, Key={"PK": {"S": session_pk(GUILD, DAY, "GUESS_WHO")}, "SK": {"S": "META"}}
    )["Item"]
    assert item["closed_by"] == {"S": "333"} and item["status"] == {"S": "CANCELLED"}
    with pytest.raises(ConflictError):  # segundo encerramento
        repo.save_transition(active, active.complete(), closed_by="444")


def test_cancelamento_de_rodada_publicada_tem_aviso_pendente(repo):
    active = open_round(repo)
    repo.save_transition(active, active.cancel(), closed_by="333")
    assert repo.reveal_pending(GUILD, DAY)
    repo.mark_revealed(GUILD, DAY, "aviso")
    assert not repo.reveal_pending(GUILD, DAY)


def test_cancelamento_de_rodada_nunca_publicada_nao_tem_aviso(repo):
    s = scheduled()
    repo.create_session(s, NORMAL, OPENED)
    repo.save_transition(s, s.cancel())
    assert not repo.reveal_pending(GUILD, DAY)


# --- Generalização: outros jogos e sessões antigas ------------------------------------------------


def test_outro_jogo_de_midia_tem_chaves_e_placar_proprios(repo, dynamodb):
    musiquiz = DynamoMediaGameRepository(dynamodb, TABLE, "MUSIQUIZ", "Musiquiz")
    track = MediaSession(
        GUILD, DAY, snapshot(CHEN), RoundMedia(CHEN.images[0].obscured), CLOSES, "s"
    )
    assert musiquiz.create_session(track, NORMAL, OPENED)
    assert repo.get_session(GUILD, DAY) is None and repo.last_used(GUILD) == {}
    loaded = musiquiz.get_session(GUILD, DAY)
    assert loaded.media.revealed is None and loaded.answer == track.answer


def test_detalhes_da_resposta_vao_e_voltam(dynamodb):
    musiquiz = DynamoMediaGameRepository(dynamodb, TABLE, "MUSIQUIZ", "Musiquiz")
    answer = replace(snapshot(CHEN), details=(("artist", "Monster Siren"), ("duration", "12")))
    s = MediaSession(GUILD, DAY, answer, RoundMedia(CHEN.images[0].obscured), CLOSES, "s")
    musiquiz.create_session(s, NORMAL, OPENED)
    loaded = musiquiz.get_session(GUILD, DAY).answer
    assert loaded.detail("artist") == "Monster Siren" and loaded.detail("duration") == "12"


def test_sessao_gravada_no_formato_antigo_ainda_e_lida(repo, dynamodb):
    """Sessões do Guess Who de até 25/12/2026 guardam `image.obscured/original`."""
    from priestess.adapters.dynamodb.codec import iso, ser

    image = CHEN.images[0]
    old = {
        "PK": session_pk(GUILD, DAY, "GUESS_WHO"),
        "SK": "META",
        "game": "GUESS_WHO",
        "guild_id": GUILD,
        "round_date": DAY.isoformat(),
        "season_id": "season-1",
        "status": "ACTIVE",
        "closes_at": iso(CLOSES),
        "answer": {"id": "chen", "name": "Ch'en", "aliases": ["Chen"]},
        "image": {
            "obscured": {
                "key": image.obscured.key,
                "sha256": image.obscured.sha256,
                "version_id": "v1",
            },
            "original": {"key": image.original.key, "sha256": image.original.sha256},
        },
    }
    dynamodb.put_item(TableName=TABLE, Item=ser(old))
    loaded = repo.get_session(GUILD, DAY)
    assert loaded.media.published.version_id == "v1"
    assert loaded.media.revealed == image.original
    assert loaded.status is SessionStatus.ACTIVE
