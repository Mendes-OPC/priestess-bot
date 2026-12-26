"""Envio do catálogo pelo proprietário: validação por inteiro, comparação e gravação."""

import json

import pytest

from priestess.application.catalog_admin import (
    CatalogPublisher,
    arkdle_catalog,
    guess_who_catalog,
)
from priestess.domain.arkdle import MIN_AVAILABLE, InvalidCatalogError, parse_catalog
from priestess.domain.errors import InfrastructureError
from priestess.ports.discord import AttachmentRejectedError

ATTRS = {"gender": "Mulher", "class": "Guard"}


def doc(*ids, unavailable=()):
    return {
        "version": 1,
        "operators": [
            {"id": i, "name": i.title(), "attributes": ATTRS, "available": i not in unavailable}
            for i in ids
        ],
    }


BASE = [f"op{i}" for i in range(10)]


class Fetcher:
    def __init__(self, body=None, error=None):
        self.body, self.error = body, error

    def fetch_attachment(self, url, max_bytes):
        if self.error:
            raise self.error
        return self.body


class Store:
    def __init__(self):
        self.bodies = []

    def put(self, game, body):
        self.bodies.append(body)
        return f"v{len(self.bodies)}"

    def describe(self, game):
        return None


class Provider:
    def __init__(self, data=None, fail=False):
        self.data, self.fail = data, fail

    def get(self):
        if self.fail:
            raise InfrastructureError("S3 fora")
        return parse_catalog(self.data)


def publish(body, provider=None):
    store = Store()
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    result = CatalogPublisher(
        Fetcher(raw), store, [arkdle_catalog(provider or Provider(doc(*BASE)))]
    ).publish("arkdle", "u")
    return result, store


def test_publica_e_compara_com_o_atual():
    new = [*BASE[1:], "novo"]
    result, store = publish(doc(*new))
    assert (result.total, result.available, result.version_id) == (10, 10, "v1")
    assert result.added == ("novo",) and result.removed == ("op0",) and result.compared
    assert json.loads(store.bodies[0]) == doc(*new)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"\xff\xfe", "JSON"),
        (b"{nao e json", "JSON"),
        ({"version": 2, "operators": []}, "version"),
        (doc(*BASE, "op1"), "ID repetido"),
        (doc(*BASE, unavailable=BASE[: 10 - MIN_AVAILABLE + 1]), "pelo menos"),
    ],
)
def test_arquivo_invalido_nao_grava_nada(body, expected):
    store = Store()
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    with pytest.raises(InvalidCatalogError, match=expected):
        CatalogPublisher(Fetcher(raw), store, [arkdle_catalog(Provider(doc(*BASE)))]).publish(
            "arkdle", "u"
        )
    assert store.bodies == []


def test_anexo_recusado_nao_grava_nada():
    store = Store()
    fetcher = Fetcher(error=AttachmentRejectedError("grande"))
    with pytest.raises(AttachmentRejectedError):
        CatalogPublisher(fetcher, store, [arkdle_catalog(Provider(doc(*BASE)))]).publish(
            "arkdle", "u"
        )
    assert store.bodies == []


def test_sem_catalogo_atual_publica_sem_comparar():
    result, store = publish(doc(*BASE), Provider(fail=True))
    assert result.compared is False and result.added == () and store.bodies


# --- Guess Who ---------------------------------------------------------------------------------


def gw_doc(n=8):
    from tests.unit.test_guess_who import ref

    def entry(i):
        o, r = ref(f"o{i}"), ref(f"r{i}")
        return {
            "id": f"op{i}",
            "name": f"Op{i}",
            "images": [
                {
                    "obscured": {"key": o.key, "sha256": o.sha256},
                    "original": {"key": r.key, "sha256": r.sha256},
                }
            ],
        }

    return {"version": 1, "operators": [entry(i) for i in range(n)]}


class Media:
    def __init__(self, missing=()):
        self.missing_keys, self.asked = set(missing), None

    def missing(self, keys):
        self.asked = keys
        return keys & self.missing_keys


def publish_gw(body, media):
    from priestess.domain.guess_who import parse_catalog as gw_parse

    store = Store()
    provider = Provider()
    provider.get = lambda: gw_parse(gw_doc())
    games = [arkdle_catalog(Provider(doc(*BASE))), guess_who_catalog(provider)]
    raw = json.dumps(body).encode()
    return CatalogPublisher(Fetcher(raw), store, games, media).publish("guess_who", "u"), store


def test_guess_who_publica_quando_todas_as_imagens_existem():
    media = Media()
    result, store = publish_gw(gw_doc(), media)
    assert result.label == "Guess Who" and result.total == 8 and store.bodies
    assert len(media.asked) == 16  # obscurecida e original de cada operador


def test_guess_who_recusa_se_falta_imagem_no_bucket():
    from priestess.domain.guess_who import parse_catalog as gw_parse

    falta = sorted(gw_parse(gw_doc()).media_keys())[0]
    with pytest.raises(InvalidCatalogError, match=r"não estão no bucket \(1\).*sync_guess_who"):
        publish_gw(gw_doc(), Media(missing=[falta]))


def test_jogo_desconhecido_e_recusado():
    with pytest.raises(InvalidCatalogError, match="Jogo sem catálogo"):
        CatalogPublisher(Fetcher(b"{}"), Store(), []).publish("musiquiz", "u")


def test_musiquiz_recusa_se_falta_trecho_no_bucket():
    from priestess.application.catalog_admin import musiquiz_catalog
    from priestess.domain.musiquiz import parse_catalog as mq_parse
    from tests.unit.test_musiquiz import clip

    def entry(i):
        ref = clip(f"t{i}")
        return {
            "id": f"t{i}",
            "title": f"Faixa {i}",
            "artist": "Monster Siren Records",
            "duration_seconds": 10,
            "clip": {"key": ref.key, "sha256": ref.sha256},
        }

    body = {"version": 1, "tracks": [entry(i) for i in range(8)]}
    provider = Provider()
    provider.get = lambda: mq_parse(body)
    falta = clip("t3").key
    publisher = CatalogPublisher(
        Fetcher(json.dumps(body).encode()),
        Store(),
        [musiquiz_catalog(provider)],
        Media(missing=[falta]),
    )
    with pytest.raises(InvalidCatalogError, match=r"\(1\).*sync_musiquiz"):
        publisher.publish("musiquiz", "u")
    ok = CatalogPublisher(
        Fetcher(json.dumps(body).encode()), Store(), [musiquiz_catalog(provider)], Media()
    ).publish("musiquiz", "u")
    assert ok.label == "Musiquiz" and ok.available == 8


def test_primeira_publicacao_de_um_jogo_sem_catalogo_anterior():
    """Regressão: "ainda não publicado" é um erro de domínio e recusava o primeiro envio."""
    from priestess.domain.errors import CatalogNotPublishedError

    provider = Provider()

    def never_published():
        raise CatalogNotPublishedError("O catálogo do Arkdle ainda não foi publicado.")

    provider.get = never_published
    body = json.dumps(doc(*BASE)).encode()
    result = CatalogPublisher(Fetcher(body), Store(), [arkdle_catalog(provider)]).publish(
        "arkdle", "u"
    )
    assert result.compared is False and result.total == len(BASE)
