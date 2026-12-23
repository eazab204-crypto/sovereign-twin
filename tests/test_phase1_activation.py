"""Which control Enter would activate, and the identifiers the answer rests on.

Two things are proved here and they are different in kind.

The first is a set of constants. The layer used to read ``30016`` as
"``UIA_IsDefaultPropertyId``". There is no such property: 30016 is
``UIA_IsControlElementPropertyId``, and the automation-element property table has no
default-button property at all. Three pattern-availability identifiers and most of the
control-type table were wrong in the same way - off by a few, or off by one from 50012
onward - and every one of them was a number recalled rather than read. These tests pin
the values to the SDK definitions, so the next "correction" from memory fails here.

The second is the decision: given what the platform can see, which control would Enter
press, and when is the answer too weak to act on. That is a pure function, so it is
tested without a desktop - and the platform layer is tested separately for reporting
what it actually saw rather than what it assumed.
"""

from __future__ import annotations

import ast
import queue
import threading
import unittest

from core.host import activation, gui, uia, winapi


def button(name: str, *, focused: bool = False, enabled: bool = True):
    return {"role": "button", "name": name, "automation_id": name.replace(" ", ""),
            "rect": {"left": 0, "top": 0, "width": 90, "height": 24},
            "enabled": enabled, "visible": True, "patterns": ["invoke"],
            "focused": focused, "children": []}


def edit(name: str = "Notes"):
    return {"role": "edit", "name": name, "automation_id": "notes",
            "rect": {"left": 0, "top": 40, "width": 200, "height": 24},
            "enabled": True, "visible": True, "patterns": ["value", "text"],
            "focused": True, "children": []}


class TestTheIdentifiersAreTheSdkValues(unittest.TestCase):
    """Every identifier this layer reads, against the definition it claims to be."""

    def test_the_control_type_table_matches_the_sdk(self):
        # UIAutomationClient.idl, module UIA_ControlTypeIds. The table used to be off
        # by one from 50012 onward: ProgressBar read as RadioButton, Tree as TreeItem,
        # Document as DataItem, and Window as SplitButton - so a window was classified
        # as an activatable control.
        expected = {50000: "button", 50004: "edit", 50007: "listitem",
                    50008: "list", 50011: "menuitem", 50012: "progressbar",
                    50013: "radiobutton", 50020: "text", 50023: "tree",
                    50024: "treeitem", 50028: "datagrid", 50029: "dataitem",
                    50030: "document", 50031: "splitbutton", 50032: "window",
                    50033: "pane", 50037: "titlebar", 50038: "separator"}
        for identifier, name in expected.items():
            self.assertEqual(uia.CONTROL_TYPES.get(identifier), name,
                             f"{identifier} is not {name}")

    def test_the_pattern_properties_match_the_sdk(self):
        # UIAutomationClient.idl, module UIA_PropertyIds.
        self.assertEqual(uia.PATTERN_PROPERTIES["invoke"], 30031)
        self.assertEqual(uia.PATTERN_PROPERTIES["value"], 30043)
        self.assertEqual(uia.PATTERN_PROPERTIES["selection_item"], 30036)
        self.assertEqual(uia.PATTERN_PROPERTIES["toggle"], 30041)
        self.assertEqual(uia.PATTERN_PROPERTIES["expand_collapse"], 30028)
        self.assertEqual(uia.PATTERN_PROPERTIES["text"], 30040)
        self.assertEqual(uia.PATTERN_PROPERTIES["legacy"], 30090)

    def test_30016_is_not_a_default_button_property(self):
        # The defect this round exists for: 30016 is UIA_IsControlElementPropertyId.
        # The module must not read it as anything else, and must not carry a
        # default-button reader at all - there is no property for one.
        self.assertNotIn(30016, set(uia.PATTERN_PROPERTIES.values()))
        self.assertNotIn(30016, {uia.IS_DIALOG_PROPERTY_ID,
                                 uia.LEGACY_STATE_PROPERTY_ID})
        self.assertFalse(hasattr(uia, "_is_default"),
                         "the invented default-button reader is back")

    def test_the_dialog_and_legacy_identifiers_are_the_sdk_values(self):
        self.assertEqual(uia.IS_DIALOG_PROPERTY_ID, 30174)     # UIA_IsDialogPropertyId
        self.assertEqual(uia.LEGACY_STATE_PROPERTY_ID, 30096)  # LegacyIAccessibleState
        self.assertEqual(uia.STATE_SYSTEM_DEFAULT, 0x100)      # MSAA object state

    def test_the_dialog_manager_constants_are_the_sdk_values(self):
        self.assertEqual(winapi.DM_GETDEFID, 0x0400)   # WM_USER+0
        self.assertEqual(winapi.DC_HASDEFID, 0x534B)
        self.assertEqual(winapi.IDOK, 1)
        self.assertEqual(winapi.SMTO_ABORTIFHUNG, 0x0002)


        # The native suite builds its dialogs from a DLGTEMPLATE, and both of these
        # stopped the first real Windows run: the template's id field is a WORD, so -1
        # has to travel as 0xFFFF, and the style is a DWORD, not a WORD. Neither can be
        # exercised here, but the bytes can.
        with self.subTest(guard="a dialog template can be built at all"):
            import struct

            from tests.test_phase1_uia_windows import _item, _template

            item = _item(-1, 0x0082, "static", 10, 10, 300, 20, 0x50000000)
            self.assertEqual(struct.unpack("<I", item[:4])[0], 0x50000000)
            self.assertEqual(struct.unpack("<H", item[16:18])[0], 0xFFFF,
                             "the no-id value has to be packed as a WORD, not as -1")
            template = _template("t", [item])
            self.assertEqual(struct.unpack("<I", template[:4])[0] & 0x80000000,
                             0x80000000, "WS_POPUP has to survive as a DWORD")
            self.assertEqual(struct.unpack("<H", template[8:10])[0], 1,
                             "the control count is a WORD")

        with self.subTest(guard="the native tests call methods that exist"):
            # Two failures on real Windows were of this shape: a test called
            # ActivationDialog.focused_handle, which had been added to the other dialog
            # class, and a missing method is an AttributeError at run time on the only
            # machine that can run it. The names are checked here instead.
            from tests.test_phase1_uia_windows import ActivationDialog, TestRealComApartment

            for name in ("focus", "focused_handle", "focused_control_id", "default_id",
                         "control_id_of", "control_text", "control_id_by_caption",
                         "bring_forward", "foreground", "pump", "close"):
                self.assertTrue(hasattr(ActivationDialog, name),
                                f"ActivationDialog has no {name}()")
            # Every COM test has to own the apartment it needs and restore it.
            self.assertTrue(hasattr(TestRealComApartment, "setUp"),
                            "the COM tests share the process's apartment state")
            # The forcing helper went with the product fix: a thread is now put into an
            # apartment by asking for one and gives it back in a finally, so what the COM
            # tests need is a thread runner, not a drop-to-zero loop.
            self.assertTrue(hasattr(TestRealComApartment, "_thread"),
                            "the COM tests have no way to run work on their own thread")
            self.assertFalse(hasattr(TestRealComApartment, "_clean_thread"),
                             "the drop-to-zero forcing loop is back")

        with self.subTest(guard="the generated comtypes module is imported in one place"):
            import inspect
            from pathlib import Path

            from core.host import uia as uia_module

            helper = inspect.getsource(uia_module._uiautomation_client)
            self.assertIn("comtypes.gen", helper)
            whole = Path("core/host/uia.py").read_text(encoding="utf-8")
            self.assertEqual(
                whole.count("from comtypes.gen import"),
                helper.count("from comtypes.gen import"),
                "a generated comtypes module is imported outside _uiautomation_client, "
                "which is the line a fresh machine fails on")
            offenders = [f"{path.name}:{number}"
                         for path in sorted(Path("core/host").glob("*.py"))
                         if path.name != "uia.py"
                         for number, line in enumerate(
                             path.read_text(encoding="utf-8").splitlines(), 1)
                         if "comtypes.gen" in line]
            self.assertEqual(offenders, [], "another module imports a generated module")
    def test_an_element_carries_no_default_flag_it_was_never_given(self):
        class Fake:
            CurrentControlType = 50000
            CurrentName = "Delete"
            CurrentAutomationId = "DeleteButton"
            CurrentIsEnabled = True
            CurrentIsOffscreen = False

            def GetCurrentPropertyValue(self, identifier):
                return False

        element = uia._element(Fake())
        self.assertEqual(element["role"], "button")
        self.assertNotIn("default", element,
                         "an element claims a default-button flag again")


