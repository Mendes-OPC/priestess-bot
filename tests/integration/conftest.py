import boto3
import pytest
from moto import mock_aws

from priestess.adapters.dynamodb.table import create_table_kwargs

TABLE = "priestess-test"


@pytest.fixture
def dynamodb(monkeypatch):
    """Tabela com o mesmo desenho da produção, no moto (nunca a tabela real)."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="sa-east-1")
        client.create_table(**create_table_kwargs(TABLE))
        yield client
