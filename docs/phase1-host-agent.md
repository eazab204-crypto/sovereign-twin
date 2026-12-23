# Phase 1: the Windows host agent

The layer that lets Sovereign Twin act on a Windows machine - look at it, type
into it, start and stop things on it, read and write files in a workspace it is
allowed to touch, run commands, and prove what happened.

This document says what is implemented, what is tested, what is only true on a
real desktop, and what is a known limit. Where it says "verified", the check that
proves it is named. Nothing here claims more than the code does.

## 1. What it is, and what it is not

**It is** an execution layer with one entry point, a risk grade on every
operation, an approval for anything that changes the machine, a receipt for every
action, and a verifier that reads the world back instead of trusting the return
value.

**It is not a sandbox.** The command runner's refusal list is a *policy*, not
isolation: a PowerShell command that the list does not name can do anything the
account can do. Nothing of his should be behind this layer that he would not run
by hand. The same sentence is in the code, in the README and here, because
"PowerShell execution" reads like isolation unless it is said in the same breath.

**It is not a general-purpose automation agent.** Phase 1 is the foundation. No
software engineering, no Unity, no Blender, no video editing, no project
management. Those come later and reuse these interfaces.

## 2. Architecture

```
                     host tool (tools/host_tool.py)
                     the only thing a model reaches
                                 |
                                 v
              WindowsHostAgent (core/host/agent.py)      <- the lifecycle
        validate -> classify -> check paths -> check command
                 -> permission -> approval -> execute
                 -> observe -> verify -> record -> return
                    |            |             |
                    v            v             v
             HostPolicy     drivers        verify.py
           (core/host/policy.py)  |        (reads the world back)
                    |             |
                    |       filesystem.py   commands.py   processes.py
                    |             |             |
                    v             v             v
                 Grant      HostBackend (backend.py)
                    |             |
                    |      win32.py / simulated.py
                    v             |
            DurableApprovalGate   winapi.py (ctypes, no new dependency)
            (core/approval.py)    uia.py (comtypes, optional)
```

The rule that holds across the package: **nothing reports success it did not
observe.** A driver says what it submitted; the facade says what it then checked;
the receipt says which of the six statuses that produced.

### The modules

| Module | What it owns |
| --- | --- |
| `risk.py` | every operation, its grade, its parameters, what proves it worked |
| `paths.py` | the workspace allowlist, protected prefixes, credential names, normalisation |
| `policy.py` | classification, the single door, the `Grant`, approvals |
| `receipts.py` | the six statuses, checks, the redacted append-only log |
| `backend.py` | the seam: what a host must answer, whatever the platform |
| `win32.py` + `winapi.py` | the real machine: ctypes bindings, GDI capture, SendInput |
| `uia.py` | the UI Automation tree, when `comtypes` is installed |
| `simulated.py` | a deterministic desktop, so the layer has tests on Linux |
| `filesystem.py` | the allowlisted filesystem engine |
| `commands.py` | PowerShell and CMD, with a policy, a timeout and a tree kill |
| `processes.py` | inspection and controlled termination |
| `agent.py` | the facade and the lifecycle |
| `verify.py` | one set of checks per operation |
| `acceptance.py` | the eight acceptance groups, as functions |

## 3. Install and dependencies

Nothing new is required. The layer is `ctypes` on Windows and the standard
library everywhere else.

| Dependency | Needed for | Why it is not a hard dependency |
| --- | --- | --- |
| `comtypes` | the UI Automation tree | Windows-only, needs a type-library generation step at install; without it the agent reads the Win32 control tree instead and the receipt says which source answered |
| Pillow | already a project dependency | used to encode a capture as PNG |

Evaluated and not used: `pywin32` (a large wheel for calls `ctypes` reaches
directly), `pyautogui` (pulls in a screenshot stack and adds its own failure
modes), `pywinauto` (a second automation model on top of the one already here),
`mss` (GDI through `ctypes` needs no package), `psutil` (the Toolhelp snapshot is
one call and avoids a dependency that must match the interpreter's ABI).

## 4. Configuration

All through the existing settings object and `.env`:

| Setting | Default | What it decides |
| --- | --- | --- |
| `HOST_BACKEND` | `auto` | `auto` is this machine (and refuses off Windows); `simulated` is the in-memory desktop |
| `HOST_WORKSPACE_ROOTS` | empty | extra directories the agent may write in, besides the workspace |
| `HOST_ALLOW_READ_OUTSIDE` | false | whether a read may leave the allowlist |
| `HOST_ALLOW_NETWORK_PATHS` | false | UNC paths |
| `HOST_MIN_DELETE_DEPTH` | 2 | how far below a root a delete may land |
| `HOST_ALLOW_INPUT` | true | whether input injection is allowed at all |
| `HOST_ALLOW_PRIVILEGED` | false | elevation, registry, services, disk: there is no code path that turns this on in Phase 1 |
| `HOST_MAX_RISK` | `sensitive` | the ceiling; anything above is refused |
| `HOST_ALLOWED_EXECUTABLES` | empty | if set, `app.launch` may only start these |
| `HOST_EVIDENCE_DIR` | `workspace/outputs/host-evidence` | where receipts and captures go |
| `HOST_COMMAND_MAX_TIMEOUT_S` | 600 | the hard ceiling on a command's run time |
| `HOST_ALLOW_ENCODED_COMMANDS` | false | encoded commands are refused, and decoded and scanned when allowed |

## 5. The permission model

Every operation has one of six grades: `read_only`, `low_risk`, `moderate_risk`,
`destructive`, `privileged`, `sensitive`.

- `read_only` and `low_risk` run without asking, with one exception: low-risk input
  aimed at a window that can run a command is authorised as a command, so it asks.
  Section 7 is the detail.
- `moderate_risk` runs without asking **inside** the workspace, and asks when it
  leaves it (or always, if `HOST_REQUIRE_APPROVAL_FOR_MODERATE` is set).
- `destructive` always asks: deleting, closing a window, terminating a process,
  **running a shell command**, **a hotkey**, **typing**.
- `privileged` and `sensitive` are classified, refused, and not implemented.

### The single door, honestly

`HostPolicy` is the only thing that mints a `Grant`. A grant is bound to one
action by a digest over the operation, the discriminating parameters and the
path, is spent once, and is claimed by exactly one driver call. Every driver takes
a grant and refuses `None`, a duck-typed impostor, a grant for another operation,
an unspent grant and a grant that was already used.

**What that does and does not protect against.** It is a guard against a mistake
in the product's own call path: a driver reached without a decision, a grant
reused across two actions, an operation slipping past classification. It is
**not** a boundary against code running in the same process: anything that can
import `core.host.policy` can forge a grant with `object.__new__` or shadow the
module, and no in-process design prevents that. The in-product caller is the
`host` tool, where a model passes arguments and never objects.

### Approvals

A destructive action is authorised by spending a token from the existing
`DurableApprovalGate`: the owner is asked once, the yes is a row in `saga.db`,
spending it is one `UPDATE` that matches only an approved, unexpired, unconsumed
row for the *same* digest, and every issue, grant, deny and spend is in the same
hash-chained audit log as everything else the twin does. The `host` tool can ask
for an approval and has no way to grant one.

### Input is authorised against the control it lands on

A window is not the last question. An ordinary application can hold a button that
deletes a project, and the keyboard is one keystroke from the same place: Enter
activates whatever has the focus. So a click, and a key that activates something, are
judged by the *control* they would reach.

The control is resolved before the decision: for a click, the smallest element whose
box contains the point; for Space, the element that has the focus; for Enter, the
control Windows would actually activate, which is not always the focused one. The
resolution goes through `HostBackend.gui_tree`, which is UI Automation where an
automation client exists (`ElementFromPoint`, `GetFocusedElement`, the element's role,
name, automation id and the patterns it supports), the Win32 child windows otherwise,
and an honest "nothing can see inside this window" when neither answers.

`core/host/gui.py` makes the judgement and does nothing else. It says destructive when:

* the control's name or automation id says so - delete, remove, erase, wipe, format,
  reset, overwrite, revoke, disable, discard, uninstall, "clear all", "empty trash",
  "move to trash", "don't save", "permanently delete";
* the control is an affirmative one - OK, Yes, Confirm, Continue, Apply - **and** the
  dialog it sits in is about destroying something. "OK" is harmless in a colour
  picker and destructive in "Delete this project? This cannot be undone", and what
  separates them is the dialog's own text and title, not the word on the button;
* the keystroke is Shift+Delete, Ctrl+Shift+Delete, Ctrl+Delete or Shift+Backspace,
  which delete without a recycle bin or a dialog;
* the control cannot be identified at all, which is treated as dangerous rather than
  safe.

It says not destructive when the control is an ordinary button, menu item or link, or
when it cannot be activated at all: a disabled Delete button does nothing, and an edit
box named "Delete reason" is a place to type, not an action. Typing text is not an
activation and is not judged here; moving the pointer is not a click.

The six answers, and why they are six. A program that draws its own interface
presents a root window and no controls. Treating that window as a place where nothing
activates would make a custom-drawn application the safest place on the desktop, so the
answer is one of these, and the receipt says which:

| Kind | What is known | Does it ask |
| --- | --- | --- |
| `identified_safe` | a control was read, and it does not destroy | no |
| `identified_destructive` | a control was read, and it does | yes |
| `non_interactive` | a positively identified area - a document, an edit, a disabled control - where a click focuses rather than activates | no |
| `unidentified` | the point is inside something no node accounts for | yes |
| `root_only` | the tree is a window and nothing else | yes |
| `no_accessibility` | nothing could be inspected, or the tree came back empty | yes |

Two things the keyboard needs beyond one key at a time.

**A sequence is one action.** Ctrl+A then Delete removes what was selected, and
neither key says that alone. The facade keeps a bounded key state with five checks on
it, and every one is applied before the state is believed:

* the window handle, its process name and its window class - a handle is a number
  Windows recycles, and a state that survives a process change describes a window that
  is no longer there;
* the focused control's identity, and a digest of the place (window title, dialog
  title, dialog text) - a different control, or the same control in a changed dialog,
  is a different place;