class TestWhichControlEnterWouldActivate(unittest.TestCase):
    """The order the platform uses, and every way the answer can be too weak."""

    def _resolve(self, *, focused=None, observation=None, key="Enter", buttons=None):
        return activation.resolve(key, (), focused=focused,
                                  observation=observation, window_title="Confirm",
                                  buttons=buttons)

    def test_a_focused_push_button_does_not_take_enter_from_the_default(self):
        # The rule this replaces said a focused push button is what Enter presses. The
        # native suite showed otherwise on a real desktop: with Cancel focused and OK the
        # default, a real Enter activated OK. Enter presses the default; Space presses the
        # focused button. Windows is the arbiter of what Windows does.
        target = self._resolve(focused=button("Cancel", focused=True),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True,
                                   default=button("Delete"), default_source="dm_getdefid",
                                   buttons_present=True))
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual(target.control["name"], "Delete")
        self.assertFalse(target.asks)
        self.assertEqual(target.focused["name"], "Cancel",
                         "the focused button is still recorded, it is just not the target")
        self.assertIn("Space", target.reason)

    def test_a_focused_push_button_with_no_default_and_no_ok_asks(self):
        # Enter sends WM_COMMAND IDOK when there is no default. With no OK button there
        # is nothing to name, and naming the focused button would be a guess - the
        # dangerous kind, because a focused Cancel is not what Enter presses.
        target = self._resolve(focused=button("Cancel", focused=True),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=None,
                                   buttons_present=True))
        self.assertEqual(target.kind, activation.UNKNOWN)
        self.assertTrue(target.asks)

    def test_a_focused_push_button_with_no_default_falls_back_to_ok(self):
        # Microsoft's default-processing table: Enter sends WM_COMMAND with IDOK when
        # the dialog has no default button. That is a real target, and naming it is what
        # stops a destructive OK being pressed without a question.
        target = self._resolve(
            focused=button("Cancel", focused=True),
            observation=activation.EnterObservation(
                available=True, dialog=True, default=None, buttons_present=True),
            buttons=[dict(button("OK"), control_id=1),
                     dict(button("Cancel"), control_id=2)])
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual(target.control["name"], "OK")
        self.assertEqual(target.source, "idok")
        self.assertFalse(target.asks)

    def test_a_focused_disabled_button_does_not_take_enter(self):
        target = self._resolve(focused=button("Cancel", enabled=False),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=button("Delete"),
                                   default_source="dm_getdefid", buttons_present=True))
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual(target.control["name"], "Delete")

    def test_a_text_field_leaves_enter_to_the_default_button(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=button("OK"),
                                   default_source="dm_getdefid", buttons_present=True))
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual(target.source, "dm_getdefid")

    def test_a_dialog_with_buttons_and_no_default_is_unknown(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, buttons_present=True))
        self.assertEqual(target.kind, activation.UNKNOWN)
        self.assertTrue(target.asks)

    def test_a_dialog_with_no_buttons_has_no_target(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, buttons_present=False))
        self.assertEqual(target.kind, activation.NO_ACTIVATION)
        self.assertFalse(target.asks)

    def test_a_window_that_is_not_a_dialog_has_no_default(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=False, buttons_present=True))
        self.assertEqual(target.kind, activation.NO_ACTIVATION)

    def test_two_sources_that_disagree_are_not_a_fact_to_pick_from(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=button("Delete"),
                                   default_source="dm_getdefid", buttons_present=True,
                                   conflict=True))
        self.assertEqual(target.kind, activation.UNKNOWN)
        self.assertTrue(target.asks)
        self.assertIn("disagree", target.reason)

    def test_a_window_that_contradicts_itself_is_unknown(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=False, default=button("Delete"),
                                   default_source="dm_getdefid", buttons_present=True))
        self.assertEqual(target.kind, activation.UNKNOWN)

    def test_nothing_could_be_asked_and_there_are_buttons(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=False, buttons_present=True,
                                   reason="the window did not answer"))
        self.assertEqual(target.kind, activation.UNKNOWN)
        self.assertIn("did not answer", target.reason)

    def test_nothing_could_be_asked_and_there_are_no_buttons(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(available=False))
        self.assertEqual(target.kind, activation.NO_ACTIVATION)

    def test_no_observation_at_all_is_the_unknown_case(self):
        target = self._resolve(focused=edit(), observation=None)
        self.assertEqual(target.kind, activation.UNKNOWN)

    def test_a_multiline_text_control_keeps_enter(self):
        target = self._resolve(focused=edit(),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=button("Delete"),
                                   default_source="dm_getdefid", buttons_present=True,
                                   focused_takes_enter=True,
                                   focused_takes_enter_source="ES_MULTILINE"))
        self.assertEqual(target.kind, activation.FROM_FOCUS_TEXT)
        self.assertEqual(target.control["name"], "Notes")
        self.assertFalse(target.asks)
        self.assertIn("ES_MULTILINE", target.reason)

    def test_a_multiline_fact_about_a_button_focus_is_ignored(self):
        # The style only means something for a text control; a button that reported it
        # would be a provider bug, and the button rule still wins.
        target = self._resolve(focused=button("Cancel", focused=True),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True, default=button("Delete"),
                                   default_source="dm_getdefid", buttons_present=True,
                                   focused_takes_enter=True))
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)

    def test_the_multiline_fact_survives_the_report_shape(self):
        parsed = activation.EnterObservation.from_dict(
            {"available": True, "dialog": True, "focused_takes_enter": True,
             "focused_takes_enter_source": "ES_MULTILINE"})
        self.assertTrue(parsed.focused_takes_enter)
        self.assertEqual(parsed.focused_takes_enter_source, "ES_MULTILINE")

    def test_space_is_not_an_enter_question(self):
        self.assertIsNone(self._resolve(focused=button("OK", focused=True), key="space"))

    def test_a_report_that_is_not_a_report_is_not_trusted(self):
        self.assertFalse(activation.EnterObservation.from_dict(None).available)
        self.assertFalse(activation.EnterObservation.from_dict({"default": "Delete"}).default)
        parsed = activation.EnterObservation.from_dict(
            {"available": True, "dialog": True, "default": button("OK"),
             "default_source": "dm_getdefid", "buttons_present": True})
        self.assertEqual(parsed.default["name"], "OK")


