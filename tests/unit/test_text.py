import pytest

from priestess.domain.text import normalize_answer


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Exusiai", "exusiai"),
        ("  Blue   Poison ", "blue poison"),
        ("Ｅｘｕｓｉａｉ", "exusiai"),  # largura total
        ("Kal'tsit", "kal'tsit"),  # pontuação é mantida: variações entram como alias
    ],
)
def test_normalize_answer(raw, expected):
    assert normalize_answer(raw) == expected
