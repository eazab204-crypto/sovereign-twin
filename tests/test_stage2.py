"""Stage 2 tests. Fully offline: stub HTTP servers, stub brain, no keys.

Covered: the new settings, the document factory (real .docx/.xlsx/.pptx/.pdf
files created, read back and edited), the Blender and Unity studios (script
generation, validation, and execution against a fake engine binary), the media
bridge against a stub Colab worker, the research tutor against stub search and
stub pages, and the wiring of all five tools into the orchestrator.
"""

from __future__ import annotations

import base64
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.orchestrator import SovereignOrchestrator  # noqa: E402
from core.skill_evolver import SkillEvolver  # noqa: E402
from tools.code_sandbox import CodeSandboxTool  # noqa: E402
from tools.doc_architect import DocArchitectTool  # noqa: E402
from tools.game_3d_studio import Game3DStudioTool  # noqa: E402
from tools.media_bridge import MediaBridgeTool  # noqa: E402
from tools.research_tutor import ResearchTutorTool, split_sections  # noqa: E402


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------
class Stage2Mixin:
    """Throw-away settings for one test."""

    def make_settings(self, **overrides):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        data = {
            "workspace_dir": root / "workspace",
            "data_dir": root / "data",
            "skills_dir": root / "skills",
            "gemini_api_key": "",
            "groq_api_key": "",
            "openrouter_api_key": "",
            "local_llm_url": "",
            "colab_worker_url": "",
            "max_self_heal_retries": 1,
            "request_timeout": 5.0,
        }
        data.update(overrides)
        return Settings.load(env_file=root / "missing.env", overrides=data)


class Route:
    """One canned HTTP response."""

    def __init__(
        self,
        body: bytes = b"{}",
        status: int = 200,
        content_type: str = "application/json",
    ) -> None:
        self.body = body
        self.status = status
        self.content_type = content_type


class StubServer:
    """A tiny HTTP server that records requests and answers from a route table."""

    def __init__(self, routes: Dict[str, Any]) -> None:
        self.routes = routes
        self.requests: List[Dict[str, Any]] = []
        handler = self._build_handler()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.routes = routes
        self._server.requests = self.requests
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _build_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the test output clean
                return

            def _respond(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                record = {
                    "method": method,
                    "path": self.path,
                    "body": raw,
                    "json": _safe_json(raw),
                    "headers": dict(self.headers),
                }
                outer.requests.append(record)

                route = outer.routes.get(self.path) or outer.routes.get("*")
                if callable(route):
                    route = route(record)
                if route is None:
                    route = Route(b'{"error": "not found"}', status=404)
                self.send_response(route.status)
                self.send_header("Content-Type", route.content_type)
                self.send_header("Content-Length", str(len(route.body)))
                self.end_headers()
                self.wfile.write(route.body)

            def do_GET(self):
                self._respond("GET")

            def do_POST(self):
                self._respond("POST")

        return Handler

    def __enter__(self) -> "StubServer":
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.stop()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"


def _safe_json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode() or "{}")
    except Exception:
        return None


def _png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 40, 40)).save(buffer, format="PNG")
    return buffer.getvalue()


class StubBrain:
    """Duck-typed BrainRouter: canned text, records the prompts it saw."""

    def __init__(self, reply: str = "stub report") -> None:
        self.reply = reply
        self.prompts: List[str] = []
        self.systems: List[str] = []
        self.temperatures: List[float] = []
        self.modes: List[Optional[str]] = []
        self.last_provider = "stub:test"

    def _record(self, prompt, system, temperature, kwargs) -> None:
        self.prompts.append(prompt)
        self.systems.append(system or "")
        self.temperatures.append(temperature)
        self.modes.append(kwargs.get("mode"))

    async def acomplete(self, prompt, system=None, temperature=0.2, max_output_tokens=2048, **kwargs):
        self._record(prompt, system, temperature, kwargs)
        return self.reply

    def complete(self, prompt, system=None, temperature=0.2, max_output_tokens=2048, **kwargs):
        self._record(prompt, system, temperature, kwargs)
        return self.reply


# ---------------------------------------------------------------------------
class TestStage2Settings(Stage2Mixin, unittest.TestCase):
    def test_new_output_folders_are_created(self):
        settings = self.make_settings()
        for path in (
            settings.docs_dir,
            settings.three_d_dir,
            settings.unity_dir,
            settings.media_dir,
        ):
            self.assertTrue(Path(path).is_dir(), f"{path} missing")
        outputs = Path(settings.outputs_dir)
        self.assertEqual(Path(settings.docs_dir), outputs / "docs")
        self.assertEqual(Path(settings.media_dir), outputs / "media")

    def test_stage2_defaults(self):
        settings = self.make_settings()
        self.assertEqual(settings.colab_worker_url, "")
        self.assertEqual(settings.blender_path, "blender")
        self.assertEqual(settings.unity_path, "Unity")

    def test_stage2_env_vars_are_read(self):
        os.environ["COLAB_WORKER_URL"] = "https://worker.example"
        os.environ["BLENDER_PATH"] = "/opt/blender/blender"
        os.environ["UNITY_PATH"] = "/opt/Unity/Unity"
        self.addCleanup(os.environ.pop, "COLAB_WORKER_URL", None)
        self.addCleanup(os.environ.pop, "BLENDER_PATH", None)
        self.addCleanup(os.environ.pop, "UNITY_PATH", None)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        settings = Settings.load(
            env_file=root / "missing.env",
            overrides={
                "workspace_dir": root / "workspace",
                "data_dir": root / "data",
                "skills_dir": root / "skills",
            },
        )
        self.assertEqual(settings.colab_worker_url, "https://worker.example")
        self.assertEqual(settings.blender_path, "/opt/blender/blender")
        self.assertEqual(settings.unity_path, "/opt/Unity/Unity")

    def test_requirements_list_stage2_packages(self):
        text = (PROJECT_ROOT / "requirements.txt").read_text()
        for package in (
            "python-docx",
            "openpyxl",
            "python-pptx",
            "reportlab",
            "pypdf",
            "beautifulsoup4",
            "Pillow",
        ):
            self.assertIn(package, text)