class TestTheLayerFailsClosedOnEnter(unittest.TestCase):
    """The classification's side of the same question."""

    def test_an_unknown_activation_target_asks(self):
        key = gui.classify_key("Enter", focused=edit(),
                               activation=activation.ActivationTarget(
                                   kind=activation.UNKNOWN, focused=edit(),
                                   reason="nothing could say"))
        self.assertEqual(key.kind, gui.UNIDENTIFIED)
        self.assertTrue(key.destructive)
        self.assertTrue(key.asks)

    def test_a_destructive_default_is_judged_as_the_destructive_control(self):
        key = gui.classify_key("Enter", focused=edit(),
                               activation=activation.ActivationTarget(
                                   kind=activation.FROM_DIALOG_DEFAULT,
                                   control=button("Delete"), focused=edit(),
                                   reason="the default button is 'Delete'"))
        self.assertTrue(key.destructive)
        self.assertEqual(key.name, "delete")

    def test_the_effective_target_is_what_the_receipt_names(self):
        key = gui.classify_key("Enter", focused=edit(),
                               activation=activation.ActivationTarget(
                                   kind=activation.FROM_DIALOG_DEFAULT,
                                   control=button("Save"), focused=edit(),
                                   reason="the default button is 'Save'"))
        self.assertFalse(key.asks)
        self.assertEqual(key.name, "save")
        self.assertIn("default", key.reason)


class TestTheBackendReportsWhatItSaw(unittest.TestCase):
    """The platform side: an answer, or an honest refusal, and never a guess."""

    def test_the_windows_backend_defines_the_methods_the_layer_calls(self):
        # Both of these were once defined below a module-level helper instead of in the
        # class, so the class silently fell back to the base implementation.
        from core.host.win32 import WindowsBackend

        for name in ("enter_target", "control_text", "gui_tree", "children"):
            self.assertIn(name, vars(WindowsBackend),
                          f"WindowsBackend does not define {name}")

    def test_the_simulated_desktop_reports_what_a_test_declared(self):
        from core.host.simulated import simulated_host

        backend = simulated_host(windows=["Dialog"])
        handle = backend.list_windows()[0].handle
        reported = backend.enter_target(handle)
        self.assertFalse(reported["available"],
                         "a simulated window that declared nothing claimed an answer")
        backend.set_enter_target(handle, default=button("OK"), dialog=True)
        reported = backend.enter_target(handle, buttons_present=True)
        self.assertTrue(reported["available"])
        self.assertEqual(reported["default"]["name"], "OK")
        self.assertEqual(reported["default_source"], "dm_getdefid")
        self.assertTrue(reported["buttons_present"])


class _ApartmentStand:
    """A module-shaped object whose apartment answers a test can bend.

    It exposes what the native acceptance helpers ask of `core.host.uia` -
    `_apartment_type()`, `_state().owned` and `ensure_apartment()` - so the helpers can
    be driven with an apartment that is wrong in one specific way.
    """

    def __init__(self, *, kind="sta", owned=False, ok=True,
                 reason="the apartment was already initialised on this thread",
                 kind_after=None, owned_after=None):
        self.kind = kind
        self.owned = owned
        self.ok = ok
        self.reason = reason
        self.kind_after = kind if kind_after is None else kind_after
        self.owned_after = owned if owned_after is None else owned_after

    def _apartment_type(self):
        return self.kind, 0

    def _state(self):
        import types

        return types.SimpleNamespace(owned=self.owned)

    def ensure_apartment(self):
        self.kind = self.kind_after
        self.owned = self.owned_after
        return self.ok, self.reason


