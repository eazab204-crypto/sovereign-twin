"""Which paths the host agent may touch, and why the others are refused.

The rule the brief sets is "the agent must not have unrestricted filesystem
access by default", so this module is the whole of the restriction: an allowlist
of roots, a list of prefixes that are never allowed whatever the configuration
says, a list of names that hold credentials, and one normalisation step that
every path goes through before any of those lists is consulted.

Three things make the difference between a rule and a speed bump:

**Normalisation happens first, once.** A path is expanded, made absolute, and
normalised before it is compared with anything. ``C:\\work\\..\\..\\Windows`` is
compared as ``C:\\Windows``, so a traversal attempt does not have to be spotted
as a traversal - it simply stops matching the allowlist.

**Containment is compared as a path, not as a string.** ``C:\\workspace-evil``
starts with the text ``C:\\workspace``, and a string prefix check would let it
through. The comparison is on the normalised path plus a separator, and on the
case-folded form where the platform is case-insensitive.

**Symlinks are resolved when the path exists, and the resolved path is checked
again.** A link inside the workspace that points at ``C:\\Windows\\System32`` is
inside the workspace by name and outside it by reach. On a platform whose paths
cannot be resolved here (the Windows semantics are being tested on Linux, which
is how the path rules get unit tests without a Windows machine) the link check
is skipped and the receipt says so.

Paths are not the only guard: :mod:`core.host.commands` refuses the verbs that
would rewrite what this module protects, because a command is a way around a
path allowlist if it is allowed to say ``del /s``.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.host.errors import InvalidArgument, ProtectedPath

#: Prefixes that are never writable and never deletable, whatever the config says.
#: A read of these is also refused: the point of a system directory is that the
#: agent has no business in it, and a read is how a write starts.
PROTECTED_NT: Tuple[str, ...] = (
    r"C:\Windows",
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
    r"C:\$Recycle.Bin",
    r"C:\Recovery",
    r"C:\System Volume Information",
    r"C:\Boot",
    r"C:\PerfLogs",
)

#: The same idea on POSIX. The Windows host agent is the target, but the path
#: policy is used by the filesystem engine on every platform the suite runs on,
#: and a Linux CI run should not be able to write to /etc either.
PROTECTED_POSIX: Tuple[str, ...] = (
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/dev",
    "/proc",
    "/sys",
    "/var/lib",
    "/root",
    "/System",
    "/Library",
)

#: File and directory names that hold credentials or configuration secrets.
#: Matched on the final component, case-folded, with globs where a name varies.
SENSITIVE_NAMES: Tuple[str, ...] = (
    ".env",
    ".env.*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "*.kdbx",
    "*.jks",
    "credentials",
    "credentials.json",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "master.key",
    "sam",
    "system",
    "ntds.dit",
    "shadow",
    "passwd",
)

#: Directories that hold the same kind of material, matched as a path component.
SENSITIVE_DIRS: Tuple[str, ...] = (".ssh", ".aws", ".gnupg", ".kube", ".docker", "gcloud")

#: A file name inside a protected *project* directory that the brief calls out.
SENSITIVE_RELATIVE: Tuple[str, ...] = (".git/config", ".git/hooks", ".git/credentials")

#: Characters that cannot appear in a path we accept. NUL and the control range
#: are refused because the OS truncates at them and the check and the write would
#: disagree about which path was meant.
_BAD_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _platform_paths(platform: str) -> Any:
    return ntpath if platform == "nt" else posixpath


@dataclass(frozen=True)
class Resolved:
    """One path after normalisation, with what was decided about it."""

    path: str
    platform: str
    root: Optional[str]
    inside_root: bool
    protected: bool
    sensitive: bool
    symlink_resolved: bool

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "platform": self.platform,
            "root": self.root,
            "inside_root": self.inside_root,
            "protected": self.protected,
            "sensitive": self.sensitive,
            "symlink_resolved": self.symlink_resolved,
        }


@dataclass
class PathPolicy:
    """The allowlist and the denylists, and one method for each decision.

    ``roots`` is the allowlist. A write or a delete must land inside one of them.
    A read must too, unless ``allow_read_outside`` is set, which exists for the
    one legitimate case (reading a file the owner named by full path) and is off
    by default.

    ``platform`` is ``"nt"`` or ``"posix"`` and decides which module normalises
    the path. It is separate from the platform this process runs on so the
    Windows rules can be tested on Linux: that is the only way a path rule for
    his machine gets a unit test in a hosted runner.
    """

    roots: Sequence[str]
    #: Empty means "the platform this process is running on". Testing the Windows
    #: rules on Linux passes "nt" explicitly; the filesystem engine, which has to
    #: touch real files, must use the real one or it normalises to paths that do
    #: not exist here.
    platform: str = ""
    extra_protected: Sequence[str] = ()
    allow_read_outside: bool = False
    allow_network_paths: bool = False
    min_delete_depth: int = 2
    environment: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.platform:
            self.platform = "nt" if os.name == "nt" else "posix"
        if self.platform not in ("nt", "posix"):
            raise InvalidArgument(f"platform has to be 'nt' or 'posix', not {self.platform!r}")
        self._path = _platform_paths(self.platform)
        if not self.roots:
            raise InvalidArgument("a path policy needs at least one workspace root")
        self._roots: List[str] = []
        host_platform = "nt" if os.name == "nt" else "posix"
        for root in self.roots:
            normalised = self.normalize(str(root))
            if not normalised:
                raise InvalidArgument(f"workspace root {root!r} normalises to nothing")
            # A root this process can see is resolved the way the disk spells it.
            # On Windows a temp directory comes back in its 8.3 short form
            # (RUNNER~1) while every path under it resolves to the long one, and a
            # comparison between the two says "outside the workspace" about a file
            # that is plainly inside it.
            if self.platform == host_platform:
                normalised = self.canonical(normalised)
            self._roots.append(normalised)
        protected = list(PROTECTED_NT if self.platform == "nt" else PROTECTED_POSIX)
        for extra in self.extra_protected:
            value = self.normalize(str(extra))
            if value:
                protected.append(value)
        self._protected: List[str] = [self.normalize(item) for item in protected]
        self._casefold = self.platform == "nt"

    # --------------------------------------------------------- normalising
    def normalize(self, value: Any) -> str:
        """Expand, absolutise and normalise one path. Never touches the disk.

        Relative paths are resolved against the first root, so a caller that says
        ``notes.txt`` means the workspace's ``notes.txt`` rather than the process
        working directory's, which is the difference between a file he can find
        and a file nobody can.
        """
        text = "" if value is None else str(value)
        if not text.strip():
            raise InvalidArgument("an empty path is not a path")
        if _BAD_CHARS.search(text):
            raise InvalidArgument("a path cannot contain control characters")
        path = text.strip().strip('"')
        if self.platform == "nt":
            path = ntpath.expandvars(path) if self.environment else path
            if self.environment:
                path = self._expand_percent(path)
            path = path.replace("/", "\\")
            if path.startswith("\\\\") or path.startswith("//"):
                if not self.allow_network_paths:
                    raise ProtectedPath("network (UNC) paths are refused by default")
            # "C:notes.txt" is drive-relative: it means "wherever the shell was".
            if re.match(r"^[A-Za-z]:(?![\\/])", path):
                raise InvalidArgument(
                    "a drive-relative path such as 'C:notes.txt' is ambiguous; "
                    "give an absolute path or one relative to the workspace")
            if not ntpath.isabs(path):
                path = ntpath.join(self._roots[0], path)
            path = ntpath.normpath(path)
        else:
            path = posixpath.expandvars(path) if self.environment else path
            path = posixpath.expanduser(path)
            if path.startswith("//"):
                if not self.allow_network_paths:
                    raise ProtectedPath("network paths are refused by default")
            if not posixpath.isabs(path):
                path = posixpath.join(self._roots[0], path)
            path = posixpath.normpath(path)
        return path

    def _expand_percent(self, path: str) -> str:
        """Expand ``%VAR%`` from the mapping this policy was given, not os.environ.

        Reading the live environment here would make the same request resolve
        differently on two machines, and a path rule that depends on the ambient
        environment is not a rule.
        """
        def replace(match: "re.Match[str]") -> str:
            name = match.group(1).upper()
            for key, value in self.environment.items():
                if key.upper() == name:
                    return str(value)
            return match.group(0)

        return re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", replace, path)

    # ---------------------------------------------------------- comparing
    def _fold(self, value: str) -> str:
        return value.casefold() if self._casefold else value

    def _sep(self) -> str:
        return "\\" if self.platform == "nt" else "/"

    def is_within(self, path: str, root: str) -> bool:
        """True when ``path`` is ``root`` or below it, compared as paths."""
        if not path or not root:
            return False
        sep = self._sep()
        folded_path = self._fold(path)
        folded_root = self._fold(root).rstrip(sep) or sep
        if folded_path == folded_root:
            return True
        return folded_path.startswith(folded_root + sep)

    def _matching_root(self, path: str) -> Optional[str]:
        best: Optional[str] = None
        for root in self._roots:
            if self.is_within(path, root):
                if best is None or len(root) > len(best):
                    best = root
        return best

    def _is_protected(self, path: str) -> bool:
        for prefix in self._protected:
            if self.is_within(path, prefix):
                return True
        return False

    def _is_sensitive(self, path: str) -> bool:
        path_module = self._path
        # ``C:\workspace\.env:$DATA`` is the default stream of ``.env`` on NTFS:
        # writing it writes the file. The stream suffix is not part of the name, so
        # it is stripped before the name is matched - otherwise the one spelling an
        # attacker would try is the one spelling the list does not see.
        checked = path
        if self.platform == "nt" and ":" in checked[2:]:
            # Strip stream suffixes repeatedly: ".env::$DATA" names the default
            # stream of ".env", and ".env:s:$DATA" names a named stream of it.
            # One strip is one spelling short, so the loop runs until the name
            # stops changing.
            while ":" in checked[2:]:
                head, _, tail = checked.rpartition(":")
                if not tail or "\\" in tail or "/" in tail:
                    break
                checked = head
            # "\.env::$DATA" leaves a trailing colon once the suffix is gone; the
            # name is what is left of it.
            checked = checked.rstrip(":")
        name = self._fold(path_module.basename(checked.rstrip(self._sep())))
        if name:
            for pattern in SENSITIVE_NAMES:
                if _glob_match(name, self._fold(pattern)):
                    return True
        # The directory and relative rules read the same stripped path as the name
        # rule: ".git\\config:$DATA" is ".git\\config" with a stream on the end.
        folded = self._fold(checked.replace("\\", "/"))
        for directory in SENSITIVE_DIRS:
            marker = f"/{self._fold(directory)}/"
            if marker in folded + "/":
                return True
        for relative in SENSITIVE_RELATIVE:
            if folded.endswith("/" + self._fold(relative)) or folded.endswith("/" + self._fold(relative) + "/"):
                return True
        return False

    def canonical(self, path: str) -> str:
        r"""The disk's own spelling of a path, whether or not the path exists yet.

        Windows has two names for one directory: ``C:\Users\RUNNER~1`` and
        ``C:\Users\runneradmin``. A file that does not exist yet keeps
        whichever spelling the caller used, so resolving only the root, or only
        the path, compares two spellings of the same folder and reports "outside
        the workspace" about a file that is plainly inside it. The nearest existing
        ancestor is resolved and the rest is rejoined, so both sides are the same.
        """
        if self.platform != ("nt" if os.name == "nt" else "posix"):
            return path
        current = Path(path)
        missing: List[str] = []
        while True:
            try:
                if current.exists() or current == current.parent:
                    break
            except OSError:
                break
            missing.append(current.name)
            current = current.parent
        try:
            base = os.path.realpath(str(current))
        except OSError:
            base = str(current)
        joined = os.path.join(base, *reversed(missing)) if missing else base
        return self._path.normpath(joined)

    def _resolve_links(self, path: str) -> Tuple[str, bool]:
        """Follow symlinks when this platform can, and say whether it did.

        The check only means something when the path is on the filesystem this
        process can see. Testing Windows path rules on Linux is exactly the case
        where it cannot, and pretending otherwise would be a check that always
        passes.
        """
        running_nt = os.name == "nt"
        if (self.platform == "nt") != running_nt:
            return path, False
        try:
            if not os.path.exists(path) and not os.path.islink(path):
                return path, False
            return os.path.realpath(path), True
        except OSError:
            return path, False

    # ---------------------------------------------------------- decisions
    def resolve(self, value: Any) -> Resolved:
        """Normalise, resolve links, and report every fact about one path."""
        path = self.normalize(value)
        resolved, followed = self._resolve_links(path)
        if followed and resolved != path:
            resolved = self.normalize(resolved)
        # One spelling on both sides of the containment comparison.
        resolved = self.canonical(resolved)
        root = self._matching_root(resolved)
        return Resolved(
            path=resolved,
            platform=self.platform,
            root=root,
            inside_root=root is not None,
            protected=self._is_protected(resolved),
            sensitive=self._is_sensitive(resolved),
            symlink_resolved=followed,
        )

    def check_read(self, value: Any) -> Resolved:
        """A read: inside the allowlist unless reading outside is turned on."""
        resolved = self.resolve(value)
        if resolved.protected:
            raise ProtectedPath(
                f"{resolved.path} is inside a protected location and is never read")
        if resolved.sensitive:
            raise ProtectedPath(
                f"{resolved.path} looks like credential or secret material and is not read")
        if not resolved.inside_root and not self.allow_read_outside:
            raise ProtectedPath(
                f"{resolved.path} is outside the workspace; reads are limited to "
                f"{', '.join(self._roots)}")
        return resolved

    def check_write(self, value: Any, *, allow_sensitive: bool = False) -> Resolved:
        """A write, a copy destination, or a mkdir: inside the allowlist."""
        resolved = self.resolve(value)
        if resolved.protected:
            raise ProtectedPath(
                f"{resolved.path} is inside a protected location and is never written")
        if resolved.sensitive and not allow_sensitive:
            raise ProtectedPath(
                f"{resolved.path} looks like credential or secret material; writing it "
                "is refused")
        if not resolved.inside_root:
            raise ProtectedPath(
                f"{resolved.path} is outside the workspace; writes are limited to "
                f"{', '.join(self._roots)}")
        return resolved

    def check_delete(self, value: Any) -> Resolved:
        """A delete: inside the allowlist, below the depth floor, not a root."""
        resolved = self.check_write(value)
        sep = self._sep()
        if resolved.path.rstrip(sep) in [root.rstrip(sep) for root in self._roots]:
            raise ProtectedPath(
                f"{resolved.path} is a workspace root; a root is never deleted")
        depth = len([part for part in resolved.path.rstrip(sep).split(sep) if part])
        floor = max(1, int(self.min_delete_depth))
        if depth < floor:
            raise ProtectedPath(
                f"{resolved.path} is too close to the root of the volume to delete "
                f"(depth {depth}, floor {floor})")
        return resolved

    def as_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "roots": list(self._roots),
            "protected": list(self._protected),
            "sensitive_names": list(SENSITIVE_NAMES),
            "allow_read_outside": bool(self.allow_read_outside),
            "allow_network_paths": bool(self.allow_network_paths),
            "min_delete_depth": self.min_delete_depth,
        }


def system_executable(*parts: str) -> str:
    """The absolute path of a Windows tool that lives under SystemRoot.

    ``notepad.exe`` and ``powershell.exe`` are on every Windows machine and in
    ``%SystemRoot%\\System32``, but they are not necessarily on PATH - the owner's
    machine is one where neither resolves by name. Asking the filesystem instead of the
    environment is the difference between a check that fails for the machine's
    configuration and one that fails for the product.

    Returns the absolute path when the file exists, and the bare name otherwise, so a
    caller that insists on an absolute path still gets a clear "not found" rather than a
    silent launch by name.
    """
    root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ""
    name = os.path.join(*[str(part) for part in parts]) if parts else ""
    if root and name:
        candidate = Path(root) / "System32" / name
        if candidate.is_file():
            return str(candidate)
    return os.path.basename(name) if name else ""


def _glob_match(name: str, pattern: str) -> bool:
    """A tiny case-insensitive glob, so a rule does not need ``fnmatch``'s rules."""
    if pattern == name:
        return True
    if "*" not in pattern and "?" not in pattern:
        return False
    regex = "^" + "".join(
        ".*" if char == "*" else "." if char == "?" else re.escape(char)
        for char in pattern
    ) + "$"
    return re.match(regex, name, re.DOTALL) is not None


