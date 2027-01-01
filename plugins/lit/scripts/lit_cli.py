#!/usr/bin/env python3
"""lit's commands (lit spec §3, §4): `lit <command> [args]`, and main(argv) in-process.

Exit 0 done; 2 usage, configuration or an error (a crash too: one line, never a traceback); 75 an OpenAlex deferral
(wins over 76); 76 another service's deferral; 77 busy; 143 stopped by SIGTERM, when run as a script. `lookup` keeps
check_bib's 0, 1 and 2, so a crash there is 2 (the lookup failed), never 1 (a cited entry is wrong). A command that
opens a run logs its start and end in the run's commands.jsonl, with the code main() returns (lit usage spec §8)."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))      # lit's modules are imported inside main's guard

USAGE = """usage: lit <command> [args]
  setup                           write the settings template once; point the fixed path at this plugin
  lookup                          the kit's reference lookup: one JSON object on stdin (check_bib --lookup)
  init <run>                      create a run folder with its templates
  merge <run>                     group records into papers
  link <run> [--distinct] W1 W2   merge two papers, or mark them as different
  search <run> [strand ...]       run index strands (every one when none is named)
  resume <run>                    run the queued calls that are due
  verify <run>                    resolve and judge known.csv's papers
  ingest <run> <file>             record an agent file: a web strand's (citations) or find-<n>.jsonl (links)
  abstracts <run>                 fill missing abstracts: OpenAlex, PubMed, Crossref, S2
  fetch <run>                     download and check free copies of the selected papers (selected.txt's, and those
                                  that the screening forwards)
  inbox <run> [folder] [--apply] [--as <file.pdf>=W0012 ...]
                                  match the PDFs a person downloaded to the selected papers; file them with --apply
  confirm <run> W0012 yes|no      settle a file waiting for a person (a check or a scan); no also takes out a file
                                  that turned out to be another document
  path <run> W0012 ... [--all]    where each paper's PDF and its text can be opened here, in the run or in lit's
                                  collection, or why not; --all adds every file the paper has had
  screen <run> <action>           screen the papers by the rules in criteria.md, on title and abstract, then full text:
    init                          write criteria.md's template
    batch --stage abstract|fulltext [--pilot | --again stale|second-pass|checks] [--count] [--all]
                                  write the next batch for agents, or --all of them; --count only counts
    ingest <file>...              record agents' answers
    close B0001                   close a batch whose agent died
    review                        write review.csv: everything that waits for the user
    apply                         record the decisions the user filled in there
    decide include|unsure|exclude|review|wrong-document W0012 ... --stage abstract|fulltext [--code C] [--note T]
                                  record a decision the user gave in chat; unsure is for title and abstract,
                                  wrong-document for full text
  collection <action>             lit's collection: one store of the papers across projects (the collection setting)
    project <path>... [--project NAME]
                                  the project each path belongs to, and whether it is declared in
    add <path>... [--project NAME] [--skip-list FILE]
                                  store PDFs and Word files, with their text
    sync <run>... [--project NAME]
                                  write what a run holds that the collection lacks; the run is left as it is
    identify                      find candidates, settle what the automatic test can, search the agents' readings,
                                  get the other version's text for a comparison, and join two files of one paper
    resume                        run the queued calls that are due
    batch [--count] [--all] | --reopen <id> | --retry-none
                                  write the next batch of files for an agent to identify, or to compare with another
                                  version; --reopen gives up a batch whose agent stopped; --retry-none sends back to
                                  agents, once, the files they answered none under the first brief
    ingest <file>... | --again    record agents' answers; --again judges again the answers refused before
    review                        write this computer's list for the user
    apply                         record the answers the user filled in there
    claim <sha256> | --from <computer>
                                  take over files whose owner no longer runs
    link [--distinct] <a> <b>     two identifiers are one paper, or are not
    exclude <identifier|sha256> --why <text>
                                  take a paper or a file out of every search
    find <words> [--year Y[-Y]] [--author NAME] [--project NAME] [--limit N] [--json]
    text <words> [--paper ID] [--limit N] [--json]
    show <identifier|sha256> [--json]
    path [--stdin] <sha256>... --project-dir DIR [--json]
                                  where files are, by SHA-256, and whether that project uses the collection
    put --stdin --project-dir DIR [--json]
                                  store files of a project's library, each under its name there: one JSON object per
                                  line, with sha256, name and path
    extract <sha256>...           make the text of stored files that have none
    collect <run>... [--delete [--yes]]
                                  add what a run's pdfs/ has and the collection lacks; --delete counts the PDFs that
                                  can go from pdfs/, and --yes deletes them
    restore <run>... | --stdin --project-dir DIR [--json]
                                  copy a run's PDFs back out of the collection, never over a file; or the files that
                                  standard input names, one JSON object per line with sha256 and name
    status                        files, papers, identification, what waits, and each computer's last event
  status <run>                    rebuild status.md, recall.md and needs_download.md; print the OpenAlex budget
  usage [--all|--project DIR] [--since DATE] [--skill PFX ...] [--runs] | --run <run>
                                  time and tokens per skill run, from Claude Code's session files"""


