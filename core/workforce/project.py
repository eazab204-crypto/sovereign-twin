"""One project a workforce role works on: a root, a test command, contained writes.

The rules here are the ones that keep a role from wandering:

* every path is resolved inside the root, and a symlink is refused rather than
  followed, because following one is exactly how a write leaves the root;
* the test command is an argv list, never a shell string, and it is the only
  command a role may run - the project says what proves the work, not the role;
* a write is atomic and reports the digest before and after, so a reviewer can
  see what changed without trusting the role's own account of it.
"""
from __future__ import annotations

import difflib
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

#: What a workforce role may write. Source and the notes around it, and never
#: something the operating system would run for it.
CODE_EXTENSIONS: Tuple[str, ...] = (
    ".py", ".md", ".txt", ".json", ".cfg", ".toml", ".ini", ".yml", ".yaml",
)

#: A command is an argv list, and this runner starts a process rather than a
#: shell, so a metacharacter inside one element is just a character in that
#: argument - ``-c "import time;time.sleep(1)"`` is legitimate Python. What is
#: refused is the shape that means the caller wrote a shell line and hoped: a
#: single element with whitespace or a metacharacter in it, which would run as one
#: impossible command name, or an element carrying a substitution or a newline,
#: which has no honest meaning in an argument.
_SHELL_METACHARACTERS: Tuple[str, ...] = ("|", "&", ";", ">", "<")

#: Characters that have no legitimate place in a single argument.
_NEVER_IN_AN_ARGUMENT: Tuple[str, ...] = ("`", "$(", "\n", "\r")

#: A shell as argv[0] would make every other rule here decorative.
_SHELLS: Tuple[str, ...] = ("sh", "bash", "zsh", "dash", "cmd", "cmd.exe", "powershell",
                            "powershell.exe", "pwsh", "pwsh.exe")

#: How much of a file is read to build a diff. A file past this is reported as
#: too large rather than silently diffed in part.
DIFF_CAP = 400_000


