import pytest

from app.catalog import invalidate_pricing_rules


@pytest.fixture
def isolated_pricing_rules():
    invalidate_pricing_rules()
    yield
    invalidate_pricing_rules()
