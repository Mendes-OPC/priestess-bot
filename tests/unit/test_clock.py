from datetime import UTC, datetime

from priestess.adapters.system_clock import SystemClock


def test_relogio_retorna_utc_com_fuso():
    agora = SystemClock().now()
    assert isinstance(agora, datetime)
    assert agora.tzinfo is UTC
