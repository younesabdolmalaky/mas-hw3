from taskflow.cache import ResultCache
from taskflow.models import TaskSpec


def test_cache_payload():
    cache = ResultCache()
    a = TaskSpec(name="op", command="emit", params={"one": 1, "two": 2})
    b = TaskSpec(name="op", command="emit", params={"two": 2, "one": 1})
    assert cache.compute_key(a) == cache.compute_key(b)
    b.params["one"] = 9
    assert cache.compute_key(a) != cache.compute_key(b)
    assert cache.compute_key(a, {"x": 1}) != cache.compute_key(a, {"x": 2})