* whether a select-all is in force, and whether a navigation key has moved since;
* when it happened, against a 120-second lifetime.

The state is written **after** the key is delivered, never at decision time: a
select-all that was refused, or that is still waiting for an approval, never happened,
and recording it would judge the next Delete against a selection that does not exist.
It is cleared by a click, a drag, typing, an expired lifetime, or a change of window,
process, class, control or dialog context - each of which is a test. Moving the pointer
and turning the wheel do not clear it: "select all, scroll to look at it, delete" is an
ordinary thing to do.

A text field is the exception that keeps the layer usable: select all and delete in an
edit is still editing, because that is what the field is for. A list, a grid, a tree or
a document area is not. Navigation after a select-all does not clear the state - it
usually collapses the selection, but "usually" is not "always" - so the state is kept
and marked *navigated*: Delete still asks, and the reason says the selection is no
longer known instead of claiming it is everything.

**Enter activates a control that may not have the focus.** Windows gives Enter to the
focused push button when there is one, and to the dialog's default push button when
there is not. The default is not simply "the button marked default": when the user tabs
to another button the dialog manager makes that button the default, which is why the
two answers usually agree - and why a layer that assumes "the default always wins" both
over-blocks and misreports. The resolution is made in the platform's order, and the
receipt records which of four answers it is:

| Resolution | What Enter would press | Effect |
| --- | --- | --- |
| `focused_push_button` | the focused button itself | judged as that control |
| `focused_text_control` | the focused multiline edit, which inserts a newline | judged as that control |
| `dialog_default` | the dialog's default push button | judged as that control |
| `no_activation_target` | nothing: the window is not a dialog, or the dialog has no buttons | judged as the focused control |
| `unknown` | nothing could say | asks |

A focused multiline edit is the case that keeps the order honest: Windows inserts a
newline there and never presses the default, and a single-line edit and a multiline one
carry the same role. The fact comes from the focused control's own window style
(`ES_MULTILINE`), read from its native handle, not from its role.

The default button is read from the dialog manager - `DM_GETDEFID` and `DC_HASDEFID`,
sent with `SendMessageTimeout` so a hung window cannot hang the agent - and, for a
dialog that is not a classic Win32 dialog, from the MSAA state `STATE_SYSTEM_DEFAULT`
exposed through the UI Automation legacy pattern. The second is supporting evidence and
is labelled as such. When the two disagree, when a window reports a default and also
reports that it is not a dialog, or when a dialog reports buttons and no default, the
answer is `unknown` and Enter asks. Nothing is inferred from the presence of a button,
and the receipt carries the focused control, the default button, the effective target,
the dialog context and the source of the answer - identities, never the dialog's text.

The keyboard has the same shape. Enter and Space take the focused control's judgement.
The Delete key is judged by what has the focus, because it is two keys: in a text field
it removes the character after the caret, and in a list it removes the selection. An
edit is editing and does not ask; a list item, a data item or a selected row is
destructive and asks; a focused control that says neither - a custom widget, an empty
role - asks, because nothing in what it reports says which of the two it is. Shift+
Delete, Ctrl+Delete and their variants delete without a recycle bin and are destructive
on their own.

Where the focus comes from. `GetFocusedElement`, not the tree: a tree can be walked
without any node saying it has the keyboard, and a caller that reads "no node is
focused" as "nothing is focused" would judge Enter against nothing. The API is asked
for the real element, its metadata is read, and it is only attached to a window's tree
when it belongs to that window - an element belonging to another window is not this
window's focus. Three states are kept apart: an element, no element at all (the desktop
has the focus), and a provider that failed, hung or returned a stale element. None of
them is the root window substituted for an answer.

An approval covers the dialog, the control and the selection. A button keeps its
name, its role, its automation id and its box while the dialog around it changes from
"Choose a colour" to "Delete this project?", so the context digest folds in the window
title, the dialog title, its text, the kind, the grade and the operation. For a key it
also folds in the selection state, because a Delete approved with nothing selected is
not a Delete approved after a select-all and the control's identity is the same in
both. For Enter the bound identity is the **effective target's**, not the focus's: an
approval for "the focused Save button" is not an approval for "whatever the dialog's
default is now".

Before the input the target is resolved again - the window, the process, the class, the
control under the point or the effective Enter target, the dialog context, the
selection state, the classification and the binding - and any difference refuses. The
dialog's text is hashed, never stored: the receipt keeps the digest and the one
sentence that decided the grade.

The limit of that, stated plainly: **it is not atomic.** Win32 has no "press Enter
inside this dialog" call, so between the last read and the injection there is a window
in which the default button can change, the dialog can be replaced, or the focus can
move. The check is as close to the input as this layer can get, a change detected after
the input is recorded as `EXECUTED_UNVERIFIED` with both identities, and no receipt
describes the check as a guarantee.

### The identifiers this reads, and where they come from

An earlier version of this layer used `30016` as `UIA_IsDefaultPropertyId`. No such
property exists. The automation-element property table lists no "default" property at
all; `30016` is `UIA_IsControlElementPropertyId`, so the code asked "is this element in
the control view" and treated a yes as "this is the dialog's default button". Three
pattern-availability identifiers and most of the control-type table were wrong in the
same way - recalled rather than read - including an off-by-one from 50012 that read a
progress bar as a radio button and a **window as a split button**.

Every identifier now used is checked against the Windows SDK, named next to the
constant with the date it was read, and pinned by `tests/test_phase1_activation.py`, so
a future correction from memory fails there:

| Constant | Value | Source |
| --- | --- | --- |
| `UIA_IsControlElementPropertyId` | 30016 | UIAutomationClient.idl |
| `UIA_IsExpandCollapsePatternAvailablePropertyId` | 30028 | UIAutomationClient.idl |
| `UIA_IsInvokePatternAvailablePropertyId` | 30031 | UIAutomationClient.idl |
| `UIA_IsSelectionItemPatternAvailablePropertyId` | 30036 | UIAutomationClient.idl |
| `UIA_IsTextPatternAvailablePropertyId` | 30040 | UIAutomationClient.idl |
| `UIA_IsTogglePatternAvailablePropertyId` | 30041 | UIAutomationClient.idl |
| `UIA_IsValuePatternAvailablePropertyId` | 30043 | UIAutomationClient.idl |
| `UIA_IsLegacyIAccessiblePatternAvailablePropertyId` | 30090 | UIAutomationClient.idl |
| `UIA_LegacyIAccessibleStatePropertyId` | 30096 | UIAutomationClient.idl |
| `UIA_IsDialogPropertyId` | 30174 | automation-element property table |
| control types | 50000-50040 | UIAutomationClient.idl, `UIA_ControlTypeIds` |
| `STATE_SYSTEM_DEFAULT` | 0x100 | Object State Constants |
| `DM_GETDEFID` / `DC_HASDEFID` | 0x0400 / 0x534B | DM_GETDEFID message |

### COM: who initialises the apartment, and who gives it back

The automation client is `comtypes`, and it stays an optional Windows dependency: a
Windows-only package with a generated type library cannot be required by a project that
installs on Linux. What changed in this round is the lifecycle around it, because the
old one was wrong in two ways.

