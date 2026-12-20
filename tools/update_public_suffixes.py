"""Rewrite core/browser/public_suffixes.py from the Public Suffix List.

Run it by hand:  python3 tools/update_public_suffixes.py

Nothing runs this automatically, and nothing should. A check that silently
updates its own ground truth cannot be trusted to disagree with itself, so the
snapshot changes only when a person runs this and reviews the diff of the one file
it writes. It is the only place in the repository that reaches the network for the
list, and it is not imported by the runtime.
"""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

SOURCE = "https://publicsuffix.org/list/public_suffix_list.dat"
TARGET = Path(__file__).resolve().parent.parent / "core" / "browser" / "public_suffixes.py"

TEMPLATE = '''"""An embedded snapshot of the Public Suffix List, and nothing else.

The runtime never fetches this list: a domain check has to answer the same way on
a machine with no network, so the rules ship with the code.

Source: {source}
Version: {version}
Commit: {commit}
Retrieved: {retrieved}
Update: run ``python3 tools/update_public_suffixes.py``, which re-fetches the list
from the URL above and rewrites this file with the new version and commit lines.
Nothing else in the code has to change, and the update is reviewed as a diff of
this file alone. The list changes most weeks; a snapshot older than a quarter is
worth refreshing.
"""
from __future__ import annotations

PUBLIC_SUFFIX_VERSION = "{version}"
PUBLIC_SUFFIX_COMMIT = "{commit}"
PUBLIC_SUFFIX_RETRIEVED = "{retrieved}"
PUBLIC_SUFFIX_SOURCE = "{source}"

#: Every rule, one per line: plain, ``*.`` wildcard and ``!`` exception rules,
#: exactly as the list publishes them.
_RULES = """\\
{rules}
"""

PUBLIC_SUFFIXES = frozenset(_RULES.split())
EXACT_SUFFIXES = frozenset(r for r in PUBLIC_SUFFIXES if not r.startswith(("*", "!")))
WILDCARD_SUFFIXES = frozenset(r[2:] for r in PUBLIC_SUFFIXES if r.startswith("*."))
EXCEPTION_SUFFIXES = frozenset(r[1:] for r in PUBLIC_SUFFIXES if r.startswith("!"))
'''


def parse(text: str) -> tuple:
    """The version, the commit and the rules, from the list's own text."""
    version = commit = ""
    rules = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("// VERSION:"):
            version = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("// COMMIT:"):
            commit = stripped.split(":", 1)[1].strip()
        elif stripped and not stripped.startswith("//"):
            rules.append(stripped)
    return version, commit, rules


def main(argv: list = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv != ["--check"]:
        raise SystemExit(f"unknown argument {argv[0]!r}: this tool takes --check or nothing")
    with urllib.request.urlopen(SOURCE, timeout=30) as response:
        version, commit, rules = parse(response.read().decode("utf-8"))
    if not version or not commit or not rules:
        raise SystemExit("the list came back without a version, a commit or any rules")
    if argv == ["--check"]:
        # Report whether the snapshot is current without writing anything. The
        # honest way to find out is to fetch and compare, and this mode is for a
        # person asking, not for a build step.
        if str(TARGET.parent.parent) not in sys.path:
            sys.path.insert(0, str(TARGET.parent.parent))
        from core.browser import public_suffixes

        same = (version, commit) == (public_suffixes.PUBLIC_SUFFIX_VERSION,
                                     public_suffixes.PUBLIC_SUFFIX_COMMIT)
        print(("the snapshot is current" if same else
               f"the snapshot is {public_suffixes.PUBLIC_SUFFIX_VERSION} and the list is "
               f"{version}: run this without --check to update it"))
        return 0 if same else 1
    import datetime

    TARGET.write_text(TEMPLATE.format(
        source=SOURCE, version=version, commit=commit,
        retrieved=datetime.date.today().isoformat(), rules="\n".join(rules)),
        encoding="utf-8")
    print(f"wrote {TARGET} with {len(rules)} rules, version {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
