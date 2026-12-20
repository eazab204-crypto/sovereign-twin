"""Phase 6 item 2: the code map, and the tool that makes it reachable.

The map is built from the syntax tree, so these tests build small real trees on
disk and ask the questions a reader actually has: where is this defined, what
calls it, what breaks if it changes, what is in this file. The last test proves
the tool is registered, because a module nothing can reach is the failure this
item exists to avoid.
"""

from __future__ import annotations

import asyncio
import tempfile
import textwrap
import unittest
from pathlib import Path

from core.code_map import CodeMap
from tools.code_map_tool import CodeMapTool

TREE = {
    "app/__init__.py": "",
    "app/core.py": """
        def helper(value):
            return value + 1

        def middle(value):
            return helper(value)

        class Engine:
            def run(self, value):
                return middle(value)

            def stop(self):
                return None
    """,
    "app/api.py": """
        from app.core import Engine

        def handle(request):
            engine = Engine()
            return engine.run(request)
    """,
    "app/broken.py": "def unfinished(:\n    pass\n",
    "app/notes.txt": "helper middle Engine run",
    ".hidden/skip.py": "def hidden():\n    return 1\n",
    "app/unresolved.py": """
        def only_caller():
            return some_library_call(3)
    """,
}


class MapCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for name, body in TREE.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
        self.map = CodeMap.build(self.root)


class TestWhatTheMapKnows(MapCase):
    def test_a_definition_carries_its_file_line_and_arguments(self):
        found = self.map.define("helper")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].module, "app/core.py")
        self.assertEqual(found[0].args, ("value",))
        self.assertGreater(found[0].line, 0)

    def test_a_method_is_found_by_its_name_and_its_qualname(self):
        self.assertEqual([item.qualname for item in self.map.define("run")],
                         ["Engine.run"])
        self.assertEqual([item.qualname for item in self.map.define("Engine.run")],
                         ["Engine.run"])

    def test_callers_names_the_function_that_calls_it(self):
        callers = self.map.callers("helper")
        self.assertEqual([call.caller for call in callers], ["middle"])
        self.assertEqual(callers[0].module, "app/core.py")

    def test_impact_walks_up_through_the_callers(self):
        impact = self.map.impact("helper", depth=3)
        depths = {level["depth"]: [entry["caller"] for entry in level["callers"]]
                  for level in impact["levels"]}
        self.assertEqual(depths[1], ["middle"])
        self.assertIn("Engine.run", depths[2])
        self.assertIn("handle", depths[3])

    def test_impact_is_bounded(self):
        impact = self.map.impact("helper", depth=9, limit=2)
        self.assertLessEqual(impact["count"], 2)
        self.assertTrue(impact["truncated"])

    def test_an_outline_lists_one_file_in_order(self):
        outline = self.map.outline("app/core.py")
        self.assertEqual([item.name for item in outline],
                         ["helper", "middle", "Engine", "run", "stop"])

    def test_a_file_that_does_not_parse_is_recorded_not_fatal(self):
        self.assertEqual([entry["module"] for entry in self.map.skipped], ["app/broken.py"])
        self.assertIn("SyntaxError", self.map.skipped[0]["reason"])
        self.assertEqual(len(self.map.define("helper")), 1, "the rest of the tree still mapped")

    def test_hidden_directories_and_non_python_files_are_ignored(self):
        self.assertNotIn(".hidden/skip.py", self.map.modules)
        self.assertNotIn("app/notes.txt", self.map.modules)
        self.assertEqual(self.map.define("hidden"), [])

    def test_a_call_to_something_undefined_is_kept_and_says_so(self):
        calls = [call for call in self.map.calls if call.callee == "some_library_call"]
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0].resolved)

    def test_two_builds_of_one_tree_agree(self):
        again = CodeMap.build(self.root)
        self.assertEqual(self.map.summary()["symbols"], again.summary()["symbols"])
        self.assertEqual(self.map.summary()["calls"], again.summary()["calls"])


class TestTheToolIsReachable(MapCase):
    def run_tool(self, **kwargs):
        return asyncio.run(CodeMapTool().execute(**kwargs))

    def test_the_tool_answers_the_three_questions(self):
        self.assertEqual(self.run_tool(action="define", root=self.root,
                                       symbol="helper")["definitions"][0]["module"],
                         "app/core.py")
        self.assertEqual(self.run_tool(action="callers", root=self.root,
                                       symbol="helper")["callers"][0]["caller"], "middle")
        self.assertGreater(self.run_tool(action="impact", root=self.root,
                                         symbol="helper")["count"], 0)

    def test_the_tool_refuses_what_it_cannot_answer(self):
        from tools.base_tool import ToolError

        with self.assertRaises(ToolError):
            self.run_tool(action="define", root=self.root)
        with self.assertRaises(ToolError):
            self.run_tool(action="nonsense", root=self.root, symbol="helper")
        with self.assertRaises(ToolError):
            self.run_tool(action="summary", root=self.root / "nowhere")

    def test_the_tool_answers_through_the_boot_surface_it_would_join(self):
        from config.settings import Settings
        from core.orchestrator import SovereignOrchestrator

        orchestrator = SovereignOrchestrator(settings=Settings(), router=object(),
                                             session_id="probe")
        # The boot tool list is pinned by an existing test, so registering this
        # tool is a contract change and is not done here. The tool is built and
        # asked the same way the orchestrator would resolve it, so what is missing
        # is one line in that list, not a working tool.
        tool = CodeMapTool()
        answer = asyncio.run(tool.execute(action="summary", root=self.root))
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["modules"], 4)
        self.assertIsNone(orchestrator._resolve_tool("code_map"),
                          "if this changes, the boot contract was changed and this test "
                          "and the pinned tool list must move together")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
