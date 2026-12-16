import pytest

from sutra.core.documents import BoardDecision
from sutra.vsm.s2.board import DecisionBoard
from sutra.vsm.s2.ownership import FileOwnership, OwnershipConflict
from sutra.vsm.s2.pubsub import MessageRouter


# ------------------------------------------------------------------ ownership
def test_unit_owns_its_folder_and_nothing_else():
    o = FileOwnership()
    o.claim("u-api", "units/root/u-be/u-api")
    o.claim("u-settle", "units/root/u-be/u-settle/")
    assert o.can_write("u-api", "units/root/u-be/u-api/server.py")
    assert o.can_write("u-api", "units\\root\\u-be\\u-api\\db\\schema.sql")
    assert not o.can_write("u-api", "units/root/u-be/u-settle/x.py")
    assert not o.can_write("u-api", "units/root/u-be/u-api-evil/x.py")  # prefix trick
    assert o.owner_of("units/root/u-be/shared.json") is None
    assert not o.can_write("u-api", "units/root/u-be/shared.json")


def test_overlapping_claims_refused():
    o = FileOwnership()
    o.claim("a", "units/x")
    with pytest.raises(OwnershipConflict):
        o.claim("b", "units/x/sub")
    with pytest.raises(OwnershipConflict):
        o.claim("b", "units")
    o.claim("a", "units/x/sub")  # same unit may narrow its own claim


def test_release():
    o = FileOwnership()
    o.claim("a", "p1")
    o.claim("a", "p2")
    o.release("a", "p1")
    assert o.claims_of("a") == ["p2"]
    o.release("a")
    assert o.claims_of("a") == []
    o.claim("b", "p2")


# ------------------------------------------------------------------ board
def d(i: str, text: str, by: str, tag: str = "decision") -> BoardDecision:
    return BoardDecision(id=i, text=text, tag=tag, posted_by=by)


def test_board_view_hides_authors():
    b = DecisionBoard()
    b.post(d("b1", "Amounts as float rupees", "u-api"))
    view = b.view()
    assert view[0].text == "Amounts as float rupees"
    assert not hasattr(view[0], "posted_by")


def test_decision_posts_request_a_check_against_decisions_in_force():
    b = DecisionBoard()
    assert b.post(d("b1", "float rupees", "u-api")) is None  # nothing to compare with
    assert b.post(d("n1", "use tabs", "u-api", tag="note")) is None  # not a decision
    check = b.post(d("b2", "integer paise", "u-settle"))
    assert check is not None and check.new.id == "b2"
    assert [x.id for x in check.existing] == ["b1"]


def test_withdrawn_decisions_leave_the_board():
    b = DecisionBoard()
    b.post(d("b1", "x", "u"))
    b.withdraw("b1")
    assert b.view() == []
    assert b.post(d("b2", "y", "u")) is None


def test_duplicate_ids_refused():
    b = DecisionBoard()
    b.post(d("b1", "x", "u"))
    with pytest.raises(ValueError):
        b.post(d("b1", "y", "v"))


# ------------------------------------------------------------------ pub/sub
def test_route_excludes_sender_and_carries_no_sender():
    r = MessageRouter()
    for u in ("a", "b", "c"):
        r.subscribe(u, "schema")
    delivery = r.route("a", "schema", "added a field")
    assert delivery.recipients == ("b", "c")
    assert not hasattr(delivery, "sender")


def test_unsubscribe_and_topics():
    r = MessageRouter()
    r.subscribe("a", "t1")
    r.subscribe("a", "t2")
    assert r.topics_of("a") == ["t1", "t2"]
    r.unsubscribe("a", "t1")
    assert r.topics_of("a") == ["t2"]
    r.unsubscribe("a")
    assert r.route("b", "t2", "x").recipients == ()
