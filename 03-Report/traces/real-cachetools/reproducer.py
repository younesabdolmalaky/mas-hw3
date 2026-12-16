from functools import partial

import pytest
from cachetools import cached, keys


def test_namespacedkey_prevents_cross_function_collisions():
    assert "namespacedkey" in keys.__all__
    key = keys.namespacedkey
    with pytest.raises(TypeError):
        key(namespace="missing-positional-prefix")
    expected = keys.hashkey("invoices") + keys.hashkey(4, namespace="US", page=2)
    actual = key("invoices", 4, page=2, namespace="US")
    assert type(actual) is type(expected)
    assert actual == expected
    assert hash(actual) == hash(expected)
    assert actual != key("customers", 4, page=2, namespace="US")
    assert key(("tenant", 1)) == keys.hashkey(("tenant", 1))
    shared = {}

    @cached(cache=shared, key=partial(key, "invoices"))
    def invoice(number):
        return ("invoice", number)

    @cached(cache=shared, key=partial(key, "customers"))
    def customer(number):
        return ("customer", number)

    assert invoice(42) == ("invoice", 42)
    assert customer(42) == ("customer", 42)
    assert len(shared) == 2