# ---------------------------------------------------------------------------
class TestDocArchitect(Stage2Mixin, unittest.TestCase):
    def setUp(self):
        self.settings = self.make_settings()
        self.tool = DocArchitectTool(self.settings)

    def run_action(self, **kwargs):
        import asyncio

        return asyncio.run(self.tool.safe_execute(kwargs))

    def test_create_and_read_docx(self):
        result = self.run_action(
            action="create_docx",
            filename="report.docx",
            content={
                "title": "Acute hepatitis",
                "subtitle": "MEQ",
                "blocks": [
                    {"type": "heading", "text": "Q1", "level": 1},
                    {"type": "paragraph", "text": "Pre-icteric phase", "bold": True},
                    {"type": "bullets", "items": ["fever", "anorexia"]},
                    {"type": "numbered", "items": ["first", "second"]},
                    {
                        "type": "table",
                        "headers": ["Virus", "Genome"],
                        "rows": [["HAV", "RNA"], ["HBV", "DNA"]],
                    },
                ],
            },
        )
        self.assertTrue(result["ok"], result)
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 1000)

        read = self.run_action(action="read_document", path="report.docx")
        self.assertTrue(read["ok"])
        self.assertEqual(read["type"], "docx")
        self.assertIn("Pre-icteric phase", read["text"])
        self.assertIn("HAV", read["text"])
        self.assertEqual(read["tables"][0][0], ["Virus", "Genome"])
        self.assertEqual(read["metadata"]["tables"], 1)

    def test_edit_docx_appends_blocks(self):
        self.run_action(
            action="create_docx",
            filename="notes.docx",
            content={"title": "Notes", "blocks": [{"type": "paragraph", "text": "first"}]},
        )
        edited = self.run_action(
            action="edit_docx",
            path="notes.docx",
            content={"blocks": [{"type": "paragraph", "text": "appended line"}]},
        )
        self.assertTrue(edited["ok"], edited)
        self.assertEqual(edited["blocks"], 1)
        read = self.run_action(action="read_document", path="notes.docx")
        self.assertIn("appended line", read["text"])
        self.assertIn("first", read["text"])

    def test_create_and_read_xlsx_with_formula(self):
        result = self.run_action(
            action="create_xlsx",
            filename="marks.xlsx",
            content={
                "sheets": [
                    {
                        "name": "Marks",
                        "header": True,
                        "widths": [20, 12],
                        "rows": [
                            ["Question", "Mark"],
                            ["Q1", 10],
                            ["Q2", 20],
                            ["Total", "=SUM(B2:B3)"],
                        ],
                    }
                ]
            },
        )
        self.assertTrue(result["ok"], result)
        read = self.run_action(action="read_document", path="marks.xlsx")
        self.assertEqual(read["type"], "xlsx")
        rows = read["sheets"]["Marks"]
        self.assertEqual(rows[0], ["Question", "Mark"])
        self.assertEqual(rows[3][1], "=SUM(B2:B3)")
        self.assertIn("Marks", read["text"])

    def test_edit_xlsx_appends_rows_and_sets_cells(self):
        self.run_action(
            action="create_xlsx",
            filename="data.xlsx",
            content={"sheets": [{"name": "Sheet1", "rows": [["a", 1]]}]},
        )
        edited = self.run_action(
            action="edit_xlsx",
            path="data.xlsx",
            content={"cells": {"D1": "note"}, "rows": [["b", 2]]},
        )
        self.assertTrue(edited["ok"], edited)
        self.assertEqual(edited["rows"], 1)
        self.assertEqual(edited["cells"], 1)
        read = self.run_action(action="read_document", path="data.xlsx")
        self.assertEqual(read["sheets"]["Sheet1"][-1][0], "b")

    def test_create_and_read_pptx(self):
        result = self.run_action(
            action="create_pptx",
            filename="deck.pptx",
            content={
                "title": "Stage 2",
                "subtitle": "tools",
                "slides": [
                    {
                        "title": "Document factory",
                        "bullets": ["docx", "xlsx", "pdf"],
                        "table": {"headers": ["a", "b"], "rows": [[1, 2]]},
                        "notes": "say this out loud",
                    },
                    {"title": "3D studio", "bullets": ["blender", "unity"]},
                ],
            },
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["slides"], 2)
        read = self.run_action(action="read_document", path="deck.pptx")
        self.assertEqual(read["metadata"]["slides"], 3)  # title slide + 2 content
        titles = [slide["title"] for slide in read["slides"]]
        self.assertIn("Document factory", titles)
        content_slide = read["slides"][1]
        self.assertEqual(content_slide["tables"][0], [["a", "b"], ["1", "2"]])

    def test_create_and_read_pdf(self):
        result = self.run_action(
            action="create_pdf",
            filename="summary.pdf",
            content={
                "title": "Hepatitis summary",
                "subtitle": "generated",
                "sections": [
                    {
                        "heading": "Findings",
                        "paragraphs": ["ALT peaks before jaundice."],
                        "bullets": ["marker one", "marker two"],
                        "table": {"headers": ["k", "v"], "rows": [["HAV", "RNA"]]},
                    }
                ],
            },
        )
        self.assertTrue(result["ok"], result)
        read = self.run_action(action="read_document", path="summary.pdf")
        self.assertEqual(read["type"], "pdf")
        self.assertEqual(read["metadata"]["pages"], 1)
        self.assertIn("Findings", read["text"])
        self.assertIn("marker one", read["text"])

    def test_unknown_block_type_is_refused(self):
        result = self.run_action(
            action="create_docx",
            filename="bad.docx",
            content={"blocks": [{"type": "hologram", "text": "no"}]},
        )
        self.assertFalse(result["ok"])
        self.assertIn("unknown docx block type", result["error"])

    def test_path_traversal_is_refused(self):
        result = self.run_action(action="create_docx", filename="../../escape.docx", content={})
        self.assertFalse(result["ok"])
        self.assertIn("plain file name", result["error"])

    def test_unsupported_read_type_is_refused(self):
        stray = Path(self.settings.docs_dir) / "notes.txt"
        stray.write_text("hello", encoding="utf-8")
        result = self.run_action(action="read_document", path="notes.txt")
        self.assertFalse(result["ok"])
        self.assertIn("unsupported file type", result["error"])

    def test_missing_file_is_reported(self):
        result = self.run_action(action="read_document", path="ghost.docx")
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"])

    def test_extension_is_added_when_missing(self):
        result = self.run_action(action="create_docx", filename="noext", content={"title": "x"})
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["path"].endswith(".docx"))


