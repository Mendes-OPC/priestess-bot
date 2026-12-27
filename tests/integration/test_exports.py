"""Exportações no moto: registro dos pedidos, participações por rodada, sessões em lotes e cópia."""

from datetime import UTC, date, datetime

import boto3

from priestess.adapters.dynamodb.export_repository import (
    DynamoExportRepository,
    DynamoParticipationSource,
)
from priestess.adapters.dynamodb.round_summaries import DynamoRoundSummaries
from priestess.adapters.s3.export_store import S3ExportStore
from priestess.domain.exports import ExportRequest, ExportStatus
from priestess.domain.history import RoundResult
from tests.integration import test_arkdle_repository as ark
from tests.integration.test_history import play_both

from .conftest import TABLE

NOW = datetime(2026, 12, 27, 15, 0, tzinfo=UTC)


def request(export_id, guild="1"):
    return ExportRequest(export_id, guild, "season-1", "ranking", "csv", "owner", NOW)


def test_pedidos_gravados_lidos_e_listados_do_mais_recente(dynamodb):
    repo = DynamoExportRepository(dynamodb, TABLE)
    repo.create(request("20261227-150000-aaaa"))
    repo.create(request("20261227-160000-bbbb"))
    failed = request("20261227-150000-aaaa").failed("sem bot", NOW)
    repo.save(failed)
    assert repo.get("20261227-150000-aaaa") == failed
    assert repo.get("nada") is None
    assert [r.export_id for r in repo.recent(10)] == [
        "20261227-160000-bbbb",
        "20261227-150000-aaaa",
    ]
    done = request("20261227-160000-bbbb").done(3, 120, NOW)
    repo.save(done)
    assert repo.recent(1) == [done] and done.status is ExportStatus.DONE


def test_pedido_repetido_nao_sobrescreve(dynamodb):
    import pytest

    from priestess.domain.errors import InfrastructureError

    repo = DynamoExportRepository(dynamodb, TABLE)
    repo.create(request("x"))
    with pytest.raises(InfrastructureError):
        repo.create(request("x"))


def test_participacoes_de_uma_rodada(dynamodb):
    play_both(dynamodb)
    source = DynamoParticipationSource(dynamodb, TABLE)
    (player,) = source.players(ark.GUILD, "ARKDLE", ark.DAY)
    assert player.user_id == ark.USER and player.entry.result is RoundResult.WON
    assert source.players(ark.GUILD, "ARKDLE", date(2026, 12, 23)) == []


def test_sessoes_em_lotes_de_cem(dynamodb):
    play_both(dynamodb)
    keys = [
        (date(2026, 1, 1).fromordinal(date(2026, 1, 1).toordinal() + i), "ARKDLE")
        for i in range(360)
    ]
    found = DynamoRoundSummaries(dynamodb, TABLE).get_many(ark.GUILD, keys)
    assert set(found) == {(ark.DAY, "ARKDLE")}


def test_copia_gravada_e_lida(dynamodb):
    s3 = boto3.client("s3", region_name="sa-east-1")
    s3.create_bucket(Bucket="acervo", CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
    store = S3ExportStore(s3, "acervo")
    store.put("exports/x.csv", b"a;b", "text/csv")
    assert store.read("exports/x.csv") == b"a;b"
    assert store.read("exports/sumiu.csv") is None
