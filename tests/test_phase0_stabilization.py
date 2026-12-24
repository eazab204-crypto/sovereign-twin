"""Phase 0: the foundation is reproducible, consistent, and does not drift.

These tests are the guard rails for the stabilization work: the dependencies the
code imports are the dependencies that get installed, the environment example
says what the code actually defaults to, and the credential vault refuses what
it must refuse. Each one failed before its fix, or pins a rule that was broken
once already.
"""

from __future__ import annotations

import ast
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Dict, Set

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

#: Distribution name -> the module it installs. A dependency can be called one
#: thing on PyPI and another in an import line, and the whole point of this test
#: is to compare the two without a guess.
DISTRIBUTION_MODULES: Dict[str, str] = {
    "httpx": "httpx",
    "pydantic": "pydantic",
    "python-dotenv": "dotenv",
    "python-docx": "docx",
    "openpyxl": "openpyxl",
    "python-pptx": "pptx",
    "reportlab": "reportlab",
    "pypdf": "pypdf",
    "beautifulsoup4": "bs4",
    "pillow": "PIL",
    "arabic-reshaper": "arabic_reshaper",
    "python-bidi": "bidi",
    "cryptography": "cryptography",
    "google-re2": "re2",
}

#: Imported only inside a function or a subprocess, or only in a place that
#: ships separately: the worker image, Blender's own interpreter, or an optional
#: extra the code already explains in a comment.
LAZY_OR_OPTIONAL = {"playwright", "bpy", "torch", "diffusers", "fastapi", "uvicorn",
                    "imageio", "requests",
                    # Phase 4 imaging: imported inside the function that needs them, and the
                    # code raises a named error rather than guessing when they are absent.
                    # They are for real DICOM and NIfTI data, which CI does not carry.
                    "nibabel", "pydicom", "skimage",
                    # Phase 4 atlas segmentation: registered at run time only, and
                    # the module names the missing package instead of substituting a
                    # threshold for the method it was asked for.
                    "SimpleITK",
                    # Phase 1: the host agent's UI Automation reader. Windows only,
                    # imported inside the function, and the Win32 control tree is
                    # what answers when it is absent.
                    "comtypes"}

LOCAL_PACKAGES = {"core", "config", "tools", "integrations", "main", "scripts", "tests"}

SHIPPED_ROOTS = ("core", "tools", "config", "integrations", "main.py")


#: A module can say, in its own first lines, that it is not a host module: it runs inside
#: another process, where that process's packages exist. The marker has to carry a reason,
#: and a test below refuses one that does not, so this cannot become a quiet escape hatch.
HOST_IMPORT_MARKER = "host-import:"


def _marker_reason(path: Path) -> str:
    """The reason a module gave for not being a host module, or an empty string."""
    import re as _re
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:2000]
    except OSError:
        return ""
    pattern = _re.compile(r"^\s*(?:#\s*)?" + HOST_IMPORT_MARKER + r"\s*(.*)$")
    for line in head.splitlines()[:40]:
        match = pattern.match(line)
        if match:
            return match.group(1).strip()
    return ""


def _declared_not_a_host_module(path: Path) -> bool:
    return bool(_marker_reason(path))


def _shipped_files():
    for root in SHIPPED_ROOTS:
        path = PROJECT_ROOT / root
        candidates = [path] if path.is_file() else list(path.rglob("*.py"))
        for candidate in candidates:
            if _declared_not_a_host_module(candidate):
                continue
            yield candidate


def _imported_modules() -> Set[str]:
    found: Set[str] = set()
    stdlib = set(sys.stdlib_module_names)
    for path in _shipped_files():
        if "__pycache__" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if top and top not in stdlib and top not in LOCAL_PACKAGES:
                    found.add(top)
    return found


def _declared_modules() -> Set[str]:
    declared: Set[str] = set()
    text = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        name = re.split(r"[<>=!~\[]", line, 1)[0].strip().lower()
        declared.add(DISTRIBUTION_MODULES.get(name, name))
    return declared


class TestDependenciesAreReproducible(unittest.TestCase):
    def test_cryptography_is_declared(self):
        """P0.1: core/vault.py imports it at module level, so it is not an extra."""
        self.assertIn("cryptography", _declared_modules(),
                      "the vault imports cryptography and requirements.txt does not install it")

    def test_every_third_party_import_is_declared(self):
        missing = sorted(_imported_modules() - _declared_modules() - LAZY_OR_OPTIONAL)
        self.assertEqual(missing, [],
                         "these modules are imported by the shipped code and never installed")

    def test_the_optional_ones_are_documented(self):
        """A dependency the code may skip is still named where a reader will look."""
        text = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("playwright", text, "the browser extra is not mentioned at all")


