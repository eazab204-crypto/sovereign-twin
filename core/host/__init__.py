"""The Windows host execution layer: perception, input, files, commands, proof.

Phase 1 of the roadmap turns Sovereign Twin from something that reasons into
something that can act on a Windows machine, and this package is that layer. It
is deliberately one-way: the core reasoning engine knows it only through a tool
(``host``) and a receipt, and nothing in here imports the brain, the router or a
model client.

The shape:

``errors``      the failures, each one a distinct outcome
``risk``        every operation, its risk grade, and what proves it worked
``paths``       the allowlist, the protected prefixes, the sensitive names
``receipts``    one ActionReceipt per action, appended to a redacted log
``policy``      the single door: classification, approval spending, grants
``backend``     the seam between this layer and the Windows APIs
``win32``       the real backend, ctypes and GDI, no new hard dependency
``uia``         the optional UI Automation reader (comtypes, when installed)
``simulated``   a deterministic desktop, so the layer has tests on Linux
``filesystem``  the allowlisted filesystem engine
``commands``    PowerShell and CMD, with policies, timeouts and tree kills
``processes``   inspection and controlled termination
``agent``       the facade every caller uses, and where verification lives

The rule that holds across the package: nothing reports success it did not
observe. A driver says what it submitted; the facade says what it then checked;
the receipt says which of the six statuses that produced.
"""

from __future__ import annotations

from core.host.errors import (  # noqa: F401
    ApprovalRequired,
    HostError,
    HostUnavailable,
    InvalidArgument,
    OperationTimeout,
    PolicyDenied,
    ProtectedPath,
    TargetNotFound,
    VerificationFailed,
)
from core.host.paths import PathPolicy  # noqa: F401
from core.host.policy import Grant, HostPolicy, binding_for, policy_from_settings  # noqa: F401
from core.host.receipts import ActionReceipt, Check, ReceiptLog, Status  # noqa: F401
from core.host.risk import (  # noqa: F401
    DESTRUCTIVE,
    LOW_RISK,
    MODERATE_RISK,
    OPERATIONS,
    PRIVILEGED,
    READ_ONLY,
    RISK_ORDER,
    SENSITIVE,
    Operation,
)

__all__ = [
    "ApprovalRequired",
    "HostError",
    "HostUnavailable",
    "InvalidArgument",
    "OperationTimeout",
    "PolicyDenied",
    "ProtectedPath",
    "TargetNotFound",
    "VerificationFailed",
    "PathPolicy",
    "Grant",
    "HostPolicy",
    "binding_for",
    "policy_from_settings",
    "ActionReceipt",
    "Check",
    "ReceiptLog",
    "Status",
    "DESTRUCTIVE",
    "LOW_RISK",
    "MODERATE_RISK",
    "OPERATIONS",
    "PRIVILEGED",
    "READ_ONLY",
    "RISK_ORDER",
    "SENSITIVE",
    "Operation",
]
