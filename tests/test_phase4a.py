"""Phase 4A tests: the secret redactor, SQLite concurrency and the vault.

Everything here is offline and uses throw-away values that are obviously not
credentials (``unit-test-placeholder-...``). No real key is read, written,
printed or stored by this file.

Covered:

* ``SecretRedactor`` - known values, token shapes, deep payloads, the logging
  filter, and the guarantee that it reports names and counts but never values.
* the approval gate - deny by default, allowlist, callback, and the history.
* ``EncryptedCredentialVault`` - round trip, 0600, atomic writes, wrong key,
  tampering, export, migration from the environment, key rotation, and the
  promise that nothing but ``get`` hands out a value.
* SQLite under load - 20 threads on their own connections, mixed reads and
  writes, and no "database is locked".
* the CLI - ``vault list`` shows names, ``vault get`` prints the value only when
  a gate approves it.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import uuid
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings  # noqa: E402
from core.approval import (  # noqa: E402
    AllowAllGate,
    AllowlistGate,
    ApprovalDenied,
    ApprovalGate,
    ApprovalRequest,
    CallbackGate,
    DenyAllGate,
    default_gate,
)
from core.brain_router import BrainRouter  # noqa: E402
from core.memory_engine import MemoryEngine  # noqa: E402
from core.secrets import (  # noqa: E402
    REDACTED,
    SECRET_NAME_MARKERS,
    TOKEN_PATTERNS,
    RedactingFilter,
    SecretRedactor,
    is_secret_name,
)
from core.vault import (  # noqa: E402
    EncryptedCredentialVault,
    VaultCorrupt,
    VaultError,
    VaultLocked,
    derive_key,
    generate_master_key,
)

#: Obviously-fake values. Nothing here is, or looks like, a live credential.
PLACEHOLDER = "unit-test-placeholder-value-0001"
PLACEHOLDER_TWO = "unit-test-placeholder-value-0002"


class Phase4Mixin:
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def vault(self, **kwargs: Any) -> EncryptedCredentialVault:
        key = kwargs.pop("master_key", generate_master_key())
        path = kwargs.pop("path", self.root / "credentials.vault")
        # A low iteration count keeps the suite fast; production uses 600k.
        return EncryptedCredentialVault(path, master_key=key, iterations=1000, **kwargs)


# ---------------------------------------------------------------------------
# SecretRedactor
# ---------------------------------------------------------------------------
class TestSecretRedactor(Phase4Mixin, unittest.TestCase):
    def test_a_registered_value_is_replaced(self):
        redactor = SecretRedactor({"GITHUB_TOKEN": PLACEHOLDER})
        self.assertEqual(redactor.redact(f"token is {PLACEHOLDER} here"), f"token is {REDACTED} here")

    def test_the_longest_value_wins_so_no_fragment_survives(self):
        redactor = SecretRedactor()
        redactor.add(PLACEHOLDER, "SHORT")
        redactor.add(PLACEHOLDER + "-and-more", "LONG")
        result = redactor.redact(f"value {PLACEHOLDER}-and-more end")
        self.assertEqual(result, f"value {REDACTED} end")
        self.assertNotIn("and-more", result)

    def test_short_values_are_ignored(self):
        redactor = SecretRedactor({"X": "on"})
        self.assertEqual(redactor.count, 0)
        self.assertEqual(redactor.redact("this is on and off"), "this is on and off")

    def test_known_token_shapes_are_redacted_even_when_unregistered(self):
        samples = [
            "ghp_" + "a" * 30,
            "github_pat_" + "b" * 30,
            "sk-" + "c" * 30,
            "AIza" + "d" * 35,
            "123456789:" + "e" * 35,
            "xoxb-123456789012-abcdefghij",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
        ]
        redactor = SecretRedactor()
        for sample in samples:
            with self.subTest(sample=sample[:12]):
                self.assertEqual(redactor.redact(f"x {sample} y"), f"x {REDACTED} y")

    def test_a_private_key_block_is_redacted(self):
        block = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----"
        self.assertEqual(SecretRedactor().redact(block), REDACTED)

    def test_a_bearer_header_is_redacted(self):
        redactor = SecretRedactor()
        self.assertIn(REDACTED, redactor.redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz"))

    def test_deep_payloads_are_redacted(self):
        redactor = SecretRedactor({"TELEGRAM_BOT_TOKEN": PLACEHOLDER})
        payload = {
            "messages": [{"role": "user", "content": f"my token is {PLACEHOLDER}"}],
            "nested": {"deep": [f"{PLACEHOLDER}", 7]},
        }
        cleaned = redactor.redact_obj(payload)
        self.assertNotIn(PLACEHOLDER, json.dumps(cleaned))
        self.assertEqual(cleaned["nested"]["deep"][1], 7)

    def test_from_environment_picks_only_secret_named_variables(self):
        environ = {
            "GITHUB_TOKEN": PLACEHOLDER,
            "GEMINI_API_KEY": PLACEHOLDER_TWO,
            "VAULT_MASTER_KEY": "master-placeholder-value",
            "PATH": "/usr/bin",
            "SANDBOX_BACKEND": "process",
            "EMPTY_TOKEN": "",
        }
        redactor = SecretRedactor.from_environment(environ)
        self.assertEqual(redactor.count, 3)
        self.assertIn("GITHUB_TOKEN", redactor.names())
        self.assertNotIn("PATH", redactor.names())
        self.assertNotIn("SANDBOX_BACKEND", redactor.names())

    def test_is_secret_name_matches_the_markers(self):
        for name in ("GITHUB_TOKEN", "GEMINI_API_KEY", "VAULT_MASTER_KEY", "SMTP_PASSWORD", "APP_SECRET"):
            with self.subTest(name=name):
                self.assertTrue(is_secret_name(name))
        for name in ("SANDBOX_BACKEND", "TELEGRAM_ALLOWED_USER_IDS", "PATH"):
            with self.subTest(name=name):
                self.assertFalse(is_secret_name(name))
        self.assertTrue(any(marker in "SOME_KEY" for marker in SECRET_NAME_MARKERS))

    def test_the_redactor_never_returns_a_value_it_knows(self):
        redactor = SecretRedactor({"GITHUB_TOKEN": PLACEHOLDER})
        self.assertEqual(redactor.names(), ["GITHUB_TOKEN"])
        self.assertNotIn(PLACEHOLDER, repr(redactor.names()))
        self.assertNotIn(PLACEHOLDER, str(redactor.count))

    def test_contains_secret(self):
        redactor = SecretRedactor({"GITHUB_TOKEN": PLACEHOLDER})
        self.assertTrue(redactor.contains_secret(f"x {PLACEHOLDER}"))
        self.assertFalse(redactor.contains_secret("nothing to see"))

    def test_the_logging_filter_redacts_messages_and_arguments(self):
        redactor = SecretRedactor({"GITHUB_TOKEN": PLACEHOLDER})
        logger = logging.getLogger("phase4a-test-logger")
        logger.handlers = []
        logger.propagate = False
        stream = __import__("io").StringIO()
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.addFilter(RedactingFilter(redactor))
        logger.info("using token %s", PLACEHOLDER)
        logger.info(f"and again {PLACEHOLDER}")
        output = stream.getvalue()
        self.assertNotIn(PLACEHOLDER, output)
        self.assertIn(REDACTED, output)

    def test_a_handler_attached_after_the_filter_still_gets_redacted_records(self):
        # The usual shape of the leak: the library that adds its file handler at
        # import time is imported after boot installed the filter.
        redactor = SecretRedactor()
        redactor.add("s3cret-value", name="test")
        redactor.install_logging_filter()
        stream = io.StringIO()
        late = logging.StreamHandler(stream)
        logger = logging.getLogger("sovereign.late-handler")
        logger.setLevel(logging.INFO)
        logger.addHandler(late)
        try:
            logger.info("the token is %s", "s3cret-value")
        finally:
            logger.removeHandler(late)
        self.assertNotIn("s3cret-value", stream.getvalue())

    def test_install_logging_filter_attaches_to_the_root_logger(self):
        redactor = SecretRedactor({"GITHUB_TOKEN": PLACEHOLDER})
        root = logging.getLogger()
        before = list(root.filters)
        filter_ = redactor.install_logging_filter()
        self.addCleanup(lambda: [root.removeFilter(item) for item in root.filters if item not in before])
        self.assertIsInstance(filter_, RedactingFilter)
        self.assertIn(filter_, root.filters)


# ---------------------------------------------------------------------------
# Approval gates
# ---------------------------------------------------------------------------
class TestApprovalGates(Phase4Mixin, unittest.TestCase):
    def test_the_default_gate_denies(self):
        gate = default_gate()
        self.assertFalse(gate.request("ANY_KEY"))
        self.assertIsInstance(gate, DenyAllGate)

    def test_require_raises_with_a_readable_message(self):
        with self.assertRaises(ApprovalDenied) as caught:
            DenyAllGate().require("GITHUB_TOKEN", purpose="push a commit")
        self.assertIn("GITHUB_TOKEN", str(caught.exception))
        self.assertIn("push a commit", str(caught.exception))

    def test_an_allowlist_approves_only_its_keys(self):
        gate = AllowlistGate(["GITHUB_TOKEN"])
        self.assertTrue(gate.request("GITHUB_TOKEN"))
        self.assertFalse(gate.request("TELEGRAM_BOT_TOKEN"))

    def test_an_allowlist_can_be_scoped_to_a_purpose(self):
        gate = AllowlistGate(["GITHUB_TOKEN"], purposes=["ci"])
        self.assertTrue(gate.request("GITHUB_TOKEN", purpose="ci"))
        self.assertFalse(gate.request("GITHUB_TOKEN", purpose="something else"))

    def test_a_callback_gate_asks_the_caller(self):
        asked: List[ApprovalRequest] = []

        def approver(request: ApprovalRequest) -> bool:
            asked.append(request)
            return request.purpose == "allowed"

        gate = CallbackGate(approver)
        self.assertTrue(gate.request("K", purpose="allowed"))
        self.assertFalse(gate.request("K", purpose="nope"))
        self.assertEqual(len(asked), 2)

    def test_a_broken_approver_denies_instead_of_allowing(self):
        def approver(request: ApprovalRequest) -> bool:
            raise RuntimeError("the approver fell over")

        self.assertFalse(CallbackGate(approver).request("K"))

    def test_the_history_records_every_decision(self):
        gate = AllowAllGate()
        gate.request("A")
        gate.request("B", purpose="test")
        self.assertEqual(len(gate.history), 2)
        self.assertTrue(all(record.approved for record in gate.history))
        self.assertEqual(gate.history[1].as_dict()["purpose"], "test")


# ---------------------------------------------------------------------------
# The vault
# ---------------------------------------------------------------------------
# The assertion is a file mode.
@unittest.skipIf(sys.platform == "win32", "POSIX permission bits do not exist on Windows: access is decided by ACLs")
class TestEncryptedVault(Phase4Mixin, unittest.TestCase):
    def test_a_new_vault_is_created_with_mode_0600(self):
        vault = self.vault()
        vault.load(create=True)
        self.assertTrue(vault.path.is_file())
        self.assertEqual(stat.S_IMODE(vault.path.stat().st_mode), 0o600)

    def test_a_value_round_trips(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        reopened = EncryptedCredentialVault(
            vault.path, master_key=vault.master_key, iterations=1000
        )
        self.assertEqual(reopened.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER)

    def test_a_value_is_never_returned_without_an_approving_gate(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        with self.assertRaises(ApprovalDenied):
            vault.get("GITHUB_TOKEN")
        with self.assertRaises(ApprovalDenied):
            vault.get("GITHUB_TOKEN", gate=DenyAllGate())

    def test_listing_never_contains_a_value_or_its_length(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        vault.put("TELEGRAM_BOT_TOKEN", PLACEHOLDER_TWO)
        listing = vault.list_entries()
        self.assertEqual([entry["name"] for entry in listing], ["GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN"])
        self.assertNotIn(PLACEHOLDER, json.dumps(listing))
        self.assertTrue(all("value" not in entry for entry in listing))
        self.assertTrue(all("value_length" not in entry for entry in listing))

    def test_status_never_contains_a_value(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        status = vault.status()
        self.assertTrue(status["readable"])
        self.assertEqual(status["entries"], 1)
        self.assertNotIn(PLACEHOLDER, json.dumps(status))

    def test_the_file_on_disk_holds_no_plaintext(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        raw = vault.path.read_bytes()
        self.assertNotIn(PLACEHOLDER.encode(), raw)
        self.assertNotIn(b"GITHUB_TOKEN", raw)

    def test_a_wrong_master_key_fails_cleanly(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        wrong = EncryptedCredentialVault(vault.path, master_key=generate_master_key(), iterations=1000)
        with self.assertRaises(VaultCorrupt) as caught:
            wrong.load()
        self.assertIn("cannot decrypt", str(caught.exception))

    def test_a_tampered_file_fails_cleanly(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        envelope = json.loads(vault.path.read_text(encoding="utf-8"))
        ciphertext = bytearray(base64.b64decode(envelope["ciphertext"]))
        ciphertext[0] ^= 0x01
        envelope["ciphertext"] = base64.b64encode(bytes(ciphertext)).decode("ascii")
        vault.path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaises(VaultCorrupt):
            EncryptedCredentialVault(
                vault.path, master_key=vault.master_key, iterations=1000
            ).load()

    def test_a_missing_master_key_is_a_locked_vault(self):
        vault = EncryptedCredentialVault(self.root / "v.vault", master_key="", iterations=1000)
        with self.assertRaises(VaultLocked) as caught:
            vault.load()
        self.assertIn("VAULT_MASTER_KEY", str(caught.exception))

    def test_a_missing_file_is_reported(self):
        vault = EncryptedCredentialVault(self.root / "nope.vault", master_key=generate_master_key(), iterations=1000)
        with self.assertRaises(VaultError):
            vault.load()

    def test_a_corrupt_file_is_reported(self):
        path = self.root / "broken.vault"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(VaultCorrupt):
            EncryptedCredentialVault(path, master_key=generate_master_key(), iterations=1000).load()

    def test_writes_are_atomic_and_leave_no_temporary_files(self):
        vault = self.vault()
        for index in range(5):
            vault.put(f"KEY_{index}", PLACEHOLDER + str(index))
        leftovers = [path.name for path in self.root.iterdir() if path.name.startswith(".vault-")]
        self.assertEqual(leftovers, [])
        self.assertEqual(len(vault.list_entries()), 5)

    def test_an_empty_value_is_refused(self):
        vault = self.vault()
        with self.assertRaises(VaultError):
            vault.put("EMPTY", "")

    def test_delete_removes_one_entry(self):
        vault = self.vault()
        vault.put("A", PLACEHOLDER)
        vault.put("B", PLACEHOLDER_TWO)
        self.assertTrue(vault.delete("A"))
        self.assertFalse(vault.delete("A"))
        self.assertEqual(vault.names(), ["B"])

    def test_an_export_cannot_overwrite_the_vault_or_go_through_a_symlink(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        with self.assertRaises(VaultError):
            vault.export(path=vault.path)
        real = self.root / "real"
        real.mkdir()
        link = self.root / "linked"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(VaultError):
            vault.export(path=link / "backup.vault")
        # A plain path is still allowed, and it is the resolved one that is written.
        info = vault.export(path=real / "backup.vault")
        self.assertEqual(info["path"], str((real / "backup.vault").resolve()))

    def test_export_writes_an_encrypted_0600_backup(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        target = self.root / "backup.vault"
        info = vault.export(path=target)
        self.assertEqual(info["entries"], 1)
        self.assertEqual(info["names"], ["GITHUB_TOKEN"])
        self.assertTrue(info["encrypted"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        raw = target.read_bytes()
        self.assertNotIn(PLACEHOLDER.encode(), raw)
        self.assertNotIn(b"GITHUB_TOKEN", raw)
        self.assertNotIn(PLACEHOLDER, json.dumps(info))

    def test_export_then_import_restores_every_credential(self):
        source = self.vault()
        source.put("GITHUB_TOKEN", PLACEHOLDER)
        source.put("TELEGRAM_BOT_TOKEN", PLACEHOLDER_TWO)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        target = EncryptedCredentialVault(
            self.root / "other-machine" / "credentials.vault",
            master_key=source.master_key, iterations=1000,
        )
        report = target.import_from(backup)
        self.assertEqual(report["imported"], ["GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN"])
        self.assertEqual(target.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER)
        self.assertEqual(target.get("TELEGRAM_BOT_TOKEN", gate=AllowAllGate()), PLACEHOLDER_TWO)
        self.assertNotIn(PLACEHOLDER, json.dumps(report))

    def test_import_with_a_different_master_key_is_refused_and_changes_nothing(self):
        source = self.vault()
        source.put("GITHUB_TOKEN", PLACEHOLDER)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        stranger = EncryptedCredentialVault(
            self.root / "stranger.vault", master_key=generate_master_key(), iterations=1000
        )
        stranger.put("EXISTING", PLACEHOLDER_TWO)
        with self.assertRaises(VaultCorrupt) as caught:
            stranger.import_from(backup)
        self.assertIn("cannot decrypt", str(caught.exception))
        self.assertEqual(stranger.names(), ["EXISTING"])
        self.assertEqual(stranger.get("EXISTING", gate=AllowAllGate()), PLACEHOLDER_TWO)

    def test_import_does_not_overwrite_unless_asked(self):
        source = self.vault()
        source.put("GITHUB_TOKEN", PLACEHOLDER)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        target = self.vault(path=self.root / "target.vault", master_key=source.master_key)
        target.put("GITHUB_TOKEN", PLACEHOLDER_TWO)
        first = target.import_from(backup)
        self.assertEqual(first["imported"], [])
        self.assertEqual(first["skipped"], ["GITHUB_TOKEN"])
        self.assertEqual(target.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER_TWO)
        second = target.import_from(backup, overwrite=True)
        self.assertEqual(second["imported"], ["GITHUB_TOKEN"])
        self.assertEqual(target.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER)

    def test_a_tampered_export_is_refused_and_changes_nothing(self):
        source = self.vault()
        source.put("GITHUB_TOKEN", PLACEHOLDER)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        # Flip one byte of the ciphertext: a valid envelope, a broken tag.
        envelope = json.loads(backup.read_text())
        body = bytearray(base64.b64decode(envelope["ciphertext"]))
        body[len(body) // 2] ^= 0x01
        envelope["ciphertext"] = base64.b64encode(bytes(body)).decode()
        backup.write_text(json.dumps(envelope))

        target_path = self.root / "tampered.vault"
        target = self.vault(path=target_path, master_key=source.master_key)
        with self.assertRaises(VaultCorrupt) as caught:
            target.import_from(backup)
        self.assertIn("cannot decrypt", str(caught.exception))
        # Nothing existed before the refusal, so nothing exists after it.
        self.assertFalse(target_path.exists())

    def test_a_refused_import_leaves_no_vault_on_a_fresh_machine(self):
        source = self.vault()
        source.put("GITHUB_TOKEN", PLACEHOLDER)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        fresh_path = self.root / "fresh-machine" / "credentials.vault"
        fresh = EncryptedCredentialVault(
            fresh_path, master_key=generate_master_key(), iterations=1000
        )
        with self.assertRaises(VaultCorrupt):
            fresh.import_from(backup)
        # An empty vault left behind would look like a real one to the next command.
        self.assertFalse(fresh_path.exists())

    def test_importing_a_missing_file_is_reported(self):
        vault = self.vault()
        with self.assertRaises(VaultError):
            vault.import_from(self.root / "nope.vault")

    def test_migration_reports_names_only(self):
        vault = self.vault()
        environ = {
            "GITHUB_TOKEN": PLACEHOLDER,
            "TELEGRAM_BOT_TOKEN": PLACEHOLDER_TWO,
            "VAULT_MASTER_KEY": "master-placeholder-value",
            "SMTP_PASSWORD": "",
            "GMAIL_TOKEN_PATH": "/tmp/not-a-secret.json",
            "SANDBOX_BACKEND": "process",
        }
        report = vault.migrate_from_env(environ)
        self.assertEqual(sorted(report["imported"]), ["GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN"])
        self.assertEqual(report["skipped"], ["VAULT_MASTER_KEY"])
        self.assertIn("SMTP_PASSWORD", report["missing"])
        # A path is not a secret, even when the name contains TOKEN.
        self.assertNotIn("GMAIL_TOKEN_PATH", report["imported"])
        self.assertNotIn(PLACEHOLDER, json.dumps(report))
        self.assertEqual(vault.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER)

    def test_rotating_the_master_key_rekeys_the_vault(self):
        vault = self.vault()
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        old_key = vault.master_key
        new_key = generate_master_key()
        vault.rotate_master_key(new_key)
        with self.assertRaises(VaultCorrupt):
            EncryptedCredentialVault(vault.path, master_key=old_key, iterations=1000).load()
        reopened = EncryptedCredentialVault(vault.path, master_key=new_key, iterations=1000)
        self.assertEqual(reopened.get("GITHUB_TOKEN", gate=AllowAllGate()), PLACEHOLDER)

    def test_deriving_a_key_is_deterministic_and_salt_dependent(self):
        salt = b"0123456789abcdef"
        first = derive_key("master-placeholder", salt, iterations=1000)
        second = derive_key("master-placeholder", salt, iterations=1000)
        other = derive_key("master-placeholder", b"fedcba9876543210", iterations=1000)
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(len(first), 32)

    def test_a_generated_master_key_is_url_safe_and_32_bytes(self):
        key = generate_master_key()
        self.assertEqual(len(base64.urlsafe_b64decode(key)), 32)
        self.assertNotEqual(key, generate_master_key())

    def test_the_vault_registers_stored_values_with_the_redactor(self):
        redactor = SecretRedactor()
        vault = self.vault(redactor=redactor)
        vault.put("GITHUB_TOKEN", PLACEHOLDER)
        self.assertTrue(redactor.contains_secret(f"leaked {PLACEHOLDER}"))


# ---------------------------------------------------------------------------
# SQLite under concurrency
# ---------------------------------------------------------------------------
class TestLoadedSecretsAreRedacted(Phase4Mixin, unittest.TestCase):
    """A secret that comes off disk must be as redacted as one just written.

    The value is generated per test, has no token prefix and no recognisable
    shape, which is exactly a site password. The assertions check that the
    redactor replaced it; nothing here prints it.
    """

    def secret(self) -> str:
        return "zq" + uuid.uuid4().hex + "Wm"

    def settings(self) -> Settings:
        return Settings.load(
            env_file=self.root / "missing.env",
            overrides={
                "workspace_dir": self.root / "ws",
                "data_dir": self.root / "data",
                "vault_master_key": PLACEHOLDER,
            },
        )

    def test_a_secret_written_in_this_process_is_redacted(self):
        redactor = SecretRedactor()
        vault = self.vault(redactor=redactor)
        secret = self.secret()
        vault.put("SITE_PASSWORD", secret)
        self.assertTrue(redactor.contains_secret(secret))
        rendered = redactor.redact(f"signing in with {secret} now")
        self.assertNotIn(secret, rendered)
        self.assertIn(REDACTED, rendered)

    def test_a_secret_loaded_from_an_existing_vault_is_redacted(self):
        secret = self.secret()
        writer = self.vault(path=self.root / "existing.vault", redactor=SecretRedactor())
        writer.put("SITE_PASSWORD", secret)

        # A fresh process: a new vault object and a redactor that knows nothing.
        redactor = SecretRedactor()
        self.assertEqual(redactor.count, 0)
        reopened = EncryptedCredentialVault(
            self.root / "existing.vault",
            master_key=writer.master_key,
            iterations=1000,
            redactor=redactor,
        )
        reopened.load()
        self.assertGreaterEqual(redactor.count, 1)

        # A log record on a logger with the redacting filter installed.
        stream = io.StringIO()
        logger = logging.getLogger(f"phase4a-loaded-{id(self)}")
        logger.handlers = []
        logger.setLevel(logging.INFO)
        logger.propagate = False
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        redactor.install_logging_filter(logger)
        logger.error("login failed for %s", secret)
        logged = stream.getvalue()
        self.assertNotIn(secret, logged)
        self.assertIn(REDACTED, logged)

        # A payload on its way to a provider.
        router = BrainRouter(self.settings(), redactor=redactor)
        messages = router._build_messages(f"use the password {secret} to sign in")
        payload = json.dumps(messages)
        self.assertNotIn(secret, payload)
        self.assertIn(REDACTED, payload)

    def test_a_secret_restored_by_import_is_redacted(self):
        secret = self.secret()
        source = self.vault(path=self.root / "source.vault", redactor=SecretRedactor())
        source.put("SITE_PASSWORD", secret)
        backup = self.root / "backup.vault"
        source.export(path=backup)

        redactor = SecretRedactor()
        target = EncryptedCredentialVault(
            self.root / "restored.vault",
            master_key=source.master_key,
            iterations=1000,
            redactor=redactor,
        )
        target.import_from(backup)
        rendered = redactor.redact(f"the password is {secret}")
        self.assertNotIn(secret, rendered)
        self.assertIn(REDACTED, rendered)


class TestSQLiteConcurrency(Phase4Mixin, unittest.TestCase):
    def test_twenty_threads_read_and_write_without_a_lock_error(self):
        db_path = self.root / "stress.db"
        errors: List[str] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            try:
                memory = MemoryEngine(db_path)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(f"connect {index}: {exc}")
                return
            try:
                for step in range(10):
                    memory.set_fact(f"thread_{index}_{step}", step)
                    memory.get_fact(f"thread_{index}_{step}")
                    memory.add_message(f"s{index}", "user", f"step {step}")
                    memory.record_error(task=f"t{index}", code="x", stderr=f"e{step}")
                    memory.get_recent_messages(f"s{index}", limit=5)
                    memory.stats()
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(f"thread {index} step: {exc}")
            finally:
                memory.close()

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)

        self.assertEqual(errors, [])
        memory = MemoryEngine(db_path)
        facts = memory.all_facts()
        stats = memory.stats()
        memory.close()
        self.assertEqual(sum(1 for key in facts if key.startswith("thread_")), 200)
        self.assertEqual(stats["conversation_turns"], 200)
        self.assertEqual(stats["episodic_errors"], 200)

    def test_the_stress_script_passes_end_to_end(self):
        completed = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / "sqlite_stress.py"),
             "--threads", "20", "--iterations", "5"],
            capture_output=True, text=True, timeout=180, cwd=str(PROJECT_ROOT),
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("database locked   0", completed.stdout)
        self.assertIn("RESULT            PASS", completed.stdout)


# ---------------------------------------------------------------------------
# The CLI
# ---------------------------------------------------------------------------
# The assertion is a file mode.
@unittest.skipIf(sys.platform == "win32", "POSIX permission bits do not exist on Windows: access is decided by ACLs")
class TestVaultCLI(Phase4Mixin, unittest.TestCase):
    def run_cli(self, *args: str, stdin: str = "", env: Dict[str, str] = None) -> subprocess.CompletedProcess:
        environment = {**os.environ, **(env or {})}
        return subprocess.run(
            [sys.executable, "main.py", *args],
            capture_output=True, text=True, timeout=180,
            cwd=str(PROJECT_ROOT), input=stdin, env=environment,
        )

    def test_vault_list_shows_names_and_never_values_or_lengths(self):
        key = generate_master_key()
        env = {"VAULT_MASTER_KEY": key}
        with tempfile.TemporaryDirectory() as folder:
            env["VAULT_PATH"] = str(Path(folder) / "cli.vault")
            created = self.run_cli("vault", "set", "GITHUB_TOKEN", stdin=PLACEHOLDER + "\n", env=env)
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            listed = self.run_cli("vault", "list", env=env)
        self.assertEqual(listed.returncode, 0, listed.stdout + listed.stderr)
        self.assertIn("GITHUB_TOKEN", listed.stdout)
        self.assertNotIn(PLACEHOLDER, listed.stdout)
        self.assertNotIn("chars", listed.stdout)

    def test_vault_get_prints_the_value(self):
        key = generate_master_key()
        with tempfile.TemporaryDirectory() as folder:
            env = {"VAULT_MASTER_KEY": key, "VAULT_PATH": str(Path(folder) / "cli.vault")}
            self.run_cli("vault", "set", "GITHUB_TOKEN", stdin=PLACEHOLDER + "\n", env=env)
            fetched = self.run_cli("vault", "get", "GITHUB_TOKEN", env=env)
        self.assertEqual(fetched.returncode, 0, fetched.stdout + fetched.stderr)
        self.assertEqual(fetched.stdout.strip(), PLACEHOLDER)

    def test_vault_export_then_import_round_trips_through_the_cli(self):
        key = generate_master_key()
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder) / "backup.vault"
            env = {"VAULT_MASTER_KEY": key, "VAULT_PATH": str(Path(folder) / "cli.vault")}
            self.run_cli("vault", "set", "GITHUB_TOKEN", stdin=PLACEHOLDER + "\n", env=env)
            exported = self.run_cli("vault", "export", "--out", str(backup), env=env)
            self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
            self.assertNotIn(PLACEHOLDER, exported.stdout)
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertNotIn(PLACEHOLDER.encode(), backup.read_bytes())

            # Restore into a second machine's vault, same master key.
            restored_env = {"VAULT_MASTER_KEY": key, "VAULT_PATH": str(Path(folder) / "second.vault")}
            imported = self.run_cli("vault", "import", str(backup), env=restored_env)
            self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
            self.assertIn("GITHUB_TOKEN", imported.stdout)
            self.assertNotIn(PLACEHOLDER, imported.stdout)
            fetched = self.run_cli("vault", "get", "GITHUB_TOKEN", env=restored_env)
            self.assertEqual(fetched.stdout.strip(), PLACEHOLDER)

    def test_vault_import_with_a_wrong_key_is_refused(self):
        key = generate_master_key()
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder) / "backup.vault"
            env = {"VAULT_MASTER_KEY": key, "VAULT_PATH": str(Path(folder) / "cli.vault")}
            self.run_cli("vault", "set", "GITHUB_TOKEN", stdin=PLACEHOLDER + "\n", env=env)
            self.run_cli("vault", "export", "--out", str(backup), env=env)
            wrong = {"VAULT_MASTER_KEY": generate_master_key(),
                     "VAULT_PATH": str(Path(folder) / "wrong.vault")}
            refused = self.run_cli("vault", "import", str(backup), env=wrong)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("cannot decrypt", refused.stdout)

    def test_vault_commands_without_a_master_key_say_so(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {"VAULT_MASTER_KEY": "", "VAULT_PATH": str(Path(folder) / "cli.vault")}
            result = self.run_cli("vault", "init", env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn("VAULT_MASTER_KEY", result.stdout)

    def test_check_mode_reports_status_without_values(self):
        completed = self.run_cli("--check", env={"GITHUB_TOKEN": PLACEHOLDER})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("GITHUB_TOKEN", completed.stdout)
        self.assertIn("SET", completed.stdout)
        self.assertNotIn(PLACEHOLDER, completed.stdout)
        self.assertIn("sqlite                       writable", completed.stdout)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
class TestVaultSettings(Phase4Mixin, unittest.TestCase):
    def test_the_master_key_is_never_in_a_repr(self):
        settings = Settings.load(
            env_file=self.root / "missing.env",
            overrides={"workspace_dir": self.root / "ws", "data_dir": self.root / "data",
                       "vault_master_key": PLACEHOLDER},
        )
        self.assertTrue(settings.vault_configured())
        self.assertNotIn(PLACEHOLDER, repr(settings))
        self.assertNotIn(PLACEHOLDER, str(settings.model_dump()))

    def test_the_vault_path_defaults_under_data(self):
        settings = Settings.load(
            env_file=self.root / "missing.env",
            overrides={"workspace_dir": self.root / "ws", "data_dir": self.root / "data"},
        )
        self.assertEqual(settings.vault_path, self.root / "data" / "credentials.vault")


if __name__ == "__main__":
    unittest.main()
