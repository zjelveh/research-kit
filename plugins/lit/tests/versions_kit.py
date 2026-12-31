"""For the tests of versions of one paper (collection spec §3.6, lit 0.7.4): files with their text made by hand
(collection_kit.put_text: no poppler), identification's own files, the user's list, and answers written as an agent
writes them. Every title, name, DOI and path here is invented."""
import csv
import io
import json

import lit_collection
import lit_collection_db
import lit_paths
import lit_store
from collection_kit import A, put_text
from lit_fake import FILLER

TITLE = "Widget Taxes and Town Budgets in Hill Counties"
SOURCES = {"project": A, "path": "notes/lit/sources/draft.pdf", "sources": True}


def folder():
    return lit_paths.state_dir() / "collection"


def state(name) -> list:
    return lit_store.read_jsonl(folder() / name)


def page(title=TITLE, author="Kim Quiller", year=2019, *more, head=()) -> str:
    """A page 1: `head` lines, the title, the author, a venue line with the year, `more`, then filler."""
    return "\n".join([*head, title, author, f"Town Studies {year}", *more, *FILLER]) + "\n"


def put(coll, name, first=None, rest=("\n".join(FILLER),), **source) -> str:
    """A file of the collection, with page 1 and more pages of text; its SHA-256."""
    return put_text(coll, f"invented file {name}".encode(), [first or page(), *rest], **source)


def where(sha, path=None, project=A, sources=False) -> dict:
    return {"project": project, "path": path or f"notes/lit/pdfs/{sha[:12]}.pdf", "sources": sources}


def answers(*objs, bid="I0001"):
    path = folder() / "answers" / f"{bid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for obj in objs:
            fh.write(json.dumps(obj) + "\n")
    return path


def verdicts() -> dict:
    return {x["sha256"]: x["verdict"] for x in state("said.jsonl")}


def view():
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        return db.view


def me() -> str:
    return lit_collection.open_collection().computer()


def list_path():
    return lit_collection.open_collection().review / f"{me()}.csv"


def review_rows() -> dict:
    path = list_path()
    return {r["sha256"]: r for r in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))}


def fill_list(answers_: dict) -> None:
    """The list written back with these answers filled in (sha256 -> answer), as Excel saves it."""
    rows = list(csv.DictReader(io.StringIO(list_path().read_text(encoding="utf-8-sig"))))
    for r in rows:
        r["answer"] = answers_.get(r["sha256"], r["answer"])
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    list_path().write_bytes(buf.getvalue().encode("utf-8-sig"))


def rec(sid, title=TITLE, author="Kim Quiller", year=2019, doi=None, source="openalex", **more) -> dict:
    fields = {"title": title, "authors": [author] if isinstance(author, str) else list(author), "year": year, **more}
    if source == "openalex":
        fields["openalex"] = sid
    if doi:
        fields["doi"] = doi
    return {"source": source, "source_id": sid, "fields": fields}


def cand(cid, *records, why=("a title search",)) -> dict:
    return {"cid": cid, "records": list(records), "from": list(why)}