def policy_for_settings(settings: Any, *, platform: Optional[str] = None) -> PathPolicy:
    """Build the policy the runtime uses from the settings object.

    The workspace is the allowlist. ``HOST_WORKSPACE_ROOTS`` may add more (a
    project folder he wants the agent to work in), and it may never add one of
    the protected prefixes: the constructor would refuse it at the first write,
    and this function refuses it earlier with a clearer message.
    """
    roots: List[str] = []
    workspace = getattr(settings, "workspace_dir", None)
    if workspace:
        roots.append(str(workspace))
    for extra in getattr(settings, "host_workspace_roots", ()) or ():
        roots.append(str(extra))
    target = platform or ("nt" if os.name == "nt" else "posix")
    policy = PathPolicy(
        roots=roots or [str(Path.cwd())],
        platform=target,
        allow_read_outside=bool(getattr(settings, "host_allow_read_outside", False)),
        allow_network_paths=bool(getattr(settings, "host_allow_network_paths", False)),
        min_delete_depth=int(getattr(settings, "host_min_delete_depth", 2) or 2),
        environment={k: v for k, v in os.environ.items() if isinstance(v, str)},
    )
    for root in policy.as_dict()["roots"]:
        if policy._is_protected(root):  # noqa: SLF001 - the constructor's own check
            raise InvalidArgument(
                f"workspace root {root} is inside a protected location; a workspace "
                "cannot be a system directory")
    return policy