class ProjectError(ValueError):
    """The project, or a path inside it, is not something a role may touch."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Project:
    """A root, the command that proves it works, and nothing else."""

    root: Path
    test_command: Tuple[str, ...]

    @classmethod
    def open(cls, root: Any, test_command: Sequence[str]) -> "Project":
        """Take a root and an argv list, and refuse anything that is not one."""
        text = str(root if root is not None else "").strip()
        if not text:
            raise ProjectError("a project needs a root; an empty one would mean the "
                               "working directory, which is never assumed")
        path = Path(text).resolve()
        if not path.is_dir():
            raise ProjectError(f"{path} is not a directory, so there is no project there")
        if isinstance(test_command, (str, bytes)):
            raise ProjectError("a test command is an argv list, not a shell string")
        argv = tuple(str(item) for item in (test_command or ()))
        if not argv:
            raise ProjectError("a project needs a test command: without one, no role can "
                               "show that a change works")
        for item in argv:
            if not item.strip():
                raise ProjectError("the test command holds an empty element")
            for mark in _NEVER_IN_AN_ARGUMENT:
                if mark in item:
                    raise ProjectError(
                        f"the test command holds {item!r}, which has a substitution or a "
                        "newline in it; this runner starts a process, never a shell")
        if len(argv) == 1:
            only = argv[0]
            if any(character.isspace() for character in only) or any(
                    mark in only for mark in _SHELL_METACHARACTERS):
                raise ProjectError(
                    f"the test command is the single string {only!r}, which is a shell "
                    "line; declare it as an argv list, one element per argument")
        if Path(argv[0]).name.lower() in _SHELLS:
            raise ProjectError(
                f"the test command starts {argv[0]!r}, a shell; declare the command itself")
        return cls(root=path, test_command=argv)

    # ----------------------------------------------------------------- paths
    def resolve(self, relative: Any) -> Path:
        """The absolute path for ``relative``, or a refusal.

        Absolute paths and ``..`` are refused before anything on disk is looked
        at. Then every component beneath the root is checked for being a symlink,
        because resolving one is what following it means.
        """
        text = str(relative if relative is not None else "")
        if not text.strip():
            raise ProjectError("an empty path names nothing")
        rel = Path(text)
        # Two checks, because the two platforms disagree about what "absolute"
        # means: Path("/etc/passwd").is_absolute() is False on Windows, where a
        # rooted path with no drive is still a path outside the project, and
        # os.path.isabs says so. Without the second check a Windows run reported
        # that refusal as "resolves outside the root", which is true but is not
        # what happened.
        if rel.is_absolute() or os.path.isabs(text):
            raise ProjectError(f"{text!r} is absolute; a role works inside the project root")
        if ".." in rel.parts:
            raise ProjectError(f"{text!r} climbs out of the project root")
        lexical = self.root
        for part in rel.parts:
            lexical = lexical / part
            if lexical.is_symlink():
                raise ProjectError(f"{text!r} passes through a symlink; refusing to follow it")
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise ProjectError(f"{text!r} resolves to {target}, outside {self.root}")
        return target

    def relative(self, path: Any) -> str:
        """The path as the project names it, so two reports of it compare equal."""
        return Path(path).resolve().relative_to(self.root).as_posix()

    def read_text(self, relative: Any, cap: int = 200_000) -> str:
        """Read a file in the project, and say how much of it was read."""
        target = self.resolve(relative)
        if not target.is_file():
            raise ProjectError(f"{relative!r} is not a file in the project")
        with target.open("rb") as handle:
            chunk = handle.read(int(cap))
        text = chunk.decode("utf-8", errors="replace")
        if len(chunk) >= int(cap):
            text += f"\n[project] read stopped at {int(cap)} bytes"
        return text

    def sha256(self, relative: Any) -> Optional[str]:
        """The digest of a file, or None when it is not there yet."""
        target = self.resolve(relative)
        if not target.is_file():
            return None
        return _digest(target.read_bytes())

    # ---------------------------------------------------------------- writes
    def write_text(self, relative: Any, text: Any, *,
                   max_bytes: int = 400_000) -> Dict[str, Any]:
        """Write one file inside the project and say exactly what changed.

        Atomic: a reader sees the old file or the new one, never half of either.
        The answer carries the digest before and after, the size, whether the file
        is new, and a unified diff - the diff is what a reviewer reads, and it is
        built here so the role cannot describe its own change instead of showing it.
        """
        if not isinstance(text, str):
            raise ProjectError(f"the content is {type(text).__name__}, not text")
        data = text.encode("utf-8")
        if len(data) > int(max_bytes):
            raise ProjectError(
                f"the content is {len(data)} bytes, over the {int(max_bytes)} byte cap")
        target = self.resolve(relative)
        suffix = target.suffix.lower()
        if suffix not in CODE_EXTENSIONS:
            raise ProjectError(
                f"{relative!r} ends with {suffix!r}; a workforce role writes "
                f"{list(CODE_EXTENSIONS)}")
        before_bytes = target.read_bytes() if target.is_file() else None
        before_text = (before_bytes or b"").decode("utf-8", errors="replace")
        if before_bytes is not None and len(before_bytes) > DIFF_CAP:
            raise ProjectError(
                f"{relative!r} is {len(before_bytes)} bytes; too large to diff, so it is "
                "not rewritten by a role")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=".role-write-",
                                            suffix=suffix)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
            os.replace(temporary, target)
        except BaseException:
            if os.path.exists(temporary):
                os.unlink(temporary)
            raise
        return {
            "path": self.relative(target),
            "sha256": _digest(data),
            "before_sha256": _digest(before_bytes) if before_bytes is not None else None,
            "byte_size": len(data),
            "created": before_bytes is None,
            "changed": before_bytes != data,
            "diff": unified_diff(self.relative(target), before_text, text),
        }


def unified_diff(path: str, before: str, after: str, *, context: int = 3) -> str:
    """The change as a reviewer reads it, with the file named on both sides."""
    lines = list(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{path}", tofile=f"b/{path}", n=int(context)))
    return "".join(lines)