# ---------------------------------------------------------------------------
class TestGame3DStudio(Stage2Mixin, unittest.TestCase):
    SCENE = {
        "name": "liver_lobe",
        "objects": [
            {
                "name": "Lobe",
                "primitive": "sphere",
                "location": [0, 0, 0],
                "radius": 1.4,
                "segments": 48,
                "rings": 24,
                "material": {
                    "name": "LiverPBR",
                    "color": [0.42, 0.13, 0.15, 1.0],
                    "roughness": 0.35,
                },
                "smooth": True,
                "subdivision": 1,
            },
            {"name": "Duct", "primitive": "cylinder", "radius": 0.12, "depth": 2.0},
        ],
        "lights": [{"type": "SUN", "name": "Key", "energy": 4.0}],
        "camera": {"location": [5, -5, 3.5], "rotation": [1.15, 0.0, 0.78]},
        "world": {"color": [0.05, 0.05, 0.06, 1.0]},
        "render": {"engine": "BLENDER_EEVEE_NEXT", "resolution": [1280, 720]},
        "export": {"format": "glb", "path": "liver_lobe.glb"},
    }

    def setUp(self):
        self.settings = self.make_settings()
        self.tool = Game3DStudioTool(self.settings)

    def run_action(self, **kwargs):
        import asyncio

        return asyncio.run(self.tool.safe_execute(kwargs))

    def test_generated_blender_script_is_valid_python(self):
        import ast

        result = self.run_action(
            action="generate_blender_scene", filename="liver.py", scene=self.SCENE
        )
        self.assertTrue(result["ok"], result)
        script_path = Path(result["script_path"])
        self.assertTrue(script_path.is_file())
        source = script_path.read_text()
        ast.parse(source)  # raises if the generated script is broken
        for token in (
            "import bpy",
            "primitive_uv_sphere_add",
            "Principled BSDF",
            "export_scene.gltf",
            "EXPORTED:",
            "liver_lobe",
        ):
            self.assertIn(token, source)
        self.assertTrue(result["validated"])
        self.assertEqual(result["objects"], 2)

    def test_missing_blender_returns_a_command_not_an_exception(self):
        settings = self.make_settings(blender_path="definitely-not-installed-blender")
        tool = Game3DStudioTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {"action": "generate_blender_scene", "filename": "x.py", "scene": self.SCENE}
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["executed"])
        self.assertIn("--background", result["command"])
        self.assertIn("not found", result["note"])

    # The fake Blender here is a POSIX shell script.
    @unittest.skipIf(sys.platform == "win32",
                     "the fake Blender is a POSIX shell script: Windows cannot execute it")
    def test_fake_blender_binary_is_executed(self):
        binary = Path(self._tmp.name) / "fake-blender"
        binary.write_text(
            "#!/bin/sh\n"
            'echo "EXPORTED:$(pwd)/fake_export.glb"\n'
            'echo "glb" > "$(pwd)/fake_export.glb"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
        settings = self.make_settings(blender_path=str(binary))
        tool = Game3DStudioTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {"action": "generate_blender_scene", "filename": "run.py", "scene": self.SCENE}
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["executed"])
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("EXPORTED:", result["stdout"])
        self.assertTrue(any(path.endswith("fake_export.glb") for path in result["artifacts"]))

    def test_bad_primitive_is_refused(self):
        result = self.run_action(
            action="generate_blender_scene",
            scene={"objects": [{"primitive": "dodecahedron"}]},
        )
        self.assertFalse(result["ok"])
        self.assertIn("unsupported primitive", result["error"])

    def test_broken_bpy_code_is_refused(self):
        result = self.run_action(action="run_blender_script", code="import bpy\nprint(")
        self.assertFalse(result["ok"])
        self.assertIn("syntax error", result["error"])

    def test_run_blender_script_saves_and_validates(self):
        result = self.run_action(
            action="run_blender_script",
            filename="manual.py",
            code="import bpy\nprint('objects', len(bpy.data.objects))\n",
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue(Path(result["script_path"]).is_file())
        self.assertTrue(result["validated"])

    def test_all_unity_templates_generate_valid_csharp(self):
        expected = {
            "player_movement": "PlayerMovement",
            "rotator": "Rotator",
            "spawner": "Spawner",
            "editor_tool": "EditorTool",
            "procedural_mesh": "ProceduralMesh",
        }
        for template, class_name in expected.items():
            result = self.run_action(
                action="generate_unity_script", unity={"template": template}
            )
            self.assertTrue(result["ok"], f"{template}: {result}")
            self.assertEqual(result["class_name"], class_name)
            self.assertTrue(Path(result["path"]).is_file())
            source = Path(result["path"]).read_text()
            self.assertIn(f"class {class_name}", source)
            self.assertEqual(source.count("{"), source.count("}"))

    def test_unity_parameters_are_applied(self):
        result = self.run_action(
            action="generate_unity_script",
            unity={
                "template": "rotator",
                "class_name": "SpinFast",
                "parameters": {"speed": 720.0},
            },
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("720.0", Path(result["path"]).read_text())

    def test_unbalanced_csharp_is_refused(self):
        result = self.run_action(
            action="generate_unity_script",
            code="using UnityEngine;\npublic class A : MonoBehaviour { void X() { } ",
        )
        self.assertFalse(result["ok"])
        self.assertIn("unbalanced braces", result["error"])

    def test_csharp_without_class_is_refused(self):
        result = self.run_action(
            action="generate_unity_script", code="using UnityEngine;\n// nothing here"
        )
        self.assertFalse(result["ok"])
        self.assertIn("declares no class", result["error"])

    def test_class_name_mismatch_is_refused(self):
        from tools.base_tool import ToolError

        with self.assertRaises(ToolError):
            Game3DStudioTool.validate_csharp(
                "using UnityEngine;\npublic class SomethingElse : MonoBehaviour { }",
                "Spin",
            )

    def test_unknown_unity_template_is_refused(self):
        result = self.run_action(
            action="generate_unity_script", unity={"template": "quantum_physics"}
        )
        self.assertFalse(result["ok"])
        self.assertIn("unknown unity template", result["error"])

    def test_unity_batch_without_engine_reports_the_command(self):
        result = self.run_action(
            action="run_unity_batch",
            project_path=self._tmp.name,
            execute_method="SovereignTwin.Build.Run",
        )
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["executed"])
        self.assertIn("-batchmode", result["command"])
        self.assertIn("-executeMethod", result["command"])

    def test_unity_batch_requires_an_execute_method(self):
        result = self.run_action(action="run_unity_batch", project_path=self._tmp.name)
        self.assertFalse(result["executed"])
        self.assertIn("executeMethod", result["note"])


# ---------------------------------------------------------------------------
class TestMediaBridge(Stage2Mixin, unittest.TestCase):
    def setUp(self):
        self.png = _png_bytes()
        self.mp4 = b"\x00\x00\x00\x18ftypmp42" + b"fake-video-payload"
        self.settings = self.make_settings(colab_worker_url="http://placeholder")
        self.server = StubServer(
            {
                "/health": Route(json.dumps({"status": "ok", "device": "cuda"}).encode()),
                "/generate-image": Route(
                    json.dumps(
                        {
                            "image_base64": base64.b64encode(self.png).decode(),
                            "mime": "image/png",
                            "seed": 7,
                        }
                    ).encode()
                ),
                "/edit-image": Route(
                    json.dumps(
                        {"image_base64": base64.b64encode(self.png).decode()}
                    ).encode()
                ),
                "/generate-video": Route(
                    json.dumps(
                        {"video_base64": base64.b64encode(self.mp4).decode()}
                    ).encode()
                ),
            }
        )
        self.server.__enter__()
        self.addCleanup(self.server.stop)

    def make_tool(self, url: Optional[str] = None) -> MediaBridgeTool:
        settings = self.make_settings(
            colab_worker_url=url if url is not None else self.server.base_url
        )
        return MediaBridgeTool(settings)

    def run_action(self, tool, **kwargs):
        import asyncio

        return asyncio.run(tool.safe_execute(kwargs))

    def test_generate_image_saves_a_real_png(self):
        tool = self.make_tool()
        result = self.run_action(tool, action="generate_image", prompt="a liver render", seed=7)
        self.assertTrue(result["ok"], result)
        path = Path(result["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(result["mime"], "image/png")
        sent = self.server.requests[-1]["json"]
        self.assertTrue(sent["prompt"].startswith("a liver render"))
        self.assertIn("cinematic three-point lighting", sent["prompt"])
        self.assertIn("negative_prompt", sent)
        self.assertEqual(sent["seed"], 7)
        self.assertEqual(sent["width"], 1024)
        self.assertEqual(result["prompt"], "a liver render")
        self.assertEqual(result["style"], "cinematic")
        self.assertIn("rule-of-thirds", result["enhanced_prompt"])

    def test_edit_image_sends_the_local_file_as_base64(self):
        tool = self.make_tool()
        source = Path(tool.media_dir) / "source.png"
        source.write_bytes(self.png)
        result = self.run_action(
            tool, action="edit_image", prompt="make it brighter", image_path="source.png"
        )
        self.assertTrue(result["ok"], result)
        sent = self.server.requests[-1]["json"]
        self.assertEqual(base64.b64decode(sent["image_base64"]), self.png)
        self.assertTrue(sent["prompt"].startswith("make it brighter"))
        self.assertIn("lighting", sent["prompt"])
        self.assertEqual(result["prompt"], "make it brighter")
        self.assertTrue(Path(result["path"]).is_file())

    def test_generate_video_saves_mp4(self):
        tool = self.make_tool()
        result = self.run_action(
            tool, action="generate_video", prompt="orbit the liver", num_frames=16
        )
        self.assertTrue(result["ok"], result)
        path = Path(result["path"])
        self.assertEqual(path.suffix, ".mp4")
        self.assertEqual(path.read_bytes(), self.mp4)
        self.assertEqual(result["frames"], 16)

    def test_health_reports_the_worker(self):
        tool = self.make_tool()
        result = self.run_action(tool, action="health")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"]["device"], "cuda")

    def test_no_worker_url_explains_how_to_start_one(self):
        tool = self.make_tool(url="")
        result = self.run_action(tool, action="generate_image", prompt="x")
        self.assertFalse(result["ok"])
        self.assertIn("COLAB_WORKER_URL", result["error"])
        self.assertIn("Colab", result["how_to_start"])

    def test_unreachable_worker_is_reported_cleanly(self):
        tool = self.make_tool(url="http://127.0.0.1:9")
        result = self.run_action(tool, action="generate_image", prompt="x", timeout=3)
        self.assertFalse(result["ok"])
        self.assertIn("cannot reach the worker", result["error"])
        self.assertIn("how_to_start", result)

    def test_worker_error_status_is_reported(self):
        failing = StubServer({"/generate-image": Route(b'{"detail": "model down"}', status=503)})
        failing.__enter__()
        self.addCleanup(failing.stop)
        tool = self.make_tool(url=failing.base_url)
        result = self.run_action(tool, action="generate_image", prompt="x")
        self.assertFalse(result["ok"])
        self.assertIn("503", result["error"])

    def test_bad_payload_is_reported(self):
        broken = StubServer({"/generate-image": Route(b'{"image_base64": "not-base64!!"}')})
        broken.__enter__()
        self.addCleanup(broken.stop)
        tool = self.make_tool(url=broken.base_url)
        result = self.run_action(tool, action="generate_image", prompt="x")
        self.assertFalse(result["ok"])
        self.assertIn("base64", result["error"])

    def test_missing_prompt_is_refused(self):
        tool = self.make_tool()
        result = self.run_action(tool, action="generate_image")
        self.assertFalse(result["ok"])
        self.assertIn("prompt", result["error"])

    def test_unknown_action_is_refused(self):
        tool = self.make_tool()
        result = self.run_action(tool, action="generate_podcast")
        self.assertFalse(result["ok"])
        self.assertIn("unknown action", result["error"])


# ---------------------------------------------------------------------------
SEARCH_HTML = """
<html><body>
  <div class="result">
    <a class="result__a" href="//duckduckgo.com/l/?uddg={a1}">Hepatitis B serology</a>
    <a class="result__snippet">HBsAg appears first, anti-HBc IgM marks the window.</a>
  </div>
  <div class="result">
    <a class="result__a" href="{a2}">Viral hepatitis overview</a>
    <a class="result__snippet">Five hepatotropic viruses.</a>
  </div>
</body></html>
"""

PAGE_HTML = """
<html><head><title>{title}</title>
<style>.x {{ color: red; }}</style>
<script>var tracking = 1;</script></head>
<body><nav>skip this nav</nav>
<h1>{title}</h1>
<p>{body}</p>
<footer>footer junk</footer></body></html>
"""


class TestResearchTutor(Stage2Mixin, unittest.TestCase):
    def setUp(self):
        self.settings = self.make_settings()
        self.search_requests: List[Dict[str, Any]] = []

        page_one = PAGE_HTML.format(
            title="Hepatitis B serology",
            body="HBsAg is the first marker to appear and disappears before anti-HBs.",
        ).encode()
        page_two = PAGE_HTML.format(
            title="Viral hepatitis overview",
            body="HAV is RNA, HBV is DNA, HCV is RNA, HDV needs HBV.",
        ).encode()

        def search_route(record):
            from urllib.parse import quote

            base = self.server.base_url
            html = SEARCH_HTML.format(
                a1=quote(f"{base}/article-1", safe=""),
                a2=f"{base}/article-2",
            )
            return Route(html.encode(), content_type="text/html")

        self.server = StubServer(
            {
                "/html/": search_route,
                "/article-1": Route(page_one, content_type="text/html"),
                "/article-2": Route(page_two, content_type="text/html"),
            }
        )
        self.server.__enter__()
        self.addCleanup(self.server.stop)

    def make_tool(self, reply: str = "report body", router: Any = "default"):
        brain = StubBrain(reply) if router == "default" else router
        endpoint = f"{self.server.base_url}/html/"
        return ResearchTutorTool(self.settings, router=brain, search_endpoint=endpoint), brain

    def run_action(self, tool, **kwargs):
        import asyncio

        return asyncio.run(tool.safe_execute(kwargs))

    def test_deep_research_reads_pages_and_cites_them(self):
        tool, brain = self.make_tool(reply="HBsAg comes first [1]. HAV is RNA [2].")
        result = self.run_action(tool, action="deep_research", query="hepatitis B serology")
        self.assertTrue(result["ok"], result)
        self.assertIn("[1]", result["report"])
        self.assertEqual(result["source_count"], 2)
        self.assertEqual(len(result["sources"]), 2)
        self.assertTrue(result["sources"][0]["url"].endswith("/article-1"))
        self.assertEqual(result["provider"], "stub:test")

        # the search really happened, and the page text reached the prompt
        self.assertTrue(any(r["path"] == "/html/" for r in self.server.requests))
        self.assertIn("HBsAg is the first marker", brain.prompts[0])
        self.assertIn("[2]", brain.prompts[0])

    def test_deep_research_unwraps_duckduckgo_redirects(self):
        tool, _ = self.make_tool()
        result = self.run_action(tool, action="deep_research", query="hepatitis")
        urls = [source["url"] for source in result["sources"]]
        self.assertTrue(all("duckduckgo.com/l/" not in url for url in urls), urls)

    def test_deep_research_with_explicit_urls_skips_the_search(self):
        tool, _ = self.make_tool()
        before = len(self.server.requests)
        result = self.run_action(
            tool,
            action="deep_research",
            query="hepatitis",
            urls=[f"{self.server.base_url}/article-2"],
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["source_count"], 1)
        paths = [request["path"] for request in self.server.requests[before:]]
        self.assertNotIn("/html/", paths)

    def test_deep_research_survives_a_dead_brain(self):
        class DeadBrain:
            last_provider = None

            async def acomplete(self, *args, **kwargs):
                raise RuntimeError("no provider configured")

        tool, _ = self.make_tool(router=DeadBrain())
        result = self.run_action(tool, action="deep_research", query="hepatitis")
        self.assertFalse(result["ok"])
        self.assertIn("sources were collected", result["error"])
        self.assertEqual(len(result["sources"]), 2)

    def test_deep_research_needs_a_query(self):
        tool, _ = self.make_tool()
        result = self.run_action(tool, action="deep_research")
        self.assertFalse(result["ok"])
        self.assertIn("query", result["error"])

    def test_pro_tutor_returns_four_sections(self):
        lesson = (
            "## 1. From first principles\nHepatitis means inflammation.\n"
            "## 2. Analogies and memory hooks\nThink of the window period as a gap.\n"
            "## 3. Comparison table\n| Virus | Genome |\n| HAV | RNA |\n"
            "## 4. Quiz with answer key\nQ1 ... A1 ...\n"
        )
        tool, brain = self.make_tool(reply=lesson)
        result = self.run_action(tool, action="pro_tutor", topic="hepatitis B serology")
        self.assertTrue(result["ok"], result)
        self.assertEqual(len(result["sections"]), 4)
        headings = " ".join(result["sections"].keys())
        self.assertIn("From first principles", headings)
        self.assertIn("Comparison table", headings)
        self.assertIn("Quiz with answer key", headings)
        self.assertIn("hepatitis B serology", brain.prompts[0])
        for heading in ("From first principles", "Analogies and memory hooks",
                        "Comparison table", "Quiz with answer key"):
            self.assertIn(heading, brain.systems[0])

    def test_pro_tutor_needs_a_topic(self):
        tool, _ = self.make_tool()
        result = self.run_action(tool, action="pro_tutor")
        self.assertFalse(result["ok"])
        self.assertIn("topic", result["error"])

    def test_split_sections_helper(self):
        sections = split_sections("## A\ntext a\n## B\ntext b")
        self.assertEqual(sections, {"A": "text a", "B": "text b"})
        self.assertEqual(split_sections(""), {})


# ---------------------------------------------------------------------------
class TestCreativeDirector(unittest.TestCase):
    def setUp(self):
        from core.creative_director import CreativeDirector

        self.director = CreativeDirector()

    def test_prompt_enhancer_adds_lighting_camera_texture_palette(self):
        enhanced = self.director.enhance_visual_prompt("a human liver")
        self.assertTrue(enhanced.startswith("a human liver"))
        for token in ("lighting", "lens", "materials", "colour palette", "8k detail"):
            self.assertIn(token, enhanced)
        self.assertGreater(len(enhanced), len("a human liver") * 4)

    def test_prompt_enhancer_respects_the_style(self):
        cinematic = self.director.enhance_visual_prompt("a liver", style="cinematic")
        medical = self.director.enhance_visual_prompt("a liver", style="medical")
        self.assertNotEqual(cinematic, medical)
        self.assertIn("clinical", medical)
        self.assertIn("cinematic", cinematic)

    def test_unknown_style_falls_back_to_the_default(self):
        fallback = self.director.enhance_visual_prompt("a liver", style="interpretive-dance")
        default = self.director.enhance_visual_prompt("a liver", style=self.director.default_style)
        self.assertEqual(fallback, default)

    def test_empty_prompt_is_refused(self):
        with self.assertRaises(ValueError):
            self.director.enhance_visual_prompt("   ")

    def test_negative_prompt_per_style(self):
        self.assertIn("watermark", self.director.negative_prompt_for("cinematic"))
        self.assertIn("gore", self.director.negative_prompt_for("medical"))
        self.assertEqual(
            self.director.negative_prompt_for("nonsense"),
            self.director.negative_prompt_for(self.director.default_style),
        )

    def test_palettes_and_aliases(self):
        dark = self.director.palette("Modern Dark")
        self.assertEqual(dark["label"], "Modern Dark")
        self.assertTrue(dark["accent"].startswith("#"))
        self.assertEqual(self.director.resolve_palette_name("tech"), "vibrant_tech")
        self.assertEqual(self.director.resolve_palette_name("CLEAN-MEDICAL"), "clean_medical")
        self.assertEqual(
            self.director.resolve_palette_name("nope"), self.director.default_palette
        )
        self.assertEqual(len(self.director.palette_names()), 3)

    def test_palette_copy_cannot_be_mutated(self):
        theme = self.director.palette("modern_dark")
        theme["accent"] = "#000000"
        self.assertNotEqual(self.director.palette("modern_dark")["accent"], "#000000")

    def test_layout_rules(self):
        rules = self.director.layout_rules()
        self.assertEqual(rules["max_bullets_per_slide"], 4)
        self.assertEqual(rules["min_contrast_ratio"], 4.5)
        rules["max_bullets_per_slide"] = 99
        self.assertEqual(self.director.layout_rules()["max_bullets_per_slide"], 4)

    def test_layout_rules_trim_and_shorten(self):
        deck = {
            "slides": [
                {"title": "Dense", "bullets": ["a", "b", "c", "d", "e", "f"]},
                {
                    "title": "Wordy",
                    "bullets": [
                        "this bullet goes on and on and on well past the fourteen word limit we set for readability here"
                    ],
                },
            ]
        }
        styled = self.director.apply_layout_rules(deck)
        self.assertEqual(len(styled["slides"][0]["bullets"]), 4)
        self.assertEqual(styled["layout_trimmed"][0]["dropped"], 2)
        self.assertTrue(styled["slides"][1]["bullets"][0].endswith("..."))
        self.assertLessEqual(len(styled["slides"][1]["bullets"][0].split()), 15)

    def test_style_document_attaches_theme_and_rules(self):
        styled = self.director.style_document(
            {"title": "x", "slides": [{"title": "t", "bullets": ["1", "2", "3", "4", "5"]}]},
            palette="vibrant_tech",
        )
        self.assertEqual(styled["palette"], "vibrant_tech")
        self.assertEqual(styled["theme"]["label"], "Vibrant Tech")
        self.assertEqual(len(styled["slides"][0]["bullets"]), 4)
        self.assertIn("layout", styled)

    def test_scene_aesthetics_add_three_point_lighting_and_pbr(self):
        scene = {"name": "lobe", "objects": [{"name": "Lobe", "primitive": "sphere"}]}
        styled = self.director.aesthetic_scene(scene)
        roles = {light["role"] for light in styled["lights"]}
        self.assertEqual(roles, {"key", "fill", "rim"})
        obj = styled["objects"][0]
        self.assertTrue(obj["smooth"])
        self.assertEqual(obj["bevel"]["segments"], 3)
        self.assertIn("color", obj["material"])
        self.assertEqual(len(obj["material"]["color"]), 4)
        self.assertEqual(styled["aesthetics"]["lighting"], "three-point (key, fill, rim)")
        self.assertEqual(styled["render"]["resolution"], [1600, 900])
        self.assertNotIn("lights", scene)

    def test_scene_aesthetics_is_idempotent(self):
        scene = {"objects": [{"name": "A", "primitive": "cube"}]}
        once = self.director.aesthetic_scene(scene)
        twice = self.director.aesthetic_scene(once)
        self.assertEqual(len(once["lights"]), 3)
        self.assertEqual(len(twice["lights"]), 3)

    def test_scene_keeps_a_light_the_caller_provided(self):
        scene = {
            "objects": [{"name": "A", "primitive": "cube"}],
            "lights": [{"role": "key", "type": "SUN", "energy": 9.0}],
        }
        styled = self.director.aesthetic_scene(scene)
        keys = [light for light in styled["lights"] if light.get("role") == "key"]
        self.assertEqual(len(keys), 1)
        self.assertEqual(keys[0]["energy"], 9.0)

    def test_print_safe_text_stays_dark_on_paper(self):
        self.assertEqual(self.director.print_safe_text("modern_dark"), "#1B2733")
        self.assertEqual(
            self.director.print_safe_text("clean_medical"),
            self.director.palette("clean_medical")["text"],
        )

    def test_colour_conversions(self):
        from core.creative_director import hex_to_linear_rgba, hex_to_rgb

        self.assertEqual(hex_to_rgb("#3B82F6"), (59, 130, 246))
        self.assertEqual(hex_to_rgb("fff"), (255, 255, 255))
        self.assertEqual(hex_to_linear_rgba("#FFFFFF"), [1.0, 1.0, 1.0, 1.0])
        self.assertLess(hex_to_linear_rgba("#0E1116")[0], 0.01)
        with self.assertRaises(ValueError):
            hex_to_rgb("not-a-colour")

    def test_tutor_style_guide_sets_the_tone(self):
        guide = self.director.tutor_style_guide("modern_dark")
        self.assertIn("Modern Dark", guide)
        self.assertIn("4", guide)

    def test_brief_lists_everything(self):
        brief = self.director.brief()
        self.assertEqual(len(brief["palettes"]), 3)
        self.assertIn("cinematic", brief["styles"])
        self.assertIn("max_bullets_per_slide", brief["layout_rules"])


class TestBrainRouterModes(unittest.TestCase):
    def test_mode_temperatures(self):
        from core.brain_router import BrainRouter

        self.assertEqual(BrainRouter.resolve_temperature("creative", 0.2), 0.85)
        self.assertEqual(BrainRouter.resolve_temperature("precise", 0.9), 0.15)
        self.assertEqual(BrainRouter.resolve_temperature("balanced", 0.9), 0.4)
        self.assertEqual(BrainRouter.resolve_temperature(None, 0.33), 0.33)
        with self.assertRaises(ValueError):
            BrainRouter.resolve_temperature("wild", 0.2)

    def test_complete_sends_the_mode_temperature(self):
        from core.brain_router import BrainRouter

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings.load(
                env_file=Path(tmp) / "none.env",
                overrides={
                    "workspace_dir": Path(tmp) / "w",
                    "data_dir": Path(tmp) / "d",
                    "skills_dir": Path(tmp) / "s",
                    "gemini_api_key": "g",
                    "local_llm_url": "",
                },
            )
            router = BrainRouter(settings)
            seen: Dict[str, Any] = {}

            def fake_post(self, spec, messages, temperature, max_output_tokens):
                seen["temperature"] = temperature
                return "ok"

            original = BrainRouter._post_sync
            BrainRouter._post_sync = fake_post
            try:
                router.complete("hello", mode="creative")
                creative = seen["temperature"]
                router.complete("hello", mode="precise")
                precise = seen["temperature"]
                router.complete("hello", temperature=0.42)
                explicit = seen["temperature"]
            finally:
                BrainRouter._post_sync = original

            self.assertEqual(creative, 0.85)
            self.assertEqual(precise, 0.15)
            self.assertEqual(explicit, 0.42)


class TestCreativeIntegration(Stage2Mixin, unittest.TestCase):
    """The director actually changes what the four tools produce."""

    def test_media_bridge_sends_a_directed_prompt(self):
        png = _png_bytes()
        server = StubServer(
            {
                "/generate-image": Route(
                    json.dumps({"image_base64": base64.b64encode(png).decode()}).encode()
                )
            }
        )
        server.__enter__()
        self.addCleanup(server.stop)
        settings = self.make_settings(colab_worker_url=server.base_url)
        tool = MediaBridgeTool(settings)

        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {"action": "generate_image", "prompt": "a liver", "style": "medical"}
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["style"], "medical")
        self.assertIn("clinical", result["enhanced_prompt"])
        sent = server.requests[-1]["json"]
        self.assertIn("clinical", sent["prompt"])
        self.assertIn("gore", sent["negative_prompt"])

    def test_blender_scene_gets_three_point_lighting_and_bevels(self):
        import ast

        settings = self.make_settings(blender_path="not-installed")
        tool = Game3DStudioTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {
                    "action": "generate_blender_scene",
                    "filename": "styled_scene.py",
                    "scene": {"name": "lobe", "objects": [{"name": "Lobe", "primitive": "sphere"}]},
                }
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["aesthetics"]["lighting"], "three-point (key, fill, rim)")
        source = Path(result["script_path"]).read_text()
        ast.parse(source)
        for token in ("Key_Light", "Fill_Light", "Rim_Light", "BEVEL", "use_smooth"):
            self.assertIn(token, source)

    def test_raw_scene_skips_the_director(self):
        settings = self.make_settings(blender_path="not-installed")
        tool = Game3DStudioTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {
                    "action": "generate_blender_scene",
                    "filename": "raw.py",
                    "scene": {"raw": True, "objects": [{"name": "A", "primitive": "cube"}]},
                }
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertNotIn("aesthetics", result)
        self.assertNotIn("Key_Light", Path(result["script_path"]).read_text())

    def test_pptx_is_trimmed_to_the_layout_rules(self):
        settings = self.make_settings()
        tool = DocArchitectTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {
                    "action": "create_pptx",
                    "filename": "styled.pptx",
                    "content": {
                        "title": "Deck",
                        "slides": [
                            {"title": "Busy", "bullets": ["1", "2", "3", "4", "5", "6"]}
                        ],
                    },
                }
            )
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["palette"], "clean_medical")
        self.assertEqual(result["layout_trimmed"][0]["dropped"], 2)
        read = asyncio.run(tool.safe_execute({"action": "read_document", "path": "styled.pptx"}))
        self.assertEqual(len(read["slides"][1]["texts"]), 4)

    def test_dark_deck_table_cells_follow_the_palette(self):
        """Regression: light text on PowerPoint's default pale cell is unreadable."""
        import zipfile

        settings = self.make_settings()
        tool = DocArchitectTool(settings)
        import asyncio

        result = asyncio.run(
            tool.safe_execute(
                {
                    "action": "create_pptx",
                    "filename": "dark-table.pptx",
                    "content": {
                        "title": "Dark deck",
                        "palette": "Modern Dark",
                        "slides": [
                            {
                                "title": "Table",
                                "bullets": ["one"],
                                "table": {"headers": ["Stage", "Marker"], "rows": [["icteric", "bilirubin"]]},
                            }
                        ],
                    },
                }
            )
        )
        self.assertTrue(result["ok"], result)
        with zipfile.ZipFile(result["path"]) as archive:
            slides = "".join(
                archive.read(name).decode()
                for name in archive.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
        self.assertIn("161B22", slides.upper())  # the palette surface fill
        self.assertIn("3B82F6", slides.upper())  # the accent header fill

    def test_documents_report_their_palette(self):
        settings = self.make_settings()
        tool = DocArchitectTool(settings)
        import asyncio

        docx = asyncio.run(
            tool.safe_execute(
                {
                    "action": "create_docx",
                    "filename": "themed.docx",
                    "content": {"title": "T", "palette": "Modern Dark", "blocks": []},
                }
            )
        )
        self.assertEqual(docx["palette"], "modern_dark")
        pdf = asyncio.run(
            tool.safe_execute(
                {
                    "action": "create_pdf",
                    "filename": "themed.pdf",
                    "content": {"title": "T", "palette": "Vibrant Tech", "sections": []},
                }
            )
        )
        self.assertEqual(pdf["palette"], "vibrant_tech")

    def test_tutor_runs_in_creative_mode_with_a_style_guide(self):
        settings = self.make_settings()
        brain = StubBrain("## 1. From first principles\nok")
        tool = ResearchTutorTool(settings, router=brain)
        import asyncio

        result = asyncio.run(tool.safe_execute({"action": "pro_tutor", "topic": "hepatitis"}))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["mode"], "creative")
        self.assertEqual(brain.modes[0], "creative")
        self.assertIn("Creative direction", brain.prompts[0])
        self.assertIn("Clean Medical", brain.prompts[0])

    def test_orchestrator_shares_one_director_with_every_tool(self):
        settings = self.make_settings()
        orchestrator = SovereignOrchestrator(settings=settings, router=FakeRouter([]))
        self.assertIn("creative", orchestrator.stats())
        for name in ("doc_architect", "game_3d_studio", "media_bridge", "research_tutor"):
            tool = orchestrator._resolve_tool(name)
            self.assertIs(tool.director, orchestrator.director, name)

    def test_tools_inventory_mentions_the_creative_director(self):
        from main import build_system, describe_tools

        settings = self.make_settings()
        system = build_system(settings)
        try:
            text = describe_tools(system)
        finally:
            system["memory"].close()
        self.assertIn("creative director", text)
        self.assertIn("clean_medical", text)