class TestTheComApartmentLifecycle(unittest.TestCase):
    """Who initialises the apartment, who gives it back, and how many times.

    The bug this replaces: `_automation()` called `comtypes.CoInitialize()` on every
    call, including the ones that found a cached object, and comtypes discards the
    HRESULT - so it could not tell "now initialised" from "already was", and nothing
    gave an apartment back on a worker thread this module had initialised itself.

    These tests use a fake ole32 and a fake comtypes, so they prove the *decision*:
    one initialisation per thread, one matching uninitialise, no initialisation when
    the apartment already exists, a refusal in a multi-threaded apartment, and no
    cached object after any failure. They do not prove COM itself - that is the native
    suite's business, and it is listed as not run.
    """

    def setUp(self):
        from core.host import uia as uia_module

        self.uia = uia_module
        self.calls = {"coinitialize": 0, "couninitialize": 0, "created": 0}
        self.apartment = ["none"]
        self.init_result = [uia_module.S_OK]
        self.create_fails = [False]
        self.threads = []

        self.addCleanup(self._restore)
        self._saved = (uia_module._on_windows, uia_module._apartment_type,
                       uia_module._coinitialize_ex, uia_module._co_uninitialize)
        uia_module._on_windows = lambda: True
        uia_module._apartment_type = lambda: (self.apartment[0],
                                              uia_module.S_OK if self.apartment[0] != "none"
                                              else uia_module.CO_E_NOTINITIALIZED)
        uia_module._coinitialize_ex = self._coinitialize
        uia_module._co_uninitialize = self._couninitialize
        # The state object is reused, not replaced. Replacing the thread-local drops the
        # real object for this thread, its destructor runs `release()`, and once the real
        # `_co_uninitialize` is back in place that is a real CoUninitialize on the main
        # thread - which is how the whole Windows suite reached the COM checks with no
        # apartment on the main thread while the native module on its own did not.
        state = uia_module._state()
        self._saved_state = (state.owned, state.automation, state.reason)
        state.owned = False
        state.automation = None
        state.reason = ""

        import sys
        import types

        fake_comtypes = types.ModuleType("comtypes")
        fake_client = types.ModuleType("comtypes.client")
        fake_client.CreateObject = self._create
        fake_gen = types.ModuleType("comtypes.gen")
        fake_uia = types.ModuleType("comtypes.gen.UIAutomationClient")
        fake_uia.CUIAutomation = object()
        fake_uia.IUIAutomation = object()
        # `import comtypes.client` needs the attribute on the parent package too.
        fake_comtypes.client = fake_client
        fake_comtypes.gen = fake_gen
        fake_gen.UIAutomationClient = fake_uia
        self._saved_modules = {name: sys.modules.get(name) for name in
                               ("comtypes", "comtypes.client", "comtypes.gen",
                                "comtypes.gen.UIAutomationClient")}
        sys.modules.update({"comtypes": fake_comtypes,
                            "comtypes.client": fake_client,
                            "comtypes.gen": fake_gen,
                            "comtypes.gen.UIAutomationClient": fake_uia})

    def _coinitialize(self, flags=None):
        self.calls["coinitialize"] += 1
        code = self.init_result[0]
        if code == self.uia.S_OK:
            self.apartment[0] = "sta"
        return code

    def _couninitialize(self):
        self.calls["couninitialize"] += 1
        self.apartment[0] = "none"

    def _create(self, *args, **kwargs):
        if self.create_fails[0]:
            raise OSError("the automation object could not be created")
        self.calls["created"] += 1
        return object()

    def _restore(self):
        import sys

        (self.uia._on_windows, self.uia._apartment_type,
         self.uia._coinitialize_ex, self.uia._co_uninitialize) = self._saved
        for name, module in self._saved_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        state = self.uia._state()
        state.owned, state.automation, state.reason = self._saved_state

    def test_the_first_call_initialises_once_and_the_next_ones_do_not(self):
        first = self.uia._automation()
        second = self.uia._automation()
        third = self.uia._automation()
        self.assertIs(first, second)
        self.assertIs(second, third)
        self.assertEqual(self.calls["coinitialize"], 1,
                         "the apartment was initialised more than once on one thread")
        self.assertEqual(self.calls["created"], 1)

    def test_an_apartment_that_already_exists_is_used_and_never_uninitialised(self):
        self.apartment[0] = "sta"   # comtypes' import already did it
        self.uia._automation()
        self.assertEqual(self.calls["coinitialize"], 0,
                         "this module initialised an apartment it did not need to")
        self.uia.release_thread()
        self.assertEqual(self.calls["couninitialize"], 0,
                         "this module uninitialised an apartment it does not own")

        # The native acceptance check must fail when that ownership invariant breaks.
        # The same helper is driven here with apartments that are wrong in one way each.
        from tests.test_phase1_uia_windows import (
            assert_an_existing_apartment_is_used_and_not_owned)

        honest = _ApartmentStand()
        assert_an_existing_apartment_is_used_and_not_owned(self, honest)
        broken = {
            "the module claimed ownership of an apartment it did not create":
                _ApartmentStand(owned_after=True),
            "this thread had no COM apartment before ensure_apartment()":
                _ApartmentStand(kind="none"),
            "this module already owned an apartment before the call":
                _ApartmentStand(owned=True),
            "ensure_apartment() refused an existing apartment":
                _ApartmentStand(ok=False, reason="refused"),
            "UI Automation is used only from a single-threaded apartment":
                _ApartmentStand(kind="mta", ok=True, reason="multi-threaded"),
        }
        for expected, stand in broken.items():
            with self.subTest(broken=expected):
                with self.assertRaises(AssertionError) as caught:
                    assert_an_existing_apartment_is_used_and_not_owned(self, stand)
                self.assertIn(expected, str(caught.exception),
                              "the assertion that failed is not the one this case breaks")

    def test_an_apartment_this_module_initialised_is_given_back_once(self):
        self.uia._automation()
        self.assertEqual(self.calls["coinitialize"], 1)
        self.uia.release_thread()
        self.uia.release_thread()
        self.assertEqual(self.calls["couninitialize"], 1,
                         "the uninitialise does not match the initialise")

    def test_a_genuine_multi_threaded_apartment_is_refused_rather_than_downgraded(self):
        # The apartment type alone does not settle it: on a real machine the type reads
        # "mta" for a thread that has no apartment. What settles it is CoInitializeEx,
        # and RPC_E_CHANGED_MODE is the answer that means a real MTA. This test used to
        # set only the type and expect a refusal, which encoded the old rule; the rule
        # moved with the owner's machine, and the refusal is now proved by the HRESULT.
        self.apartment[0] = "mta"
        self.init_result[0] = self.uia.RPC_E_CHANGED_MODE
        with self.assertRaises(Exception) as caught:
            self.uia._automation()
        self.assertIn("multi-threaded", str(caught.exception))
        self.assertEqual(self.calls["created"], 0)
        self.assertEqual(self.calls["coinitialize"], 1,
                         "the type was trusted without asking CoInitializeEx")

    def test_a_reported_mta_that_initialises_is_not_refused(self):
        # The other half, and the case the owner's machine is in: the type says mta, and
        # CoInitializeEx says S_OK, which means there was no apartment to change from.
        self.apartment[0] = "mta"
        self.init_result[0] = self.uia.S_OK
        automation = self.uia._automation()
        self.assertIsNotNone(automation)
        self.assertEqual(self.calls["coinitialize"], 1)
        self.assertTrue(self.uia._state().owned,
                        "the apartment this module created was not owned")

    def test_a_changed_mode_is_a_refusal_not_a_success(self):
        self.init_result[0] = self.uia.RPC_E_CHANGED_MODE
        with self.assertRaises(Exception) as caught:
            self.uia._automation()
        self.assertIn("RPC_E_CHANGED_MODE", str(caught.exception))
        self.assertEqual(self.calls["created"], 0)
        # And the failure left nothing behind: the next attempt tries again.
        self.init_result[0] = self.uia.S_OK
        self.assertIsNotNone(self.uia._automation())
        self.assertEqual(self.calls["coinitialize"], 2)

    def test_s_false_still_owes_an_uninitialise(self):
        # Microsoft's rule for CoInitializeEx: every call that succeeds, including one
        # that returns S_FALSE, must be balanced - S_FALSE increments the count too.
        self.init_result[0] = self.uia.S_FALSE
        self.uia._automation()
        self.assertEqual(self.calls["coinitialize"], 1)
        self.uia.release_thread()
        self.assertEqual(self.calls["couninitialize"], 1,
                         "a successful S_FALSE call was never balanced")

    def test_the_destructor_is_a_release_path(self):
        # In production nothing calls release_thread(): the thread ending is what
        # releases the apartment, through this object's destructor.
        self.uia._automation()
        state = self.uia._state()
        self.assertTrue(state.owned)
        state.__del__()
        self.assertEqual(self.calls["couninitialize"], 1)
        self.assertIsNone(state.automation)
        # And a second destructor call does not uninitialise twice.
        state.__del__()
        self.assertEqual(self.calls["couninitialize"], 1)

    def test_a_failed_creation_caches_nothing_and_retries(self):
        self.create_fails[0] = True
        with self.assertRaises(Exception):
            self.uia._automation()
        self.create_fails[0] = False
        self.assertIsNotNone(self.uia._automation())
        self.assertEqual(self.calls["created"], 1)

    def test_two_threads_get_two_apartments_and_two_objects(self):
        import threading

        seen = {}

        def work(name):
            try:
                seen[name] = self.uia._automation()
                seen[name + "-state"] = (self.uia._state().owned,
                                         self.uia.ensure_apartment()[1])
            finally:
                self.uia.release_thread()

        first = threading.Thread(target=work, args=("a",))
        second = threading.Thread(target=work, args=("b",))
        first.start(); first.join(10)
        second.start(); second.join(10)
        self.assertIsNot(seen.get("a"), seen.get("b"))
        self.assertEqual(self.calls["created"], 2)
        # Each thread initialised its own apartment and gave it back.
        self.assertEqual(self.calls["coinitialize"], 2)
        self.assertEqual(self.calls["couninitialize"], 2)

    def test_the_main_threads_state_is_not_the_workers(self):
        import threading

        self.uia._automation()
        main_state = self.uia._state()
        other = {}

        def work():
            other["same"] = self.uia._state() is main_state
            self.uia.release_thread()

        thread = threading.Thread(target=work)
        thread.start(); thread.join(10)
        self.assertFalse(other.get("same"), "two threads share one apartment record")

        # The native acceptance check for the same property must fail when the isolation
        # breaks. Each case below breaks one thing and names the assertion that must
        # catch it.
        from tests.test_phase1_uia_windows import (
            assert_a_finished_thread_leaves_this_thread_untouched)

        def worker_returning(record):
            return lambda: {"result": record}

        def worker_that_errors():
            return {"error": "RuntimeError: the worker thread died"}

        honest = _ApartmentStand(owned=False)
        assert_a_finished_thread_leaves_this_thread_untouched(
            self, honest, worker_returning({"kind": "sta", "owned": True}))

        broken = {
            "the worker thread never held a COM apartment":
                (_ApartmentStand(owned=False),
                 worker_returning({"kind": "none", "owned": True})),
            "the worker thread did not initialise an apartment of its own":
                (_ApartmentStand(owned=False),
                 worker_returning({"kind": "sta", "owned": False})),
            "the worker thread died":
                (_ApartmentStand(owned=False), worker_that_errors),
            "the worker thread produced no result":
                (_ApartmentStand(owned=False), lambda: {}),
        }
        for expected, (stand, worker) in broken.items():
            with self.subTest(broken=expected):
                with self.assertRaises(AssertionError) as caught:
                    assert_a_finished_thread_leaves_this_thread_untouched(self, stand,
                                                                          worker)
                self.assertIn(expected, str(caught.exception),
                              "the assertion that failed is not the one this case breaks")

        # A worker that changes this thread's own state must be caught too, and the two
        # ways it can do that are separate assertions.
        def worker_changing_ownership():
            def run():
                shared.owned = True
                return {"result": {"kind": "sta", "owned": True}}
            return run

        def worker_changing_the_model():
            def run():
                shared.kind = "mta"
                return {"result": {"kind": "sta", "owned": True}}
            return run

        for expected, run in (
                ("the worker thread changed this thread's ownership",
                 worker_changing_ownership),
                ("the worker thread changed this thread's apartment model",
                 worker_changing_the_model)):
            with self.subTest(broken=expected):
                shared = _ApartmentStand(owned=False, kind="sta")
                with self.assertRaises(AssertionError) as caught:
                    assert_a_finished_thread_leaves_this_thread_untouched(self, shared,
                                                                          run())
                self.assertIn(expected, str(caught.exception),
                              "the assertion that failed is not the one this case breaks")

    def test_an_unknown_apartment_fails_closed(self):
        self.uia._apartment_type = lambda: ("unknown", 0x80004005)
        with self.assertRaises(Exception) as caught:
            self.uia._automation()
        self.assertIn("could not be determined", str(caught.exception))
        self.assertEqual(self.calls["created"], 0)


