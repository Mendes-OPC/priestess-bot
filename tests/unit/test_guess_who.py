"""Regras do Guess Who: catálogo com imagens e as regras comuns de mídia com 10 pontos."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from priestess.domain.arkdle import InvalidCatalogError, InvalidTransitionError, RoundNotOpenError
from priestess.domain.guess_who import (
    POINTS,
    RULES,
    GuessWhoCatalog,
    GuessWhoOperator,
    OperatorImage,
    check_publishable,
    media_options,
    parse_catalog,
    round_media,
    snapshot,
)
from priestess.domain.media_game import (
    AlreadyGuessedError,
    MediaRef,
    MediaSession,
    SessionStatus,
    UnknownAnswerError,
)
from priestess.domain.media_game import submit_guess as submit

DAY = date(2026, 12, 24)
CLOSES = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)


def ref(seed: str, ext: str = "png") -> MediaRef:
    digest = hashlib.sha256(seed.encode()).hexdigest()
    return MediaRef(f"guess-who/{digest}.{ext}", digest)


def image(seed: str) -> OperatorImage:
    return OperatorImage(ref(f"{seed}-obscured"), ref(f"{seed}-original"))


def op(id_: str, name: str, *seeds: str, aliases=(), enabled=True) -> GuessWhoOperator:
    return GuessWhoOperator(id_, name, tuple(image(s) for s in seeds or (id_,)), aliases, enabled)


CHEN = op("chen", "Ch'en", "chen-e0", "chen-e2", aliases=("Chen",))
AMIYA = op("amiya", "Amiya")
CATALOG = GuessWhoCatalog([CHEN, AMIYA])


def session(status=SessionStatus.ACTIVE) -> MediaSession:
    s = MediaSession("g", DAY, snapshot(CHEN), round_media(CHEN.images[1]), CLOSES, "t1")
    return replace(s, status=status)


def submit_guess(session, user, previous, guess, catalog, now):
    return submit(session, user, previous, guess, catalog, RULES, now)


# --- Catálogo ----------------------------------------------------------------------------------


def raw(**overrides) -> dict:
    chen = {
        "id": "chen",
        "name": "Ch'en",
        "aliases": ["Chen"],
        "images": [
            {
                "obscured": {"key": ref("o").key, "sha256": ref("o").sha256},
                "original": {"key": ref("r").key, "sha256": ref("r").sha256},
            }
        ],
    }
    return {"version": 1, "operators": [{**chen, **overrides}]}


def test_le_o_catalogo_json():
    catalog = parse_catalog(raw())
    chen = catalog.get("chen")
    assert chen.enabled and chen.images[0].original == ref("r")
    assert catalog.resolve("  CHEN ") is chen
    assert catalog.media_keys() == {ref("o").key, ref("r").key}


def test_campo_faltando_rejeita_o_catalogo():
    data = raw()
    del data["operators"][0]["images"]
    with pytest.raises(InvalidCatalogError, match="formato"):
        parse_catalog(data)


def test_chave_precisa_ser_o_sha256_do_conteudo():
    bad = {"key": "guess-who/qualquer.png", "sha256": ref("o").sha256}
    data = raw(
        images=[{"obscured": bad, "original": {"key": ref("r").key, "sha256": ref("r").sha256}}]
    )
    with pytest.raises(InvalidCatalogError, match="não corresponde ao SHA-256"):
        parse_catalog(data)


def test_extensao_e_prefixo_sao_validados():
    gif = MediaRef(f"guess-who/{ref('x').sha256}.gif", ref("x").sha256)
    with pytest.raises(InvalidCatalogError, match="png|jpg|jpeg"):
        GuessWhoCatalog([GuessWhoOperator("a", "A", (OperatorImage(gif, ref("y")),))])


def test_jpeg_e_aceito():
    jpg = ref("foto", "jpeg")
    GuessWhoCatalog([GuessWhoOperator("a", "A", (OperatorImage(jpg, ref("y")),))])


def test_arquivo_repetido_entre_operadores_rejeita():
    dup = op("dup", "Dup", "amiya")  # mesmas imagens da Amiya
    with pytest.raises(InvalidCatalogError, match="arquivo repetido em 'dup', já usado em 'amiya'"):
        GuessWhoCatalog([AMIYA, dup])


def test_obscurecida_igual_a_original_rejeita():
    same = OperatorImage(ref("a"), ref("a"))
    with pytest.raises(InvalidCatalogError, match="arquivo repetido"):
        GuessWhoCatalog([GuessWhoOperator("a", "A", (same,))])


def test_alias_ambiguo_rejeita():
    with pytest.raises(InvalidCatalogError, match="'amiya'"):
        GuessWhoCatalog([AMIYA, op("outra", "Outra", aliases=("Amiya",))])


def test_operador_ativo_sem_imagem_rejeita_mas_desativado_pode():
    with pytest.raises(InvalidCatalogError, match="sem imagem"):
        GuessWhoCatalog([GuessWhoOperator("a", "A", ())])
    catalog = GuessWhoCatalog([GuessWhoOperator("a", "A", (), enabled=False), AMIYA])
    assert catalog.eligible_ids() == ["amiya"]


def test_publicar_exige_operadores_suficientes():
    with pytest.raises(InvalidCatalogError, match="pelo menos 8"):
        check_publishable(CATALOG)
    check_publishable(GuessWhoCatalog([op(f"o{i}", f"O{i}") for i in range(8)]))


# --- Sessão ------------------------------------------------------------------------------------


def test_snapshot_guarda_operador_e_imagem_sorteada():
    s = session(SessionStatus.SCHEDULED)
    assert s.answer.name == "Ch'en" and s.answer.aliases == ("Chen",)
    assert s.media.published == CHEN.images[1].obscured
    assert s.media.revealed == CHEN.images[1].original


def test_sorteio_escolhe_entre_as_artes_do_operador():
    options = media_options(CHEN)
    assert [m.published for m in options] == [i.obscured for i in CHEN.images]
    assert [m.revealed for m in options] == [i.original for i in CHEN.images]


def test_falha_de_inicio_so_a_partir_de_agendada():
    assert session(SessionStatus.SCHEDULED).fail_to_start().status is SessionStatus.FAILED_TO_START
    with pytest.raises(InvalidTransitionError):
        session(SessionStatus.ACTIVE).fail_to_start()
    with pytest.raises(InvalidTransitionError):
        session(SessionStatus.FAILED_TO_START).activate()


def test_cancelar_e_concluir():
    assert session().complete().status is SessionStatus.COMPLETED
    assert session().cancel().status is SessionStatus.CANCELLED
    with pytest.raises(InvalidTransitionError):
        session(SessionStatus.COMPLETED).cancel()


# --- Palpite -----------------------------------------------------------------------------------


def test_acerto_vale_10_pontos_pelo_alias():
    p = submit_guess(session(), "u", None, "chen", CATALOG, NOW)
    assert p.correct and p.points == POINTS == 10 and p.guess_id == "chen"


def test_erro_gasta_a_tentativa_sem_pontos():
    p = submit_guess(session(), "u", None, "Amiya", CATALOG, NOW)
    assert not p.correct and p.points == 0 and p.guess_id == "amiya"


def test_segunda_tentativa_e_recusada_mesmo_depois_de_errar():
    first = submit_guess(session(), "u", None, "Amiya", CATALOG, NOW)
    with pytest.raises(AlreadyGuessedError):
        submit_guess(session(), "u", first, "Ch'en", CATALOG, NOW)


def test_nome_desconhecido_nao_gasta_a_tentativa():
    with pytest.raises(UnknownAnswerError, match="Operador desconhecido"):
        submit_guess(session(), "u", None, "Chenn", CATALOG, NOW)


def test_resposta_vem_do_snapshot_mesmo_fora_do_catalogo_atual():
    # O operador foi removido do catálogo depois do sorteio: o acerto continua valendo.
    p = submit_guess(session(), "u", None, "Ch'en", GuessWhoCatalog([AMIYA]), NOW)
    assert p.correct


def test_palpite_so_com_a_rodada_aberta():
    with pytest.raises(RoundNotOpenError):
        submit_guess(session(SessionStatus.SCHEDULED), "u", None, "Ch'en", CATALOG, NOW)
    with pytest.raises(RoundNotOpenError):
        submit_guess(session(), "u", None, "Ch'en", CATALOG, CLOSES)
