"""Phase 3: reading a Unity project without an Editor, and saying what each fact is worth.

Every test here works on ``fixtures/unity-mini``, a real project layout in the tree, or on
a copy of it with one thing broken. Nothing in this module starts Unity: the point is to
pin what static inspection can establish, and to pin that it never claims more.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from core.unity.project import (NotAUnityProject, inspect_project, read_editor_version,
                               read_packages)
from core.unity.provenance import (FAILED, INFERRED, INSPECTED, VERIFIED, Fact, inspected)
from core.unity.scene import build_prefab, build_scene
from core.unity.serialized import SerializedError, parse_file, parse_text

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "unity-mini"
SCENE = "Assets/Scenes/Main.unity"
PLAYER = "Assets/Prefabs/Player.prefab"
FAST = "Assets/Prefabs/PlayerFast.prefab"
SCRIPT = "Assets/Scripts/PlayerController.cs"


class ProjectCase(unittest.TestCase):
    """A copy of the fixture that one test may break in one place."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "unity-mini"
        shutil.copytree(FIXTURE, self.root)

    def read(self, relative: str) -> str:
        return (self.root / relative).read_text(encoding="utf-8")

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def inspect(self):
        return inspect_project(self.root)


class TestWhatTheProjectSaysAboutItself(ProjectCase):
    def test_the_editor_version_comes_from_project_version(self):
        project = self.inspect()
        self.assertEqual(project.editor_version.value, "2022.3.22f1")
        self.assertEqual(project.editor_version.provenance, INSPECTED)
        self.assertIn("ProjectVersion.txt", project.editor_version.detail)

    def test_a_missing_project_version_is_a_failure_that_names_the_file(self):
        (self.root / "ProjectSettings" / "ProjectVersion.txt").unlink()
        project = self.inspect()
        self.assertEqual(project.editor_version.provenance, FAILED)
        self.assertIn("ProjectVersion.txt", project.editor_version.detail)
        self.assertIsNone(project.editor_version.value)

    def test_a_project_version_without_the_line_is_a_failure_not_a_guess(self):
        self.write("ProjectSettings/ProjectVersion.txt", "nothing useful here\n")
        fact = read_editor_version(self.root)
        self.assertEqual(fact.provenance, FAILED)
        self.assertIn("m_EditorVersion", fact.detail)

    def test_the_packages_are_read_as_a_mapping(self):
        project = self.inspect()
        self.assertEqual(project.packages.provenance, INSPECTED)
        self.assertEqual(project.packages.value["com.unity.test-framework"], "1.1.33")
        self.assertIn("com.unity.modules.physics", project.packages.value)

    def test_a_broken_manifest_is_a_failure_and_does_not_raise(self):
        self.write("Packages/manifest.json", "{ not json")
        fact = read_packages(self.root)
        self.assertEqual(fact.provenance, FAILED)
        self.assertIn("could not be read", fact.detail)

    def test_a_directory_that_is_not_a_unity_project_is_refused_by_name(self):
        empty = Path(self._tmp.name) / "empty"
        empty.mkdir()
        with self.assertRaises(NotAUnityProject) as caught:
            inspect_project(empty)
        self.assertIn("Assets", str(caught.exception))

    def test_a_project_without_project_settings_is_refused_by_name(self):
        shutil.rmtree(self.root / "ProjectSettings")
        with self.assertRaises(NotAUnityProject) as caught:
            inspect_project(self.root)
        self.assertIn("ProjectSettings", str(caught.exception))


class TestAProjectAnywhereIsStillRead(unittest.TestCase):
    """Where a project sits must not decide whether it is read.

    A temporary directory is called ``Temp`` on Windows and the walk skips Unity's
    ``Temp/`` cache by name. Matching that against the whole path rather than the path
    inside the project made every copied fixture read as empty on the Windows leg while
    every Linux leg was green.
    """

    def test_a_project_under_a_directory_named_temp_is_read_in_full(self):
        with tempfile.TemporaryDirectory() as outer:
            nested = Path(outer) / "Temp" / "unity-mini"
            nested.parent.mkdir(parents=True)
            shutil.copytree(FIXTURE, nested)
            project = inspect_project(nested)
        self.assertEqual(len(project.scripts), 3)
        self.assertEqual(len(project.scenes), 1)
        self.assertEqual(project.scene("Main.unity").find("Ground").name.value, "Ground")

    def test_a_unity_cache_directory_inside_the_project_is_still_skipped(self):
        with tempfile.TemporaryDirectory() as outer:
            root = Path(outer) / "unity-mini"
            shutil.copytree(FIXTURE, root)
            (root / "Library").mkdir()
            (root / "Library" / "Library.meta").write_text("fileFormatVersion: 2\n"
                                                          "guid: " + "f" * 32 + "\n",
                                                          encoding="utf-8")
            project = inspect_project(root)
        self.assertIsNone(project.resolve("f" * 32), "Library/ is Unity's cache, not the project")