class _StandIn:
    """A stand-in for an apartment-bound COM object: attributes, a method, a value."""

    value = 7

    def call(self) -> int:
        return 11


class TestAnApartmentBoundObjectRefusesAnotherThread(unittest.TestCase):
    """The guard that turns the abort into an exception, proved on every platform.

    The Windows suite aborted on 2026-12-23 inside a test that carried an automation
    object back to the main thread and released it after the worker's apartment was
    gone. A process that aborts reports nothing, so the guard is the only thing that can
    say which thread did it - and these tests do not need COM to prove the guard.
    """

    def _elsewhere(self, work):
        """Run `work` on another thread and return what it raised."""
        seen: dict = {}

        def run() -> None:
            try:
                seen["result"] = work()
            except BaseException as exc:  # noqa: BLE001 - the exception is the result
                seen["error"] = exc

        thread = threading.Thread(target=run, name="the-other-thread")
        thread.start()
        thread.join(30)
        self.assertFalse(thread.is_alive(), "the other thread never finished")
        return seen

    def test_the_owning_thread_uses_it_normally(self):
        guarded = uia.ApartmentObject(_StandIn(), what="a stand-in")
        self.assertEqual(guarded.value, 7)
        self.assertEqual(guarded.call(), 11)
        self.assertEqual(guarded.thread, threading.get_ident())

    def test_another_thread_cannot_use_it(self):
        guarded = uia.ApartmentObject(_StandIn(), what="a stand-in")
        seen = self._elsewhere(lambda: guarded.value)
        self.assertIsInstance(seen.get("error"), uia.HostUnavailable, seen)
        message = str(seen["error"])
        self.assertIn(str(guarded.thread), message)
        self.assertIn("a stand-in", message)
        self.assertIn("used", message)

    def test_another_thread_cannot_release_it_and_it_still_works_afterwards(self):
        guarded = uia.ApartmentObject(_StandIn(), what="a stand-in")
        seen = self._elsewhere(guarded.close)
        self.assertIsInstance(seen.get("error"), uia.HostUnavailable, seen)
        self.assertIn("released", str(seen["error"]))
        # The refusal must not have released it: that is the crash it exists to prevent.
        self.assertEqual(guarded.value, 7,
                         "a refused release dropped the object anyway")

    def test_the_owning_thread_releases_it_and_later_use_is_refused(self):
        guarded = uia.ApartmentObject(_StandIn(), what="a stand-in")
        guarded.close()
        with self.assertRaises(uia.HostUnavailable) as caught:
            guarded.value
        self.assertIn("released", str(caught.exception))

    def test_the_apartment_release_refuses_an_object_from_another_thread(self):
        # A state object holding a guard made on a different thread: `release` must refuse
        # and leave the reference where it is, rather than dropping it here.
        seen = self._elsewhere(lambda: uia.ApartmentObject(_StandIn(), what="a stand-in"))
        foreign = seen["result"]
        state = uia._state()
        saved = (state.owned, state.automation, state.reason)
        try:
            state.owned = False
            state.automation = foreign
            with self.assertRaises(uia.HostUnavailable):
                state.release()
            self.assertIs(state.automation, foreign,
                          "a refused release dropped the reference it refused")
        finally:
            state.owned, state.automation, state.reason = saved

    def test_guarding_is_idempotent_and_passes_none_through(self):
        stand = _StandIn()
        once = uia._guard(stand)
        self.assertIsInstance(once, uia.ApartmentObject)
        self.assertIs(uia._guard(once), once)
        self.assertIsNone(uia._guard(None))