**The defect.** `_automation()` called `comtypes.CoInitialize()` on every call,
including the ones that found a cached object, and never gave an apartment back on a
thread this module had initialised itself. `comtypes` cannot report whether that call
did anything: checked against its own source (`comtypes/__init__.py`, read 2026-12-22),
`CoInitialize()` is `CoInitializeEx(COINIT_APARTMENTTHREADED)`, which calls
`ole32.CoInitializeEx` and **discards the HRESULT**. `S_OK` (this call created the
apartment and owes an uninitialise), `S_FALSE` (somebody else already had) and
`RPC_E_CHANGED_MODE` (the thread is in the other apartment model) are three different
facts, and none of them reached the caller.

**The design, in one place.** `ensure_apartment()` is the only code that initialises:

* **already single-threaded** - use it, own nothing, never uninitialise it. This is the
  common path: `comtypes` initialises the thread that imports it, at import time, for
  that thread only, so on the main thread this module makes no COM call at all;
* **multi-threaded or neutral** - do not use UI Automation on this thread. An
  apartment-bound object created in an MTA is a different object with different rules,
  and the honest answer is a reason, not a quiet downgrade;
* **not initialised** - `CoInitializeEx` once, through `ole32` directly so the HRESULT
  is visible. `S_OK` and `S_FALSE` both succeed and both owe exactly one
  `CoUninitialize`: `S_FALSE` means the count was already above zero on this thread,
  and the call incremented it anyway, so the reference it took is the module's to give
  back. `RPC_E_CHANGED_MODE` is a refusal, never a success, and owes nothing; any other
  failure is reported with its code;
* **undeterminable** - `CoGetApartmentType` is what answers "is this thread
  initialised, and how" without changing anything. If it cannot be called, the answer
  is `unknown` and the call fails closed.

The object is created once per thread and cached there, because a `CUIAutomation` is
apartment-bound and sharing one across threads would marshal every call or fail. A
creation failure caches nothing, so the next attempt retries against the same
apartment. `release_thread()` gives back exactly one apartment, only one this module
owns, and it is what the tests call to prove the balance.

**The limits.** In production the destructor is the release path: nothing calls
`release_thread()` outside the tests, and the apartment is given back when the thread's
`threading.local` storage is dropped at thread exit. A thread that ends without Python
running that cleanup - a C thread, `os._exit`, a thread killed mid-call - leaks one
reference count for the life of the process; `comtypes`' own `atexit` shutdown still
runs at exit, and `release_thread()` is the explicit form for code that wants to be
certain. A destructor test asserts that the path releases once and only once. Nothing here makes UI
Automation work from a multi-threaded apartment, and nothing tries to: the refusal is
the design. The lifecycle is proved by unit tests against a fake `ole32` and a fake
`comtypes` - one initialisation per thread, one matching uninitialise, no initialisation
when the apartment exists, a refusal in an MTA, no cached object after any failure, and
two threads getting two apartments - and by the native suite, which exercises the real
apartment on a real desktop. The native half ran on the owner's machine at `cc5fc7e` and passed; see section 9.

**Without comtypes** the Win32 child windows answer, and nothing in the receipt calls
that equivalent to full UI Automation: `gui.source` says `win32` or `none`, and Enter,
Space and Delete ask where nothing could be identified.

What it reads, exactly, and what it does not. It reads the control's role, its name,
its automation id, its box, whether it is enabled, and the text and title of the dialog
it sits in. It does **not** read the dialog's automation id, the control's help text or
accessible description, its keyboard accelerator, its tooltip, or its position in a
menu hierarchy beyond which control contains it. A destructive word that appears only
in one of those is not a signal this layer sees.

The click lands on a button even when the smallest box under the point is the button's
own caption or glyph, which is how WinUI, WPF content, Qt and a web view's accessibility
tree present a button. So the smallest box under the point is walked outwards to the
nearest ancestor that can be activated, and that ancestor is judged; the caption of an
"OK" inside a destructive dialog is therefore graded as the "OK" button, not as text.
A control that reports no role, no name and no automation id is unidentified, whatever
its role string looks like, because a control that says nothing about itself is the
case the fail-closed rule exists for.

The control's identity - role, name, automation id, box - goes into the approval
digest next to the window's, so an approval given for "Keep" cannot be spent on the
"Delete" that replaced it, and an approval for one window cannot be spent on another.
The control is read again immediately before the input and any change refuses. The
receipt records the window, the control, whether the inspection succeeded, and the
sentence that decided the grade.

What this cannot see, stated plainly: an interface a program draws itself - a game, a
canvas, a toolkit with no automation provider - presents one window and no controls.
Nothing can say what is under the point there, so a click in one asks. That is the
cost of not guessing, and it is the honest boundary of this protection: it knows the
signals a control carries, and it does not know what a program means by them.

### Input is authorised against the window it lands on

A click, a key press or typing is not treated as harmless. The facade resolves the
target - the window named, the window under the point for a click, or the foreground
window - and the policy asks whether that window can run a command. If it is a
terminal, the input is authorised as a command is: the owner is asked.

What counts as a terminal, exactly, because "the common ones" is a claim the list has
to support. Matched case-folded against three things, any one of which is enough:

* the process: `cmd.exe`, `powershell.exe`, `pwsh.exe`, `windowsterminal.exe`,
  `wt.exe`, `conhost.exe`, `bash.exe`, `wsl.exe`, `ubuntu.exe`, `mintty.exe`,
  `putty.exe`, `kitty.exe`, `alacritty.exe`, `wezterm-gui.exe`, `hyper.exe`,
  `terminus.exe`, `conemu.exe`, `conemu64.exe`, `conemuc.exe`, `conemuc64.exe`,
  `cmder.exe`, and `python.exe`, `python3.exe`, `node.exe`;
* the window class: `ConsoleWindowClass`, `CASCADIA_HOSTING_WINDOW_CLASS`, `mintty`,
  `PuTTY`, `WindowsTerminal`, `VirtualConsoleClass`, `VirtualConsole` (ConEmu),
  `ConEmuMainWindow`;
* the title: it names a shell (command prompt, PowerShell, terminal, bash, WSL,
  cmd.exe), or it is nothing but a drive path such as `C:\src`, which is how ConEmu
  and cmder title themselves.

The last rule is the one with a known cost: an Explorer folder window is titled the
same way, so a click into a folder window showing `C:\src` is asked about. That is
over-gating, and it is the side of the trade this layer takes - a question costs
seconds, a keystroke into a shell costs the machine. The window is also re-read after
the focus and judged again, because a handle is a number Windows recycles. If the target cannot be identified, it asks too,
because a policy that guesses "probably harmless" about a window it could not name is
the one that gets a machine changed without a question. An ordinary application
window stays as it was, so GUI automation is still usable.

## 6. The tool

One tool, `host`, registered with the runtime and reachable by any planner:

```python
{"action": "fs.write", "parameters": {"path": "notes.txt", "content": "hello"}}
{"action": "window.list", "parameters": {}}
{"action": "request_approval", "parameters": {"operation": "fs.delete",
                                              "parameters": {"path": "notes.txt"}}}
{"action": "fs.delete", "parameters": {"path": "notes.txt"}, "approval_token": "<token>"}
```

It also answers `capabilities` (the whole operation table) and `session` (what
kind of session this is). Every call returns the receipt: status, checks,
evidence, error, and a sentence for the planner.

## 7. The six statuses

| Status | Means |
| --- | --- |
| `VERIFIED_SUCCESS` | it ran and the expected state was observed |
| `EXECUTED_UNVERIFIED` | it ran and the check could not be made |
| `FAILED` | it did not run, or it ran and the check said no |
| `TIMED_OUT` | it started and did not finish inside its budget |
| `DENIED` | policy refused it |
| `APPROVAL_REQUIRED` | the owner has to say yes; the receipt carries the token |

### What a receipt carries

Alongside the epoch fields (`started_at`, `finished_at`, `duration_ms`, unchanged):
`timestamp_utc` (ISO 8601, Z), `timestamp_local` with its offset, `timezone`,
`project_id`, `session_id`, `agent_id`, the `action_id`, the operation and its
parameters, the risk grade, the approval, the result, the checks, the evidence paths,
any error and any warning.

