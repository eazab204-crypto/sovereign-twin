"""The 24/7 Telegram interface.

A long-polling daemon that turns a Telegram chat into a session with the
orchestrator. Four things make it safe to leave running:

* **A hard allowlist.** ``TELEGRAM_ALLOWED_USER_IDS`` is checked before anything
  else happens in a message. An unknown user gets one short refusal and the
  message never reaches the brain, the tools or memory.
* **A session per chat.** Each authorised chat keeps its own transcript
  (``telegram_<chat_id>``), so two people talking to the bot never share context.
* **Resilience.** Transient network and API errors back off exponentially, the
  poll offset advances only after a batch is handled, and ``SIGINT``/``SIGTERM``
  stop the loop cleanly instead of killing a run mid-flight.
* **Artifacts come back.** Files that appear in ``workspace/outputs`` during a
  run are sent to the chat that asked for them: photos, videos or documents by
  extension.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import signal
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

HELP_TEXT = """sovereign-twin

/goal <text>   run a goal through the thinking loop
/tools         every active tool and skill
/skills        installed skills
/facts         what the twin knows about you
/history       this chat's recent turns
/stats         brain, memory and tool counts
/clear         clear this chat's history
/cancel        abort the run in progress
/health        daemon heartbeat
/start, /help  this message

Anything that is not a command runs as a goal."""

PHOTO_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
DOCUMENT_SUFFIXES = {
    ".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".md", ".json",
    ".py", ".cs", ".zip", ".glb", ".fbx", ".obj",
}

#: How often a typing action is re-sent while a goal runs (Telegram expires it).
TYPING_INTERVAL = 4.0


def split_message(text: str, limit: int = 4096) -> List[str]:
    """Split a reply at Telegram's size limit, preferring paragraph breaks."""
    body = str(text or "")
    if limit <= 0:
        limit = 4096
    if len(body) <= limit:
        return [body] if body else [""]
    chunks: List[str] = []
    remaining = body
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind("\n\n")
        if cut < limit // 2:
            cut = window.rfind("\n")
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


def artifact_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in PHOTO_SUFFIXES:
        return "photo"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return "document"