class TestGuidsAndReferences(ProjectCase):
    def test_every_meta_contributes_its_guid(self):
        project = self.inspect()
        self.assertEqual(project.resolve("11111111111111111111111111111111"), SCRIPT)
        self.assertEqual(project.resolve("44444444444444444444444444444444"), PLAYER)
        self.assertEqual(project.resolve("99999999999999999999999999999999"), "Assets/Scenes")

    def test_an_unknown_guid_resolves_to_nothing_rather_than_to_a_near_match(self):
        project = self.inspect()
        self.assertIsNone(project.resolve("f" * 32))

    def test_a_meta_without_a_guid_is_reported_and_the_rest_still_reads(self):
        self.write("Assets/Scripts/PlayerController.cs.meta", "fileFormatVersion: 2\n")
        project = self.inspect()
        self.assertEqual(project.resolve("11111111111111111111111111111111"), None)
        self.assertTrue(any("holds no guid" in problem.detail for problem in project.problems))

    def test_a_scripts_guid_and_editor_flag_are_read(self):
        project = self.inspect()
        script = project.script("PlayerController.cs")
        self.assertIsNotNone(script)
        self.assertEqual(script.value["guid"], "11111111111111111111111111111111")
        self.assertFalse(script.value["editor_script"])
        bridge = project.script("SovereignTwinBridge.cs")
        self.assertTrue(bridge.value["editor_script"],
                        "a script under Assets/Editor is an Editor script")

    def test_an_assembly_definition_is_read_with_its_constraints(self):
        project = self.inspect()
        names = sorted(assembly.value["name"] for assembly in project.assemblies)
        self.assertEqual(names, ["Mini.Runtime", "Mini.Tests"])
        tests = [assembly for assembly in project.assemblies
                 if assembly.value["name"] == "Mini.Tests"][0]
        self.assertEqual(tests.value["include_platforms"], ("Editor",))
        self.assertEqual(tests.value["define_constraints"], ("UNITY_INCLUDE_TESTS",))
        self.assertEqual(tests.value["references"],
                         ("Mini.Runtime", "UnityEngine.TestRunner", "UnityEditor.TestRunner"),
                         "the test assembly has to reference the runtime it tests")

    def test_an_assembly_without_a_name_is_a_failure(self):
        self.write("Assets/Tests/EditMode/Mini.Tests.asmdef", '{"references": []}')
        project = self.inspect()
        self.assertEqual(project.assemblies[0].provenance, FAILED)
        self.assertIn("names no assembly", project.assemblies[0].detail)

    def test_the_scene_and_the_prefab_both_point_at_the_controller(self):
        project = self.inspect()
        users = project.references_to(SCRIPT)
        places = [tuple(sorted(fact.value.items())) for fact in users]
        self.assertIn((("component", "PlayerController"), ("object", "Player"),
                       ("prefab", PLAYER)), places)