class TestConfigurationIsConsistent(unittest.TestCase):
    """P0.2: the example file and the code say the same thing."""

    def setUp(self) -> None:
        self.example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        self.settings_source = (PROJECT_ROOT / "config" / "settings.py").read_text(encoding="utf-8")

    def _example_value(self, name: str) -> str:
        match = re.search(rf"^{name}=(.*)$", self.example, re.M)
        self.assertIsNotNone(match, f".env.example does not mention {name}")
        return match.group(1).strip()

    def test_the_model_defaults_match_the_code(self):
        from config.settings import Settings

        settings = Settings(env_file=None)
        for env_name, attribute in [
            ("GEMINI_MODEL", "gemini_model"),
            ("GEMINI_LIGHT_MODEL", "gemini_light_model"),
            ("GEMINI_DEEP_MODEL", "gemini_deep_model"),
            ("GROQ_MODEL", "groq_model"),
            ("OPENROUTER_MODEL", "openrouter_model"),
            ("PRIMARY_PROVIDER", "primary_provider"),
        ]:
            self.assertEqual(self._example_value(env_name), getattr(settings, attribute),
                             f".env.example and settings.py disagree about {env_name}")

    def test_every_variable_the_code_reads_is_in_the_example(self):
        read = set(re.findall(r'_env_(?:str|int|float|bool)\(\s*"([A-Z0-9_]+)"', self.settings_source))
        read |= set(re.findall(r'"(VAULT_MASTER_KEY)"', self.settings_source))
        documented = set(re.findall(r"^([A-Z0-9_]+)=", self.example, re.M))
        missing = sorted(read - documented)
        self.assertEqual(missing, [], "the code reads these and .env.example never names them")

    def test_a_provider_choice_the_code_does_not_know_is_refused(self):
        from config.settings import Settings

        settings = Settings(env_file=None, primary_provider="not-a-provider")
        with self.assertRaises(ValueError) as caught:
            settings.provider_chain()
        self.assertIn("PRIMARY_PROVIDER", str(caught.exception))


class TestTheVaultRefusesWhatItMust(unittest.TestCase):
    """P0.4: the credential vault, tested for the failure it exists to prevent."""

    def setUp(self) -> None:
        from core.vault import EncryptedCredentialVault

        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "credentials.vault"
        self.vault = EncryptedCredentialVault(self.path, master_key="a-test-key", iterations=1000)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a_secret_round_trips(self):
        from core.approval import AllowAllGate

        self.vault.put("github", "not-a-real-token")
        self.assertEqual(self.vault.get("github", gate=AllowAllGate()), "not-a-real-token")

    def test_a_read_without_an_approval_is_refused(self):
        """The safe default: no gate approval, no secret, even for a name that exists."""
        from core.approval import ApprovalDenied, DenyAllGate

        self.vault.put("github", "not-a-real-token")
        with self.assertRaises(ApprovalDenied):
            self.vault.get("github", gate=DenyAllGate())

    def test_a_wrong_key_never_returns_plaintext(self):
        from core.vault import EncryptedCredentialVault

        from core.approval import AllowAllGate

        self.vault.put("github", "not-a-real-token")
        other = EncryptedCredentialVault(self.path, master_key="the-wrong-key", iterations=1000)
        with self.assertRaises(Exception) as caught:
            other.get("github", gate=AllowAllGate())
        self.assertNotIn("not-a-real-token", str(caught.exception))

    def test_the_file_on_disk_is_not_plaintext(self):
        self.vault.put("github", "not-a-real-token")
        raw = self.path.read_bytes()
        self.assertNotIn(b"not-a-real-token", raw, "the vault wrote the secret in the clear")

    def test_a_tampered_file_is_refused(self):
        from core.vault import EncryptedCredentialVault

        self.vault.put("github", "not-a-real-token")
        from core.approval import AllowAllGate

        raw = bytearray(self.path.read_bytes())
        raw[-1] ^= 0xFF
        self.path.write_bytes(bytes(raw))
        from core.vault import VaultCorrupt

        reopened = EncryptedCredentialVault(self.path, master_key="a-test-key", iterations=1000)
        with self.assertRaises(VaultCorrupt):
            reopened.get("github", gate=AllowAllGate())


