"""Envio do catálogo pelo proprietário: validação por inteiro, comparação e gravação."""

import json

import pytest

from priestess.application.catalog_admin import CatalogPublisher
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
    result = CatalogPublisher(Fetcher(raw), store, provider or Provider(doc(*BASE))).publish("u")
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
        CatalogPublisher(Fetcher(raw), store, Provider(doc(*BASE))).publish("u")
    assert store.bodies == []


def test_anexo_recusado_nao_grava_nada():
    store = Store()
    fetcher = Fetcher(error=AttachmentRejectedError("grande"))
    with pytest.raises(AttachmentRejectedError):
        CatalogPublisher(fetcher, store, Provider(doc(*BASE))).publish("u")
    assert store.bodies == []


def test_sem_catalogo_atual_publica_sem_comparar():
    result, store = publish(doc(*BASE), Provider(fail=True))
    assert result.compared is False and result.added == () and store.bodies
