import pytest

from sutra.vsm.s2.graph import CycleError, DependencyGraph


def make() -> DependencyGraph:
    g = DependencyGraph()
    for u in ("a", "b", "c"):
        g.add_unit(u)
    return g


def test_consumer_blocked_until_published_then_released():
    g = make()
    g.add_interface("i1", "a", ["b", "c"])
    g.add_interface("i2", "b", ["c"])
    assert g.blocked_on("c") == ["i1", "i2"]
    assert g.ready_units() == ["a"]
    assert g.publish("i1") == ["b"]
    assert g.blocked_on("c") == ["i2"]
    assert g.publish("i2") == ["c"]
    assert g.ready_units() == ["a", "b", "c"]


def test_publishing_twice_releases_nothing_new():
    g = make()
    g.add_interface("i1", "a", ["b"])
    assert g.publish("i1") == ["b"]
    assert g.publish("i1") == []


def test_cycle_is_refused_and_graph_unchanged():
    g = make()
    g.add_interface("i1", "a", ["b"])
    g.add_interface("i2", "b", ["c"])
    with pytest.raises(CycleError) as err:
        g.add_interface("i3", "c", ["a"])
    assert err.value.cycle == ["c", "a", "b", "c"]
    assert err.value.interface_id == "i3"
    assert g.blocked_on("a") == []


def test_self_dependency_is_a_cycle():
    g = make()
    with pytest.raises(CycleError):
        g.add_interface("i1", "a", ["a"])


def test_cycle_check_is_all_or_nothing_for_multi_consumer_interface():
    g = make()
    g.add_interface("i1", "a", ["b"])
    with pytest.raises(CycleError):
        g.add_interface("i2", "b", ["c", "a"])
    assert g.blocked_on("c") == []


def test_topological_order_respects_dependencies():
    g = DependencyGraph()
    for u in ("fe", "api", "settle", "docs"):
        g.add_unit(u)
    g.add_interface("i-settle", "settle", ["api"])
    g.add_interface("i-api", "api", ["fe"])
    order = g.topological_order()
    assert order.index("settle") < order.index("api") < order.index("fe")
    assert set(order) == {"fe", "api", "settle", "docs"}


def test_copy_is_independent():
    g = make()
    g.add_interface("i1", "a", ["b"])
    h = g.copy()
    h.add_interface("i2", "b", ["c"])
    h.publish("i1")
    assert g.blocked_on("c") == [] and g.blocked_on("b") == ["i1"]