class TelegramAPI:
    """Thin Telegram Bot API client. Every call returns ``result`` or raises."""

    def __init__(self, token: str, api_url: str = "https://api.telegram.org", timeout: float = 40.0) -> None:
        self.token = str(token or "")
        self.api_url = str(api_url or "https://api.telegram.org").rstrip("/")
        self.timeout = float(timeout)

    def call(self, method: str, payload: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Any:
        url = f"{self.api_url}/bot{self.token}/{method}"
        data = json.dumps(payload or {}).encode("utf-8")
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                body = json.loads(response.read().decode("utf-8", errors="replace") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"telegram {method}: HTTP {exc.code}: {raw[:300]}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"telegram {method}: network error: {exc}") from exc
        if not body.get("ok"):
            raise RuntimeError(f"telegram {method}: {body.get('description') or 'not ok'}")
        return body.get("result")

    # ------------------------------------------------------------- methods
    def get_me(self) -> Dict[str, Any]:
        return self.call("getMe") or {}

    def get_updates(self, offset: Optional[int], timeout: int = 30) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"timeout": int(timeout), "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = int(offset)
        return self.call("getUpdates", payload, timeout=float(timeout) + 15.0) or []

    def send_message(self, chat_id: Any, text: str) -> Any:
        return self.call("sendMessage", {"chat_id": chat_id, "text": text})

    def send_chat_action(self, chat_id: Any, action: str = "typing") -> Any:
        return self.call("sendChatAction", {"chat_id": chat_id, "action": action})

    def send_photo(self, chat_id: Any, path: Path, caption: str = "") -> Any:
        return self.call(
            "sendPhoto",
            {"chat_id": chat_id, "photo": str(path), "caption": caption[:1000]},
            timeout=120.0,
        )

    def send_video(self, chat_id: Any, path: Path, caption: str = "") -> Any:
        return self.call(
            "sendVideo",
            {"chat_id": chat_id, "video": str(path), "caption": caption[:1000]},
            timeout=180.0,
        )

    def send_document(self, chat_id: Any, path: Path, caption: str = "") -> Any:
        return self.call(
            "sendDocument",
            {"chat_id": chat_id, "document": str(path), "caption": caption[:1000]},
            timeout=180.0,
        )


class TelegramBot:
    """Long-polling daemon: allowlist, per-chat sessions, artifacts, backoff."""

    def __init__(
        self,
        orchestrator: Any,
        settings: Any,
        api: Any = None,
        sleep: Any = None,
        clock: Any = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.settings = settings
        self.token = str(getattr(settings, "telegram_bot_token", "") or "")
        self.allowed_user_ids = {
            int(value) for value in (getattr(settings, "telegram_allowed_user_ids", None) or [])
        }
        self.max_chars = int(getattr(settings, "telegram_max_message_chars", 4096) or 4096)
        self.poll_timeout = int(getattr(settings, "telegram_poll_timeout", 30) or 30)
        self.outputs_dir = Path(str(getattr(settings, "outputs_dir", Path.cwd() / "workspace" / "outputs")))
        self.api = api or TelegramAPI(
            self.token, getattr(settings, "telegram_api_url", "https://api.telegram.org")
        )
        self._sleep = sleep or asyncio.sleep
        self._clock = clock or time.time
        self.offset: Optional[int] = None
        self.stop_event = asyncio.Event()
        self.active_runs: Dict[int, asyncio.Task] = {}
        self.stats: Dict[str, Any] = {
            "started_at": None,
            "updates_seen": 0,
            "updates_handled": 0,
            "rejected": 0,
            "errors": 0,
            "last_error": None,
            "last_update_at": None,
            "artifacts_sent": 0,
        }
        self._log_path = Path(str(getattr(settings, "data_dir", Path.cwd() / "data"))) / "telegram.log"

    # ----------------------------------------------------------------- setup
    def configured(self) -> bool:
        return bool(self.token and self.allowed_user_ids)

    def log(self, event: str, **fields: Any) -> None:
        """Append one JSON line. Never raises: logging must not stop the daemon."""
        record = {"ts": round(self._clock(), 3), "event": event}
        record.update(fields)
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def session_for(self, chat_id: Any) -> str:
        return f"telegram_{chat_id}"

    def is_allowed(self, user_id: Any, chat_id: Any) -> bool:
        if not self.allowed_user_ids:
            return False
        try:
            return int(user_id) in self.allowed_user_ids
        except (TypeError, ValueError):
            return False

    # -------------------------------------------------------------- sending
    def send_text(self, chat_id: Any, text: str) -> List[Any]:
        results = []
        for chunk in split_message(text, self.max_chars):
            if not chunk:
                continue
            results.append(self.api.send_message(chat_id, chunk))
        return results

    def send_artifacts(self, chat_id: Any, paths: Sequence[Path]) -> List[Dict[str, Any]]:
        sent: List[Dict[str, Any]] = []
        for path in paths:
            if not path.is_file():
                continue
            kind = artifact_kind(path)
            caption = path.name
            try:
                if kind == "photo":
                    self.api.send_photo(chat_id, path, caption)
                elif kind == "video":
                    self.api.send_video(chat_id, path, caption)
                else:
                    self.api.send_document(chat_id, path, caption)
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest
                self.stats["errors"] += 1
                self.stats["last_error"] = str(exc)
                sent.append({"file": str(path), "kind": kind, "sent": False, "error": str(exc)})
                continue
            self.stats["artifacts_sent"] += 1
            sent.append({"file": str(path), "kind": kind, "sent": True})
        return sent

    def snapshot_outputs(self) -> Dict[str, float]:
        snapshot: Dict[str, float] = {}
        if not self.outputs_dir.is_dir():
            return snapshot
        for path in self.outputs_dir.rglob("*"):
            if path.is_file():
                try:
                    snapshot[str(path)] = path.stat().st_mtime
                except OSError:
                    continue
        return snapshot

    def new_outputs(self, before: Dict[str, float]) -> List[Path]:
        after = self.snapshot_outputs()
        fresh = [
            Path(path)
            for path, mtime in after.items()
            if path not in before or mtime > before[path] + 0.001
        ]
        return sorted(fresh)

    # ------------------------------------------------------------- commands
    def handle_command(self, chat_id: Any, text: str) -> Optional[str]:
        """Return the reply for a command, or None when it is not a command."""
        memory = getattr(self.orchestrator, "memory", None)
        skills = getattr(self.orchestrator, "skills", None)
        session = self.session_for(chat_id)
        head = text.split(maxsplit=1)[0].lower()
        argument = text[len(head):].strip()

        if head in ("/start", "/help"):
            return HELP_TEXT
        if head == "/goal":
            if not argument:
                return "usage: /goal <text>"
            return None  # handled as a goal
        if head == "/tools":
            lines = ["active tools"]
            for tool in getattr(self.orchestrator, "core_tools", []):
                lines.append(f"- {tool.name}: {tool.description}")
            installed = skills.list_skills() if skills is not None else []
            lines.append("skills")
            if not installed:
                lines.append("  (none installed yet)")
            for item in installed:
                lines.append(f"- {item['name']}: {item['description']}")
            return "\n".join(lines)
        if head == "/skills":
            installed = skills.list_skills() if skills is not None else []
            if not installed:
                return "(no skills installed yet)"
            return "\n".join(f"- {item['name']}: {item['description']}" for item in installed)
        if head == "/facts":
            return (memory.get_all_profile_context() if memory is not None else "") or "(nothing stored yet)"
        if head == "/history":
            if memory is None:
                return "(no memory)"
            turns = memory.get_recent_messages(session, limit=20)
            if not turns:
                return "(this chat has no history yet)"
            return "\n".join(f"[{turn['role']}] {turn['content'][:300]}" for turn in turns)
        if head == "/stats":
            stats = self.orchestrator.stats() if hasattr(self.orchestrator, "stats") else {}
            stats = dict(stats)
            stats["telegram"] = {
                "updates_handled": self.stats["updates_handled"],
                "rejected": self.stats["rejected"],
                "artifacts_sent": self.stats["artifacts_sent"],
                "active_runs": len(self.active_runs),
            }
            return json.dumps(stats, indent=2, ensure_ascii=False, default=str)
        if head == "/clear":
            removed = memory.clear_session(session) if memory is not None else 0
            return f"cleared {removed} turns from this chat"
        if head == "/cancel":
            task = self.active_runs.get(int(chat_id)) if chat_id is not None else None
            if task is not None and not task.done():
                task.cancel()
                return "cancelling the run in progress"
            return "nothing is running"
        if head == "/health":
            return json.dumps(self.health(), indent=2, ensure_ascii=False, default=str)
        return None

    # ----------------------------------------------------------------- runs
    async def run_goal_for_chat(self, chat_id: Any, goal: str) -> Dict[str, Any]:
        """Run one goal for a chat, with typing indicators and artifact delivery."""
        before = self.snapshot_outputs()
        # Signal typing straight away: Telegram expires the indicator, and the
        # first one should not wait for a scheduling round trip.
        try:
            self.api.send_chat_action(chat_id, "typing")
        except Exception:  # noqa: BLE001 - a typing indicator is best effort
            pass
        typing_task = asyncio.create_task(self._keep_typing(chat_id))
        try:
            report = await self.orchestrator.run_goal(goal, session_id=self.session_for(chat_id))
        except TypeError:
            # An orchestrator that predates per-chat sessions.
            report = await self.orchestrator.run_goal(goal)
        except asyncio.CancelledError:
            typing_task.cancel()
            self.send_text(chat_id, "cancelled")
            raise
        finally:
            typing_task.cancel()

        text = self.format_report(report)
        self.send_text(chat_id, text)
        fresh = self.new_outputs(before)
        if fresh:
            self.send_artifacts(chat_id, fresh)
        return report

    def format_report(self, report: Dict[str, Any]) -> str:
        if not isinstance(report, dict):
            return str(report)
        if report.get("ok"):
            body = report.get("answer") or "(no text)"
        else:
            body = "stopped: " + str(report.get("error") or "unknown failure")
            for line in report.get("errors") or []:
                body += f"\n- {line}"
        steps = report.get("steps") or []
        if steps:
            body += "\n\nsteps"
            for step in steps:
                mark = "ok" if step.get("ok") else "fail"
                body += f"\n[{mark}] {step.get('step')} {step.get('tool')}"
        return body

    async def _keep_typing(self, chat_id: Any) -> None:
        while True:
            try:
                self.api.send_chat_action(chat_id, "typing")
            except Exception:  # noqa: BLE001 - a typing indicator is best effort
                pass
            await self._sleep(TYPING_INTERVAL)

    # --------------------------------------------------------------- update
    async def handle_update(self, update: Dict[str, Any]) -> bool:
        """Handle one update. Returns True when a goal actually ran."""
        self.stats["updates_seen"] += 1
        message = (update or {}).get("message") or {}
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")
        text = str(message.get("text") or "").strip()
        if not text or chat_id is None:
            return False

        if not self.is_allowed(user_id, chat_id):
            self.stats["rejected"] += 1
            self.log("rejected", user_id=user_id, chat_id=chat_id, chars=len(text))
            try:
                self.send_text(chat_id, "This bot is private. Your user id is not on the allowlist.")
            except Exception as exc:  # noqa: BLE001
                self.stats["errors"] += 1
                self.stats["last_error"] = str(exc)
            return False

        self.stats["updates_handled"] += 1
        self.stats["last_update_at"] = round(self._clock(), 3)
        self.log("message", user_id=user_id, chat_id=chat_id, command=text.split(maxsplit=1)[0][:32])

        reply = self.handle_command(chat_id, text)
        if reply is not None:
            self.send_text(chat_id, reply)
            return False

        goal = text[5:].strip() if text.lower().startswith("/goal") else text
        if not goal:
            self.send_text(chat_id, "usage: /goal <text>")
            return False

        task = asyncio.create_task(self.run_goal_for_chat(chat_id, goal))
        self.active_runs[int(chat_id)] = task
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            self.active_runs.pop(int(chat_id), None)
        return True

    async def poll_once(self) -> int:
        """Fetch and handle one batch. Returns how many updates were handled."""
        updates = self.api.get_updates(self.offset, timeout=self.poll_timeout)
        handled = 0
        for update in updates or []:
            update_id = update.get("update_id")
            if update_id is not None:
                self.offset = int(update_id) + 1
            try:
                await self.handle_update(update)
            except Exception as exc:  # noqa: BLE001 - one bad update must not stop the loop
                self.stats["errors"] += 1
                self.stats["last_error"] = str(exc)
                self.log("update_error", error=str(exc))
            handled += 1
        return handled

    # ------------------------------------------------------------------ loop
    async def run(self, max_iterations: Optional[int] = None) -> Dict[str, Any]:
        """Poll until stopped, backing off on errors. Returns the final stats."""
        self.stats["started_at"] = round(self._clock(), 3)
        self.log("start", allowed=len(self.allowed_user_ids))
        backoff = 1.0
        iterations = 0
        while not self.stop_event.is_set():
            iterations += 1
            try:
                await self.poll_once()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - transient API and network errors
                self.stats["errors"] += 1
                self.stats["last_error"] = str(exc)
                self.log("poll_error", error=str(exc), backoff=backoff)
                await self._sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
            if max_iterations is not None and iterations >= max_iterations:
                break
            if self.stop_event.is_set():
                break
            # Yield to the loop without counting as a backoff delay.
            await asyncio.sleep(0)
        self.log("stop", handled=self.stats["updates_handled"])
        return self.health()

    def request_stop(self, *_args: Any) -> None:
        """Signal handler: finish the current poll and leave cleanly."""
        self.stop_event.set()
        self.log("signal", stop=True)

    def install_signal_handlers(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        loop = loop or asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.request_stop)
            except (NotImplementedError, RuntimeError, AttributeError):
                try:
                    signal.signal(sig, self.request_stop)
                except (ValueError, OSError):
                    continue

    def health(self) -> Dict[str, Any]:
        started = self.stats.get("started_at")
        uptime = round(self._clock() - started, 1) if started else 0.0
        return {
            "ok": bool(self.token) and bool(self.allowed_user_ids),
            "configured": self.configured(),
            "allowed_users": len(self.allowed_user_ids),
            "uptime_seconds": uptime,
            "offset": self.offset,
            "active_runs": len(self.active_runs),
            "stats": dict(self.stats),
        }

    def heartbeat(self) -> Dict[str, Any]:
        """Write a heartbeat line so an external supervisor can see liveness."""
        state = self.health()
        self.log("heartbeat", **{k: state[k] for k in ("uptime_seconds", "offset", "active_runs")})
        return state
