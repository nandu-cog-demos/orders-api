import pytest

from app import config


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", 30), ("   ", 30), ("invalid", 30),
        ("nan", 30), ("inf", 30), ("-inf", 30), ("-1", 30),
        ("0", 0), ("2.5", 2.5),
    ],
)
def test_pricing_rules_ttl_s(monkeypatch, value, expected):
    monkeypatch.setenv("PRICING_RULES_TTL_S", value)
    assert config._pricing_rules_ttl_s() == expected
