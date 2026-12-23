"""Formato JSON do catálogo (seção 8.2) e o arquivo gerado a partir do legado."""

import json
from pathlib import Path

import pytest

from priestess.domain.arkdle import InvalidCatalogError, parse_catalog

ROOT = Path(__file__).resolve().parents[2]


def test_catalogo_versionado_no_repositorio_e_valido():
    data = json.loads((ROOT / "catalogs/arkdle/operators.json").read_text(encoding="utf-8"))
    catalog = parse_catalog(data)
    assert len(catalog) == 178
    assert catalog.resolve("chen").id == "chen"


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"version": 2, "operators": []},
        {"version": 1},
        {"version": 1, "operators": [{"id": "x", "name": "X"}]},
        {"version": 1, "operators": [{"id": "x", "name": "X", "attributes": "texto"}]},
    ],
)
def test_formato_errado_recusa_o_catalogo_inteiro(data):
    with pytest.raises(InvalidCatalogError):
        parse_catalog(data)
