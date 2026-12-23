"""B10: Sutra joins the operational units' files itself; S3 is asked only when something is left to write."""

import json

import pytest

from sutra.core import events as ev
from sutra.core.documents import AcceptanceCriterion, Contract, CopyStep
from sutra.core.domain import UnitKind, UnitState
from sutra.core.events import ApprovalKind
from sutra.core.views import ChildDelivery
from sutra.vsm.assemble import assemble, plain_manifest
from sutra.vsm.drivers.control import IntegrationDriver
from sutra.vsm.drivers.hold import HoldDriver
from sutra.vsm.manifest import MANIFEST_PATH, read_manifest

from vsm_helpers import FIXED_TS, History, ScriptedRunner, budget, make_view, unit

ROOT = unit("u-root", title="Root", kind=UnitKind.VIABLE)
A = unit("u-a", parent="u-root", depth=1, title="Guide")
B = unit("u-b", parent="u-root", depth=1, title="Pages")


def put(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())


def steps(*pairs):
    return [CopyStep(source=s, to=t) for s, t in pairs]


def join(folder, *pairs, before=None):
    return assemble(folder, "units/root", steps(*pairs), before or {}, root=False)


# ------------------------------------------------------------------ the copying
def test_folders_globs_and_single_files_are_copied_byte_for_byte(tmp_path):
    put(tmp_path, {"u-a/output/guide.md": "caf\u00e9\r\n", "u-b/output/data/x.csv": "1", "u-b/output/data/y.txt": "2",
                   "u-b/output/node_modules/dep.js": "no"})
    done = join(tmp_path, ("u-a/output/", "output/"), ("u-b/output/data/*.csv", "output/tables/"),
                ("units/root/u-b/output/data/y.txt", "output/notes.txt"), ("u-b/output", "output/b/"))
    assert done.problems == []
    assert sorted(done.copied) == ["output/b/data/x.csv", "output/b/data/y.txt", "output/guide.md", "output/notes.txt",
                                   "output/tables/x.csv"]  # installed folders stay out
    assert (tmp_path / "output/guide.md").read_bytes() == (tmp_path / "u-a/output/guide.md").read_bytes()


@pytest.mark.parametrize("source, to", [
    ("../other/secret", "output/"), ("C:/Windows/win.ini", "output/"), ("/etc/passwd", "output/"),
    ("u-a/../../x", "output/"), ("output/old", "output/new"), ("u-a/output/", "../output/"), ("u-a/output/", "src/"),
    ("u-a/output/", "output/../../x"), ("u-a/nothing/", "output/")])
def test_a_step_that_leaves_the_folder_or_names_nothing_copies_nothing(tmp_path, source, to):
    folder = tmp_path / "root"
    put(folder, {"u-a/output/guide.md": "x", "u-b/output/b.md": "y", "output/old/o.md": "z"})
    done = join(folder, ("u-b/output/", "output/"), (source, to))
    assert len(done.problems) == 1 and not (folder / "output/b.md").exists()


def test_a_link_to_the_outside_is_refused(tmp_path):
    folder = tmp_path / "root"
    put(tmp_path, {"secret.txt": "s", "root/u-a/output/a.md": "x"})
    try:
        (folder / "u-a/output/link.txt").symlink_to(tmp_path / "secret.txt")
    except OSError:
        pytest.skip("no symlinks here")
    assert "points outside" in join(folder, ("u-a/output/", "output/")).problems[0]


def test_different_files_for_one_place_clash_and_identical_ones_dont(tmp_path):
    put(tmp_path, {"u-a/output/style.css": "a", "u-b/output/style.css": "b"})
    both = [("u-a/output/", "output/"), ("u-b/output/", "output/")]
    assert "both go to output/style.css" in join(tmp_path, *both).problems[0]
    assert not (tmp_path / "output").exists()
    put(tmp_path, {"u-b/output/style.css": "a"})
    assert join(tmp_path, *both).problems == []
    put(tmp_path, {"u-a/output/Read.md": "a", "u-b/output/read.md": "b"})  # one file on Windows and macOS
    assert "both go to" in join(tmp_path, *both).problems[0]


