import random
from datetime import UTC, datetime, timedelta

import pytest

from priestess.domain.selection import NoEligibleItemError, SelectionReason, choose

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
WINDOW = timedelta(days=7)


def days_ago(n: int) -> datetime:
    return NOW - timedelta(days=n)


def test_nunca_escolhe_item_usado_dentro_da_janela():
    last_used = {"a": days_ago(1), "b": days_ago(6)}
    for seed in range(50):
        s = choose(["a", "b", "c"], last_used, NOW, WINDOW, random.Random(seed))
        assert s.item_id == "c"
        assert s.reason is SelectionReason.NORMAL
        assert s.last_used_at is None


def test_item_usado_ha_exatamente_7_dias_volta_a_ser_elegivel():
    s = choose(["a"], {"a": days_ago(7)}, NOW, WINDOW, random.Random(0))
    assert s.reason is SelectionReason.NORMAL


def test_fallback_escolhe_o_uso_mais_antigo():
    last_used = {"a": days_ago(1), "b": days_ago(5), "c": days_ago(3)}
    s = choose(["a", "b", "c"], last_used, NOW, WINDOW, random.Random(0))
    assert s.item_id == "b"
    assert s.reason is SelectionReason.FALLBACK
    assert s.last_used_at == days_ago(5)


def test_empate_no_fallback_e_resolvido_ao_acaso():
    last_used = {"a": days_ago(2), "b": days_ago(2)}
    escolhidos = {
        choose(["a", "b"], last_used, NOW, WINDOW, random.Random(seed)).item_id
        for seed in range(50)
    }
    assert escolhidos == {"a", "b"}


def test_resultado_nao_depende_da_ordem_dos_candidatos():
    a = choose(["x", "y", "z"], {}, NOW, WINDOW, random.Random(7))
    b = choose(["z", "y", "x"], {}, NOW, WINDOW, random.Random(7))
    assert a == b


def test_sem_candidatos_nao_inicia_a_rodada():
    with pytest.raises(NoEligibleItemError):
        choose([], {}, NOW, WINDOW, random.Random(0))