class TestTheNotAHostModuleMarker(unittest.TestCase):
    """The marker exists so a module that runs inside another process is not judged as one.

    It is one line of text in the module itself, so it is visible where the claim is made,
    and it has to say why.
    """

    def test_every_marker_carries_a_reason(self):
        marked = []
        for path in (PROJECT_ROOT / "core").rglob("*.py"):
            reason = _marker_reason(path)
            if not reason:
                continue
            marked.append(str(path.relative_to(PROJECT_ROOT)))
            self.assertGreater(len(reason), 20, f"{path} uses the marker with no reason")
        self.assertTrue(marked, "the marker is in use, so this test is not vacuous")

    def test_the_blender_script_is_the_one_marked(self):
        self.assertTrue(_declared_not_a_host_module(
            PROJECT_ROOT / "core" / "blender" / "inblender.py"),
            "inblender.py runs inside Blender and must say so")


class TestEveryModuleImports(unittest.TestCase):
    """P0.3: nothing in the shipped code fails at import time."""

    def test_every_shipped_module_imports(self):
        import importlib

        failures = []
        for path in _shipped_files():
            if "__pycache__" in path.parts:
                continue
            relative = path.relative_to(PROJECT_ROOT).with_suffix("")
            module = ".".join(relative.parts)
            if module.endswith(".__init__"):
                module = module[: -len(".__init__")]
            try:
                importlib.import_module(module)
            except SystemExit:
                # A command-line script that refuses to be imported without its
                # arguments. It is not a startup blocker; it is a script.
                source = path.read_text(encoding="utf-8", errors="ignore")
                self.assertIn('__main__', source,
                              f"{module} exits on import and is not a script")
            except Exception as exc:  # noqa: BLE001 - the point is to collect them all
                failures.append(f"{module}: {type(exc).__name__}: {exc}")
        self.assertEqual(failures, [], "these modules do not import")

    def test_the_entry_point_starts(self):
        import subprocess

        run = subprocess.run([sys.executable, "main.py", "--check"],
                             cwd=str(PROJECT_ROOT), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr[-800:])
        self.assertNotIn("Traceback", run.stdout + run.stderr)


class TestTheSandboxIsHonestAboutItsLimits(unittest.TestCase):
    """P1.1: on a platform without setrlimit it says so instead of implying a cap."""

    def _tool(self):
        from config.settings import Settings
        from tools.code_sandbox import CodeSandboxTool

        Settings(env_file=None)  # the settings must build without a .env present
        return CodeSandboxTool(Path(tempfile.mkdtemp()) / "sandbox")

    def test_the_limits_are_reported_when_the_platform_has_them(self):
        tool = self._tool()
        limits = tool.limits()
        self.assertIn("enforced", limits)
        self.assertEqual(limits["enforced"], sys.platform != "win32")

    def test_without_resource_it_says_timeout_only(self):
        import tools.code_sandbox as sandbox_module

        tool = self._tool()
        original = sandbox_module.resource
        sandbox_module.resource = None
        try:
            self.assertFalse(tool.limits_enforced)
            self.assertIsNone(tool._limit_child())
            limits = tool.limits()
            self.assertFalse(limits["enforced"])
            self.assertIn("timeout", str(limits).lower())
        finally:
            sandbox_module.resource = original

    def test_a_run_still_works_without_resource(self):
        import asyncio
        import tools.code_sandbox as sandbox_module

        tool = self._tool()
        original = sandbox_module.resource
        sandbox_module.resource = None
        try:
            result = asyncio.run(tool.execute(code="print('still runs')", timeout=20))
        finally:
            sandbox_module.resource = original
        self.assertTrue(result["ok"], result)
        self.assertIn("still runs", result["stdout"])