class TestTheAutomationThreadUnderRepetitionAndAHang(unittest.TestCase):
    """One worker, many calls; and what happens when one of them never returns.

    A hang inside a Win32 or COM call cannot be cancelled from Python. What can be
    decided is what the module does next: before this, the abandoned request stayed at
    the head of the queue and every later call queued behind it and timed out too, so one
    hung provider turned UI Automation off for the rest of the process without saying so.
    """

    def setUp(self):
        self.saved = uia._STA_WORKER
        uia._STA_WORKER = None
        self.workers = []
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for worker in self.workers:
            worker.stop(0.2)
        uia._STA_WORKER = self.saved

    def _worker(self):
        worker = uia._sta_worker()
        self.workers.append(worker)
        return worker

    def test_many_calls_on_one_thread_are_all_answered_and_the_thread_is_reused(self):
        worker = self._worker()
        for number in range(50):
            self.assertEqual(worker.call(lambda n=number: n * 2), number * 2)
        self.assertIs(uia._sta_worker(), worker,
                      "a second call built a second thread")
        self.assertFalse(worker.poisoned)
        mine = [entry for entry in uia.abandoned_workers()
                if entry["thread"] == int(worker._thread.ident or 0)]
        self.assertEqual(mine, [], "a worker that answered was recorded as abandoned")

    def test_a_failure_inside_a_call_is_raised_and_the_thread_keeps_working(self):
        worker = self._worker()

        def explode() -> None:
            raise ValueError("the provider said no")

        with self.assertRaises(ValueError):
            worker.call(explode)
        self.assertEqual(worker.call(lambda: "still here"), "still here")
        self.assertFalse(worker.poisoned)

    def test_a_hung_call_quarantines_the_thread_and_the_next_call_gets_a_new_one(self):
        from core.host.errors import HostUnavailable

        worker = self._worker()
        self.assertEqual(worker.call(lambda: "answered"), "answered")
        release = threading.Event()
        try:
            with self.assertRaises(HostUnavailable) as caught:
                worker.call(release.wait, timeout=0.05)
        finally:
            release.set()
        self.assertIn("abandoned", str(caught.exception))
        self.assertTrue(worker.poisoned, "a thread stuck in a call was left in service")
        mine = [entry for entry in uia.abandoned_workers()
                if entry["thread"] == int(worker._thread.ident or 0)]
        self.assertEqual(len(mine), 1, mine)
        self.assertEqual(mine[0]["timeout_s"], 0.05)
        # And the quarantined thread takes nothing further, so nothing queues behind it.
        with self.assertRaises(HostUnavailable):
            worker.call(lambda: "never")
        fresh = self._worker()
        self.assertIsNot(fresh, worker, "the quarantined thread was handed out again")
        self.assertEqual(fresh.call(lambda: "fresh"), "fresh")

    def test_a_request_dropped_before_it_started_leaves_the_thread_in_service(self):
        from core.host.errors import HostUnavailable

        worker = self._worker()
        release = threading.Event()
        # One call occupies the thread; the second is still in the queue when it gives up.
        worker._queue.put_nowait((release.wait, {}, threading.Event()))
        ran = []
        try:
            with self.assertRaises(HostUnavailable):
                worker.call(lambda: ran.append(1), timeout=0.05)
        finally:
            release.set()
        self.assertFalse(worker.poisoned,
                         "a request that never started should not condemn the thread")
        self.assertEqual(worker.call(lambda: "after"), "after")
        self.assertEqual(ran, [], "a request nobody waited for was still run")


