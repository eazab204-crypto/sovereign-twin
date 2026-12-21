"""Tests for the code-review fixes.

One section per finding from the review:

1. the procedural-mesh template assigned ``mesh.uv = uv`` (a variable that does
   not exist) - fixed, and every template is now checked by a validator that
   would have caught it;
2. ``validate_csharp`` was a shallow check - it now resolves declared
   identifiers, requires the usings a file needs, and uses a real compiler when
   one is on PATH;
3. the rim light sat on the camera side of the subject - it is now placed from
   the camera vector, behind the subject;
4. the README test counts drifted from the real suite - a test now guards them;
5. the sandbox had no resource limits, and the Colab / Blender paths had no way
   to prove they work - both now ship a runnable check, exercised here against
   stub servers and fake engine binaries.

Everything is offline: stub HTTP servers, fake compiler and fake Blender
binaries, no keys.
"""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import re
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings  # noqa: E402
from core.creative_director import CreativeDirector, orbit_position  # noqa: E402
from tools.base_tool import ToolError  # noqa: E402
from tools.code_sandbox import CodeSandboxTool  # noqa: E402
from tools.game_3d_studio import (  # noqa: E402
    Game3DStudioTool,
    UNITY_TEMPLATES,
    compiler_syntax_errors,
    csharp_undefined_identifiers,
    csharp_usings,
    find_csharp_compiler,
)