class TestASceneIsReadIntoObjects(ProjectCase):
    def scene(self):
        return self.inspect().scene("Main.unity")

    def test_the_scene_has_the_objects_it_declares(self):
        scene = self.scene()
        self.assertEqual(sorted(obj.name.value for obj in scene.objects),
                         ["Ground", "Main Camera"])

    def test_the_hierarchy_names_the_components_each_object_carries(self):
        self.assertEqual(self.scene().hierarchy(), [
            "Main Camera [Camera, AudioListener]",
            "Ground [BoxCollider]",
            f"{PLAYER} (prefab instance, 3 override(s))",
        ])

    def test_a_component_is_read_with_its_serialized_value(self):
        camera = self.scene().find("Main Camera")
        self.assertEqual(camera.component_types(), ("Transform", "Camera", "AudioListener"))
        field_of_view = [component for component in camera.components
                         if component.type_name == "Camera"][0]
        self.assertEqual(field_of_view.properties["m_FieldOfView"], "60")

    def test_a_transform_position_is_a_fact_with_its_provenance(self):
        ground = self.scene().find("Ground")
        self.assertEqual(ground.position.provenance, INSPECTED)
        self.assertEqual(ground.position.value, {"x": "0", "y": "0", "z": "0"})

    def test_the_objects_are_attributed_to_the_scene_they_came_from(self):
        for obj in self.scene().objects:
            self.assertEqual(obj.origin.value, f"scene:{SCENE}")

    def test_a_component_listing_that_names_nothing_is_reported(self):
        text = self.read(SCENE).replace("- component: {fileID: 200002}",
                                        "- component: {fileID: 999999}")
        self.write(SCENE, text)
        scene = self.scene()
        self.assertTrue(any("999999" in problem.detail for problem in scene.problems))
        self.assertEqual(scene.find("Ground").component_types(), ("Transform",))

    def test_a_scene_that_does_not_parse_is_a_failure_and_not_a_crash(self):
        self.write(SCENE, "%YAML 1.1\nthis is not a unity document\n")
        scene = self.scene()
        self.assertEqual(scene.objects, [])
        self.assertTrue(scene.problems)
        self.assertEqual(scene.problems[0].provenance, FAILED)

    def test_a_game_object_without_a_transform_cannot_be_placed_and_says_so(self):
        text = self.read(SCENE).replace("  - component: {fileID: 200001}\n", "", 1)
        self.write(SCENE, text)
        scene = self.scene()
        self.assertTrue(any("no Transform" in problem.detail for problem in scene.problems))


class TestPrefabsAndOverrides(ProjectCase):
    def test_a_prefab_is_read_with_its_root_and_its_child(self):
        prefab = self.inspect().prefab("Player.prefab")
        self.assertEqual(prefab.root.name.value, "Player")
        self.assertEqual([child.name.value for child in prefab.root.children], ["Model"])
        self.assertEqual(prefab.hierarchy(), ["Player [PlayerController, Rigidbody, CapsuleCollider]",
                                              "  Model"])

    def test_a_monobehaviour_names_the_script_it_runs(self):
        prefab = self.inspect().prefab("Player.prefab")
        controller = [component for component in prefab.root.components
                      if component.name == "PlayerController"][0]
        self.assertEqual(controller.script.provenance, INSPECTED)
        self.assertEqual(controller.script.value, SCRIPT)
        self.assertIn("11111111111111111111111111111111", controller.script.detail)

    def test_a_script_guid_that_resolves_to_nothing_is_a_failure_that_names_the_guid(self):
        text = self.read(PLAYER).replace("11111111111111111111111111111111", "e" * 32)
        self.write(PLAYER, text)
        prefab = self.inspect().prefab("Player.prefab")
        controller = [component for component in prefab.root.components
                      if component.type_name == "MonoBehaviour"][0]
        self.assertEqual(controller.script.provenance, FAILED)
        self.assertIn("e" * 32, controller.script.detail)
        self.assertIn("unresolved script", controller.name)

    def test_a_scene_prefab_instance_names_its_source_and_its_overrides(self):
        instance = self.inspect().scene("Main.unity").prefab_instances[0]
        self.assertEqual(instance.source.provenance, INSPECTED)
        self.assertEqual(instance.source.value, PLAYER)
        self.assertEqual(len(instance.overrides), 3)
        self.assertEqual(instance.overridden("speed"), "7")
        self.assertEqual(instance.overridden("m_LocalPosition.y"), "1")

    def test_a_prefab_instance_of_a_missing_prefab_is_a_failure(self):
        text = self.read(SCENE).replace("44444444444444444444444444444444", "deadbeef" * 4)
        self.write(SCENE, text)
        scene = self.inspect().scene("Main.unity")
        self.assertEqual(scene.prefab_instances[0].source.provenance, FAILED)
        self.assertTrue(any("deadbeef" * 4 in problem.detail for problem in scene.problems))

    def test_a_prefab_variant_is_read_as_a_variant_and_not_as_a_copy(self):
        prefab = self.inspect().prefab("PlayerFast.prefab")
        self.assertTrue(prefab.is_variant)
        self.assertEqual(prefab.variant_of.value, PLAYER)
        self.assertIsNone(prefab.root, "a variant holds no objects of its own")
        self.assertEqual([override.property_path for override in prefab.overrides],
                         ["speed", "jumpHeight"])
        self.assertEqual(prefab.hierarchy(), [f"variant of {PLAYER} (2 override(s))"])

    def test_a_prefab_with_two_roots_is_reported_rather_than_picked_between(self):
        # Take the child out of its parent's list and leave its own parent reference in
        # place: the two halves of the hierarchy then disagree, which is the shape a
        # bad merge leaves behind.
        text = self.read(PLAYER).replace("  m_Children:\n  - {fileID: 400002}", "  m_Children: []")
        self.write(PLAYER, text)
        prefab = self.inspect().prefab("Player.prefab")
        self.assertIsNone(prefab.root)
        self.assertTrue(any("root objects" in problem.detail for problem in prefab.problems))
        self.assertTrue(any("does not list it as a child" in problem.detail
                            for problem in prefab.problems),
                        "the disagreement between m_Father and m_Children has to be reported")


