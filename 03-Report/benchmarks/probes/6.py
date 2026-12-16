from taskflow.cache import ResultCache


def test_nested_results_isolated_on_store_and_load():
    cache = ResultCache()
    state = {"values": [11]}
    cache.set("example", state)
    state["values"].append(12)
    assert cache.get("example") == {"values": [11]}
    cache.get("example")["values"].append(13)
    assert cache.get("example") == {"values": [11]}
