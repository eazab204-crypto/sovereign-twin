# Phase 3: how it is built, and how to run it

## The shape

Two processes, one contract, and a rule about who may claim what.

```
host (this tree, Python)                      container (GameCI editor image)
  core/unity/project.py    read the project   /opt/unity/Editor/Unity -executeMethod
  core/unity/scene.py      scenes, prefabs      SovereignTwinBridge.Run
  core/unity/serialized.py YAML, guids, metas          |
  core/unity/provenance.py what a fact is worth        | writes response.json
  core/unity/bridge.py     request/response  <---------+ reads request.json
  core/unity/docker.py     run the container
  core/unity/workforce.py  the eight roles
  core/unity/objective.py  understand -> plan -> change -> prove -> test
  core/unity/testrun.py    Unity's results file, parsed
  core/unity/repair.py     correct, re-run, never edit a test
```

The host cannot run inside the editor image: `core` imports its dependencies at import time
and the image has a bare Python with no pip. It does not need to. The contract is two JSON
files in a mounted directory, so the host writes the request and reads the response on the
machine that has Python, and the Editor answers on the machine that has Unity.

The license is a mounted home directory (`/unity-home`), because both the licensing client
and the Editor keep their state under `HOME`: the client writes the entitlement, the Editor
reads it, and the next run reuses it instead of spending another seat.

## What each part is for

- `provenance.py` - four states and nothing else: `inspected`, `failed-to-inspect`,
  `inferred`, `verified-through-unity`. Every fact in every module carries one, and the
  roles and the flow refuse to promote one into another.
- `project.py`, `scene.py`, `serialized.py` - the project without an Editor: version,
  packages, assemblies, scripts, guids, scene hierarchies, prefab overrides, and the
  problems found while reading. A fact an Editor would settle stays unverified.
- `bridge.py` - the contract. A request names an operation and its parameters; a response
  names the implementation, the Unity version, its provenance, and one entry per operation.
- `docker.py` - the container: separate stdout and stderr (docker's chatter is not Unity's
  log), a probe before anything is asked, activation through the licensing client the Editor
  ships, a validated license cache, and `-runTests` for the tests.
- `workforce.py` - the eight specialists. Each reads the project, asks the Editor where the
  question needs one, and reports findings with their provenance.
- `objective.py` - the flow: understand, plan, change, prove, test. A step that cannot be
  evidenced is reported with the dependency that stopped it.
- `repair.py` - the bounded correction loop, with one refusal built in: a candidate that
  edits a test file is refused before anything is written.
- `testrun.py` - the results file. A missing, empty or unparseable file is a failure carrying
  the text it could not read, never a zero.

## What it reuses from earlier phases

- `core/host/engines.py` is not rewritten: `unity_profile` gained the `UNITY_PATH` name with
  `HOST_UNITY_PATH` as a documented alias, and the bridge is the "real Unity accepting
  `-executeMethod`" that the module's docstring called unproven.
- The workforce write tier and its record are untouched; the objective flow's digests and
  diffs are the same shape.
- The safety, approval and audit machinery is not duplicated here: this phase adds analysis
  and an Editor, not a second permission system.

## Running it

The whole thing runs in CI on every push that touches it:

```
.github/workflows/unity.yml
  secrets    - fails loudly when UNITY_EMAIL or UNITY_PASSWORD is absent
  editmode   - the fixture's EditMode tests through GameCI's own runner
  bridge     - the host driving a real Editor: the three inspections, then four objectives
```

Locally, without Unity:

```
python3 scripts/unity_bridge_demo.py --project fixtures/unity-mini --stand-in
python3 scripts/unity_objective.py --project fixtures/unity-mini \
    --field PlayerController.speed --value 9
```

Both report what they could not prove and name the missing dependency: the stand-in says it
is a stand-in in every response, and a flow without an Editor says the proof and the test
are unverified.

With Unity, the container path is the same one CI uses:

```
python3 scripts/unity_bridge_demo.py --project fixtures/unity-mini \
    --docker-image unityci/editor:ubuntu-2022.3.22f1-linux-il2cpp-3 \
    --docker-license-dir /tmp/unity-license --activate --require-editor
```

`UNITY_EMAIL` and `UNITY_PASSWORD` come from the environment; they are passed to docker by
name, never by value, and nothing this tree builds puts either on a command line.

## Files this phase added or changed

- `core/unity/`: `provenance.py`, `serialized.py`, `scene.py`, `project.py`, `bridge.py`,
  `docker.py`, `workforce.py`, `objective.py`, `testrun.py`, `repair.py`
- `core/host/engines.py`: the `unity_profile` alias, with its test
- `fixtures/unity-mini/`: a real Unity project - scene, prefab, runtime script, asmdefs,
  EditMode tests, build settings, and the C# bridge in `Assets/Editor`
- `tools/unity_standin.py`: the same contract without Unity, saying so in every response
- `scripts/unity_bridge_demo.py`, `scripts/unity_objective.py`
- `.github/workflows/unity.yml`
- `tests/test_phase3_unity_*.py`: inspection, bridge, roles, objective, repair
- `docs/phase3-report.md`: the ten criteria, each with the run behind it