def cmd_setup(args: list[str]) -> int:
    import lit_paths
    argparse.ArgumentParser(prog="lit setup").parse_args(args)
    return lit_paths.setup()


def cmd_lookup(args: list[str]) -> int:
    import lit_lookup
    return lit_lookup.cmd_lookup(args)


def _parse(name: str, args: list[str], *more) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog=f"lit {name}")
    ap.add_argument("run", type=Path)
    for flags, kw in more:
        ap.add_argument(*flags, **kw)
    return ap.parse_args(args)


def run_on(run: Path, name: str, work, *, network: bool = True) -> int:
    """Run `work(store, client)` holding the run's lock; print the deferrals; return the exit code."""
    import lit_store
    with lit_store.Store.open(run, name) as store:
        client = None
        if network:
            import lit_http
            import lit_paths
            client = lit_http.Client(store, lit_paths.settings())
        work(store, client)
    for line in store.deferral_lines():
        print(line)
    return store.exit_code()


def cmd_init(args: list[str]) -> int:
    import lit_paths
    import lit_plan
    a = _parse("init", args)
    lit_plan.init_run(a.run)
    code = run_on(a.run, "init", lambda store, client: None, network=False)
    print(f"lit: run folder ready at {a.run}; write plan.md and known.csv, and get the plan approved")
    if lit_paths.temporary(a.run):
        print(f"lit: warning: {a.run} is in a temporary folder: the run and its PDFs can be erased at a restart or a "
              "cleanup; make it in the project instead (notes/lit/searches/)", file=sys.stderr)
    return code


def cmd_merge(args: list[str]) -> int:
    import lit_merge
    import lit_retrieval
    a = _parse("merge", args)

    def merge(store, client):
        lit_retrieval.recover(store)              # what a link or a filing that stopped left, before merge reads
        lit_merge.report(lit_merge.merge(store))
    return run_on(a.run, "merge", merge, network=False)


def cmd_link(args: list[str]) -> int:
    import lit_merge
    import lit_retrieval
    a = _parse("link", args, (["--distinct"], {"action": "store_true"}), (["a"], {}), (["b"], {}))

    def link(store, client):
        lit_retrieval.recover(store)
        lit_merge.link(store, a.a, a.b, a.distinct)
    return run_on(a.run, "link", link, network=False)


def _plan(store):
    import lit_plan
    return lit_plan.read_plan(store.run / "plan.md")


def cmd_search(args: list[str]) -> int:
    import lit_search
    a = _parse("search", args, (["strands"], {"nargs": "*", "metavar": "strand"}))
    return run_on(a.run, "search", lambda store, client: lit_search.search(store, client, _plan(store), a.strands))


def cmd_resume(args: list[str]) -> int:
    import lit_search
    a = _parse("resume", args)
    return run_on(a.run, "resume", lambda store, client: lit_search.resume(store, client, _plan(store)))


def cmd_verify(args: list[str]) -> int:
    import lit_verify
    a = _parse("verify", args)
    return run_on(a.run, "verify", lambda store, client: lit_verify.verify(store, client, _plan(store)))


