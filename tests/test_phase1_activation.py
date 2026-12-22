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

    def _resolve(self, *, focused=None, observation=None, key="Enter"):
        return activation.resolve(key, (), focused=focused,
                                  observation=observation, window_title="Confirm")

    def test_a_focused_push_button_takes_enter_itself(self):
        target = self._resolve(focused=button("Cancel", focused=True),
                               observation=activation.EnterObservation(
                                   available=True, dialog=True,
                                   default=button("Delete"), default_source="dm_getdefid",
                                   buttons_present=True))
        self.assertEqual(target.kind, activation.FROM_FOCUS)
        self.assertEqual(target.control["name"], "Cancel")
        self.assertFalse(target.asks)
        self.assertEqual(target.default["name"], "Delete")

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