class TestBlenderIsNotCalledSandboxed(unittest.TestCase):
    """P1.3: ast.parse is syntax analysis. A bpy script runs as the host user."""

    def _settings(self, **kwargs):
        from config.settings import Settings

        base = {"env_file": None, "data_dir": Path(tempfile.mkdtemp()) / "data",
                "blender_path": sys.executable}
        base.update(kwargs)
        return Settings(**base)

    def test_the_run_reports_no_isolation(self):
        import asyncio
        from tools.game_3d_studio import Game3DStudioTool

        tool = Game3DStudioTool(self._settings())
        result = asyncio.run(tool.safe_execute({
            "action": "run_blender_script", "filename": "t.py",
            "code": "print('hello from bpy')\n", "timeout": 20}))
        self.assertEqual(result.get("isolation", "")[:4], "none",
                         "a bpy run claimed an isolation it does not have")

    def test_the_switch_refuses_to_execute(self):
        import asyncio
        from tools.game_3d_studio import Game3DStudioTool

        tool = Game3DStudioTool(self._settings(blender_allow_unsandboxed_scripts=False))
        result = asyncio.run(tool.safe_execute({
            "action": "run_blender_script", "filename": "t.py",
            "code": "print('hello from bpy')\n", "timeout": 20}))
        self.assertFalse(result.get("executed"))
        self.assertIn("BLENDER_ALLOW_UNSANDBOXED_SCRIPTS", result.get("note", ""))


class TestDockerFallbackIsObservable(unittest.TestCase):
    """P1.2: a downgraded boundary is named, never silent."""

    def test_an_unreachable_daemon_is_reported_as_a_fallback(self):
        import asyncio
        from config.settings import Settings
        from tools.docker_sandbox import DockerSandboxTool

        settings = Settings(env_file=None, sandbox_backend="docker",
                            data_dir=Path(tempfile.mkdtemp()) / "data",
                            docker_path="definitely-not-a-docker-binary")
        tool = DockerSandboxTool(settings)
        result = asyncio.run(tool.execute(code="print('hi')", timeout=20))
        self.assertEqual(result.get("requested_backend"), "docker")
        self.assertEqual(result.get("backend"), "process")
        self.assertIn("fallback_reason", result)
        self.assertIn("process", result.get("isolation", ""))


class TestTheDatabaseWaitsInsteadOfFailing(unittest.TestCase):
    """CI found this: twenty threads opening one file, one got "database is locked".

    The busy_timeout pragma ran after the first statements, so it could not help
    them. The timeout now belongs to the connection itself, and the pragma is set
    before the journal switch that needs a lock.
    """

    def test_a_locked_open_is_retried_a_bounded_number_of_times(self):
        """The retry is narrow and counted, so CI can say what it did."""
        import sqlite3
        import unittest.mock as mock

        from core.memory_engine import MemoryEngine

        real_open = MemoryEngine._open
        calls = {"n": 0}

        def flaky(self):
            calls["n"] += 1
            if calls["n"] < 3:
                raise sqlite3.OperationalError("database is locked")
            return real_open(self)

        with mock.patch.object(MemoryEngine, "_open", flaky):
            engine = MemoryEngine(Path(tempfile.mkdtemp()) / "retry.db")
        self.assertEqual(engine.open_attempts, 3)
        self.assertIn("locked", engine.open_last_error)
        engine.close()

    def test_the_retry_gives_up_rather_than_looping(self):
        import sqlite3
        import unittest.mock as mock

        from core.memory_engine import MemoryEngine

        def always_locked(self):
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(MemoryEngine, "_open", always_locked):
            with self.assertRaises(sqlite3.OperationalError):
                MemoryEngine(Path(tempfile.mkdtemp()) / "never.db")

    def test_the_connection_carries_a_timeout(self):
        import sqlite3
        from unittest import mock

        from core.memory_engine import MemoryEngine

        real_connect = sqlite3.connect
        calls = []

        def watching(*args, **kwargs):
            calls.append(kwargs)
            return real_connect(*args, **kwargs)

        with mock.patch("core.memory_engine.sqlite3.connect", side_effect=watching):
            engine = MemoryEngine(Path(tempfile.mkdtemp()) / "t.db")
            engine.close()
        self.assertTrue(calls, "the engine never opened a connection")
        self.assertGreaterEqual(float(calls[0].get("timeout", 0)), 5.0,
                                "the connection has no wait, so a busy file raises at once")

    def test_twenty_threads_open_the_same_file(self):
        import threading

        from core.memory_engine import MemoryEngine

        path = Path(tempfile.mkdtemp()) / "race.db"
        errors = []
        barrier = threading.Barrier(20)

        def open_one(index):
            try:
                barrier.wait()
                engine = MemoryEngine(path)
                engine.set_fact(f"k{index}", index)
                engine.close()
            except Exception as exc:  # noqa: BLE001 - the point is to collect them
                errors.append(f"{index}: {exc}")

        threads = [threading.Thread(target=open_one, args=(index,)) for index in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [], f"opening one database from many threads failed: {errors[:5]}")


