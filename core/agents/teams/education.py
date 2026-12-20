"""The education team: plans, quizzes, decks and a review schedule, deterministically.

Nothing here invents a fact. A study plan is arithmetic over the topics the caller
gave, a quiz is refused when its own answer key does not point at one of its
choices, a deck is deduplicated and exported, and a review schedule is SM-2 with
its ease floor. A missing root or an impossible input is a refusal, not a guess.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Tuple

from core.agents.contract import AgentResult, ContractError, SubAgentManifest
from core.agents.teams._common import (
    make_operation_resolver,
    parse_iso_date,
    read_capped_utf8,
    read_table,
    write_contained_file,
)

MANIFEST = SubAgentManifest(
    name="education",
    team="education",
    version="1.0.0",
    description="study plans, quiz validation, flashcard decks and SM-2 review schedules",
    capabilities=("study_plan", "quiz_build", "flashcard_deck", "review_schedule"),
    allowed_tools=(),
    allowed_adapters=(),
    side_effects="local_write",
    requires_approval=True,
    timeout_s=120.0,
    max_output_bytes=512 * 1024,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "topics": {"type": "array", "items": {"type": "object"}},
            "total_hours": {"type": "number"},
            "days": {"type": "integer"},
            "start_date": {"type": "string"},
            "exam_date": {"type": "string"},
            "items": {"type": "array", "items": {"type": "object"}},
            "source_path": {"type": "string"},
            "cards": {"type": "array", "items": {"type": "object"}},
            "output_path": {"type": "string"},
            "overwrite": {"type": "boolean"},
            "card_id": {"type": "string"},
            "repetitions": {"type": "integer"},
            "interval_days": {"type": "integer"},
            "ease_factor": {"type": "number"},
            "quality": {"type": "integer"},
            "as_of": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "sessions": {"type": "array", "items": {"type": "object"}},
            "total_hours": {"type": "number"},
            "note": {"type": "string"},
            "items": {"type": "array", "items": {"type": "object"}},
            "count": {"type": "integer"},
            "cards": {"type": "array", "items": {"type": "object"}},
            "duplicates_removed": {"type": "integer"},
            "artifact": {"type": "object"},
            "card_id": {"type": "string"},
            "repetitions": {"type": "integer"},
            "interval_days": {"type": "integer"},
            "ease_factor": {"type": "number"},
            "due_date": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

#: One table: every action, and the capability it belongs to.
OPERATION_CAPABILITIES: Dict[str, str] = {
    "study_plan": "study_plan",
    "quiz_build": "quiz_build",
    "flashcard_deck": "flashcard_deck",
    "review_schedule": "review_schedule",
}

resolve_education_capability = make_operation_resolver(OPERATION_CAPABILITIES,
                                                       field_label="action")

EXPORT_EXTENSIONS = (".json", ".tsv", ".csv", ".md")
EASE_FLOOR = 1.3


def _number(value: Any, field: str, *, minimum: float = 0.0,
            exclusive: bool = False) -> float:
    """A finite JSON number, never a bool, never NaN or an infinity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"{field} must be a number, not {type(value).__name__}")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ContractError(f"{field} must be finite, not {value!r}")
    if exclusive and number <= minimum:
        raise ContractError(f"{field} must be greater than {minimum}, not {value!r}")
    if not exclusive and number < minimum:
        raise ContractError(f"{field} cannot be below {minimum}, not {value!r}")
    return number


