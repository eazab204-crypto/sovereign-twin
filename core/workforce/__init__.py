"""The workforce: roles that work on a project, and the record of what they did.

The engineering team that ships with the tree reads a workspace and proposes a
change; it never runs anything, and its plan is three fixed steps. This package
grows that team rather than replacing it, in three pieces:

* :mod:`core.workforce.project` - the project a role works on: one root, one
  declared test command, and writes that cannot leave the root;
* :mod:`core.workforce.command` - running that command, guarded like the code
  sandbox guards a child (see :mod:`core.proc`);
* :mod:`core.workforce.plan` and :mod:`core.workforce.record` - the plan the
  roles are derived from, and the record of which role held which step with the
  evidence that moved it forward.

Nothing here decides that an action is allowed. That is the host's job and it
already has the machinery: a role is a plugin with a manifest, the registry
refuses what it may not declare, and the bridge computes the approval floor and
audits the dispatch.
"""
