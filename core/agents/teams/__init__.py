"""The first wave of concrete sub-agents.

Five plugins, each wired to something the repository already has rather than to a
stub: the browser operator, the delivery staging adapter, the transfer guards and
the three service connectors. Two rules run through all of them - a missing
dependency is reported as ``unavailable`` rather than faked, and anything derived
from outside this machine is marked untrusted.
"""