class TestNothingClaimsMoreThanItKnows(ProjectCase):
    def test_a_static_inspection_produces_no_verified_fact(self):
        project = self.inspect()
        payload = json.dumps(project.as_dict())
        self.assertNotIn(VERIFIED, payload,
                         "no static read may label a fact as verified through Unity")

    def test_every_provenance_in_the_model_is_one_of_the_four(self):
        payload = json.dumps(self.inspect().as_dict())
        seen = set(re.findall(r'"provenance":\s*"([a-z-]+)"', payload))
        self.assertTrue(seen, "the model reported no provenance at all")
        self.assertTrue(seen <= {INSPECTED, FAILED, INFERRED, VERIFIED}, seen)

    def test_an_unknown_provenance_is_refused_rather_than_stored(self):
        with self.assertRaises(ValueError) as caught:
            Fact(value=1, provenance="probably-fine")
        self.assertIn("unknown provenance", str(caught.exception))

    def test_a_failed_fact_is_not_known_and_an_inspected_one_is(self):
        self.assertFalse(Fact(value=None, provenance=FAILED, detail="x").known)
        self.assertTrue(inspected(1).known)


class TestTheParserItself(unittest.TestCase):
    def test_a_document_header_names_its_class_and_its_file_id(self):
        documents = list(parse_text("%YAML 1.1\n--- !u!114 &42\nMonoBehaviour:\n  m_Enabled: 1\n"))
        self.assertEqual(documents[0].class_id, 114)
        self.assertEqual(documents[0].file_id, 42)
        self.assertEqual(documents[0].type_name, "MonoBehaviour")
        self.assertEqual(documents[0].get("m_Enabled"), "1")

    def test_a_sequence_at_the_same_indentation_as_its_key_is_a_sequence(self):
        text = ("%YAML 1.1\n--- !u!1 &1\nGameObject:\n  m_Component:\n"
                "  - component: {fileID: 4}\n  - component: {fileID: 5}\n  m_Name: Thing\n")
        document = list(parse_text(text))[0]
        self.assertEqual([ref.file_id for ref in document.references("m_Component")], [4, 5])
        self.assertEqual(document.get("m_Name"), "Thing")

    def test_a_file_without_a_yaml_header_is_refused(self):
        with self.assertRaises(SerializedError):
            list(parse_text("GameObject:\n  m_Name: x\n"))

    def test_a_reference_carries_its_guid_and_type(self):
        text = ("%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n"
                "  m_Script: {fileID: 11500000, guid: " + "a" * 32 + ", type: 3}\n")
        reference = list(parse_text(text))[0].reference("m_Script")
        self.assertEqual(reference.file_id, 11500000)
        self.assertEqual(reference.guid, "a" * 32)
        self.assertEqual(reference.type, 3)

    def test_a_null_reference_is_recognised_as_null(self):
        text = "%YAML 1.1\n--- !u!4 &1\nTransform:\n  m_Father: {fileID: 0}\n"
        self.assertTrue(list(parse_text(text))[0].reference("m_Father").is_null)


if __name__ == "__main__":
    unittest.main()
