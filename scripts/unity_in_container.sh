#!/usr/bin/env bash
# What runs inside the GameCI editor image: activate the Editor once, then let this
# project's own host code drive it through -executeMethod.
#
# This is a file rather than a string inside the workflow on purpose. Every failure so far
# in this job came from shell quoting and errexit inside a `bash -lc '...'` argument: a
# command that failed took the step down before it could say why, and a variable exported
# in that shell was empty by the time the host read it. A file has neither problem, and
# `bash -n` can check it before it is pushed.
#
# No `set -e`: each step reports its own result and the last one decides the exit code, so
# a failing activation prints its reason and the demonstration still runs and says what it
# saw. Nothing here prints a credential, and the Editor log is filtered before it is shown.
set -uo pipefail

UNITY=/opt/unity/Editor/Unity
PROJECT=fixtures/unity-mini
LOG=/tmp/activation.log

echo "== the editor =="
ls -l "$UNITY" || true
"$UNITY" -version 2>/dev/null || echo "unknown"

echo "== activation =="
"$UNITY" -batchmode -quit -nographics \
  -username "$UNITY_EMAIL" -password "$UNITY_PASSWORD" \
  -projectPath "$PROJECT" -logFile "$LOG"
echo "activation exit: $?"

echo "== the editor log, minus any line that could hold the account =="
if [ -f "$LOG" ]; then
  grep -viE "password|username|email" "$LOG" | tail -n 30
else
  echo "(the editor wrote no log)"
fi

echo "== compiler errors, if there are any =="
if [ -f "$LOG" ]; then
  grep -E "error CS|warning CS" "$LOG" | head -20
else
  echo "(no log to read)"
fi

echo "== the host driving the editor =="
# The image has Python but no pip and none of this project's dependencies, and the tree's
# core package imports them at import time. ensurepip is what a bare interpreter has.
python3 -m ensurepip --upgrade >/dev/null 2>&1 || true
python3 -m pip install --quiet -r requirements.txt
python3 scripts/unity_bridge_demo.py --project "$PROJECT" \
  --unity-path "$UNITY" --require-editor
code=$?
echo "bridge exit: $code"
# The step's result is the demonstration's result. An echo after it made this job green
# once while the bridge had failed, which is the one outcome this phase must never produce.
exit "$code"