class TestUiAutomationRunsWhereItIsSafe(unittest.TestCase):
    """UI Automation must work when the process's main thread is in an MTA.

    An MTA thread cannot host an STA object, and a process that already initialised its
    main thread as multi-threaded is not going to change its mind for this module. The
    answer is a thread the module owns, in an STA, with every request run on it; these
    tests prove the dispatch, the isolation, and that a failure on that thread comes
    back as an exception rather than a hang or a silent empty answer.
    """

    def setUp(self):
        from core.host import uia

        self.uia = uia
        self.addCleanup(uia.stop_sta_thread)

    def test_an_sta_thread_runs_the_work_here(self):
        from unittest import mock

        seen = {}

        def work():
            seen["thread"] = threading.get_ident()
            return "here"

        with mock.patch.object(self.uia, "_apartment_type", return_value=("sta", 0)):
            self.assertEqual(self.uia._on_sta_thread(work), "here")
        self.assertEqual(seen["thread"], threading.get_ident())
        self.assertIsNone(self.uia._STA_WORKER, "an STA thread started a worker anyway")

    def test_an_mta_thread_runs_the_work_on_the_modules_own_thread(self):
        from unittest import mock

        seen = []

        def work():
            seen.append(threading.get_ident())
            return "there"

        with mock.patch.object(self.uia, "_apartment_type", return_value=("mta", 0)):
            self.assertEqual(self.uia._on_sta_thread(work), "there")
            self.assertEqual(self.uia._on_sta_thread(work), "there")
        self.assertEqual(len(seen), 2)
        self.assertNotEqual(seen[0], threading.get_ident(),
                            "the work ran on the MTA thread it was dispatched from")
        self.assertEqual(seen[0], seen[1], "each request got a different thread")

    def test_an_error_on_the_worker_reaches_the_caller_and_the_worker_survives(self):
        from unittest import mock

        def boom():
            raise ValueError("the provider refused")

        with mock.patch.object(self.uia, "_apartment_type", return_value=("mta", 0)):
            with self.assertRaises(ValueError):
                self.uia._on_sta_thread(boom)
            self.assertEqual(self.uia._on_sta_thread(lambda: "still here"), "still here")

    def test_a_stopped_worker_refuses_instead_of_hanging(self):
        from core.host.errors import HostUnavailable

        worker = self.uia._StaWorker()
        worker.start()
        worker.stop()
        with self.assertRaises(HostUnavailable):
            worker.call(lambda: 1)

    def test_stopping_and_asking_again_gives_a_new_thread(self):
        from unittest import mock

        # The thread object, not its id: an operating system may hand the same id to
        # the next thread it starts, and that is not the same thread.
        with mock.patch.object(self.uia, "_apartment_type", return_value=("mta", 0)):
            first = self.uia._on_sta_thread(threading.current_thread)
            self.uia.stop_sta_thread()
            second = self.uia._on_sta_thread(threading.current_thread)
        self.assertIsNot(first, second, "the stopped thread was used again")

    def test_the_focused_element_is_read_on_the_workers_thread(self):
        from unittest import mock

        seen = {}

        class Automation:
            def GetFocusedElement(self):
                seen["thread"] = threading.get_ident()
                return None

        with mock.patch.object(self.uia, "available_reason", return_value=None), \
             mock.patch.object(self.uia, "_automation", return_value=Automation()), \
             mock.patch.object(self.uia, "_apartment_type", return_value=("mta", 0)):
            answer = self.uia.focused()
        self.assertTrue(answer["available"], answer)
        self.assertIsNone(answer["element"])
        self.assertNotEqual(seen["thread"], threading.get_ident(),
                            "UI Automation was called from the MTA thread")


    def test_a_full_queue_is_refused_rather_than_grown(self):
        from core.host.errors import HostUnavailable

        blocked = self.uia._StaWorker()
        blocked.start()
        self.addCleanup(blocked.stop)
        release = threading.Event()
        # Put the blocking request straight on the queue: going through call() would
        # make this test wait for the very request it is using to occupy the thread.
        blocked._queue.put_nowait((release.wait, {}, threading.Event()))
        try:
            while True:
                try:
                    blocked._queue.put_nowait((lambda: None, {}, threading.Event()))
                except queue.Full:
                    break       # the worker may already have taken the blocking one
            with self.assertRaises(HostUnavailable):
                blocked.call(lambda: "never queued", timeout=1)
        finally:
            release.set()

    def test_a_request_abandoned_by_its_caller_does_not_run_later(self):
        from core.host.errors import HostUnavailable

        worker = self.uia._StaWorker()
        worker.start()
        self.addCleanup(worker.stop)
        release = threading.Event()
        worker._queue.put_nowait((release.wait, {}, threading.Event()))
        ran = []
        try:
            with self.assertRaises(HostUnavailable):
                worker.call(lambda: ran.append(1), timeout=0.05)
        finally:
            release.set()
        worker.call(lambda: None, timeout=5)       # let the queue drain
        self.assertEqual(ran, [], "a request nobody waited for was still run")

    def test_a_dispatch_failure_is_an_unavailable_tree_not_an_exception(self):
        from unittest import mock

        from core.host.errors import HostUnavailable

        with mock.patch.object(self.uia, "available_reason", return_value=None), \
             mock.patch.object(self.uia, "_apartment_type", return_value=("mta", 0)), \
             mock.patch.object(self.uia, "_sta_worker",
                               side_effect=HostUnavailable("the thread could not start")):
            answer = self.uia.tree(42)
            focused = self.uia.focused()
        self.assertFalse(answer["available"])
        self.assertIn("could not start", answer["reason"])
        self.assertEqual(answer["nodes"], [])
        self.assertFalse(focused["available"])
        self.assertIsNone(focused["element"])

    def test_a_worker_that_cannot_enter_an_apartment_is_not_used(self):
        from unittest import mock

        from core.host.errors import HostUnavailable

        self.uia.stop_sta_thread()
        with mock.patch.object(self.uia._StaWorker, "start", return_value=False):
            with self.assertRaises(HostUnavailable):
                self.uia._sta_worker()


class TestEveryNativeBindingNamesTheLibraryThatOwnsIt(unittest.TestCase):
    """A function bound to the wrong DLL fails only on Windows, and only at run time.

    The fourth native run made that concrete: ``user32.GetCurrentThreadId`` raises
    ``AttributeError: function 'GetCurrentThreadId' not found``, so all seven activation
    scenarios errored inside ``bring_forward()`` before they could press anything. The
    fix is one word; the reason it happened is that nothing checked the pairing, so this
    reads the native harness and checks every binding against the map that says which
    library exports which function.
    """

    def test_get_current_thread_id_is_exported_by_kernel32(self):
        from core.host import winapi

        self.assertEqual(winapi.library_of("GetCurrentThreadId"), "kernel32")
        self.assertNotIn("GetCurrentThreadId", winapi.USER32_FUNCTIONS)

    def test_every_binding_in_the_native_harness_uses_the_library_that_owns_it(self):
        import ast
        from pathlib import Path

        from core.host import winapi

        source = Path(__file__).with_name("test_phase1_uia_windows.py").read_text()
        libraries = ("user32", "kernel32", "gdi32")
        bindings = {}
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Attribute):
                continue
            owner = node.value
            if isinstance(owner, ast.Attribute):
                name = owner.attr
            elif isinstance(owner, ast.Name):
                name = owner.id
            else:
                continue
            if name not in libraries or node.attr in libraries:
                continue
            bindings.setdefault(node.attr, set()).add(name)

        self.assertTrue(bindings, "the harness was not parsed")
        for function, used_in in sorted(bindings.items()):
            with self.subTest(function=function):
                self.assertEqual(
                    sorted(used_in), [winapi.library_of(function)],
                    f"the harness binds {function} from {sorted(used_in)}, and the "
                    "library that exports it is " + (winapi.library_of(function) or
                                                     "not in the map"))