def test_a_folder_that_copying_again_leaves_empty_goes_too(tmp_path):
    put(tmp_path, {"u-a/output/x/old/1.md": "1", "u-a/output/x/2.md": "2", "u-a/output/y/3.md": "3", "u-a/output/z.md": "z",
                   "output/y/mine.md": "m"})
    one = ("u-a/output/", "output/")
    first = join(tmp_path, one)
    for gone in ("x/old/1.md", "y/3.md"):
        (tmp_path / "u-a/output" / gone).unlink()
    assert join(tmp_path, one, before=first.copied).problems == []
    assert not (tmp_path / "output/x/old").exists() and (tmp_path / "output/x/2.md").exists() and (tmp_path / "output/y/mine.md").exists()
    (tmp_path / "u-a/output/x/2.md").unlink()
    join(tmp_path, one, before={"output/x/2.md": first.copied["output/x/2.md"]})
    assert not (tmp_path / "output/x").exists() and (tmp_path / "output").is_dir()


def test_copying_again_updates_removes_and_never_overwrites_an_edit(tmp_path):
    put(tmp_path, {"u-a/output/a.md": "1", "u-a/output/b.md": "1", "u-a/output/c.md": "1"})
    one = ("u-a/output/", "output/")
    first = join(tmp_path, one)
    put(tmp_path, {"output/b.md": "edited here", "u-a/output/a.md": "2"})
    (tmp_path / "u-a/output/c.md").unlink()
    second = join(tmp_path, one, before=first.copied)
    assert second.problems == []
    assert (tmp_path / "output/a.md").read_text() == "2" and not (tmp_path / "output/c.md").exists()
    assert (tmp_path / "output/b.md").read_text() == "edited here"
    put(tmp_path, {"u-a/output/b.md": "3"})  # now the unit changed it too: said once, the edit stays
    third = join(tmp_path, one, before=second.copied)
    assert "merge the two" in third.problems[0] and (tmp_path / "output/b.md").read_text() == "edited here"
    assert join(tmp_path, one, before=third.copied).problems == []


def test_a_manifest_is_only_generated_for_files_to_open():
    m = plain_manifest("s", [("Guide", "How to", ["output/guide.md"]),
                             ("Site", "", ["output/index.html", "output/app.js", "output/data.json"])])
    assert [(i.name, i.type.value, i.entry_point) for i in m.items] == [
        ("Guide", "document", "output/guide.md"), ("Site", "static_site", "output/index.html")]
    assert plain_manifest("s", [("Tool", "", ["output/tool.py"])]) is None  # something must say how to run it
    assert plain_manifest("s", [("Nothing", "", [])]) is None


# ------------------------------------------------------------------ the integration
def root(tmp_path, *, files, acceptance="output/guide.md exists", setup=None):
    """The root with two delivered units, whose files are on disk."""
    h = History()
    h.unit(ROOT, kind=UnitKind.VIABLE)
    for u in (A, B):
        h.unit(u)
    if setup:
        setup(h)
    put(tmp_path / "units/root", files)
    for u in (A, B):
        last = h.state(u.id, UnitState.DELIVERED)
    contract = Contract(id="k", unit_id="u-root", goal="A guide and its pages", budget=budget(2, 100, 1000),
                        acceptance=[AcceptanceCriterion(id="c1", description=acceptance, check="open it")])

    def view():
        return make_view(ROOT, contract=contract, children=[A, B], history=h.events, workspace=str(tmp_path),
                         child_deliveries={u.id: ChildDelivery(summary=f"{u.title} done. More.", paths=["output/"])
                                           for u in (A, B)})
    return h, view, last


FILES = {"u-a/output/guide.md": "g", "u-b/output/pages/one.html": "1"}


def keep(h, out):
    for e in out:
        h.events.append(e.model_copy(update={"seq": h.events[-1].seq + 1}))