class TestARunWithoutCapsSaysSo(unittest.TestCase):
    """P1.1, at runtime: the result carries the warning, not just the docs."""

    def test_the_result_warns_when_nothing_was_enforced(self):
        import asyncio
        import tools.code_sandbox as sandbox_module
        from tools.code_sandbox import CodeSandboxTool

        tool = CodeSandboxTool(Path(tempfile.mkdtemp()) / "sandbox")
        original = sandbox_module.resource
        sandbox_module.resource = None
        try:
            result = asyncio.run(tool.execute(code="print('hi')", timeout=20))
        finally:
            sandbox_module.resource = original
        self.assertTrue(result["warnings"], "a run with no caps reported none")
        self.assertIn("docker", " ".join(result["warnings"]).lower())

    def test_a_normal_run_carries_no_such_warning(self):
        import asyncio
        from tools.code_sandbox import CodeSandboxTool

        tool = CodeSandboxTool(Path(tempfile.mkdtemp()) / "sandbox")
        result = asyncio.run(tool.execute(code="print('hi')", timeout=20))
        if tool.limits_enforced:
            self.assertEqual(result["warnings"], [])


class TestAWriterMakesTheOtherOneWait(unittest.TestCase):
    """The lock is held longer than a default connect timeout, so this is decisive.

    Python's ``sqlite3.connect`` waits five seconds unless it is told otherwise,
    and the engine used to set its ``busy_timeout`` pragma after the statements
    that need the lock. A fresh database is still in rollback-journal mode, so
    the first connection has to switch it to WAL, and that needs an exclusive
    lock: on a loaded CI runner twenty of them raced and one raised "database is
    locked". Here one connection holds that lock for seven seconds - longer than
    the default wait, shorter than the engine's own - and a second engine must
    wait for it and then work. Against the old ordering the second open raises at
    five seconds.
    """

    def test_the_second_connection_waits_and_then_succeeds(self):
        import sqlite3
        import threading
        import time

        from core.memory_engine import MemoryEngine

        path = Path(tempfile.mkdtemp()) / "fresh.db"
        holder = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        holder.execute("CREATE TABLE seed (x INTEGER)")
        holder.execute("INSERT INTO seed VALUES (1)")
        holder.execute("BEGIN EXCLUSIVE")
        self.assertEqual(holder.execute("PRAGMA journal_mode").fetchone()[0], "delete",
                         "the fixture is only decisive in rollback-journal mode")

        def release():
            time.sleep(7.0)
            holder.execute("ROLLBACK")
            holder.close()

        threading.Thread(target=release, daemon=True).start()
        started = time.time()
        second = MemoryEngine(path)  # must wait, not raise
        waited = time.time() - started
        second.set_fact("after the lock", "ok")
        second.close()

        self.assertGreater(waited, 5.0,
                           "the second connection did not wait for the writer at all")
        again = MemoryEngine(path)
        self.assertEqual(again.get_fact("after the lock"), "ok")
        again.close()


class TestUnityIsNotCalledSandboxedEither(unittest.TestCase):
    """The same honesty Blender gets: a batch run executes the project's scripts."""

    def _settings(self, **kwargs):
        from config.settings import Settings

        base = {"env_file": None, "data_dir": Path(tempfile.mkdtemp()) / "data",
                "unity_path": sys.executable}
        base.update(kwargs)
        return Settings(**base)

    def test_the_switch_refuses_to_execute(self):
        import asyncio
        from tools.game_3d_studio import Game3DStudioTool

        project = Path(tempfile.mkdtemp())
        tool = Game3DStudioTool(self._settings(unity_allow_unsandboxed_scripts=False))
        result = asyncio.run(tool.safe_execute({
            "action": "run_unity_batch", "project_path": str(project),
            "execute_method": "Editor.Build", "timeout": 20}))
        self.assertFalse(result.get("executed"), result)
        self.assertEqual(result.get("isolation"), "none")
        self.assertIn("UNITY_ALLOW_UNSANDBOXED_SCRIPTS", result.get("note", ""))

    def test_a_run_reports_no_isolation(self):
        import asyncio
        from tools.game_3d_studio import Game3DStudioTool

        project = Path(tempfile.mkdtemp())
        tool = Game3DStudioTool(self._settings())
        result = asyncio.run(tool.safe_execute({
            "action": "run_unity_batch", "project_path": str(project),
            "execute_method": "Editor.Build", "timeout": 20}))
        if result.get("executed"):
            self.assertEqual(result.get("isolation", "")[:4], "none")


