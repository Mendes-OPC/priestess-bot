from datetime import UTC, date, datetime

import pytest

from priestess.domain.arkdle import (
    HINT_FIELDS,
    ArkdleSession,
    GuessResult,
    InvalidCatalogError,
    InvalidTransitionError,
    Operator,
    OperatorCatalog,
    Participation,
    PlayerFinishedError,
    PlayerStatus,
    RoundNotOpenError,
    SessionStatus,
    UnknownOperatorError,
    points_for,
    submit_guess,
    unlocked_hints,
)

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)  # 15h em São Paulo
CLOSES = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)  # 22h em São Paulo

FULL = {
    "gender": "Mulher",
    "faction": "Lungmen",
    "rarity": "6 estrelas",
    "class": "Guard",
    "subclass": "Swordmaster",
    "nationality": "Lungmen",
    "infection_status": "Infectado",
}


def op(id_: str, name: str, aliases: tuple[str, ...] = (), **attrs: str) -> Operator:
    return Operator(id=id_, name=name, attributes={**FULL, **attrs}, aliases=aliases)


CHEN = op("chen", "Ch'en", aliases=("Chen",))
AMIYA = op("amiya", "Amiya")
EXUSIAI = op("exusiai", "Exusiai")
CATALOG = OperatorCatalog([CHEN, AMIYA, EXUSIAI])


def active_session(answer: Operator = CHEN) -> ArkdleSession:
    return ArkdleSession("g1", date(2026, 12, 22), answer, CLOSES, "s1").activate()


# --- Pontuação ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hints", "points"), [(1, 30), (2, 15), (3, 10), (4, 8), (5, 6), (6, 5), (7, 5)]
)
def test_tabela_de_pontuacao_do_documento_mestre(hints, points):
    assert points_for(hints) == points


def test_pontuacao_exige_ao_menos_uma_dica():
    with pytest.raises(ValueError):
        points_for(0)


# --- Catálogo ----------------------------------------------------------------------------------


@pytest.mark.parametrize("guess", ["Ch'en", "ch'en", "  CH'EN ", "Chen", "chen"])
def test_resolve_nome_e_alias_sem_diferenciar_maiusculas_e_espacos(guess):
    assert CATALOG.resolve(guess) is CHEN


def test_sem_fuzzy_matching():
    assert CATALOG.resolve("Chenn") is None
    assert CATALOG.resolve("Exu") is None


def test_alias_ambiguo_rejeita_o_catalogo_inteiro():
    with pytest.raises(InvalidCatalogError, match="chen"):
        OperatorCatalog([CHEN, op("chen2", "Chen the Holungday", aliases=("CHEN",))])


def test_id_repetido_rejeita_o_catalogo():
    with pytest.raises(InvalidCatalogError, match="ID repetido"):
        OperatorCatalog([AMIYA, op("amiya", "Outra")])


def test_operador_sem_dicas_rejeita_o_catalogo():
    vazio = Operator(id="x", name="X", attributes={})
    with pytest.raises(InvalidCatalogError, match="sem dicas"):
        OperatorCatalog([vazio])


def test_dicas_vazias_nao_contam_e_seguem_a_ordem():
    parcial = op("p", "Parcial", subclass="  ", nationality="")
    assert [h.field for h in parcial.hints] == [
        f for f in HINT_FIELDS if f not in ("subclass", "nationality")
    ]


def test_desconhecido_e_dica_valida():
    # Decisão de 23/12: "Desconhecido" é dado real do lore (nacionalidade, infecção) e ajuda.
    misterio = op("m", "Mistério", nationality="Desconhecido")
    assert ("nationality", "Desconhecido") in [(h.field, h.value) for h in misterio.hints]
    assert len(misterio.hints) == len(HINT_FIELDS)


def test_indisponivel_nao_entra_no_sorteio():
    catalog = OperatorCatalog([AMIYA, Operator("off", "Off", FULL, available=False)])
    assert catalog.eligible_ids() == ["amiya"]


# --- Sessão ------------------------------------------------------------------------------------


