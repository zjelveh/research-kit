#!/usr/bin/env python3
"""Point the stable path at this plugin (shareable-kit spec §3), unless this plugin is in a git worktree and the path
already leads to a working copy; `kit setup` runs it. With --incomplete (setup could not install a package) it reports
the stable path without calling the environment ready. Exit 0 ok, 2 error."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import PLUGIN_ROOT, KitError, data_dir, in_linked_worktree, link_stable  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    state = "" if args == ["--incomplete"] else "environment ready; "
    try:
        kept = link_stable(PLUGIN_ROOT)
    except (KitError, OSError) as e:
        print(f"kit setup: ERROR: {e}", file=sys.stderr)
        return 2
    link = data_dir() / "plugin"
    if kept is None:
        print(f"research-kit: {state or 'stable path '}{link} -> {PLUGIN_ROOT}")
        if in_linked_worktree(PLUGIN_ROOT):
            print("research-kit: this plugin is in a git worktree; before removing the worktree, point the stable path "
                  "at another copy with that copy's `bin/kit setup`")
    else:
        print(f"research-kit: {state}stable path {link} left at {kept}; this plugin ({PLUGIN_ROOT}) is in "
              "a git worktree, so commands through the stable path run that copy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