def _gone(pid: int, within: float = 3.0) -> bool:
    """Wait for a killed process to leave, instead of requiring it gone already.

    The kill is delivered asynchronously: for a grandchild the parent never
    waited on, the kernel still has to schedule its death. Asking once, the
    instant the call returns, turns a passing test into a failure whenever the
    machine is busy - it failed that way in a clean venv on a loaded box while
    passing everywhere else.
    """
    deadline = time.time() + within
    while time.time() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return not _alive(pid)


def _alive(pid: int) -> bool:
    """Is this process still running? A zombie is dead: its state says so."""
    import os
    import sys

    if sys.platform == "win32":  # os.kill(pid, 0) would TERMINATE the process there
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)

    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            state = stat.read_text().split(") ", 1)[1].split(" ", 1)[0]
            return state != "Z"
        except (IndexError, OSError):
            pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class TestATimeoutReallyEndsTheProcess(unittest.TestCase):
    """The Windows review found this path raising AttributeError instead of killing.

    ``os.killpg`` and ``os.getpgid`` are Unix-only. On Windows the timeout handler
    raised out of the except block, so the caller got an exception and the child
    kept running. These tests assert the process is *gone* after the call, not
    merely that the call returned.
    """

    def setUp(self) -> None:
        from tools.code_sandbox import CodeSandboxTool

        self.tool = CodeSandboxTool(Path(tempfile.mkdtemp()) / "sandbox")

    def _run(self, code, timeout=2):
        import asyncio

        return asyncio.run(self.tool.execute(code=code, timeout=timeout))

    def test_the_child_is_gone_after_a_timeout(self):
        pid_file = Path(tempfile.mkdtemp()) / "child.pid"
        result = self._run(
            "import os, pathlib, time\n"
            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
            "time.sleep(300)\n", timeout=2)
        self.assertTrue(result["timed_out"], result)
        self.assertIn("killed after 2s timeout", result["stderr"])
        pid = int(pid_file.read_text())
        self.assertTrue(_gone(pid), "the timed-out child was still running after the call")

    def test_a_grandchild_dies_with_it(self):
        pid_file = Path(tempfile.mkdtemp()) / "grandchild.pid"
        result = self._run(
            "import subprocess, sys, pathlib, time\n"
            "child = subprocess.Popen([sys.executable, '-c', "
            "'import time; time.sleep(300)'])\n"
            f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
            "time.sleep(300)\n", timeout=2)
        self.assertTrue(result["timed_out"], result)
        grandchild = int(pid_file.read_text())
        self.assertTrue(_gone(grandchild),
                        "a grandchild outlived the run: the group kill did not reach it")

    @unittest.skipIf(sys.platform == "win32", "killpg does not exist on Windows")
    def test_the_posix_group_kill_is_the_one_used(self):
        import os
        import unittest.mock as mock

        calls = []
        real = os.killpg

        def watching(pgid, sig):
            calls.append((pgid, sig))
            return real(pgid, sig)

        with mock.patch("os.killpg", side_effect=watching):
            result = self._run("import time\ntime.sleep(300)\n", timeout=1)
        self.assertEqual(result["kill_method"], "killpg")
        self.assertTrue(calls, "the process group was never killed")

    def test_windows_never_calls_the_unix_only_functions(self):
        """The Windows path, exercised here by making the platform seam say nt."""
        import unittest.mock as mock

        from tools.code_sandbox import CodeSandboxTool

        seen = []

        class FakeCompleted:
            returncode = 0

        def fake_run(command, **kwargs):
            seen.append(command)
            return FakeCompleted()

        with mock.patch.object(CodeSandboxTool, "_on_windows", staticmethod(lambda: True)), \
             mock.patch("os.killpg", create=True, side_effect=AttributeError("no killpg on Windows")), \
             mock.patch("subprocess.run", side_effect=fake_run):
            result = self._run("import time\ntime.sleep(300)\n", timeout=1)

        self.assertTrue(result["timed_out"], result)
        self.assertIn("taskkill", result["kill_method"])
        self.assertTrue(seen and seen[0][0] == "taskkill",
                        "the Windows path did not call taskkill")
        self.assertIn("/T", seen[0], "taskkill was asked for the child but not its tree")

    def test_a_run_that_finishes_is_not_killed(self):
        result = self._run("print('done')", timeout=20)
        self.assertFalse(result["timed_out"])
        self.assertEqual(result["kill_method"], "none")
        self.assertIn("done", result["stdout"])