`timestamp_utc` is UTC, always, and never depends on the machine. The local fields
are the machine's own zone, and where that zone comes from is fixed: a configured
`HOST_TIMEZONE` wins; otherwise Windows is asked through
`GetDynamicTimeZoneInformation` (`TimeZoneKeyName`, for example "Egypt Standard
Time"), and the wall clock comes from the operating system, so daylight saving is its
business; on POSIX the zone comes from `TZ` or `/etc/localtime`. **If the zone cannot
be determined, `timezone` and `timestamp_local` are empty and the receipt carries a
warning saying so.** It is never UTC wearing a local label: a receipt from a machine
in Cairo that says `timezone: UTC` is a wrong fact that looks right, and a reader has
no way to tell.

`session_id` is the runtime's own session, passed down from the orchestrator.
`agent_id` is the requester. `project_id` comes from the caller: `agent_from_settings`
takes it as an argument and otherwise reads `settings.project_id`, so a deployment that
has no project passes none and the field stays empty rather than being invented here. The
host agent never guesses one.

**The receipt declares its own shape.** Every receipt carries `schema`
(`sovereign-twin.host.receipt`) and `schema_version` as its first two fields, and
`core/host/receipts.py` declares the whole field set in `RECEIPT_FIELDS` and the ones a
reader may rely on in `REQUIRED_FIELDS`. The engine run receipt travels inside `result`,
which is a plain dict, so it has its own declaration - `engines.RUN_RECEIPT_SCHEMA`,
`RUN_RECEIPT_FIELDS`, `RUN_RECEIPT_REQUIRED_FIELDS` - because those are the fields a later
phase reads one by one and nothing above them would notice one changing. A field added to
either without being declared fails the schema test rather than appearing in the log
undocumented. Version 1 is every receipt
written before the version existed - the same fields, no declaration - and
`normalise_receipt` reads one of those and says it is version 1 rather than guessing; a
version or a schema name this reader does not know comes back with a warning naming it, and
fields it does not recognise are kept rather than dropped, so a newer writer's receipt
survives a read here. That is what lets a later phase tell which shape it is holding.

What it never does is fill a missing required field with a plausible default. A payload
that never stated an outcome is not a failed action and one that never recorded a result is
not "nothing happened", so those fields come back as `None` and are named in the warnings -
the required keys are always present, as `REQUIRED_FIELDS` promises, and every one the
payload did not carry says so. A payload that is not a receipt at all, or a line the log
could not parse, comes back with `schema_version: None`: no version, because there is none,
so a reader comparing numbers cannot mistake it for one it understands - and with every
other field `None` too, because a fresh receipt's `requester: "agent"` on a line nothing
recorded is a fabricated attribution, not a default.

Every input action also carries `application`: the handle, process name, class name and
title of the window the action was aimed at, as the approval bound it. A workflow that
acts on one application, switches to another and comes back leaves one of these per
action, so a reader can see which application each keystroke hit instead of
reconstructing it from a handle number Windows recycles. The wall-clock fields are additive: a receipt written
before they existed still parses and verifies, and a test says so.

### What a cancelled workflow's receipt says

A saga can be stopped with `SagaOrchestrator.cancel` or `MasterAgent.cancel`. Stopping is
neither a failure nor a completion, and a status word alone cannot answer the question a
person asks afterwards - did the send happen, and did the one after it? - so every
snapshot carries a `partial` block:

| Field | Means |
| --- | --- |
| `stopped` | `completed`, `cancelled`, `failed`, `undone`, `uncertain` or `not_finished` |
| `reason` | why it stopped, in words |
| `ran` | step indices whose work happened |
| `not_run` | step indices that never ran, and will not |
| `failed` | step indices that raised |
| `unknown` | step indices whose execution cannot be told |
| `execution_uncertain` | true when `unknown` is not empty |

A cancellation rewrites nothing: the steps that succeeded stay `SUCCEEDED`, the later ones
stay `PENDING`, and `resume()` on a cancelled saga returns it unchanged rather than
restarting it. The one case that cannot be answered is a cancellation while a step is
inside `execute()`: the store has the write-ahead `RUNNING` row and nothing else, so the
saga becomes `NEEDS_MANUAL_REVIEW` with `execution_uncertain` true. Guessing either way is
how a double send is recorded as "did not run" or a lost one as "done".

## 8. Capability matrix

45 operations. `no` in the implemented column means the operation is classified,
refused, and has no code path.

| Operation | Risk | Implemented | What proves it |
| --- | --- | --- | --- |
| `app.close` | destructive | yes | the process is gone, or the receipt says it is still running |
| `app.launch` | low_risk | yes | the process exists after the launch, and its window was seen when a window was requested |
| `app.list` | read_only | yes | every process id in the result is still running |
| `cmd.cmd` | destructive | yes | the process exited, its output was captured, and its exit code is the one in the receipt |
| `cmd.elevated` | privileged | **no** | the command runs in an elevated token and the token's integrity level reads back as high |
| `cmd.powershell` | destructive | yes | the process exited, its output was captured, and its exit code is the one in the receipt |
| `credential.read` | sensitive | **no** | nothing: a read of credential material has no verification that makes it acceptable |
| `desktop.state` | read_only | yes | the active window, when there is one, is in the window list |
| `disk.operate` | privileged | **no** | the volume's geometry and file system read back as the ones that were requested |
| `fs.append` | moderate_risk | yes | the file grew by exactly the bytes appended and ends with them |
| `fs.copy` | moderate_risk | yes | the destination exists and its digest equals the source's |
| `fs.delete` | destructive | yes | the path does not exist afterwards |
| `fs.exists` | read_only | yes | the answer is the filesystem's own |
| `fs.list` | read_only | yes | the listing matches a second read of the directory |
| `fs.mkdir` | low_risk | yes | the directory exists and is a directory |
| `fs.move` | moderate_risk | yes | the source is gone and the destination has the source's digest |
| `fs.read` | read_only | yes | the bytes read back hash to the digest in the result |
| `fs.rename` | moderate_risk | yes | the old name is gone and the new one has the same digest |
| `fs.stat` | read_only | yes | the size and digest are read from the file itself |
| `fs.write` | moderate_risk | yes | the file exists and its digest equals the digest of the bytes sent |
| `key.hotkey` | destructive | yes | the combination was delivered with every modifier held |
| `key.press` | low_risk | yes | the window that was asked for is still the foreground window, the control with the focus was re-read, and the key was delivered |
| `mouse.click` | low_risk | yes | the pointer is at the coordinate, and the window under it before the click is the window under it after |
| `mouse.drag` | low_risk | yes | the window under the start point and the window under the end point were both re-read and both are the authorised window, and the pointer ends at the destination |
| `mouse.move` | low_risk | yes | the pointer reads back at the requested coordinate |
| `mouse.scroll` | low_risk | yes | the pointer is at the coordinate before the wheel turns |
| `proc.inspect` | read_only | yes | the process is still running and its start time matches |
| `proc.list` | read_only | yes | every pid in the result is still running |
| `proc.terminate` | destructive | yes | the process is gone from a second read of the process list |
| `registry.write` | privileged | **no** | the value reads back from the key with the data that was written |
| `screen.capture` | read_only | yes | the PNG exists, decodes, and its size matches the requested area |
| `screen.monitors` | read_only | yes | the list is non-empty and every rectangle has a positive area |
| `service.control` | privileged | **no** | the service's state reads back as the state that was requested |
| `system.config` | privileged | **no** | the setting reads back with the value that was requested |
| `text.type` | destructive | yes | the typed text is reported as delivered, the count of characters sent matches the string, and the window was re-read before the typing |
| `window.active` | read_only | yes | the handle matches a second read of the foreground window |
| `window.close` | destructive | yes | the window is gone, or the receipt says it refused to close |
| `window.focus` | moderate_risk | yes | the foreground window reads back as the requested handle |
| `window.inspect` | read_only | yes | the window still exists and the node count is what was returned |
| `window.list` | read_only | yes | every returned handle is still a window |
| `window.maximize` | low_risk | yes | the window reports maximized |
| `window.minimize` | low_risk | yes | the window reports minimized |
| `window.move` | moderate_risk | yes | the window rectangle reads back at the requested position |
| `window.resize` | moderate_risk | yes | the window rectangle reads back at the requested size |
| `window.restore` | low_risk | yes | the window reports neither minimized nor maximized |

## 9. Testing

Five kinds of proof, kept apart, because they are five different claims and this
document will not let them run together.

| # | Kind of proof | What it can establish | Where it ran |
| --- | --- | --- | --- |
| 1 | automated CI results | the logic: classification, activation resolution, approvals, digests, sequences, the facade, the identifiers | Linux 3.10, Linux 3.11, Windows 3.10 and the Docker build, on every push |
| 2 | stand-in tests | the decision path, given what the platform reports: that an unknown target asks, that a stale state is not believed, that a failure cannot fall through to safe. **Never** what Windows returns | the same runs |
| 3 | real interactive Windows integration | what `IUIAutomation`, `DM_GETDEFID` and the dialog manager actually return for a native dialog this suite creates, **and which control Windows actually activates** when real Enter arrives | `tests/test_phase1_uia_windows.py`, on the owner's desktop and, since run 147, on the Windows CI job as its own step (34 of 34 then; the module is 37 checks now, and the latest run's own line is quoted in the report) |
| 4 | local acceptance by the owner | that the layer works on his machine, through `scripts/host_acceptance.py` | his laptop, by him. No result is claimed here until he gives one |
| 5 | known limitations | what none of the above proves | section 10 |