def cmd_ingest(args: list[str]) -> int:
    import lit_ingest
    a = _parse("ingest", args, (["file"], {"type": Path}))
    return run_on(a.run, "ingest", lambda store, client: lit_ingest.ingest(store, client, _plan(store), a.file))


def cmd_abstracts(args: list[str]) -> int:
    import lit_abstracts
    a = _parse("abstracts", args)
    return run_on(a.run, "abstracts", lambda store, client: lit_abstracts.abstracts(store, client))


def cmd_fetch(args: list[str]) -> int:
    import lit_fetch
    a = _parse("fetch", args)
    return run_on(a.run, "fetch", lambda store, client: lit_fetch.fetch(store, client))


def cmd_inbox(args: list[str]) -> int:
    import lit_inbox
    a = _parse("inbox", args, (["folder"], {"nargs": "?", "type": Path}), (["--apply"], {"action": "store_true"}),
               (["--as"], {"dest": "pairs", "action": "append", "default": [], "metavar": "<file.pdf>=W0012"}))
    return run_on(a.run, "inbox", lambda store, client: lit_inbox.inbox(store, a.folder, a.apply, a.pairs),
                  network=False)


def cmd_confirm(args: list[str]) -> int:
    import lit_inbox
    a = _parse("confirm", args, (["paper"], {}), (["answer"], {"choices": ("yes", "no")}))
    return run_on(a.run, "confirm", lambda store, client: lit_inbox.confirm(store, a.paper, a.answer),
                  network=False)


def cmd_path(args: list[str]) -> int:
    """`lit path` (collection wiring spec §3.7): it reads a run without its lock, and logs nothing."""
    import lit_runfiles
    a = _parse("path", args, (["papers"], {"nargs": "+", "metavar": "W0012"}),
               (["--all"], {"action": "store_true", "help": "every file that the paper has had, and where each is"}))
    return lit_runfiles.path(a.run, a.papers, a.all)


def cmd_screen(args: list[str]) -> int:
    """`lit screen <run> <action>` (screening spec §2). No action makes a network call."""
    import lit_screen
    ap = argparse.ArgumentParser(prog="lit screen")
    ap.add_argument("run", type=Path)
    actions = ap.add_subparsers(dest="action", required=True, metavar="action")
    actions.add_parser("init", help="write criteria.md's template")
    batch = actions.add_parser("batch", help="write the next batch files for agents")
    batch.add_argument("--stage", required=True, choices=("abstract", "fulltext"))
    which = batch.add_mutually_exclusive_group()
    which.add_argument("--pilot", action="store_true")
    which.add_argument("--again", choices=("stale", "second-pass", "checks"))
    batch.add_argument("--count", action="store_true", help="write nothing: print the papers and the agents it takes")
    batch.add_argument("--all", action="store_true", help="write every batch the papers need")
    actions.add_parser("ingest", help="record agents' files").add_argument("files", nargs="+", type=Path)
    actions.add_parser("close", help="close a batch whose agent died").add_argument("batch")
    actions.add_parser("review", help="write review.csv: everything that waits for the user")
    actions.add_parser("apply", help="record the decisions the user filled in")
    decide = actions.add_parser("decide", help="record a decision the user gave in chat")
    decide.add_argument("decision", choices=tuple(dict.fromkeys(
        word for words in lit_screen.CHOICES.values() for word in words)))
    decide.add_argument("papers", nargs="+", metavar="W0012")
    decide.add_argument("--stage", required=True, choices=("abstract", "fulltext"))
    decide.add_argument("--code", default="")
    decide.add_argument("--note", default="")
    a = ap.parse_args(args)
    work = {"init": lambda store, client: lit_screen.init(store),
            "batch": lambda store, client: lit_screen.batch(store, a.stage, a.pilot, a.again, count=a.count,
                                                            everything=a.all),
            "ingest": lambda store, client: lit_screen.ingest(store, a.files),
            "close": lambda store, client: lit_screen.close(store, a.batch),
            "review": lambda store, client: lit_screen.review(store),
            "apply": lambda store, client: lit_screen.apply(store),
            "decide": lambda store, client: lit_screen.decide(store, a.decision, a.papers, a.stage, a.code,
                                                              a.note)}[a.action]
    return run_on(a.run, "screen", work, network=False)