SCRIPTS_DIR = PROJECT_ROOT / "scripts"
BLENDER_CHECK = SCRIPTS_DIR / "blender_render_check.py"
SMOKE_TEST = PROJECT_ROOT / "colab_worker" / "smoke_test.py"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
class ReviewMixin:
    """Throw-away settings and a temp folder per test."""

    @property
    def root(self) -> Path:
        if not hasattr(self, "_root"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self._root = Path(tmp.name)
        return self._root

    def make_settings(self, **overrides: Any) -> Settings:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        data: Dict[str, Any] = {
            "workspace_dir": root / "workspace",
            "data_dir": root / "data",
            "skills_dir": root / "skills",
            "gemini_api_key": "",
            "groq_api_key": "",
            "openrouter_api_key": "",
            "local_llm_url": "",
            "colab_worker_url": "",
            "request_timeout": 5.0,
            "three_d_dir": root / "workspace" / "three_d",
            "unity_dir": root / "workspace" / "unity",
            "blender_path": "",
        }
        data.update(overrides)
        return Settings.load(env_file=root / "missing.env", overrides=data)

    def make_tool(self, **overrides: Any) -> Game3DStudioTool:
        return Game3DStudioTool(self.make_settings(**overrides), CreativeDirector())


def write_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return path


def gradient_png(width: int, height: int, offset: int = 0) -> bytes:
    """A PNG with real shading variation, written with PIL."""
    from PIL import Image

    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = ((x * 5 + offset) % 256, (y * 7) % 256, (x * y) % 256)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def flat_png(width: int, height: int, colour: tuple = (0, 0, 0)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(buffer, format="PNG")
    return buffer.getvalue()


def fake_mp4(payload_bytes: int = 12_000) -> bytes:
    body = b"\x00\x00\x00\x18ftypmp42" + b"moov" + b"\x00\x00\x00\x08" + b"mdat"
    return body + b"\x00" * max(0, payload_bytes - len(body))


class Route:
    def __init__(self, body: bytes = b"{}", status: int = 200) -> None:
        self.body = body
        self.status = status


class StubServer:
    """Minimal JSON HTTP server; records what it was sent."""

    def __init__(self, routes: Dict[str, Any]) -> None:
        self.routes = routes
        self.requests: List[Dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _respond(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    parsed = json.loads(raw.decode() or "{}")
                except Exception:
                    parsed = None
                outer.requests.append({"method": method, "path": self.path, "json": parsed})
                route = outer.routes.get(self.path) or Route(b'{"detail": "not found"}', status=404)
                self.send_response(route.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(route.body)))
                self.end_headers()
                self.wfile.write(route.body)

            def do_GET(self):
                self._respond("GET")

            def do_POST(self):
                self._respond("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "StubServer":
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


# ---------------------------------------------------------------------------
# Finding 1: the procedural mesh template and the identifier it invented
# ---------------------------------------------------------------------------
class TestProceduralMeshTemplate(ReviewMixin, unittest.TestCase):
    def test_template_assigns_the_uv_array_that_exists(self):
        template = UNITY_TEMPLATES["procedural_mesh"]
        self.assertIn("mesh.uv = uvs;", template)
        self.assertNotIn("mesh.uv = uv;", template)

    def test_template_assigns_every_mesh_channel_from_a_declared_variable(self):
        template = UNITY_TEMPLATES["procedural_mesh"]
        for channel in ("mesh.vertices", "mesh.uv", "mesh.triangles"):
            self.assertIn(channel + " =", template)

    def test_every_template_passes_the_deep_validator(self):
        tool = self.make_tool()
        for name in UNITY_TEMPLATES:
            with self.subTest(template=name):
                built = tool.build_unity_script({"template": name})
                report = Game3DStudioTool.validate_csharp(built["code"], check_compiler=False)
                self.assertEqual(report["undefined_identifiers"], [])
                self.assertEqual(report["class_name"], built["class_name"])

    def test_generated_procedural_mesh_script_is_valid(self):
        tool = self.make_tool()
        result = self.async_run(
            tool.execute(
                action="generate_unity_script",
                unity={"class_name": "GridBuilder", "template": "procedural_mesh"},
            )
        )
        written = Path(result["path"]).read_text(encoding="utf-8")
        self.assertIn("mesh.uv = uvs;", written)
        self.assertEqual(result["validation"]["undefined_identifiers"], [])

    @staticmethod
    def async_run(coroutine):
        import asyncio

        return asyncio.run(coroutine)


# ---------------------------------------------------------------------------
# Finding 2: the C# validator has to catch the bug it missed
# ---------------------------------------------------------------------------
BUGGY_MESH = """using UnityEngine;

public class MeshBuilder : MonoBehaviour
{
    void Build()
    {
        var vertices = new Vector3[4];
        var uvs = new Vector2[4];
        var mesh = new Mesh();
        mesh.vertices = vertices;
        mesh.uv = uv;
    }
}
"""


# The fake compiler and the fake Blender are shell scripts.
@unittest.skipIf(sys.platform == "win32", "the fake engine here is a POSIX shell script: it cannot be executed on Windows")
class TestCSharpValidator(ReviewMixin, unittest.TestCase):
    def test_the_original_bug_is_now_rejected(self):
        with self.assertRaises(ToolError) as caught:
            Game3DStudioTool.validate_csharp(BUGGY_MESH, check_compiler=False)
        self.assertIn("uv", str(caught.exception))
        self.assertIn("undefined identifier", str(caught.exception))

    def test_undefined_identifier_is_named(self):
        self.assertEqual(csharp_undefined_identifiers(BUGGY_MESH), ["uv"])

    def test_the_corrected_source_is_accepted(self):
        fixed = BUGGY_MESH.replace("mesh.uv = uv;", "mesh.uv = uvs;")
        report = Game3DStudioTool.validate_csharp(fixed, check_compiler=False)
        self.assertEqual(report["class_name"], "MeshBuilder")
        self.assertEqual(report["undefined_identifiers"], [])
        self.assertIn("UnityEngine", report["usings"])

    def test_missing_using_is_rejected(self):
        source = """using UnityEngine;

public class Spawner : MonoBehaviour
{
    private List<GameObject> items = new List<GameObject>();
}
"""
        with self.assertRaises(ToolError) as caught:
            Game3DStudioTool.validate_csharp(source, check_compiler=False)
        self.assertIn("System.Collections.Generic", str(caught.exception))

    def test_required_usings_are_detected_per_template(self):
        source = """using UnityEngine;

public class Tool : MonoBehaviour
{
    private void Start()
    {
        var list = new List<int>();
    }
}
"""
        report = Game3DStudioTool.validate_csharp(
            "using System.Collections.Generic;\n" + source, check_compiler=False
        )
        self.assertEqual(report["usings"], ["System.Collections.Generic", "UnityEngine"])
        self.assertEqual(csharp_usings("using UnityEngine;\nclass A {}"), ["UnityEngine"])

    def test_member_access_and_literals_are_not_mistaken_for_identifiers(self):
        source = """using UnityEngine;

public class Reader : MonoBehaviour
{
    private string label = "uv and mesh.uv live in a string";

    void Start()
    {
        var text = transform.position.x.ToString();
        Debug.Log(label + text);
    }
}
"""
        self.assertEqual(csharp_undefined_identifiers(source), [])

    def test_missing_braces_are_reported(self):
        source = """using UnityEngine;

public class Broken : MonoBehaviour
{
    void Start()
    {
        var value = 1;
"""
        with self.assertRaises(ToolError) as caught:
            Game3DStudioTool.validate_csharp(source, check_compiler=False)
        self.assertIn("brace", str(caught.exception).lower())

    def test_no_compiler_is_reported_as_skipped(self):
        empty = tempfile.mkdtemp()
        original = os.environ.get("PATH", "")
        os.environ["PATH"] = empty
        try:
            self.assertIsNone(find_csharp_compiler())
            report = Game3DStudioTool.validate_csharp(BUGGY_MESH.replace("mesh.uv = uv;", "mesh.uv = uvs;"))
            self.assertTrue(report["syntax_check"].startswith("skipped"))
        finally:
            os.environ["PATH"] = original

    def test_a_real_compiler_is_used_when_present(self):
        tmp = Path(tempfile.mkdtemp())
        fake = write_executable(
            tmp / "csc",
            f"#!{sys.executable}\nimport sys\nprint('Validation.cs(1,1): error CS1002: ; expected')\nsys.exit(1)\n",
        )
        source = BUGGY_MESH.replace("mesh.uv = uv;", "mesh.uv = uvs;")
        status, errors = compiler_syntax_errors(str(fake), source, tmp)
        self.assertEqual(status, "failed")
        self.assertTrue(any("CS1002" in line for line in errors))

        clean = write_executable(tmp / "csc_ok", f"#!{sys.executable}\nprint('ok')\n")
        status, errors = compiler_syntax_errors(str(clean), source, tmp)
        self.assertEqual(status, "passed")
        self.assertEqual(errors, [])

    def test_a_compiler_syntax_error_fails_validation(self):
        tmp = Path(tempfile.mkdtemp())
        bindir = tmp / "bin"
        bindir.mkdir()
        write_executable(
            bindir / "csc",
            f"#!{sys.executable}\nimport sys\nprint('Validation.cs(7,9): error CS1002: ; expected')\nsys.exit(1)\n",
        )
        original = os.environ.get("PATH", "")
        os.environ["PATH"] = str(bindir)
        try:
            with self.assertRaises(ToolError) as caught:
                Game3DStudioTool.validate_csharp(BUGGY_MESH.replace("mesh.uv = uv;", "mesh.uv = uvs;"))
            self.assertIn("CS1002", str(caught.exception))
        finally:
            os.environ["PATH"] = original


# ---------------------------------------------------------------------------
# Finding 3: the rim light belongs behind the subject
# ---------------------------------------------------------------------------
class TestLightingGeometry(ReviewMixin, unittest.TestCase):
    def test_orbit_zero_sits_on_the_camera_side(self):
        position = orbit_position([5.2, -5.2, 3.4], 0.0, 5.5, 0.0)
        self.assertGreater(position[0], 0)
        self.assertLess(position[1], 0)
        # Parallel to the camera vector: the cross product is zero.
        self.assertAlmostEqual(position[0] * (-5.2) - position[1] * 5.2, 0.0, places=3)

    def test_orbit_180_is_the_exact_opposite(self):
        forward = orbit_position([5.2, -5.2, 3.4], 0.0, 5.5, 0.0)
        backward = orbit_position([5.2, -5.2, 3.4], 180.0, 5.5, 0.0)
        for axis in (0, 1):
            self.assertAlmostEqual(forward[axis], -backward[axis], places=3)

    def test_orbit_90_is_perpendicular(self):
        camera = [5.2, -5.2, 3.4]
        side = orbit_position(camera, 90.0, 5.5, 0.0)
        self.assertAlmostEqual(side[0] * camera[0] + side[1] * camera[1], 0.0, places=3)

    def test_rim_light_sits_behind_the_subject(self):
        scene = CreativeDirector().aesthetic_scene({"objects": [{"name": "A", "primitive": "cube"}]})
        camera = scene["camera"]["location"]
        lights = {light["role"]: light for light in scene["lights"]}
        rim = lights["rim"]["location"]
        dot = rim[0] * camera[0] + rim[1] * camera[1]
        self.assertLess(dot, 0.0, "the rim light is on the camera side of the subject")
        # Squarely behind: the horizontal direction is the camera's, negated.
        self.assertAlmostEqual(rim[0], -rim[1], places=3)
        self.assertGreater(rim[2], 0.0, "the rim light should sit above the subject")

    def test_key_and_fill_stay_on_the_camera_side(self):
        scene = CreativeDirector().aesthetic_scene({"objects": [{"name": "A", "primitive": "cube"}]})
        camera = scene["camera"]["location"]
        lights = {light["role"]: light for light in scene["lights"]}
        for role in ("key", "fill"):
            position = lights[role]["location"]
            self.assertGreater(
                position[0] * camera[0] + position[1] * camera[1], 0.0,
                f"the {role} light should be in front of the subject",
            )
        self.assertGreater(lights["key"]["location"][2], lights["fill"]["location"][2])

    def test_rim_follows_a_custom_camera(self):
        scene = CreativeDirector().aesthetic_scene(
            {
                "objects": [{"name": "A", "primitive": "cube"}],
                "camera": {"location": [0.0, 10.0, 3.0]},
            }
        )
        rim = next(light for light in scene["lights"] if light["role"] == "rim")
        self.assertAlmostEqual(rim["location"][0], 0.0, places=3)
        self.assertAlmostEqual(rim["location"][1], -5.5, places=3)

    def test_light_positions_are_recorded_in_the_aesthetics_block(self):
        scene = CreativeDirector().aesthetic_scene({"objects": [{"name": "A", "primitive": "cube"}]})
        recorded = scene["aesthetics"]["light_positions"]
        self.assertEqual(set(recorded), {"key", "fill", "rim"})
        self.assertEqual(recorded["rim"], next(
            light["location"] for light in scene["lights"] if light["role"] == "rim"
        ))

    def test_caller_supplied_rim_is_not_duplicated(self):
        scene = CreativeDirector().aesthetic_scene(
            {
                "objects": [{"name": "A", "primitive": "cube"}],
                "lights": [{"role": "rim", "type": "POINT", "name": "MyRim", "location": [0, 0, 9]}],
            }
        )
        rims = [light for light in scene["lights"] if light.get("role") == "rim"]
        self.assertEqual(len(rims), 1)
        self.assertEqual(rims[0]["name"], "MyRim")


# ---------------------------------------------------------------------------
# Finding 4: the README has to match the suite
# ---------------------------------------------------------------------------
class TestReadmeCounts(unittest.TestCase):
    def test_readme_test_counts_match_the_suite(self):
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        counts = {}
        # Both spellings count: an async test is a test, and the Phase 4B suite
        # is almost entirely async.
        pattern = re.compile(r"^\s*(?:async\s+)?def test_")
        for path in sorted((PROJECT_ROOT / "tests").glob("test_*.py")):
            counts[path.name] = len(
                [line for line in path.read_text(encoding="utf-8").splitlines()
                 if pattern.match(line)]
            )
        total = sum(counts.values())

        claims = {
            "total": f"{total} tests",
            "stage1": f"{counts['test_stage1.py']} unit tests",
            "stage2": f"{counts['test_stage2.py']} unit tests",
        }
        if "test_review_fixes.py" in counts:
            claims["review"] = f"{counts['test_review_fixes.py']} unit tests"
        for label, needle in claims.items():
            self.assertTrue(needle in readme, f"README does not state the real {label} count: {needle}")

        # The per-file numbers are load-bearing too: a stale count in the tree
        # listing or the prose sentence has shipped before, so pair every file
        # name with its own count instead of trusting the total alone.
        for name, count in counts.items():
            lines = [line for line in readme.splitlines() if name in line]
            self.assertTrue(lines, f"README does not mention {name}")
            self.assertTrue(
                any(f"{count} unit tests" in line or f"{count} tests" in line for line in lines),
                f"README states the wrong count for {name}: the suite has {count}",
            )

        # And the prose sentence that walks the same numbers has to agree with
        # them: it has carried a stale per-file figure while the listing was
        # right, which the per-file pairing above cannot see.
        paragraph, seen_total = [], False
        for line in readme.splitlines():
            if f"{total} tests, no network" in line:
                seen_total = True
            if seen_total:
                if not line.strip():
                    break
                paragraph.append(line)
        self.assertTrue(seen_total, "README has no 'N tests, no network' sentence")
        numbers = {int(n) for n in re.findall(r"\b\d+\b", " ".join(paragraph))}
        missing = {name: count for name, count in counts.items() if count not in numbers}
        self.assertFalse(missing, f"the 'N tests' sentence omits these per-file counts: {missing}")


# ---------------------------------------------------------------------------
# Finding 5a: sandbox resource limits
# ---------------------------------------------------------------------------
# The caps these tests prove are setrlimit caps.
@unittest.skipIf(sys.platform == "win32", "setrlimit is POSIX-only; on Windows this run is a timeout and nothing more")
class TestSandboxLimits(ReviewMixin, unittest.TestCase):
    def make_box(self, **kwargs: Any) -> CodeSandboxTool:
        return CodeSandboxTool(Path(tempfile.mkdtemp()) / "sandbox", **kwargs)

    def test_limits_are_reported_with_every_run(self):
        box = self.make_box(default_timeout=10, memory_mb=256, cpu_seconds=5, max_output_bytes=1024)
        result = self.async_run(box.execute(code="print('ok')"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["limits"]["memory_mb"], 256)
        self.assertEqual(result["limits"]["cpu_seconds"], 5)
        self.assertEqual(result["limits"]["max_output_bytes"], 1024)

    def test_a_memory_hog_is_stopped(self):
        box = self.make_box(default_timeout=20, memory_mb=256)
        result = self.async_run(box.execute(code="block = bytearray(900 * 1024 * 1024)\nprint(len(block))"))
        self.assertFalse(result["ok"])
        self.assertIn("MemoryError", result["stderr"])

    def test_a_cpu_hog_is_killed(self):
        box = self.make_box(default_timeout=20, cpu_seconds=2)
        result = self.async_run(box.execute(code="while True:\n    pass"))
        self.assertFalse(result["ok"])
        self.assertIn("CPU time", result["stderr"])

    def test_runaway_output_is_capped(self):
        box = self.make_box(default_timeout=10, max_output_bytes=2048)
        result = self.async_run(box.execute(code="print('x' * 500000)"))
        self.assertLess(len(result["stdout"]), 4096)
        self.assertIn("truncated", result["stdout"])

    def test_wall_clock_timeout_still_works(self):
        box = self.make_box(default_timeout=1, cpu_seconds=60)
        result = self.async_run(box.execute(code="import time\ntime.sleep(30)"))
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["ok"])

    def test_settings_reach_the_sandbox(self):
        settings = self.make_settings(sandbox_memory_mb=384, sandbox_cpu_seconds=12)
        box = CodeSandboxTool(
            settings.sandbox_dir,
            memory_mb=settings.sandbox_memory_mb,
            cpu_seconds=settings.sandbox_cpu_seconds,
        )
        self.assertEqual(box.limits()["memory_mb"], 384)
        self.assertEqual(box.limits()["cpu_seconds"], 12)

    # -- helper: run a coroutine without needing an event loop plugin --------
    @staticmethod
    def async_run(coroutine):
        import asyncio

        return asyncio.run(coroutine)


# ---------------------------------------------------------------------------
# Finding 5b: the Blender render check
# ---------------------------------------------------------------------------
# The fake compiler and the fake Blender are shell scripts.
@unittest.skipIf(sys.platform == "win32", "the fake engine here is a POSIX shell script: it cannot be executed on Windows")
class TestBlenderRenderCheck(ReviewMixin, unittest.TestCase):
    def test_template_renders_when_asked(self):
        tool = self.make_tool()
        scene = {"name": "r", "objects": [{"name": "Cube", "primitive": "cube"}],
                 "render": {"resolution": [320, 180], "image": "out.png"}}
        script = tool.build_blender_script(scene, "r.py")
        self.assertIn("bpy.ops.render.render(write_still=True)", script)
        self.assertIn('print("RENDERED:"', script)

    def test_template_does_not_render_by_default(self):
        tool = self.make_tool()
        script = tool.build_blender_script(
            {"name": "r", "objects": [{"name": "Cube", "primitive": "cube"}]}, "r.py"
        )
        # The render call is always in the template, guarded by the spec: with no
        # render block in the scene it never runs.
        self.assertIn('render_target = configure_render(render_spec) if render_spec else None', script)
        self.assertNotIn('"render":', script.split("SPEC = json.loads(", 1)[1].split(")", 1)[0])

    def test_png_inspection_reads_dimensions_and_spread(self):
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib

        module = importlib.import_module("blender_render_check")
        path = self.root / "gradient.png"
        path.write_bytes(gradient_png(64, 36))
        stats = module.inspect_png(path)
        self.assertTrue(stats["ok"])
        self.assertEqual((stats["width"], stats["height"]), (64, 36))
        self.assertGreater(stats["unique_byte_values"], 32)
        passed, problems = module.judge(stats, expected=(64, 36))
        self.assertTrue(passed, problems)

    def test_flat_frame_is_judged_a_failure(self):
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib

        module = importlib.import_module("blender_render_check")
        path = self.root / "flat.png"
        path.write_bytes(flat_png(64, 36))
        stats = module.inspect_png(path)
        passed, problems = module.judge(stats, expected=(64, 36))
        self.assertFalse(passed)
        self.assertTrue(any("flat" in problem for problem in problems))

    def test_wrong_resolution_is_judged_a_failure(self):
        sys.path.insert(0, str(SCRIPTS_DIR))
        import importlib

        module = importlib.import_module("blender_render_check")
        path = self.root / "small.png"
        path.write_bytes(gradient_png(32, 18))
        passed, problems = module.judge(module.inspect_png(path), expected=(64, 36))
        self.assertFalse(passed)
        self.assertTrue(any("resolution" in problem for problem in problems))

    def test_check_script_runs_a_fake_blender_end_to_end(self):
        result = self.run_check(self.fake_blender("good"), resolution="64x36")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RESULT       : PASS", result.stdout)

    def test_check_script_fails_on_a_black_frame(self):
        result = self.run_check(self.fake_blender("black"), resolution="64x36")
        self.assertEqual(result.returncode, 1)
        self.assertIn("RESULT       : FAIL", result.stdout)

    def test_check_script_fails_when_nothing_is_rendered(self):
        result = self.run_check(self.fake_blender("silent"), resolution="64x36")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no image", result.stdout)

    def test_check_script_reports_a_missing_blender_distinctly(self):
        out = self.root / "no-blender"
        completed = subprocess.run(
            [sys.executable, str(BLENDER_CHECK), "--out", str(out), "--blender", str(self.root / "nope")],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("SKIPPED", completed.stdout)

    def test_dry_run_writes_the_script_without_rendering(self):
        out = self.root / "dry"
        completed = subprocess.run(
            [sys.executable, str(BLENDER_CHECK), "--out", str(out), "--dry-run"],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("blender --background --factory-startup --python", completed.stdout)
        self.assertTrue((out / "render_check_scene.py").exists())

    # -- helpers -----------------------------------------------------------
    def fake_blender(self, kind: str) -> Path:
        body = f"""#!{sys.executable}
import os, sys
sys.path.insert(0, {str(PROJECT_ROOT / 'tests')!r})
from pathlib import Path
kind = {kind!r}
target = Path(os.getcwd()) / "render_check.png"
if kind == "silent":
    print("SCENE_OK:2 objects")
    sys.exit(0)
from test_review_fixes import gradient_png, flat_png
target.write_bytes(gradient_png(64, 36) if kind == "good" else flat_png(64, 36))
print("RENDERED:" + str(target))
print("SCENE_OK:2 objects")
"""
        return write_executable(Path(tempfile.mkdtemp()) / f"blender-{kind}", body)

    def run_check(self, binary: Path, resolution: str) -> subprocess.CompletedProcess:
        out = Path(tempfile.mkdtemp()) / "out"
        return subprocess.run(
            [sys.executable, str(BLENDER_CHECK), "--blender", str(binary),
             "--out", str(out), "--resolution", resolution],
            capture_output=True, text=True, timeout=180,
        )


# ---------------------------------------------------------------------------
# Finding 5c: the Colab worker smoke test
# ---------------------------------------------------------------------------
class TestColabSmokeTest(ReviewMixin, unittest.TestCase):
    def run_smoke(self, base_url: str, extra: Optional[List[str]] = None) -> subprocess.CompletedProcess:
        out = Path(tempfile.mkdtemp()) / "smoke"
        command = [sys.executable, str(SMOKE_TEST), "--url", base_url, "--out", str(out), "--timeout", "20"]
        command.extend(extra or [])
        return subprocess.run(command, capture_output=True, text=True, timeout=180)

    def healthy_routes(self) -> Dict[str, Route]:
        image = gradient_png(512, 512)
        edited = gradient_png(512, 512, offset=40)
        return {
            "/health": Route(json.dumps(
                {"status": "ok", "device": "cuda", "torch": "2.4.0",
                 "image_models": {"sdxl": "stabilityai/sdxl-turbo"}, "video_models": {"animatediff": "x"}}
            ).encode()),
            "/generate-image": Route(json.dumps(
                {"image_base64": base64.b64encode(image).decode(), "mime": "image/png"}
            ).encode()),
            "/edit-image": Route(json.dumps(
                {"image_base64": base64.b64encode(edited).decode(), "mime": "image/png"}
            ).encode()),
            "/generate-video": Route(json.dumps(
                {"video_base64": base64.b64encode(fake_mp4()).decode(), "mime": "video/mp4"}
            ).encode()),
        }

    def test_a_healthy_worker_passes_every_check(self):
        with StubServer(self.healthy_routes()) as server:
            completed = self.run_smoke(server.base_url)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("4/4 checks passed", completed.stdout)
            paths = [request["path"] for request in server.requests]
            self.assertEqual(paths, ["/health", "/generate-image", "/edit-image", "/generate-video"])
            # The edit request must carry the generated image back to the worker.
            edit = next(request for request in server.requests if request["path"] == "/edit-image")
            self.assertTrue(edit["json"]["image_base64"])

    def test_a_flat_image_fails_the_check(self):
        routes = self.healthy_routes()
        routes["/generate-image"] = Route(json.dumps(
            {"image_base64": base64.b64encode(flat_png(512, 512, (9, 9, 9))).decode()}
        ).encode())
        with StubServer(routes) as server:
            completed = self.run_smoke(server.base_url)
            self.assertEqual(completed.returncode, 1)
            self.assertIn("[FAIL] generate-image", completed.stdout)

    def test_a_dead_worker_fails_fast(self):
        completed = self.run_smoke("http://127.0.0.1:9")
        self.assertEqual(completed.returncode, 1)
        self.assertIn("[FAIL] health", completed.stdout)

    def test_a_worker_error_is_reported_not_raised(self):
        with StubServer({"/health": Route(json.dumps({"status": "ok", "device": "cuda"}).encode()),
                         "/generate-image": Route(b'{"detail": "model down"}', status=503)}) as server:
            completed = self.run_smoke(server.base_url)
            self.assertEqual(completed.returncode, 1)
            self.assertIn("503", completed.stdout)

    def test_skip_video_drops_the_video_check(self):
        with StubServer(self.healthy_routes()) as server:
            completed = self.run_smoke(server.base_url, ["--skip-video"])
            self.assertEqual(completed.returncode, 0, completed.stdout)
            self.assertIn("[SKIP] generate-video", completed.stdout)
            self.assertEqual(len(server.requests), 3)


if __name__ == "__main__":
    unittest.main()