Rows 1 and 2 are what a green build means. Row 3 is the one that matters for this
round's central claim - that the layer reads Windows' own answer about the default
button rather than a constant - and it is the row the Windows job fills: it installs `comtypes` and runs the module as
its own step, where it passed 34 of 34 in run 147 - the module's size then; it is 37 checks now. A skip is still not a pass anywhere.

The local suite creates a real `#32770` dialog with `CreateDialogIndirectParamW` and a
plain window, moves the focus between its controls, and compares what the layer reports
with what the dialog manager and `GetFocusedElement` say.

It also settles the question the whole design rests on - does Windows activate the
control the resolver names? - by asking Windows instead of itself. A dialog with an
edit, an OK, a Cancel and a configurable default records the `WM_COMMAND` it receives;
the test observes, predicts, then delivers **real Enter through `SendInput`**, the same
call the product makes, and compares **the control id the resolver named with the id
the dialog recorded** - not the category. A category assertion proves the resolver's
opinion; the id comparison proves the claim. Nothing in that path calls the resolver or
invokes a button's callback.

Nine activation methods, and the counts mean different things: seven deliver Enter
through `SendInput`, one delivers a real Tab, and two press no key at all - they take a
dialog destroyed before activation and an invalid handle, and prove the resolver fails
closed and asks instead of guessing.