def test_sessao_so_aceita_palpites_ativa_e_antes_do_prazo():
    agendada = ArkdleSession("g1", date(2026, 12, 22), CHEN, CLOSES, "s1")
    assert not agendada.is_open(NOW)
    ativa = agendada.activate()
    assert ativa.is_open(NOW)
    assert not ativa.is_open(CLOSES)
    assert not ativa.complete().is_open(NOW)


def test_transicoes_invalidas():
    ativa = active_session()
    with pytest.raises(InvalidTransitionError):
        ativa.activate()
    with pytest.raises(InvalidTransitionError):
        ativa.complete().cancel()
    assert ativa.cancel().status is SessionStatus.CANCELLED


# --- Palpites ----------------------------------------------------------------------------------


def test_acerto_na_primeira_tentativa_vale_30():
    outcome = submit_guess(active_session(), Participation("u1"), "chen", CATALOG, NOW)
    assert outcome.result is GuessResult.CORRECT
    assert outcome.points == 30
    assert outcome.participation.status is PlayerStatus.WON
    assert outcome.participation.guesses == ("chen",)


def test_erro_libera_a_proxima_dica():
    sessao = active_session()
    p = Participation("u1")
    assert [h.field for h in unlocked_hints(sessao, p)] == ["gender"]

    outcome = submit_guess(sessao, p, "Amiya", CATALOG, NOW)
    assert outcome.result is GuessResult.WRONG
    assert outcome.next_hint is not None and outcome.next_hint.field == "faction"
    assert [h.field for h in unlocked_hints(sessao, outcome.participation)] == [
        "gender",
        "faction",
    ]


def test_acerto_depois_de_erros_usa_as_dicas_vistas():
    sessao = active_session()
    p = Participation("u1")
    for _ in range(2):
        p = submit_guess(sessao, p, "Amiya", CATALOG, NOW).participation
    outcome = submit_guess(sessao, p, "Ch'en", CATALOG, NOW)
    assert outcome.points == 10  # 3 dicas vistas


def test_esgotar_as_tentativas_leva_a_failed_sem_revelar():
    sessao = active_session()
    p = Participation("u1")
    for _ in range(sessao.max_attempts - 1):
        outcome = submit_guess(sessao, p, "Amiya", CATALOG, NOW)
        assert outcome.result is GuessResult.WRONG
        p = outcome.participation
    final = submit_guess(sessao, p, "Exusiai", CATALOG, NOW)
    assert final.result is GuessResult.FAILED
    assert final.next_hint is None
    assert final.participation.status is PlayerStatus.FAILED
    assert len(unlocked_hints(sessao, final.participation)) == sessao.max_attempts


def test_acerto_na_ultima_tentativa_vale_5():
    sessao = active_session()
    p = Participation("u1", guesses=("amiya",) * (sessao.max_attempts - 1))
    assert submit_guess(sessao, p, "Chen", CATALOG, NOW).points == 5


def test_operador_desconhecido_nao_gasta_tentativa():
    with pytest.raises(UnknownOperatorError):
        submit_guess(active_session(), Participation("u1"), "Doctor", CATALOG, NOW)


def test_jogador_que_terminou_nao_joga_de_novo():
    venceu = Participation("u1", status=PlayerStatus.WON, guesses=("chen",), points=30)
    with pytest.raises(PlayerFinishedError):
        submit_guess(active_session(), venceu, "Chen", CATALOG, NOW)


def test_palpite_depois_das_22h_e_recusado():
    with pytest.raises(RoundNotOpenError):
        submit_guess(active_session(), Participation("u1"), "Chen", CATALOG, CLOSES)


def test_resposta_vem_do_snapshot_e_nao_do_catalogo_atual():
    # O alias "Chen" foi removido do catálogo depois do sorteio: o snapshot ainda o aceita.
    catalogo_novo = OperatorCatalog([op("chen", "Ch'en"), AMIYA])
    outcome = submit_guess(active_session(CHEN), Participation("u1"), "Chen", catalogo_novo, NOW)
    assert outcome.result is GuessResult.CORRECT


def test_limite_de_tentativas_e_o_total_de_dicas_validas():
    curto = op("curto", "Curto", subclass="", nationality="")
    sessao = active_session(curto)
    assert sessao.max_attempts == len(HINT_FIELDS) - 2