async def test_files_that_lie_next_to_each_other_need_no_s3_call(tmp_path):
    h, view, last = root(tmp_path, files=FILES)
    r = ScriptedRunner()
    done, sub = await IntegrationDriver(now=lambda: FIXED_TS).handle(last, view(), r)
    assert r.calls == [] and isinstance(done, ev.IntegrationCompleted) and isinstance(sub, ev.DeliverableSubmitted)
    assert set(done.copied) == {"output/guide.md", "output/pages/one.html", MANIFEST_PATH}
    assert sub.paths == ["output/deliverable.json", "output/guide.md", "output/pages/"]
    manifest, problems = read_manifest(tmp_path)
    assert problems == [] and [i.entry_point for i in manifest.items] == ["output/guide.md", "output/pages/one.html"]


async def test_s3_is_asked_for_what_is_missing_and_its_copy_list_is_carried_out(tmp_path):
    h, view, last = root(tmp_path, files={**FILES, "u-b/output/guide.md": "another"},
                         acceptance="output/index.html links both")
    put(tmp_path / "units/root", {"output/index.html": "glue", MANIFEST_PATH: json.dumps(
        {"summary": "s", "items": [{"name": "Site", "type": "static_site", "entry_point": "output/index.html"}]})})
    bad = {"summary": "s", "copies": [{"source": "u-a/output/", "to": "elsewhere/"}]}
    good = {"summary": "Joined", "copies": [{"source": "u-a/output/"}, {"source": "u-b/output/pages/", "to": "output/b/"}]}
    r = ScriptedRunner().add("integrate", bad).add("integrate (repair)", good)
    done, sub = await IntegrationDriver(now=lambda: FIXED_TS).handle(last, view(), r)
    assert "both go to output/guide.md" in r.calls[0].turn.prompt and "inside output/" in r.calls[1].turn.prompt
    assert set(done.copied) == {"output/guide.md", "output/b/one.html"} and len(done.copies) == 2
    assert "output/index.html" in sub.paths
    # the layout stays in force: after a rework the same files are refreshed without S3
    keep(h, [done, sub])
    put(tmp_path / "units/root", {"u-a/output/guide.md": "g2"})
    h.state("u-a", UnitState.WORKING)
    again = h.state("u-a", UnitState.DELIVERED)
    out = await IntegrationDriver(now=lambda: FIXED_TS).handle(again, view(), ScriptedRunner())
    assert out[0].copies == done.copies and (tmp_path / "units/root/output/guide.md").read_text() == "g2"


async def test_an_integration_waits_for_the_answer_to_its_own_question(tmp_path):
    h, view, last = root(tmp_path, files=FILES, acceptance="output/index.html links both")

    class Asks(ScriptedRunner):
        async def call(self, role, system_prompt, turn):
            if not self.calls:
                h.add(ev.ApprovalRequested, "u-root", approval_id="ap-1", kind=ApprovalKind.ESCALATION,
                      title="Which logo?", detail="d", options=["red", "blue"])
            return await super().call(role, system_prompt, turn)

        def view(self):
            return view()

    r = Asks().add("integrate", {"summary": "half"}).add("integrate (repair)", {"summary": "half"}) \
        .add("integrate", {"summary": "whole"}).add("integrate (repair)", {"summary": "whole"})
    driver = IntegrationDriver(now=lambda: FIXED_TS)
    assert await driver.handle(last, view(), r) == []
    assert await driver.handle(last, view(), ScriptedRunner()) == []  # still open: not even a call
    answer = h.add(ev.ApprovalResolved, None, approval_id="ap-1", approved=True, choice="blue")
    out = await HoldDriver(now=lambda: FIXED_TS).handle(answer, view(), r)
    assert isinstance(out[-1], ev.DeliverableSubmitted) and out[-1].summary == "whole"
    assert "Which logo?" in r.calls[2].turn.prompt and "blue" in r.calls[2].turn.prompt
    keep(h, out)
    assert await HoldDriver(now=lambda: FIXED_TS).handle(answer, view(), ScriptedRunner()) == []