class FakeRouter:
    """Scripted brain for the orchestrator wiring test."""

    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.last_provider = "fake:test"

    def require_provider(self):
        return None

    async def aplan_tool_call(self, **kwargs):
        if not self.decisions:
            return {"type": "final", "content": "done"}
        return self.decisions.pop(0)

    async def arepair_code(self, task, code, stderr, past_fixes=None):
        return code

    def decide_skill_promotion(self, task, code, stdout=""):
        return {"promote": False, "reason": "test"}

    def health(self):
        return {"providers": ["fake"]}


class TestOrchestratorWiring(Stage2Mixin, unittest.TestCase):
    def build(self, router=None):
        settings = self.make_settings()
        return SovereignOrchestrator(settings=settings, router=router or FakeRouter([]))

    def test_all_stage2_tools_are_registered(self):
        orchestrator = self.build()
        names = [schema["name"] for schema in orchestrator.available_tools()]
        for expected in (
            "code_sandbox",
            "doc_architect",
            "game_3d_studio",
            "media_bridge",
            "research_tutor",
        ):
            self.assertIn(expected, names)
        self.assertEqual(orchestrator.tool_errors, [])
        self.assertIn("doc_architect", orchestrator.stats()["tools"])

    def test_orchestrator_runs_a_document_tool_call(self):
        decision = {
            "type": "tool_call",
            "tool": "doc_architect",
            "arguments": {
                "action": "create_docx",
                "filename": "from-loop.docx",
                "content": {"title": "Built by the loop"},
            },
        }
        orchestrator = self.build(FakeRouter([decision, {"type": "final", "content": "file made"}]))
        report = orchestrator.run_goal_sync("make me a document")
        self.assertTrue(report["ok"])
        self.assertTrue(report["steps"][0]["ok"])
        self.assertTrue(
            (Path(orchestrator.settings.docs_dir) / "from-loop.docx").is_file()
        )

    def test_orchestrator_runs_a_unity_tool_call(self):
        decision = {
            "type": "tool_call",
            "tool": "game_3d_studio",
            "arguments": {"action": "generate_unity_script", "unity": {"template": "rotator"}},
        }
        orchestrator = self.build(FakeRouter([decision, {"type": "final", "content": "script ready"}]))
        report = orchestrator.run_goal_sync("give me a rotating object script")
        self.assertTrue(report["ok"])
        self.assertTrue(report["steps"][0]["ok"])
        self.assertTrue((Path(orchestrator.settings.unity_dir) / "Rotator.cs").is_file())

    def test_tool_inventory_lists_everything(self):
        from main import describe_tools, build_system

        settings = self.make_settings()
        system = build_system(settings)
        try:
            text = describe_tools(system)
        finally:
            system["memory"].close()
        for name in ("code_sandbox", "doc_architect", "game_3d_studio", "media_bridge", "research_tutor"):
            self.assertIn(name, text)
        self.assertIn("active skills", text)

    def test_media_tool_degrades_without_a_worker(self):
        orchestrator = self.build()
        tool = orchestrator._resolve_tool("media_bridge")
        result = tool.execute_sync(action="generate_image", prompt="x")
        self.assertFalse(result["ok"])
        self.assertIn("COLAB_WORKER_URL", result["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
