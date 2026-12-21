"""The collection's index (collection spec §2.1, §2.2): this computer's ID made once, events with their ID, time, host
and kind, a copied state folder refused, sequence numbers from the counter, two processes appending whole lines, this
computer's unfinished last line cut, a reader taking complete lines only and counting bad ones, no setting and an
unreachable folder (never made), and the digest that compares events."""
import json
import multiprocessing

import pytest

import lit_collection
import lit_paths
import lit_store
from collection_kit import coll, host, set_collection  # noqa: F401 - coll is a fixture
from lit_collection import Collection, CollectionError
from lit_paths import LitError


def lines(path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_the_computer_id_is_made_once(coll):
    first = Collection(coll).computer()
    assert lit_collection.COMPUTER_RE.fullmatch(first)
    assert Collection(coll).computer() == first
    saved = json.loads((lit_paths.state_dir() / "collection-computer").read_text())
    assert saved["id"] == first and saved["host"] == "host-a"
    assert sorted(p.name for p in coll.iterdir()) == ["files", "index", "review", "text"]


def test_an_event_has_its_id_time_host_and_kind(coll):
    c = Collection(coll)
    ids = [c.append("link", a="doi:10.5555/w.1", b="openalex:W9001") for _ in range(2)]
    me = c.computer()
    assert ids == [f"{me}:1", f"{me}:2"]
    got = [json.loads(x) for x in lines(coll / "index" / f"{me}.jsonl")]
    assert [e["id"] for e in got] == ids
    for e in got:
        assert e["host"] == "host-a" and e["kind"] == "link" and e["a"] == "doi:10.5555/w.1"
        assert lit_store.moment(e["time"]).tzinfo is not None


def test_an_event_lit_would_not_read_is_never_written(coll):
    c = Collection(coll)
    with pytest.raises(LitError, match="nonsense"):
        c.append("nonsense", a="x")
    with pytest.raises(LitError, match="needs b"):
        c.append("link", a="doi:10.5555/w.1")
    assert list((coll / "index").iterdir()) == []


def test_a_copied_state_folder_is_refused(coll, monkeypatch):
    c = Collection(coll)
    c.append("link", a="doi:10.5555/w.1", b="openalex:W9001")
    path = coll / "index" / f"{c.computer()}.jsonl"
    before = path.read_bytes()
    host(monkeypatch, "host-b")
    with pytest.raises(CollectionError, match="collection-computer") as e:
        c.append("link", a="doi:10.5555/w.1", b="openalex:W9001")
    assert "host-a" in str(e.value) and str(lit_paths.state_dir()) in str(e.value)
    assert path.read_bytes() == before


def test_sequence_numbers_come_from_the_counter(coll):
    c = Collection(coll)
    for _ in range(3):
        c.append("link", a="doi:10.5555/w.1", b="openalex:W9001")
    path = coll / "index" / f"{c.computer()}.jsonl"
    path.write_text(lines(path)[0] + "\n", encoding="utf-8")                  # a restore of an older copy
    assert c.append("link", a="doi:10.5555/w.1", b="openalex:W9001").endswith(":4")


def _append_many(folder: str, n: int) -> None:
    c = Collection(lit_collection.Path(folder))
    for k in range(n):
        c.append("excluded", what=f"doi:10.5555/w.{k}", why="x" * 2048)


def test_two_processes_append_whole_lines(coll):
    me = Collection(coll).computer()                         # made before the fork, as one computer's
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_append_many, args=(str(coll), 200)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    got = [json.loads(x) for x in lines(coll / "index" / f"{me}.jsonl")]
    assert len(got) == 400 and all(len(e["why"]) == 2048 for e in got)
    assert sorted(int(e["id"].rsplit(":", 1)[1]) for e in got) == list(range(1, 401))


def test_this_computer_s_unfinished_last_line_is_cut(coll, capsys):
    c = Collection(coll)
    c.append("link", a="doi:10.5555/w.1", b="openalex:W9001")
    path = coll / "index" / f"{c.computer()}.jsonl"
    whole = path.read_bytes()
    path.write_bytes(whole + b'{"id": "' + c.computer().encode() + b':2", "ti')
    capsys.readouterr()
    c.append("link", a="doi:10.5555/w.2", b="openalex:W9002")
    got = lines(path)
    assert len(got) == 2 and path.read_bytes().startswith(whole)
    assert [json.loads(x)["b"] for x in got] == ["openalex:W9001", "openalex:W9002"]
    assert "an unfinished last line of this computer's index was cut" in capsys.readouterr().err


def test_complete_lines_only_and_bad_lines_counted(coll):
    path = coll / "index" / "c-00000000.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)

    def ev(n, kind="link", cid="c-00000000", **more):
        body = {"a": "doi:10.5555/w.1", "b": "openalex:W9001"} if kind == "link" else {}
        return json.dumps({"id": f"{cid}:{n}", "time": "2026-12-21T10:00:00.000+00:00", "host": "host-b",
                           "kind": kind, **body, **more})
    whole = "\n".join([ev(1), "not json", ev(2, cid="c-11111111"), ev(3, kind="nonsense"), ev(4)]) + "\n"
    path.write_text(whole + ev(5)[:20], encoding="utf-8")
    events, bad, end = lit_collection.read_lines(path, 0)
    assert [e["id"] for e in events] == ["c-00000000:1", "c-00000000:4"] and bad == 3
    assert end == len(whole.encode("utf-8"))
    assert lit_collection.read_lines(path, end) == ([], 0, end)


def test_a_line_missing_what_its_kind_needs_or_with_a_bad_time_is_bad(coll):
    path = coll / "index" / "c-00000000.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    base = {"host": "host-b", "kind": "link", "a": "doi:10.5555/w.1", "b": "openalex:W9001"}
    rows = [{"id": "c-00000000:1", "time": "2026-12-21T10:00:00+00:00", **base},
            {"id": "c-00000000:2", "time": "yesterday", **base},
            {"id": "c-00000000:3", "time": "2026-12-21T10:00:00+00:00", **base, "why": "more is kept"},
            {"id": "c-00000000:4", "time": "2026-12-21T10:00:00+00:00", "host": "host-b", "kind": "link", "a": "x"},
            {"id": "c-00000000:x", "time": "2026-12-21T10:00:00+00:00", **base}, [1, 2]]
    path.write_bytes("".join(json.dumps(r) + "\n" for r in rows).encode("utf-8") + b"\xff\xfe{}\n")  # not UTF-8
    events, bad, _ = lit_collection.read_lines(path, 0)
    assert [e["id"] for e in events] == ["c-00000000:1", "c-00000000:3"] and bad == 5


def test_without_a_setting_lit_says_how_to_set_one():
    with pytest.raises(LitError, match="no collection is set") as e:
        lit_collection.open_collection()
    assert str(lit_paths.config_dir() / "settings.toml") in str(e.value)
    assert not isinstance(e.value, CollectionError)


def test_an_unreachable_folder_is_never_made(coll, tmp_path):
    set_collection(tmp_path / "gone")
    with pytest.raises(CollectionError, match="can't be reached"):
        lit_collection.open_collection()
    assert not (tmp_path / "gone").exists()
    set_collection(coll)
    assert lit_collection.open_collection().folder == coll


def test_the_digest_leaves_out_id_time_and_host():
    one = {"id": "c-0000000a:1", "time": "2026-12-21T10:00:00.000+00:00", "host": "host-a", "kind": "link",
           "a": "doi:10.5555/w.1", "b": "openalex:W9001"}
    two = {**one, "id": "c-0000000b:7", "time": "2026-12-22T11:00:00.000+00:00", "host": "host-b"}
    assert lit_collection.digest(one) == lit_collection.digest(two)
    assert lit_collection.digest(one) == lit_collection.digest({k: one[k] for k in ("b", "a", "kind")})
    assert lit_collection.digest({**one, "b": "openalex:W9002"}) != lit_collection.digest(one)


# -- review fixes S6, S13 (2026-12-21) ---------------------------------------------------------------------------------

def test_a_restored_counter_never_reuses_a_number(coll, monkeypatch):
    """S13: the next number is the counter's or one after this computer's last line, whichever is higher; the counter
    file is synced to the disk."""
    import os
    c = Collection(coll)
    for _ in range(3):
        c.append("link", a="doi:10.5555/w.1", b="openalex:W9001")
    state = lit_paths.state_dir() / "collection-computer"
    me = json.loads(state.read_text())
    state.write_text(json.dumps({**me, "next": 1}) + "\n", encoding="utf-8")       # a restored state folder
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real(fd))
    assert c.append("link", a="doi:10.5555/w.1", b="openalex:W9001").endswith(":4")
    assert synced and json.loads(state.read_text())["next"] == 5
    assert [json.loads(x)["id"].rsplit(":", 1)[1] for x in lines(coll / "index" / f"{me['id']}.jsonl")] == \
        ["1", "2", "3", "4"]


