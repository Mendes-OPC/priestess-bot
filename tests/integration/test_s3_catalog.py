"""Cache do catálogo no S3 (moto): ETag, catálogo inválido e falha do S3."""

import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from moto import mock_aws

from priestess.adapters.s3.catalog import ARKDLE_KEY, S3ArkdleCatalog
from priestess.adapters.s3.catalog_store import S3CatalogStore
from priestess.domain.errors import CatalogNotPublishedError, InfrastructureError

BUCKET = "priestess-catalogs-test"
ATTRS = {"gender": "Mulher", "class": "Guard"}


def doc(*names):
    return {
        "version": 1,
        "operators": [{"id": n.lower(), "name": n, "attributes": ATTRS} for n in names],
    }


class Clock:
    def __init__(self):
        self.value = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)

    def now(self):
        return self.value


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("s3", region_name="sa-east-1")
        client.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "sa-east-1"}
        )
        yield client


def put(s3, data):
    s3.put_object(Bucket=BUCKET, Key=ARKDLE_KEY, Body=json.dumps(data).encode())


class Counting:
    """Conta as chamadas ao S3 para provar que o cache evita leituras."""

    def __init__(self, client):
        self.client, self.calls = client, 0

    def get_object(self, **kw):
        self.calls += 1
        return self.client.get_object(**kw)


def test_cache_evita_leituras_dentro_de_5_minutos(s3):
    put(s3, doc("Chen"))
    counting, clock = Counting(s3), Clock()
    cat = S3ArkdleCatalog(counting, BUCKET, clock)
    assert len(cat.get()) == 1
    clock.value += timedelta(minutes=4)
    cat.get()
    assert counting.calls == 1


def test_versao_nova_entra_na_proxima_verificacao(s3):
    put(s3, doc("Chen"))
    clock = Clock()
    cat = S3ArkdleCatalog(s3, BUCKET, clock)
    cat.get()
    put(s3, doc("Chen", "Amiya"))
    clock.value += timedelta(minutes=6)
    assert len(cat.get()) == 2


def test_versao_nova_invalida_mantem_a_anterior(s3):
    put(s3, doc("Chen"))
    clock = Clock()
    cat = S3ArkdleCatalog(s3, BUCKET, clock)
    cat.get()
    put(s3, doc("Chen", "Chen"))  # ID repetido
    clock.value += timedelta(minutes=6)
    assert len(cat.get()) == 1


def test_s3_fora_usa_o_ultimo_valido_por_24h(s3):
    put(s3, doc("Chen"))
    clock = Clock()
    cat = S3ArkdleCatalog(s3, BUCKET, clock)
    cat.get()
    s3.delete_object(Bucket=BUCKET, Key=ARKDLE_KEY)  # simula falha na leitura
    clock.value += timedelta(hours=23)
    assert len(cat.get()) == 1
    clock.value += timedelta(hours=2)
    with pytest.raises(InfrastructureError):
        cat.get()


def test_catalogo_nunca_publicado_e_um_estado_e_nao_uma_falha(s3):
    with pytest.raises(CatalogNotPublishedError):
        S3ArkdleCatalog(s3, BUCKET, Clock()).get()


def test_catalogo_publicado_mas_invalido_e_erro_de_infraestrutura(s3):
    s3.put_object(Bucket=BUCKET, Key=ARKDLE_KEY, Body=b"nao e json")
    with pytest.raises(InfrastructureError, match="Nenhum catálogo válido"):
        S3ArkdleCatalog(s3, BUCKET, Clock()).get()


def test_cada_envio_vira_uma_versao_e_o_cache_ve_a_nova(s3):
    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    store = S3CatalogStore(s3, BUCKET)
    assert store.describe("arkdle") is None
    v1 = store.put("arkdle", json.dumps(doc("Amiya")).encode())
    v2 = store.put("arkdle", json.dumps(doc("Amiya", "Kaltsit")).encode())
    assert v1 and v2 and v1 != v2
    info = store.describe("arkdle")
    assert info.version_id == v2 and info.size > 0
    versions = s3.list_object_versions(Bucket=BUCKET, Prefix=ARKDLE_KEY)["Versions"]
    assert len(versions) == 2
    assert len(S3ArkdleCatalog(s3, BUCKET, Clock()).get()) == 2


# --- Guess Who ---------------------------------------------------------------------------------


def test_media_store_aponta_so_as_chaves_que_faltam(s3):
    from priestess.adapters.s3.media_store import S3MediaStore

    for i in range(3):
        s3.put_object(Bucket=BUCKET, Key=f"guess-who/{i}.png", Body=b"x")
    s3.put_object(Bucket=BUCKET, Key="musiquiz/0.mp3", Body=b"x")
    store = S3MediaStore(s3, BUCKET)
    wanted = {"guess-who/0.png", "guess-who/2.png", "guess-who/9.png", "musiquiz/0.mp3"}
    assert store.missing(wanted) == {"guess-who/9.png"}
    assert store.missing({"musiquiz/1.ogg"}) == {"musiquiz/1.ogg"}


def test_catalogo_do_musiquiz_e_lido_da_sua_chave(s3):
    import hashlib

    from priestess.adapters.s3.catalog import MUSIQUIZ_KEY, S3MusiquizCatalog

    digest = hashlib.sha256(b"alive").hexdigest()
    track = {
        "id": "alive",
        "title": "Alive",
        "artist": "Monster Siren Records",
        "duration_seconds": 12,
        "clip": {"key": f"musiquiz/{digest}.mp3", "sha256": digest},
    }
    body = json.dumps({"version": 1, "tracks": [track]})
    s3.put_object(Bucket=BUCKET, Key=MUSIQUIZ_KEY, Body=body)
    catalog = S3MusiquizCatalog(s3, BUCKET, Clock()).get()
    assert catalog.get("alive").artist == "Monster Siren Records"


def test_catalogo_do_guess_who_e_lido_com_o_mesmo_cache(s3):
    from priestess.adapters.s3.catalog import GUESS_WHO_KEY, S3GuessWhoCatalog
    from tests.unit.test_catalog_admin import gw_doc

    s3.put_object(Bucket=BUCKET, Key=GUESS_WHO_KEY, Body=json.dumps(gw_doc()).encode())
    catalog = S3GuessWhoCatalog(s3, BUCKET, Clock()).get()
    assert len(catalog) == 8 and len(catalog.media_keys()) == 16


def test_sem_catalogo_do_guess_who_o_erro_cita_o_jogo(s3):
    from priestess.adapters.s3.catalog import S3GuessWhoCatalog

    with pytest.raises(CatalogNotPublishedError, match="Guess Who"):
        S3GuessWhoCatalog(s3, BUCKET, Clock()).get()


def test_media_store_le_a_versao_pedida(s3):
    from priestess.adapters.s3.media_store import S3MediaStore

    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    first = s3.put_object(Bucket=BUCKET, Key="guess-who/a.png", Body=b"v1")["VersionId"]
    s3.put_object(Bucket=BUCKET, Key="guess-who/a.png", Body=b"v2")
    store = S3MediaStore(s3, BUCKET)
    assert store.read("guess-who/a.png").body == b"v2"
    old = store.read("guess-who/a.png", first)
    assert old.body == b"v1" and old.version_id == first


def test_media_store_sem_o_arquivo_e_erro_de_infraestrutura(s3):
    from priestess.adapters.s3.media_store import S3MediaStore

    with pytest.raises(InfrastructureError):
        S3MediaStore(s3, BUCKET).read("guess-who/nao-existe.png")