def cmd_collection(args: list[str]) -> int:
    """`lit collection <action>` (collection spec §3, §4): it opens no run, but for `collect --delete --yes` and
    `restore` (collection wiring spec §5)."""
    import lit_collection_cli
    return lit_collection_cli.main(args)


def cmd_status(args: list[str]) -> int:
    import lit_views
    a = _parse("status", args)
    code = run_on(a.run, "status", lambda store, client: lit_views.print_status(store), network=False)
    print(f"lit: status.md, recall.md and needs_download.md rebuilt in {a.run}")
    return code


def cmd_usage(args: list[str]) -> int:
    """`lit usage` (lit usage spec §5): opens no run and takes no lock, so it doesn't go through run_on."""
    import lit_usage
    from lit_paths import LitError
    ap = argparse.ArgumentParser(prog="lit usage")
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true")
    scope.add_argument("--project", type=Path, metavar="DIR")
    ap.add_argument("--since", metavar="YYYY-MM-DD")
    ap.add_argument("--skill", nargs="+", action="extend", default=[], metavar="PREFIX")
    ap.add_argument("--runs", action="store_true")
    ap.add_argument("--run", type=Path, metavar="RUN")
    a = ap.parse_args(args)
    if a.run is not None and (a.all or a.project is not None or a.skill or a.runs):
        raise LitError("usage: --run can't be combined with --all, --project, --skill or --runs")
    since = lit_usage.parse_since(a.since)
    if a.run is not None:
        return lit_usage.run_report(a.run, since)
    return lit_usage.report(a.all, a.project, since, a.skill, a.runs)


COMMANDS = {"setup": cmd_setup, "lookup": cmd_lookup, "init": cmd_init, "merge": cmd_merge, "link": cmd_link,
            "search": cmd_search, "resume": cmd_resume, "verify": cmd_verify,
            "ingest": cmd_ingest, "abstracts": cmd_abstracts, "fetch": cmd_fetch, "inbox": cmd_inbox,
            "confirm": cmd_confirm, "path": cmd_path, "screen": cmd_screen, "collection": cmd_collection,
            "status": cmd_status, "usage": cmd_usage}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    name, args = argv[0], argv[1:]
    if name in ("help", "-h", "--help"):
        print(USAGE)
        return 0
    if name not in COMMANDS:
        print(f"lit: unknown command {name}\n{USAGE}", file=sys.stderr)
        return 2
    try:
        from lit_paths import LitError           # here, not at load: a broken install is a crash like any other
        try:
            return COMMANDS[name](args)
        except SystemExit as e:                  # argparse's usage errors, and SIGTERM (_install_term)
            import lit_store
            return lit_store.exit_code_for(e, None)
        except LitError as e:
            print(f"lit: {e}", file=sys.stderr)
            return e.exit_code
        except OSError as e:                     # an unwritable run, state or cache folder: one line, exit 2
            print(f"lit: {e}", file=sys.stderr)
            return 2
    except Exception as e:  # noqa: BLE001 - a crash (a broken install, a bug): one line naming it, exit 2
        what = crash_text(e)
        print(f"check_bib: ERROR: the lookup failed: {what}" if name == "lookup" else f"lit: crashed: {what}",
              file=sys.stderr)
        return 2


def crash_text(e: Exception) -> str:
    """The exception's type and message, scrubbed of the keys and the contact email. When lit_paths or the settings
    can't be read, the keys alone are replaced (an email that couldn't be read can't be in the message)."""
    text = f"{type(e).__name__}: {e}"
    try:
        import lit_paths
        return lit_paths.scrub(text)
    except Exception:  # noqa: BLE001
        for key in sorted((s for s in (os.environ.get("OPENALEX_API_KEY"), os.environ.get("S2_API_KEY"))
                           if s and len(s) >= 4), key=len, reverse=True):
            text = text.replace(key, "[removed]")
        return text


def _install_term() -> None:
    """SIGTERM (a Bash timeout, a kill) becomes SystemExit(143), so Store.open's end line is written."""
    import signal

    def _term(signum, frame):
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, _term)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    _install_term()
    raise SystemExit(main())