class TestTheApartmentLedger(unittest.TestCase):
    """The acceptance table for COM balance, one test per row.

    The rule is Microsoft's: every ``CoInitializeEx`` that succeeds - ``S_OK`` and
    ``S_FALSE`` alike - owes exactly one ``CoUninitialize``, ``RPC_E_CHANGED_MODE`` owes
    none, and an apartment this module did not create owes none from us however it was
    made. Each row is checked here with the COM calls counted, so the ledger is proven
    on every platform rather than only where the native suite runs.
    """

    def _ledger(self, *, code, kind="none"):
        from unittest import mock

        from core.host import uia

        calls = {"init": 0, "uninit": 0}

        def fake_init(flags=None):
            calls["init"] += 1
            return code

        def fake_uninit():
            calls["uninit"] += 1

        state = uia._ThreadApartment()
        # The stand is collected after these patches are undone, and a stand that still
        # claims to own an apartment would call the real `_co_uninitialize` from its
        # destructor - one real CoUninitialize per row, on the thread running the suite.
        self.addCleanup(setattr, state, "owned", False)
        patches = [
            mock.patch.object(uia, "_on_windows", return_value=True),
            mock.patch.object(uia, "_apartment_type", return_value=(kind, 0)),
            mock.patch.object(uia, "_coinitialize_ex", side_effect=fake_init),
            mock.patch.object(uia, "_co_uninitialize", side_effect=fake_uninit),
            mock.patch.object(uia, "_state", return_value=state),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return uia, state, calls

    def test_s_ok_owes_exactly_one_uninitialise(self):
        uia, state, calls = self._ledger(code=uia_s_ok())
        ok, _ = uia.ensure_apartment()
        self.assertTrue(ok)
        self.assertTrue(state.owned)
        uia.release_thread()
        self.assertEqual(calls["uninit"], 1)
        uia.release_thread()
        self.assertEqual(calls["uninit"], 1, "a second release released it again")

    def test_s_false_owes_exactly_one_uninitialise(self):
        uia, state, calls = self._ledger(code=uia_s_false())
        ok, _ = uia.ensure_apartment()
        self.assertTrue(ok)
        self.assertTrue(state.owned, "S_FALSE still took a reference")
        uia.release_thread()
        self.assertEqual(calls["uninit"], 1)

    def test_rpc_e_changed_mode_owes_nothing(self):
        uia, state, calls = self._ledger(code=uia_changed_mode())
        ok, reason = uia.ensure_apartment()
        self.assertFalse(ok)
        self.assertIn("RPC_E_CHANGED_MODE", reason)
        self.assertFalse(state.owned)
        uia.release_thread()
        self.assertEqual(calls["uninit"], 0)

    def test_an_apartment_someone_else_created_is_never_released_by_us(self):
        uia, state, calls = self._ledger(code=uia_s_ok(), kind="sta")
        ok, _ = uia.ensure_apartment()
        self.assertTrue(ok)
        self.assertFalse(state.owned, "an apartment we did not create was claimed")
        uia.release_thread()
        self.assertEqual(calls["init"], 0, "an existing apartment was initialised again")
        self.assertEqual(calls["uninit"], 0)

    def test_a_thread_reported_as_mta_that_initialises_owes_one_uninitialise(self):
        uia, state, calls = self._ledger(code=uia_s_ok(), kind="mta")
        ok, reason = uia.ensure_apartment()
        self.assertTrue(ok, reason)
        self.assertTrue(state.owned, "an apartment created here was not claimed")
        self.assertEqual(calls["init"], 1)
        uia.release_thread()
        self.assertEqual(calls["uninit"], 1)

    def test_a_genuine_mta_owes_nothing_and_is_refused(self):
        uia, state, calls = self._ledger(code=uia_changed_mode(), kind="mta")
        ok, reason = uia.ensure_apartment()
        self.assertFalse(ok)
        self.assertIn("RPC_E_CHANGED_MODE", reason)
        self.assertFalse(state.owned)
        uia.release_thread()
        self.assertEqual(calls["uninit"], 0)

    def test_the_neutral_apartment_is_still_refused(self):
        # Unchanged on purpose: the evidence for treating a reported MTA as "not
        # initialised" is about MTA, and nothing here has seen a neutral thread answer
        # S_OK. If that is ever observed, this row moves with it.
        uia, state, calls = self._ledger(code=uia_s_ok(), kind="neutral")
        ok, reason = uia.ensure_apartment()
        self.assertFalse(ok)
        self.assertIn("neutral", reason)
        self.assertEqual(calls["init"], 0, "a neutral thread was initialised anyway")

    def test_a_thread_that_ends_releases_what_it_owned(self):
        from unittest import mock

        from core.host import uia

        calls = {"uninit": 0}
        with mock.patch.object(uia, "_co_uninitialize",
                               side_effect=lambda: calls.__setitem__("uninit",
                                                                     calls["uninit"] + 1)):
            def work():
                state = uia._ThreadApartment()
                state.owned = True
                state.automation = object()
                # The thread ends here; CPython drops the thread-local storage and the
                # object's own cleanup is what must release the reference.

            thread = threading.Thread(target=work)
            thread.start()
            thread.join(10)
        self.assertEqual(calls["uninit"], 1, "a thread that ended leaked its apartment")


def uia_s_ok():
    from core.host import uia

    return uia.S_OK


def uia_s_false():
    from core.host import uia

    return uia.S_FALSE


def uia_changed_mode():
    from core.host import uia

    return uia.RPC_E_CHANGED_MODE


class TestTheDialogFixturesDefineWhatTheyUse(unittest.TestCase):
    """A name a dialog class reads but never binds is a NameError on Windows only.

    Twice now an edit has landed in the wrong one of the two dialog classes: a method
    added to the class the scenarios do not use, and a block reading ``no_default``
    inside a constructor that has no such parameter. Both are invisible here, because
    neither class can be constructed off Windows. This reads the source instead and
    fails when a method loads a name it never binds, which is what a NameError is.
    """

    CLASSES = ("NativeDialog", "ActivationDialog")

    def _module_names(self, tree):
        """What the module itself defines: imports, top-level names, defs, classes.

        Deliberately not every argument name in the file: a parameter of one function is
        not a name another function can read, and treating it as one is how a NameError
        slips through a check like this.
        """
        import ast
        import builtins

        names = set(dir(builtins))

        def collect(statements):
            for node in statements:
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    for alias in node.names:
                        names.add((alias.asname or alias.name).split(".")[0])
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    # The name is module-level; its body is not.
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        for inner in ast.walk(target):
                            if isinstance(inner, ast.Name):
                                names.add(inner.id)
                elif isinstance(node, (ast.Try, ast.If, ast.With)):
                    for field in ("body", "orelse", "finalbody"):
                        collect(getattr(node, field, []) or [])
                    for handler in getattr(node, "handlers", []) or []:
                        if handler.name:
                            names.add(handler.name)
                        collect(handler.body)

        collect(tree.body)
        return names

    def test_neither_dialog_class_reads_a_name_it_never_binds(self):
        from pathlib import Path

        source = Path(__file__).with_name("test_phase1_uia_windows.py").read_text()
        tree = ast.parse(source)
        known = self._module_names(tree)
        classes = [node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name in self.CLASSES]
        self.assertEqual(sorted(node.name for node in classes), sorted(self.CLASSES),
                         "the dialog classes were not found; this test proves nothing")
        problems = []
        for klass in classes:
            for function in [n for n in klass.body
                             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                bound = set(known)
                for node in ast.walk(function):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                        bound.add(node.id)
                    elif isinstance(node, ast.arg):
                        bound.add(node.arg)
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                           ast.ClassDef)):
                        # A nested function binds its own name in this scope.
                        bound.add(node.name)
                for node in ast.walk(function):
                    if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                            and node.id not in bound):
                        problems.append(f"{klass.name}.{function.name} reads "
                                        f"{node.id!r}, which it never binds")
        self.assertEqual(problems, [], "; ".join(problems))
