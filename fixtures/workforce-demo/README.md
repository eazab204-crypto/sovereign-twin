# workforce-demo

This is a test fixture, not anybody's project. It is a two-function calculator
with one deliberate defect: `add` subtracts, and the check in `tests/check_calc.py` catches it.

`scripts/workforce_demo.py` copies this folder to a temporary directory and runs
the workforce against the copy, so nothing here is ever modified by a demo.
