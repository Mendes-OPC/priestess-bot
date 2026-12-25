"""Regras do Musiquiz: catálogo de trechos e as regras comuns de mídia com 15 pontos."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from priestess.domain.arkdle import InvalidCatalogError
from priestess.domain.media_game import MediaRef, MediaSession, SessionStatus, UnknownAnswerError
from priestess.domain.media_game import submit_guess as submit
from priestess.domain.musiquiz import (
    MAX_CLIP_SECONDS,
    POINTS,
    RULES,
    MusiquizCatalog,
    Track,
    check_publishable,
    media_options,
    parse_catalog,
    snapshot,
)

DAY = date(2026, 12, 28)
CLOSES = datetime(2026, 12, 29, 1, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 28, 16, 0, tzinfo=UTC)


def clip(seed: str, ext: str = "mp3") -> MediaRef:
    digest = hashlib.sha256(seed.encode()).hexdigest()
    return MediaRef(f"musiquiz/{digest}.{ext}", digest)


def track(id_, title, artist="Monster Siren Records", aliases=(), enabled=True, seconds=12):
    return Track(id_, title, artist, seconds, clip(id_), aliases, enabled)


ALIVE = track("alive", "Alive", aliases=("Alive (Instrumental)",))
SPEED = track("speed-of-light", "Speed of Light", artist="DJ Okawari")
CATALOG = MusiquizCatalog([ALIVE, SPEED])


def raw_track(**overrides) -> dict:
    ref = clip("alive")
    base = {
        "id": "alive",
        "title": "Alive",
        "artist": "Monster Siren Records",
        "aliases": ["Alive (Instrumental)"],
        "duration_seconds": 12,
        "clip": {"key": ref.key, "sha256": ref.sha256},
    }
    return {**base, **overrides}


# --- Catálogo ----------------------------------------------------------------------------------


def test_le_o_catalogo_json():
    catalog = parse_catalog({"version": 1, "tracks": [raw_track()]})
    alive = catalog.get("alive")
    assert alive.artist == "Monster Siren Records" and alive.duration_seconds == 12
    assert alive.enabled and alive.clip == clip("alive")


@pytest.mark.parametrize("field", ["title", "artist", "duration_seconds", "clip"])
def test_campo_obrigatorio_faltando_rejeita(field):
    item = raw_track()
    del item[field]
    with pytest.raises(InvalidCatalogError):
        parse_catalog({"version": 1, "tracks": [item]})


@pytest.mark.parametrize("seconds", [0, MAX_CLIP_SECONDS + 1, "12", 12.5, True])
def test_duracao_precisa_ser_inteira_e_dentro_do_limite(seconds):
    with pytest.raises(InvalidCatalogError):
        parse_catalog({"version": 1, "tracks": [raw_track(duration_seconds=seconds)]})


def test_titulo_e_artista_vazios_rejeitam():
    with pytest.raises(InvalidCatalogError, match="sem título"):
        MusiquizCatalog([track("x", "  ")])
    with pytest.raises(InvalidCatalogError, match="sem artista"):
        MusiquizCatalog([track("x", "X", artist="")])


def test_chave_do_trecho_e_validada():
    wav = replace(ALIVE, clip=replace(clip("alive"), key=clip("alive").key[:-3] + "wav"))
    with pytest.raises(InvalidCatalogError, match="musiquiz/"):
        MusiquizCatalog([wav])
    outro = replace(ALIVE, clip=MediaRef(clip("a").key, clip("b").sha256))
    with pytest.raises(InvalidCatalogError, match="não corresponde ao SHA-256"):
        MusiquizCatalog([outro])
    assert MusiquizCatalog([replace(ALIVE, clip=clip("alive", "ogg"))])


def test_mesmo_arquivo_em_duas_faixas_rejeita():
    with pytest.raises(InvalidCatalogError, match="arquivo repetido"):
        MusiquizCatalog([ALIVE, replace(SPEED, clip=ALIVE.clip)])


def test_alias_igual_ao_titulo_de_outra_faixa_ativa_rejeita():
    """Q353: o título oficial também participa da verificação de ambiguidade."""
    with pytest.raises(InvalidCatalogError, match="'alive'"):
        MusiquizCatalog([ALIVE, replace(SPEED, aliases=("ALIVE",))])


def test_titulo_repetido_vale_se_so_uma_estiver_ativa():
    """Q352 + Q353: títulos repetidos, mas cada resposta aceita aponta para uma só faixa ativa."""
    velha = track("alive-old", "Alive", enabled=False)
    catalog = MusiquizCatalog([velha, ALIVE])
    assert catalog.resolve("alive").id == "alive"
    with pytest.raises(InvalidCatalogError):
        MusiquizCatalog([track("alive-2", "Alive"), ALIVE])


def test_faixa_desativada_nao_e_sorteada_mas_e_reconhecida():
    off = track("off", "Bloom", enabled=False)
    catalog = MusiquizCatalog([ALIVE, off])
    assert catalog.eligible_ids() == ["alive"] and catalog.resolve("bloom").id == "off"
    assert catalog.media_keys() == {ALIVE.clip.key, off.clip.key}


def test_publicar_exige_musicas_ativas_suficientes():
    with pytest.raises(InvalidCatalogError, match="8 músicas ativas"):
        check_publishable(CATALOG)
    check_publishable(MusiquizCatalog([track(f"t{i}", f"Faixa {i}") for i in range(8)]))


# --- Rodada ------------------------------------------------------------------------------------


def session(status=SessionStatus.ACTIVE) -> MediaSession:
    s = MediaSession("g", DAY, snapshot(ALIVE), media_options(ALIVE)[0], CLOSES, "t1")
    return replace(s, status=status)


def test_snapshot_guarda_titulo_artista_e_duracao():
    answer = snapshot(ALIVE)
    assert answer.name == "Alive" and answer.aliases == ("Alive (Instrumental)",)
    assert answer.detail("artist") == "Monster Siren Records"
    assert answer.detail("duration_seconds") == "12"


def test_trecho_e_a_unica_midia_e_nao_ha_midia_na_revelacao():
    (media,) = media_options(ALIVE)
    assert media.published == ALIVE.clip and media.revealed is None


def test_acerto_vale_15_pontos():
    p = submit(session(), "u", None, "alive (instrumental)", CATALOG, RULES, NOW)
    assert p.correct and p.points == POINTS == 15


def test_erro_gasta_a_tentativa_sem_pontos():
    p = submit(session(), "u", None, "Speed of Light", CATALOG, RULES, NOW)
    assert not p.correct and p.points == 0 and p.guess_id == "speed-of-light"


def test_musica_desconhecida_nao_gasta_a_tentativa():
    with pytest.raises(UnknownAnswerError, match="Música desconhecida: 'Alvie'"):
        submit(session(), "u", None, "Alvie", CATALOG, RULES, NOW)