Scenarios: edit focused with a default button; Cancel focused; **Cancel focused with
Cancel as the default**, pressed with Enter and with Space - the two cases where the
focus and the default agree, so the row asserts where the answer came from (the
dialog manager's `DM_GETDEFID`) rather than only that the ids match; **real Tab** navigation,
with the focused handle, its control id, `DM_GETDEFID` and the predicted control
recorded before and after, so whether the default follows the focus is reported rather
than assumed; a destructive default with the focus elsewhere;
a harmless default; a multiline edit, where Windows keeps Enter and no button is
pressed; a dialog whose buttons carry no default, where the resolver asks and Windows'
answer is recorded rather than predicted; and the failure cases - a dialog destroyed
before activation, an invalid handle, and information the platform could not supply.

The apartment is checked against ole32 by eight more native checks: an existing
apartment used and not owned, a fresh thread initialised and given back, `S_FALSE`
holding a reference that one release leaves in place and two take down, an MTA refused,
`RPC_E_CHANGED_MODE` observed on a real apartment change, repeated access reusing one
object, two threads with two objects, and a finished thread leaving this one usable.

Scope: a classic Win32 dialog with standard buttons. It says nothing about a
custom-drawn dialog, a provider that lies about its role, or a third-party application.

Every check prints `PASS`, `FAIL` or `SKIP` and one verdict line, and the exit code
follows: 0 when every check that ran passed, 1 when any failed, 2 when the suite could
not run at all because this is not Windows or `comtypes` is missing. A skip is not a
pass, and the verdict says so.

```powershell
python -m pip install -r requirements.txt
python -m pip install comtypes
python -m tests.test_phase1_uia_windows        # PASS/FAIL/SKIP per check, then VERDICT
"exit code: $LASTEXITCODE"
```

The first run on a machine that has never used comtypes generates the UI Automation type
library, because comtypes writes its wrapper into `comtypes.gen` the first time it is
asked for one; `core/host/uia.py` asks, so the suite runs on a fresh machine with no
manual generation step. Notepad and PowerShell are found under `%SystemRoot%\System32`
rather than through PATH, so a machine whose PATH cannot resolve them still runs those
checks. Notepad is not launched from System32 - the policy confines a launch to the
workspace - so the check copies it into the run directory and launches the copy, and
PowerShell is run from `System32\WindowsPowerShell\v1.0` directly.

The COM checks assert each claim they print rather than asserting only that the call
succeeded: an apartment that already exists is used and not owned, a worker thread holds
an apartment of its own while it runs, and neither the worker nor its cleanup changes
this thread's apartment or ownership. Each of those invariants has a case in
`tests/test_phase1_activation.py` that breaks it and asserts the *named* assertion
fails, so the checks are proved to bite without a Windows machine.

comtypes is optional, and the conservative path is described in section 5. Without it
the receipt's `gui.source` is `win32` or `none`, and Enter, Space and Delete ask where
nothing could be identified - so the weaker path is visible in the receipt rather than
looking like a normal safe answer.

```bash
python -m unittest discover -s tests -t .          # 2424 tests, no network
python scripts/host_acceptance.py --workspace C:\host-acceptance   # 36 checks, every run
python scripts/host_acceptance.py --workspace C:\host-acceptance --yes
python scripts/host_acceptance.py --simulated      # no desktop needed
```

Every implemented operation is exercised by `tests/test_phase1_operations.py`,
which also fails if an operation in the table has no test behind it. What the suite
covers: the operation table, the path rules (traversal, sibling
prefixes, UNC, protected prefixes, credential names, alternate data streams,
symlinks out of the workspace), the single door and its refusals, approvals
against a real `DurableApprovalGate`, the facade on a simulated desktop, the
command policy (the encoded-command family including quoted payloads, the
refusal list, the approval verbs),
receipts and redaction, the tool adapter, and the acceptance groups.

What the suite cannot cover here: **a real desktop.** The CI jobs have not been shown to
have an interactive session, so screen capture, input injection and window activation
are only ever exercised against the simulated backend there. That is why
`scripts/host_acceptance.py` exists and why its results name the backend.

### Which acceptance groups a runner can prove, and which only his laptop can

| Group | What it checks | Proven in CI? |
| --- | --- | --- |
| 1 perception | monitors, capture to a file, the active window | **No.** Capture and the active window are a real desktop. CI exercises the code against the simulated backend only. |
| 2 input | the pointer moves and reads back | **No.** Input injection needs an interactive session. Simulated in CI. |
| 3 applications | launch, find the window, focus, minimise, restore, close | **Partly.** Launch and process inspection are real on any Windows; focus, minimise, restore and close need a window on a desktop. Simulated in CI. |
| 4 filesystem | create, write, read, rename, copy, move, delete in the workspace | **Yes.** Real files, real digests, on both platforms. |
| 5 commands | PowerShell and CMD, exit codes, timeouts, tree cleanup | **Yes on Windows**, for the real shell; skipped on Linux with the reason. |
| 6 security | every refusal: traversal, credentials, refused verbs, elevation, approval | **Yes.** These are policy decisions and they are the same on every platform. |
| 7 orchestration | the `host` tool answers with a receipt | **Yes.** |
| 8 reliability | the session says what kind of session this is | **Yes.** |

So: groups 4, 6, 7 and 8 are proved by CI on both platforms; group 5 is proved by
CI on Windows; groups 1, 2 and most of 3 are **local acceptance** - they are what
`scripts/host_acceptance.py` is for, and a green CI run says nothing about them.

## 9a. Command execution boundaries

**The sentence that matters: the command layer is a policy, not a sandbox.** A
PowerShell command this list does not name can do anything the account can do. What
the layer does is make a command a question rather than a keystroke, and make the
common ways of hiding one fail.

What is enforced, in order:

1. **Every shell command is destructive**, so it always goes to the owner. There is
   no configuration that turns that off, because a shell is not a moderate action.
2. **The command is checked at the door, before the owner is asked.** A verb the
   policy refuses is `DENIED` outright; asking him to approve `format C:` and then
   refusing it would teach him the approval means nothing.
3. **Refused outright:** elevation (`runas`, `Start-Process -Verb RunAs`), registry
   modification, boot configuration, disk and partition operations, disk format and
   wipe, security configuration, network configuration, account creation, privilege
   grants, ownership and ACL changes, scheduled-task creation, service control, WMI
   deletion, software installation, host power state, shadow-copy deletion, event-log
   clearing, and the execution proxies whose only purpose is to run something else:
   `mshta`, `regsvr32` with a remote scriptlet, `installutil`, `bitsadmin /transfer`.
4. **Asked about, never silently run:** deletion, process termination, `git push`,
   `Start-Process`, a nested `cmd /c`, `wscript`/`cscript`, `rundll32`, `msbuild`,
   `dotnet run`, and an interpreter given inline code (`python -c`, `node -e`).
5. **An encoded command is decoded and scanned**, in every spelling PowerShell
   accepts, including a quoted payload. `Invoke-Expression`, `FromBase64String`, and
   anything that fetches code (`Invoke-WebRequest`, `DownloadString`, `curl`) are
   refused.
6. **The approval is bound to the command's digest**, not to the word "command": an
   approval for `dir` does not cover `del`.

**What it does not cover, exactly:** any .NET call (`[IO.File]::Delete(...)`,
`[System.IO.Directory]::Delete(...)`), `Register-ScheduledTask` and the other cmdlets
that wrap what the refused verbs do, `wmic process call create`, `certutil
-urlcache`, registry writes through `Set-ItemProperty -Path Registry::...`, a
PowerShell alias for a refused verb, a parameter abbreviation outside the
encoded-command family, and any program on the machine that does the same thing under
another name. Approval is a decision about a command, not a proof about its effect;
the receipt records what ran, what it printed and what the check observed.

## 9b. Unity and Blender

Both engines have a documented non-interactive entry point, and this layer uses it rather
than driving their windows: a batch run reports its own exit code and log, and a GUI
reports neither.

| What | Where |
| --- | --- |
| Unity profile, from `HOST_UNITY_PATH` | `engines.unity_profile` |
| Blender profile, from `HOST_BLENDER_PATH` or the `blender` on `PATH` | `engines.blender_profile` |
| Unity's entry point: `-batchmode -quit -nographics -projectPath P -executeMethod M -logFile -` | `engines.unity_batch_arguments` |
| Blender's entry point: `--background [file.blend] --python script.py` | `engines.blender_background_arguments` |
| The runner: exit code, crash versus failure, hang detection, kill | `engines.run` |
| A health read that names the missing setting | `engines.profiles_from_settings` |

A missing or wrong path is refused with the setting named - `HOST_UNITY_PATH` is not
guessed, because an editor install path differs per machine and per version.

**What is proven, exactly.** The profiles, the argument builders, the refusal for a
missing install, and the runner are proved by `tests/test_phase1_engines.py`, and every
one of those runs executes a small Python script in place of the engine. The stand-in is
run through the interpreter (`sys.executable` plus the script path), because Windows
honours neither a shebang nor a bare `.py`; the crash case asserts the shape the platform
actually reports, a negative exit code on POSIX and the terminating code on Windows. That
is what makes the cases run on the Windows job rather than skip there.

What it proves is the supervisor: a real child process is started, its output is read as
it arrives, a non-zero exit is a failure, a crash is distinguished from a failure, a run
that says nothing is killed and reported as hung, the log kept in the receipt is bounded,
and the child is killed on every abnormal end. What happens to the child's own children
differs by platform and the receipt says which case it was: on POSIX the group is taken
while the parent is alive, so a failed run's children are still reachable after it exits;
on Windows the tree is stopped through `taskkill /T`, which walks the tree from the
parent's pid, and a failed run's parent has already been reaped by the time the failure is
known - so its children survive, the receipt reports the tree as unconfirmed rather than
stopped, and a job object is the fix and is not built here. The tests pin both: the
grandchild's marker file must not appear on POSIX and does appear on Windows.

**What the tree claims.** Three separate fields, because they are three separate facts:
`child_stopped` (the process this layer started is gone), `group_confirmed_empty` (the
process group holds no live process - what POSIX can see) and `tree_confirmed_stopped`
(the platform's own tree operation ran and found nothing it failed to end). On Windows
that operation is `taskkill /T /F` and the field is true when it exits 0 - which says
taskkill found nothing it failed on, not that the tree is empty: a descendant orphaned
before taskkill ran is not in the chain it walks. On POSIX there is no tree operation, so
the field is false: an empty group is not an empty tree. It is `None` when the tree was
never reached - on Windows, when the parent had already exited and there was no pid for
`taskkill` to walk from. A descendant that starts its own session is outside all three,
and `tree_stop_note` says which check was made. `tests/test_phase1_engines.py` pins both
limits with a run whose grandchild escapes and writes a marker file.

`group_confirmed_empty` is `None`, never `True`, when the group cannot be read - and that
includes the case where the question was asked and the answer was not understood. The
group is read from `/proc` where it exists, and otherwise from `ps`, trying the GNU, BSD
and busybox argument shapes in turn. An answer is believed only when pid 1 is in what was
parsed: every real listing contains it, so its presence is what shows the columns were
read as intended. That is a check on the format, not on membership - nothing here cares
which group init is in - and it is what stops a `ps` that ignores `-o` from turning a live
group into a confident "confirmed empty". Five tests cover it, including a stand-in `ps`
that exits 0 while printing the default columns, and the receipt is asserted, not only the
helper.

The cost of that rule, stated so it is not a surprise: on a host where `/proc` is mounted
with `hidepid=2`, or any mount where `/proc/1/stat` is not readable by this user, the
reader cannot see pid 1 and returns `None` on every run. `group_confirmed_empty` is then
permanently unconfirmed and every abnormal end's note reads "the process group could not
be asked what is left in it". That is the direction this field must fail in - unconfirmed
rather than a false empty - and on such a host the tree claim is simply not available.

**What is not proven.** That a real Unity editor accepts `-executeMethod` here, that a
real Blender accepts `--background --python`, what either prints when it fails, and what a
project's own method does. Those need a real install, a real project and a real scene, and
nothing in this tree claims them.

**What the child can see, and what the receipt says about it.** A project's
`-executeMethod` and a `--python` script are arbitrary code by design, so the child does
not inherit this process's environment: it gets an allowlist (`PATH`, `SystemRoot`,
`TEMP`, `USERPROFILE` and the variables a build needs) plus whatever the caller passes.
`pass_through_environment=True` hands over everything, and the receipt records which of
the two was used. The receipt also says `output_truncated` when the log was longer than
the tail it keeps, and `child_stopped`, `group_confirmed_empty` and
`tree_confirmed_stopped` say what was actually established about the processes the run
started - `None` where the question was not answered, which is a different thing from
answered no. Lines are kept without their terminator, and a Windows CRLF is one
terminator: the Windows job is where that was found, when every line of every receipt
there carried a carriage return the engine never printed and a blank CRLF line counted as
output, which is how a hung engine would have escaped the silence check.

The log is read as bytes in chunks and split here, on both terminators, rather than with
`readline`. A build reports progress with a carriage return and no newline at all - Unity
does - and a reader that waits for a newline delivers nothing from such a run, so the
silence clock never moves and a healthy engine is killed as hung. A `\r` tick is
therefore output, because it is how a long build says it is alive, and it is not a line:
each tick overwrites the last in place, so a line's content is what follows its last
carriage return. Ten thousand ticks land in the receipt as one line with the final
content, not as ten thousand. `output_lines` counts lines - a run that prints only ticks
and never terminates one counts one when the first tick arrives, and does not count again
however many follow - and `output_truncated` stays what it was: the tail limit's own fact,
true only when the receipt dropped whole lines. A tick stream is not truncated by that
limit, it is overwritten by the terminal's own rule, and the receipt says nothing it
cannot back about the ticks it never showed.

Three things the reader has to be right about, because a pipe splits wherever it likes and
a build writes as fast as it likes:

* **The ceiling runs on every iteration.** It used to be checked only when nothing had
  arrived, so a fast stream postponed it: ticks every millisecond against a one-second
  ceiling ran to the child's own exit, and a spinner that never exits meant the run never
  returned at all. The ceiling and the silence window are now checked whether or not
  output arrived, and the test drives 1ms and 20ms ticks against a one-second ceiling on a
  watchdog thread, because the defect was that the call did not come back.
* **A terminator split across two reads loses nothing.** On Windows every terminator is
  CRLF, and the two bytes can land in different reads: a carriage return in one and a
  newline in the next arrives as an empty segment, which now closes the line in flight
  instead of leaving it open for the next line to overwrite. Tested with a 4-byte read
  size and a split write.
* **A character split across two reads is not a lost byte.** A read can end in the middle
  of a UTF-8 character; only content that decodes cleanly is sent as progress, so
  `output_decoded_with_replacement` stays false for a character that was merely late.

A segment that never terminates is bounded at `MAX_SEGMENT_BYTES` (64 KB), keeping the
newest part and sending progress as it arrives. Unbounded, 32 MB of it completed with the
whole log dropped, because nothing was ever delivered to the tail; it hangs only when the
silence window is shorter than the write takes, which is the measured half of that story
and the only half worth claiming. A terminal shows the end of a line that long, and so does
the receipt - and it says so: `output_segment_capped` is true, with
`output_segment_bytes_dropped` and `output_segment_bytes_kept` alongside it.
`output_truncated` keeps its own meaning, whole lines dropped by the tail limit, because a
capped line and a dropped line are different facts and a reader that could not tell them
apart would read an incomplete log as a complete one.

One limit this leaves, on the page rather than discovered: progress is only sent for
content that decodes cleanly, so a long unterminated write of bytes that are not UTF-8
still sends nothing and is reported hung on the silence window. That is how it behaved
before the cap, no build engine writes that, and it is a limit rather than a bug - but a
reader of this document should not have to find it out from a hang.

**What is not proven, and is not claimed anywhere.** That a real Unity editor accepts
`-executeMethod` on this machine, that a real Blender accepts `--background --python`,
what either prints when it fails, and what a project's own `-executeMethod` target does.
Those need a real install, a real project and a real scene. Nothing in this tree says
Unity interaction works, and no test in it has run either engine.

## 9c. What the layer may spend

The owner's machine is an i7-8665U with 16 GB, and it is doing his work at the same time.
So the layer has an explicit budget, and going over it is a refusal that carries the
numbers rather than an `OSError` or a swap storm somewhere else.

| Bound | Default | Configured by | Over it |
| --- | --- | --- | --- |
| Threads this layer has live | 32 | `HOST_MAX_THREADS` | the call is refused, with the ceiling in the reason |
| Memory it has reserved | 512 MB | `HOST_MEMORY_CEILING_MB` | the reservation is refused before anything is allocated |
| Entries in a ledger kept for the record | 64 | `HOST_LEDGER_SIZE` | the oldest are dropped, and the ledger says how many |

Every driver call takes a thread slot and releases it when the thread ends, so a thread
stuck in a Win32 call keeps its slot - which is the honest accounting, and the reason the
budget refuses rather than waits: waiting for a slot held by a hung call is waiting for
the hang to clear. The table of abandoned calls is bounded by the same ledger size, and a
session that meets too many hung calls stops starting new ones instead of growing a table
of threads nobody can stop.

`ResourceGuard.usage()` reports what is live against each ceiling, and
`ResourceGuard.refusals()` the refusals with their reasons - both bounded, both honest
about what they dropped.

## 9d. What a later phase can rely on, and what it must not

Phase 2 onwards needs to use this layer without depending on how it is built. What is
stable, and where each thing is declared:

| what | declared as | what a later phase may do with it |
| --- | --- | --- |
| the receipt's shape | `receipts.RECEIPT_SCHEMA`, `receipts.SCHEMA_VERSION`, `receipts.RECEIPT_FIELDS`, `receipts.REQUIRED_FIELDS` | store receipts, compare versions, rely on `REQUIRED_FIELDS` and nothing else |
| the statuses | `receipts.Status`, six of them | branch on them; a seventh is a schema change and the test says so |
| the operation table | `risk.describe_table()`, `risk.TABLE_VERSION` | plan against the operations, their grades and parameters |
| time | `timestamp_utc`, `timestamp_local`, `timezone` | order events and reason about them without knowing the machine |
| identity | `action_id`, `project_id`, `session_id`, `agent_id` | join receipts to a project, a session and an agent |
| errors | `error`, `warnings`, `checks` | report what went wrong without parsing prose |
| cancellation | `TIMED_OUT`, `DENIED`, and a saga's `partial` block | tell "did not finish" from "did not start" from "stopped half way" |
| permissions | the approval block on every receipt | see what was approved, for what target, and when it was spent |

What a later phase must not do: import `core.host` internals to act - dispatch goes
through the agent and its approvals, always; assume an operation name it saw once still
exists, because the table has a version and `describe_table()` is how to read it; or treat
a receipt it does not understand as an empty one, because `normalise_receipt` names what
it does not know rather than guessing.

`describe_table()` is data only. It carries no callable, no handle and no dispatch path,
so reading the table cannot run anything - a test asserts exactly that. What it does not
carry is equally deliberate: nothing about how an operation is implemented, so a later
phase cannot come to depend on the current implementation by accident.

## 10. Known limitations

- **The command policy is a policy, not a sandbox.** It names families of verbs it
  refuses (elevation, registry, services, disk, network configuration, account
  creation, software installation, power state, shadow copies, event logs) and
  families it asks about (deletion, process termination, `git push`). It does
  **not** cover: .NET calls such as `[IO.File]::Delete`, `Register-ScheduledTask`,
  `wmic process call create`, `certutil -urlcache`, registry writes through
  `Set-ItemProperty -Path Registry::...`, parameter abbreviations other than the
  encoded-command family, or a program it does not know that does the same thing.
- **A click is low risk, and a click into a terminal is not.** A click is
  authorised against the window under the point, the same way a key press is
  authorised against the window it names: if that window is a terminal, the click
  needs the owner's yes, and the approval is bound to that window's identity. The
  click re-reads the window under the point immediately before it lands and refuses
  if it changed, became unidentified, or became a shell, and the receipt records
  whether the window before the click is the window after it. Requiring a yes for
  every click would make the layer useless for the work it exists to do; requiring
  it for a click that can run a command does not, so an ordinary application window
  is clicked without asking.
- **The Windows tree kill is a tree walk**, not a job object: a grandchild that
  re-parents first can survive, and a tree stop after the parent has been reaped cannot
  reach the tree at all - which is the case for every failed run, since the failure is
  only known once the parent has exited. The receipt reports that case as unconfirmed
  (`tree_confirmed_stopped: None`) and the test pins the grandchild surviving it.
- **The native checks need the foreground, and a long process does not give it to
  them.** They create a dialog and press real keys into it, so the dialog has to be the
  foreground window when `SendInput` runs. Inside a whole-suite process on the Windows
  runner, `test_a_edit_focused_activates_the_predicted_default` saw its dialog receive no
  `WM_COMMAND` at all, while the same check passed standalone on the same runner eighteen
  seconds earlier (run 147). The consequence is not only a test one: an Enter that does
  not land leaves the action dispatched and not executed, and the command is the only
  thing that proves it arrived - so a receipt that said the press was sent would be
  telling the truth about the send and a lie about the effect. Severity: moderate; it
  makes the acceptance harness unreliable in a busy process, and it is the same shape as
  a dispatch that lands in the wrong window. Workaround: run the module on its own, which
  is what CI and the owner's procedure do. Fix path, block 2: assert the foreground
  before injecting and fail with that reason, and consider a foreground precondition in
  the product's dispatch rather than only in the harness.
- **A recycled handle is refused, and the refusal says why.** A window that closes between
  the approval and the dispatch, and a new window that inherits its number, are both
  refused - the approval is bound to the target, so the digest does not match and nothing
  is sent. That holds even for an impostor with the same process, class and title, because
  the binding is what is compared and not the window. The refusal now names the target the
  approval was issued for, the target the action names, and the window that answers to the
  handle now, so the owner can tell a stale window from a mis-spent token. A token nobody
  issued is refused as such: the gate spends the approval the caller was given, not any
  live approval for the same action.
- **A key goes wherever the foreground is, and the foreground can move between the check
  and the send.** `_focus_for_input` puts the window in front and reads it back before the
  classification and the authorisation; `_require_foreground` reads it again immediately
  before `SendInput`, and refuses when it is not the target. What remains is the gap
  between that read and the `SendInput` call itself, which is microseconds of Python and
  cannot be closed from inside this process. Severity: low, and the failure direction is a
  refusal. Workaround: none. Fix path: a hook that attaches the input to the target thread
  (`AttachThreadInput`) or a check the platform performs, which is a larger change than
  this block. The receipt says which foreground the press was sent under, so a reader can
  tell "sent" from "sent while the target was in front".
- **The context label is only as good as the tree it was read from.** A control is
  labelled with the nearest enclosing window, which is what makes a button inside
  "Delete project? This cannot be undone." a yes to that question rather than an ordinary
  OK in "Project Manager". The label still comes from the window's title, so an
  application that puts the question in a text node and titles its dialog something
  harmless is judged by the text node instead - `dialog_text_of` reads those, and the
  grade is the worse of the two. Severity: low; both signals are read. Workaround: none.
  Fix path: none needed.
- **A tree is not always nested, and the label cannot depend on it.** `win32.gui_tree`
  reads UI Automation first and appends the Win32 child list to those nodes *as siblings*
  when the provider exposes no buttons - what a classic dialog looks like when UIA sees the
  window and not its controls. In that tree nothing encloses the buttons, so a walk that
  only inherits from parents found no dialog for any of them and a destructive dialog's OK
  was graded ordinary: `H2` on the Windows job recorded `kind identified_safe,
  destructive False, asks False, the OK button carries ''`. Closed in two places -
  `buttons_with_dialog` takes the title of the window the nodes were read from and uses it
  for a button with no enclosing window, and the Win32 children the merge adds carry that
  caption themselves. A destructive dialog now asks whichever shape the tree arrives in.
  Two residual edges, named rather than left to be found. On the Win32-only branch - UI
  Automation sees nothing at all - `win32.py` builds nodes with `_control_node`, which sets
  no dialog, so that tree is flat and untagged; production covers it because the call site
  passes the window title and `classify_key` also reads the body text from the flat tree, so
  a destructive body is still caught. What is left is a window with **no caption at all** on
  that branch: no dialog label, no caption, only the body text - and if the body says
  nothing either, the action is not identifiable and asks. And the ask surface is wider than
  before: an ordinary OK in any pane of a window whose caption contains a destructive word
  now asks, which is fail-closed by design and not a defect.
- **A command id can name more than one button, and the layer cannot tell which handler
  it reaches.** The layer reads a caption, a control id and the command id Windows sends;
  the handler behind that id is the application's. When two buttons in the dialog answer
  to the same id, `activation._one_handler` refuses the target and Enter asks rather than
  being sent. What remains open is the same id reaching a *different* handler through an
  application that dispatches inside its own handler: the control tree cannot show that,
  and nothing in this layer reads the application's code. Severity: moderate, and it is a
  question rather than an execution, which is the direction to fail in. Workaround: none
  needed. Fix path: an application-side signal (a UIA pattern the app publishes), which
  is not in this phase.
- **A source sweep cannot see every way to import a module.** The boundary sweep
  refuses an import of the input layer written as an import statement, as a literal
  string, and - since this round - as `__import__` or `importlib.import_module` with a
  computed name, anywhere outside `core/host`. What it cannot see is the same builtin
  reached through `getattr`, and a module loaded from a file path
  (`spec_from_file_location`, which the skill loader uses for skill files). Severity:
  moderate; it is a route to the primitives only for code that is already inside this
  process. Workaround: none needed for the product's own paths. Fix path: the same
  process boundary the seal needs; a sweep over source is a detection aid, not an
  enforcement point.
- **A decision can still be recorded from inside the process.** The policy used to
  export `_register_test_decision`, a production entry point for sealing a decision the
  policy never made; it is gone, because a production affordance for forging a decision
  is worse than a test that names the internals it needs. What remains is
  `_seal_decision` and the `_DECISIONS` table. Python has no private names, so a caller
  who reaches them gets a decision nobody made, and `grants.mint` will accept it.
  Severity: high in the hostile-code model, none for the product's own paths, which reach
  the policy only through `authorize`. Workaround: none inside this process. Fix path: a
  process boundary, or a decision store the dispatcher cannot write to - the same
  redesign the seal's limitation needs. `tests/test_phase1_boundary_properties.py` holds
  what can be held here: no production module outside `policy.py` may name either
  internal, and the policy may not grow a second sealing path.
- **An apartment-bound object is now guarded, and the guard is at the boundary.** The
  module hands out `uia.ApartmentObject`, which records the thread that created it and
  raises `HostUnavailable` with both thread ids when another thread uses it or releases
  it - and refuses the release *before* dropping the reference, because a refusal that
  released it anyway would cause the crash it exists to prevent. The automation object
  and the elements the module names are guarded; the elements it reads on the way down a
  tree are not. That is a measured decision, not an omission: an attribute read through
  the guard costs 0.575 us against 0.051 us direct (2026-12-23, 300,000 reads), a node is
  about fifteen reads, so guarding every element of a two-thousand-node tree would add
  about 17 ms per inspection to protect objects that never leave their thread. What the
  guard does not cover is a caller that takes an *element* out of this module through some
  future path and uses it elsewhere: the elements that leave are guarded, and a new exit
  is one `_guard()` call away. Severity of the remainder: low. Workaround: none needed.
  Fix path: `_guard()` at whatever new exit appears, or a per-element guard if the tree
  ever grows to the point where 17 ms is affordable and the risk is real.
- **UI Automation needs `comtypes`**; without it the Win32 control tree is read
  instead, and the receipt says which.
- **A driver call that hangs is abandoned on a daemon thread** after its timeout; the
  thread can outlive the receipt, and the receipt says `abandoned_thread` with the target.
  Nothing in Python can cancel it, so what is guaranteed is the layer's own behaviour: the
  abandoned call is bound to its window, and a second operation on that window is refused
  while the call is alive (`_require_nothing_abandoned`), so the layer never writes a
  receipt on top of an action it no longer controls. A UI Automation call that hangs
  quarantines its thread the same way - the worker is marked poisoned, recorded in
  `uia.abandoned_workers()`, and the next call gets a fresh thread instead of queueing
  behind the hang and timing out too. What remains: the abandoned call itself still runs,
  and a request that never started is dropped rather than run. Severity: moderate for a
  provider that hangs on a window the owner is still using. Workaround: none needed.
  Fix path: an out-of-process driver, where the call can be killed with its process.
- **8.3 short names and trailing spaces** in a path are normalised where this
  process can see the disk; a path that does not exist yet is compared through
  its nearest existing ancestor.
- **GUI risk is judged from what a control says about itself.** A button named "Go"
  that deletes every row is invisible to the classification, and a control whose
  provider lies about its role is believed. What is protected is the small, honest set
  of signals above; what is not is semantics.
- **A custom-drawn interface asks on every click.** UI Automation and the Win32 child
  tree both see nothing there, so the tree is a root window and nothing else, the answer
  is `root_only`, and `root_only` asks. Over-asking on a canvas is the deliberate side
  of that trade. Applications with no accessibility provider at all - some games, some
  Electron builds, some Java and Qt applications - are the same case, and they ask every
  time.
- **The fallback is only used where it can identify something.** When UI Automation is
  unavailable, the Win32 child windows are read, and they can positively identify a
  standard control: a `Button` class with a caption is a button, and its caption is its
  name. When they show nothing, that is `no_accessibility`, not a clean window. There is
  no third fallback, and no screenshot guessing.
- **A change between the re-read and the injection is recorded, not prevented.** The
  window, the control, the focus and the dialog context are all read immediately before
  the input and again after it; a change between those two reads leaves a receipt marked
  `EXECUTED_UNVERIFIED` with both identities, because the input has already happened.
  Binding is not atomic: Win32 offers no "click inside this window" call, so the honest
  statement is that the target is checked as close to the input as this layer can get.
- **The sequence state is cleared by what the layer can see.** A click, a drag, typing,
  a different window, a different control, a changed dialog and the 120-second clock all
  clear it. A selection changed from somewhere else - a keyboard shortcut the layer did
  not route, an application's own menu, another program - is not seen, and the state
  would still say a select-all happened. That is why it is bounded in time and why the
  control and context identities are part of it.
- **Delete in a canvas web app grades as editing.** A web view exposes its content as
  a document, so Delete with the focus in one is judged as text editing. In most such
  applications that is undoable; in some it is not. It is the same class as a button
  named "Go", and it is stated rather than guessed at.
- **The Win32 fallback carries no focus information, so keys there always ask.** The
  focused element is read through UI Automation; when UI Automation is unavailable and
  the Win32 child tree is what answered, nothing can say what has the focus, and Enter
  or Delete in that window asks every time. That is the safe direction, and it is a
  cost of the fallback rather than a bug.
- **The focus is read through `GetFocusedElement`, and that call is Windows evidence.**
  The tests for it use a stand-in for the automation API and prove the wiring, the
  three-state handling and the decisions around it. They do not prove what real UI
  Automation returns; that is the Windows runner's result and the owner's laptop, and
  neither this document nor the report claims more.
- **The grant is a mistake guard, not an in-process boundary** (section 5).
- **A window that changes between the re-read and the injection is recorded, not
  prevented.** The window under a click is read again immediately before it lands and
  again immediately after, and the receipt carries both handles: a change between
  those two reads is `EXECUTED_UNVERIFIED` with the two ids, not a refusal, because
  the click has already happened by then. Closing that gap needs an atomic
  "click in this window" call, which Win32 does not offer; the honest statement is
  that the window is checked as close to the input as this layer can get.
- **A dialog's Enter behaviour is read, not guaranteed.** The default button comes from
  `DM_GETDEFID` on a classic dialog and from the MSAA state through the legacy pattern
  elsewhere; a dialog that subclasses its own window procedure, or a provider that
  reports nothing, leaves the answer unknown and Enter asks. A dialog with buttons and
  no default is not inert: Enter sends `IDOK`, so the OK button is the target and is
  classified like any other. With no OK button either, nothing is named and Enter asks.
- **Enter presses the default button, and Space presses the focus.** A focused push
  button does not take Enter from the dialog's default: Enter on a dialog whose default
  destroys something, with the focus on Cancel, presses the default - which is what
  Windows does, and what the native suite recorded on a real desktop. The receipt
  records both the focused control and the target, so the decision is auditable rather
  than implicit.
- **A drag that starts in one window and ends in another is refused.** The drag is
  authorised against the window under its start point, and the drop is required to
  land in that same window. Dragging between two applications is therefore not
  available through this layer yet.