BAD = {"paper": dict(project="proj-a", run="r", lit_id="W0001"),
       "id": dict(sha256="1" * 64, by="user", paper=True, identifiers=["doi:10.5555/z.1"], record=None, replaces=[]),
       "text": dict(sha256="1" * 64, text_sha256=None, pages="3"),
       "claim": dict(sha256s="1" * 64),
       "file": dict(sha256="1" * 64, **{"from": {"project": {"roots": []}, "path": "x.pdf"}}),
       "decision": dict(project={"name": "proj-a", "roots": []}, run="r", lit_id="W0001", stage="abstract",
                        state="include"),
       "not-this-paper": dict(sha256="not a sha", withdraws=[]),
       "link": dict(a="doi:10.5555/w.1", b=["doi:10.5555/w.2"])}


@pytest.mark.parametrize("kind", sorted(BAD))
def test_an_event_of_the_wrong_shape_is_never_written(coll, kind):
    """S6: writers refuse an event whose fields aren't of its kind's types."""
    c = Collection(coll)
    with pytest.raises(LitError, match="of the wrong type"):
        c.append(kind, **BAD[kind])
    assert list((coll / "index").iterdir()) == []


def test_a_line_of_the_wrong_shape_is_skipped_and_counted(coll):
    """S6: a reader skips a line whose fields aren't of its kind's types, from another computer or a newer lit, and
    counts it with the bad lines; every other reader goes on."""
    other = "c-0000000b"
    c = Collection(coll)
    good = {"id": f"{other}:1", "time": "2026-12-21T10:00:00.000+00:00", "host": "host-b", "kind": "link",
            "a": "doi:10.5555/w.1", "b": "openalex:W9001"}
    rows = [good] + [{"id": f"{other}:{n}", "time": "2026-12-21T10:00:00.000+00:00", "host": "host-b", "kind": kind,
                      **BAD[kind]} for n, kind in enumerate(sorted(BAD), 2)]
    rows.append({**rows[2], "id": f"{other}:20", "sha256": "2" * 64})                 # two ids with no record
    (coll / "index" / f"{other}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    got, bad, _ = lit_collection.read_lines(coll / "index" / f"{other}.jsonl", 0)
    assert [e["id"] for e in got] == [f"{other}:1"] and bad == len(rows) - 1
    import lit_collection_db
    with lit_collection_db.open_db(c) as db:
        assert db.bad_lines() == {other: len(rows) - 1} and len(db.view.events) == 1