def _integer(value: Any, field: str, *, minimum: int = 0,
             exclusive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(f"{field} must be an integer, not {type(value).__name__}")
    if exclusive and value <= minimum:
        raise ContractError(f"{field} must be greater than {minimum}, not {value!r}")
    if not exclusive and value < minimum:
        raise ContractError(f"{field} cannot be below {minimum}, not {value!r}")
    return value


def _study_plan(inputs: Mapping[str, Any]) -> Dict[str, Any]:
    topics = inputs.get("topics")
    if not isinstance(topics, list) or not topics:
        raise ContractError("a study plan needs at least one topic")
    total_hours = _number(inputs.get("total_hours"), "total_hours", exclusive=True)
    days = _integer(inputs.get("days"), "days", exclusive=True)
    start = parse_iso_date(inputs["start_date"], "start_date") if inputs.get("start_date") else None
    if inputs.get("exam_date"):
        if start is None:
            raise ContractError("exam_date needs start_date, so the window is known")
        exam = parse_iso_date(inputs["exam_date"], "exam_date")
        if exam < start:
            raise ContractError(f"exam_date {exam} is before start_date {start}")

    names: List[str] = []
    weights: List[float] = []
    for index, topic in enumerate(topics):
        if not isinstance(topic, Mapping):
            raise ContractError(f"topic {index} is not an object")
        name = str(topic.get("name") or "").strip()
        if not name:
            raise ContractError(f"topic {index} has no name")
        if name in names:
            raise ContractError(f"topic {name!r} is listed twice")
        names.append(name)
        weights.append(_number(topic.get("weight"), f"topics[{index}].weight", exclusive=True))
        if topic.get("hours_est") is not None:
            _number(topic["hours_est"], f"topics[{index}].hours_est")

    # Largest-remainder allocation over a fixed number of quarter-hour slots, so
    # the sessions sum to exactly the budget that was asked for.
    slots = int(round(total_hours * 4))
    if slots == 0:
        # A budget that cannot fill one quarter-hour slot is not a plan with no
        # sessions; it is a budget this planner cannot allocate.
        raise ContractError(f"total_hours {total_hours} is under the 0.25-hour slot this plan "
                            "allocates in, so nothing can be scheduled")
    weight_total = sum(weights)
    raw = [slots * weight / weight_total for weight in weights]
    floors = [int(value) for value in raw]
    remainder = slots - sum(floors)
    order = sorted(range(len(raw)), key=lambda index: (-(raw[index] - floors[index]), index))
    for index in order[:remainder]:
        floors[index] += 1
    # Which days each topic is taught on: the same contiguous split as before, but
    # a topic that spans several days has its quarter-hour slots divided between
    # them instead of being given the whole allocation on each one. With more days
    # than topics that split is what stops the sessions from summing to more than
    # the budget the caller asked for.
    owned: Dict[int, List[int]] = {index: [] for index in range(len(names))}
    for day in range(days):
        start_index = (day * len(names)) // days
        end_index = ((day + 1) * len(names)) // days
        for index in range(start_index, max(end_index, start_index + 1)):
            if index < len(names):
                owned[index].append(day)
    sessions: List[Dict[str, Any]] = []
    for index, name in enumerate(names):
        if floors[index] <= 0 or not owned[index]:
            continue
        share, spare = divmod(floors[index], len(owned[index]))
        for position, day in enumerate(owned[index]):
            slots_today = share + (1 if position < spare else 0)
            if slots_today <= 0:
                continue
            entry: Dict[str, Any] = {"day": day + 1, "topic": name,
                                     "hours": slots_today / 4.0}
            if start is not None:
                entry["date"] = (start + timedelta(days=day)).isoformat()
            sessions.append(entry)
    sessions.sort(key=lambda entry: (entry["day"], names.index(entry["topic"])))
    allocated = sum(floors) / 4.0
    return {"action": "study_plan", "sessions": sessions, "total_hours": allocated,
            "note": (f"{len(sessions)} sessions across {days} days, {allocated:g} of "
                     f"{total_hours:g} hours allocated in quarter-hour steps")}


def _quiz_from(inputs: Mapping[str, Any], context: Any) -> Tuple[List[Any], bool]:
    if inputs.get("items") is not None:
        items = inputs["items"]
        if not isinstance(items, list):
            raise ContractError("items must be a list")
        return items, False
    path = str(inputs.get("source_path") or "")
    if not path:
        raise ContractError("quiz_build needs items or a source_path")
    source = context.path(path, root="education")
    text, truncated = read_capped_utf8(source)
    if truncated:
        raise ContractError(f"{path} exceeds the read cap; a quiz built from half a file "
                            "would mark the missing half wrong")
    try:
        loaded = json.loads(text)
    except ValueError as exc:
        raise ContractError(f"{path} is not JSON: {exc}") from exc
    if not isinstance(loaded, list):
        raise ContractError(f"{path} has to hold a JSON list of items")
    return loaded, True


def _quiz_build(inputs: Mapping[str, Any], context: Any) -> Dict[str, Any]:
    items, untrusted = _quiz_from(inputs, context)
    if not items:
        raise ContractError("a quiz needs at least one item")
    checked: List[Dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ContractError(f"item {index} is not an object")
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            raise ContractError(f"item {index} has no prompt")
        choices = item.get("choices")
        if not isinstance(choices, list) or len(choices) < 2:
            raise ContractError(f"item {index} needs at least two choices")
        keys: List[str] = []
        kept: List[Dict[str, Any]] = []
        for choice in choices:
            if not isinstance(choice, Mapping):
                raise ContractError(f"item {index} has a choice that is not an object")
            key = str(choice.get("key") or "").strip()
            if not key:
                raise ContractError(f"item {index} has a choice with no key")
            if key in keys:
                raise ContractError(f"item {index} repeats the choice key {key!r}")
            if not str(choice.get("text") or "").strip():
                raise ContractError(f"item {index} has an empty choice {key!r}")
            keys.append(key)
            # The text of the choice is what a learner reads; a quiz that keeps
            # only the keys is a quiz nobody can sit.
            kept.append({"key": key, "text": str(choice.get("text")).strip()})
        answer = str(item.get("answer_key") or "").strip()
        if answer not in keys:
            raise ContractError(
                f"item {index} answers {answer!r}, which is not one of its choices {keys}")
        entry: Dict[str, Any] = {"prompt": prompt, "choices": kept, "answer_key": answer}
        explanation = item.get("explanation")
        if explanation is not None and str(explanation).strip():
            entry["explanation"] = str(explanation).strip()
        checked.append(entry)
    return {"action": "quiz_build", "items": checked, "count": len(checked),
            "untrusted": untrusted}


def _cards_from(inputs: Mapping[str, Any], context: Any) -> Tuple[List[Any], bool]:
    if inputs.get("cards") is not None:
        cards = inputs["cards"]
        if not isinstance(cards, list):
            raise ContractError("cards must be a list")
        return cards, False
    path = str(inputs.get("source_path") or "")
    if not path:
        raise ContractError("flashcard_deck needs cards or a source_path")
    source = context.path(path, root="education")
    text, truncated = read_capped_utf8(source)
    if truncated:
        raise ContractError(f"{path} exceeds the read cap; refusing to build a deck from "
                            "half a file")
    suffix = source.suffix.lower()
    cards: List[Any] = []
    if suffix == ".csv":
        # The exported .csv carries a front/back header, and read_table refuses a
        # duplicate header or a row with an unnamed extra field rather than letting
        # the last duplicate win.
        headers, rows = read_table(text, path)
        if [str(header).lower() for header in headers[:2]] != ["front", "back"]:
            raise ContractError(f"{path} has the columns {headers}; a deck is front and back")
        cards = [{"front": row["front"], "back": row["back"]} for row in rows]
    elif suffix == ".json":
        try:
            loaded = json.loads(text)
        except ValueError as exc:
            raise ContractError(f"{path} is not JSON: {exc}") from exc
        if not isinstance(loaded, list):
            raise ContractError(f"{path} has to hold a JSON list of cards")
        cards = loaded
    elif suffix in (".tsv", ".txt"):
        # csv.reader, so a quoted field can hold the delimiter, a comma or a line
        # break instead of being cut in half by a split.
        # The delimiter follows the suffix: .tsv is a tab file, .csv is a comma
        # file. Only .txt has no delimiter of its own, and there a tab means
        # tab-separated - so a tab in a .csv cannot change how the file is read.
        delimiter = "\t" if suffix == ".tsv" or (suffix == ".txt" and "\t" in text) else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        # The export writes a front/back header, so the import skips one. A deck
        # read back after being written is the same deck, not one with a card
        # called "front".
        if rows and [str(field).strip().lower() for field in rows[0][:2]] == ["front", "back"]:
            rows = rows[1:]
        for row in rows:
            if not row or not any(str(field).strip() for field in row):
                continue
            if len(row) < 2:
                raise ContractError(f"{path}: {row!r} is not a front/back pair")
            cards.append({"front": row[0], "back": row[1]})
    elif suffix == ".md":
        # The Markdown exporter writes "Q: front" then "A: back", and this reads
        # exactly that, so a deck written as Markdown reads back as the same deck.
        front = None
        for line in text.splitlines():
            if line.startswith("Q:"):
                front = line[2:]
            elif line.startswith("A:") and front is not None:
                cards.append({"front": front, "back": line[2:]})
                front = None
    else:
        raise ContractError(f"{path!r} is {suffix or 'extensionless'}; a deck is read from "
                            f"{list(EXPORT_EXTENSIONS)}")
    return cards, True


def _flashcard_deck(inputs: Mapping[str, Any], context: Any) -> Dict[str, Any]:
    cards, untrusted = _cards_from(inputs, context)
    seen: Dict[Tuple[str, str], Dict[str, Any]] = {}
    duplicates = 0
    for index, card in enumerate(cards):
        if not isinstance(card, Mapping):
            raise ContractError(f"card {index} is not an object")
        front = str(card.get("front") or "").strip()
        back = str(card.get("back") or "").strip()
        if not front or not back:
            raise ContractError(f"card {index} needs a front and a back")
        key = (front.lower(), back)
        if key in seen:
            duplicates += 1
            continue
        entry: Dict[str, Any] = {"front": front, "back": back}
        tags = card.get("tags")
        if tags is not None:
            if not isinstance(tags, list):
                raise ContractError(f"card {index} has tags that are not a list")
            entry["tags"] = [str(tag) for tag in tags]
        seen[key] = entry
    deck = list(seen.values())
    result: Dict[str, Any] = {"action": "flashcard_deck", "cards": deck,
                              "count": len(deck), "duplicates_removed": duplicates}
    output_path = str(inputs.get("output_path") or "")
    if output_path:
        suffix = "." + output_path.rsplit(".", 1)[-1].lower() if "." in output_path else ""
        if suffix == ".json":
            data = json.dumps(deck, indent=2, sort_keys=True).encode("utf-8")
        elif suffix in (".tsv", ".csv"):
            from core.agents.teams._common import escape_csv_cell

            buffer = io.StringIO()
            writer = csv.writer(buffer, delimiter="\t" if suffix == ".tsv" else ",",
                                lineterminator="\n")
            writer.writerow(("front", "back"))
            for card in deck:
                # Quoted and escaped by csv.writer, so a tab, a comma or a line
                # break inside a card is carried rather than splitting the row.
                writer.writerow((escape_csv_cell(card["front"]),
                                 escape_csv_cell(card["back"])))
            data = buffer.getvalue().encode("utf-8")
        elif suffix == ".md":
            data = ("\n".join(f"Q: {card['front']}\nA: {card['back']}\n" for card in deck)
                    ).encode("utf-8")
        else:
            raise ContractError(f"{output_path!r} is not one of {list(EXPORT_EXTENSIONS)}")
        result["artifact"] = write_contained_file(
            context, output_path, data, root_label="education",
            allowed_extensions=EXPORT_EXTENSIONS,
            overwrite=bool(inputs.get("overwrite", False)))
    if untrusted:
        result["untrusted"] = True
    return result


def _review_schedule(inputs: Mapping[str, Any]) -> Dict[str, Any]:
    card_id = str(inputs.get("card_id") or "").strip()
    if not card_id:
        raise ContractError("review_schedule needs a card_id")
    repetitions = _integer(inputs.get("repetitions"), "repetitions")
    interval = _integer(inputs.get("interval_days"), "interval_days")
    ease = _number(inputs.get("ease_factor"), "ease_factor", minimum=EASE_FLOOR)
    quality = _integer(inputs.get("quality"), "quality")
    if quality > 5:
        raise ContractError(f"quality is 0 to 5, not {quality}")
    as_of = parse_iso_date(inputs["as_of"], "as_of") if inputs.get("as_of") else date.today()
    if quality < 3:
        next_repetitions = 0
        next_interval = 1
    else:
        next_repetitions = repetitions + 1
        if next_repetitions == 1:
            next_interval = 1
        elif next_repetitions == 2:
            next_interval = 6
        else:
            next_interval = max(1, int(round(interval * ease)))
    next_ease = max(EASE_FLOOR, ease + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02)))
    return {"action": "review_schedule", "card_id": card_id,
            "repetitions": next_repetitions, "interval_days": next_interval,
            "ease_factor": round(next_ease, 4),
            "due_date": (as_of + timedelta(days=next_interval)).isoformat()}


class EducationAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "")
        try:
            resolve_education_capability(
                action, requested=getattr(context, "capability", "") or None,
                allowed=context.manifest.capabilities)
            if action == "study_plan":
                output = _study_plan(inputs)
            elif action == "quiz_build":
                output = _quiz_build(inputs, context)
            elif action == "flashcard_deck":
                output = _flashcard_deck(inputs, context)
            else:
                output = _review_schedule(inputs)
        except ContractError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": action},
                               error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a refusal or a missing root is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               error=f"{type(exc).__name__}: {exc}")
        output.setdefault("action", action)
        return AgentResult(ok=True, agent=MANIFEST.name, team=MANIFEST.team,
                           status="completed", output=output,
                           untrusted=bool(output.pop("untrusted", False)))
