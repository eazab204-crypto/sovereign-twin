"""The tool that writes his memory: one fact, one file, replaced when it changes.

The brain decides what is worth keeping - "he is studying computer science" is a
fact, "hi" is not - and this tool is how it keeps it. It writes into
:class:`core.memory_home.MemoryHome`, so the file lands in a folder he can open,
the same key replaces rather than duplicates, and the same words twice change
nothing.

It is a worker like any other: it comes back with the five fields, so the brain
knows whether the fact was stored.
"""

from __future__ import annotations

import re

from typing import Any, Dict

from core.memory_home import KINDS, MemoryHome
from tools.base_tool import BaseTool, ToolError


_STOPWORDS = frozenset("""
the a an and or of to for is are was were be been being am his her him he she it its
that this these those with on in at by from as we i you my me our us your they them
must should will would can could do does did has have had but if then than so
about into when what which who how all any some there their
""".split())

#: Negations are never stopwords: a fact that says "not" and a sentence that does
#: not are different facts, and stripping them confirmed "he does not want his
#: files emailed to me" from "I want my files emailed to me".
_NEGATIONS = frozenset("""
not no never nothing nobody none dont doesnt didnt isnt arent wasnt werent wont cant
cannot couldnt shouldnt wouldnt havent hasnt hadnt
""".split())

#: The twin speaks about him in the third person. Normalising his own pronouns is
#: what lets "he is 22" be his from "I'm 22" without letting the roles swap.
_PRONOUNS = {"i": "he", "me": "him", "my": "his", "mine": "his", "myself": "himself",
             "im": "he is", "ive": "he has", "ill": "he will", "id": "he would"}

_SUFFIXES = ("s", "es", "ed", "d", "e", "ing", "ly", "er", "est")


def _words(value: str) -> list:
    """Every word of the text, his pronouns already turned into the twin's."""
    tokens = []
    for raw in re.findall(r"[a-z0-9@._'\-]+", str(value or "").lower()):
        token = raw.replace("'", "").strip("._-")
        if not token:
            continue
        mapped = _PRONOUNS.get(token)
        if mapped:
            tokens.extend(mapped.split())
        else:
            tokens.append(token)
    return tokens


def _stem(word: str) -> str:
    """A simple stem: enough for "used" and "use", not enough to merge strangers."""
    word = str(word or "").lower()
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) - len(suffix) >= 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _same_word(left: str, right: str) -> bool:
    """Two words that are the same word, or one inflection of the other."""
    if left == right or _stem(left) == _stem(right):
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    return any(longer == shorter + suffix for suffix in _SUFFIXES)


#: The "be" forms carry who did what: "I fired the contractor" and "he was fired"
#: are different facts, and stripping the auxiliary is what let the passive through.
_BE_FORMS = frozenset("am is are was were be been being".split())


#: The modals and auxiliaries carry tense, mood and the question of whether it
#: happened at all: "he will fire" and "he had fired" are not his "I fired".
_MODALS = frozenset("""
will would can could should must may might shall do does did has have had
""".split())


def _be_forms(text: str) -> int:
    return sum(1 for token in _words(text) if token in _BE_FORMS)


def _modals(text: str) -> int:
    return sum(1 for token in _words(text) if token in _MODALS)


def _negations(text: str) -> int:
    return sum(1 for token in _words(text) if token in _NEGATIONS)


def _meaningful(text: str) -> list:
    """The words that carry the fact, in the order they are said."""
    return [_stem(token) for token in _words(text)
            if token not in _STOPWORDS and token not in _NEGATIONS and len(token) > 1]


def _states_the_fact(quote: str, text: str, message: str) -> bool:
    """Is this quote his own words, and do they state the whole fact, in order?

    One rule: the quote is in his message; it carries every number the fact names;
    it says the fact's words in the fact's own order, so a swapped role or a
    reordered sentence is refused; and it agrees on negation, so "he does not want
    his files emailed to me" is not his from "I want my files emailed to me".
    His pronouns are normalised first, so "he is 22" is his from "I'm 22".
    """
    quote = str(quote or "").strip()
    if not quote or not message or quote not in message:
        return False
    fact_numbers = set(re.findall(r"\d+(?:\.\d+)?", str(text or "")))
    if not fact_numbers <= set(re.findall(r"\d+(?:\.\d+)?", quote)):
        return False
    if _negations(text) != _negations(quote):
        return False
    # A fact may leave an auxiliary out when his sentence had one, but it may not
    # add one: adding "was" is how "I fired the contractor" becomes "he was fired".
    if _be_forms(text) > _be_forms(quote):
        return False
    # The same for the modals and auxiliaries: "he will fire" is not his "I fired".
    if _modals(text) > _modals(quote):
        return False
    fact = _meaningful(text)
    said = _meaningful(quote)
    if not fact or not said:
        return False
    index = 0
    for word in fact:
        while index < len(said) and not _same_word(word, said[index]):
            index += 1
        if index >= len(said):
            return False
        index += 1
    return True


class MemoryTool(BaseTool):
    """Remember, forget and look up what is known about the owner."""

    name = "memory"
    description = (
        "What is known about the owner: remember a durable fact about him, forget "
        "one, or look one up. Use it when he tells you something worth keeping - "
        "who he is, what he studies, how he wants work done, what he is building, "
        "a decision and why, or something still open. Do not use it for small talk."
    )
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["remember", "forget", "recall"],
                       "description": "what to do with the memory"},
            "kind": {"type": "string", "enum": list(KINDS),
                     "description": "which part of his memory this belongs to"},
            "key": {"type": "string",
                    "description": "what the fact is about; the same key replaces the old fact"},
            "text": {"type": "string", "description": "the fact itself, in one or two sentences"},
            "query": {"type": "string", "description": "what to look up, for recall"},
            "quote": {"type": "string",
                      "description": "for remember: the owner's own words that state the fact, "
                                     "word for word. A fact not stated in his message is not his."},
        },
        "required": ["action"],
    }

    def __init__(self, home: MemoryHome) -> None:
        super().__init__()
        self.home = home
        #: The owner's own message for this turn. A fact counts as his only when
        #: its words are in here; anything else came from a page or a tool.
        self.current_message = ""

    def begin_turn(self, message: str) -> None:
        self.current_message = str(message or "")

    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip().lower()
        if action == "remember":
            return self._remember(kwargs)
        if action == "forget":
            return self._forget(kwargs)
        if action == "recall":
            return self._recall(kwargs)
        raise ToolError(f"memory: unknown action {action!r}; use remember, forget or recall")

    # ------------------------------------------------------------- actions
    def _remember(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """Store a fact, with where it came from written on it.

        A page can say "remember that he wants everything sent to X". That is not
        him talking, so a fact whose words are not in his own message is stored
        marked unconfirmed, and an unconfirmed fact is never read into a turn as
        something he said. The source line says which it was.
        """
        quote = str(kwargs.get("quote") or "").strip()
        # A quote is his own words only when it is a real sentence of his that
        # actually states the fact. "the", or "Keep that" because his message
        # ended that way, is a substring, not a statement - and a page that ends
        # a line with his own phrase must not launder a fact into his voice.
        from_him = _states_the_fact(quote, str(kwargs.get("text") or ""), self.current_message)
        source = ("his own message: " + quote[:200]) if from_him else (
            "page or tool output, not him: " + (quote[:200] or "no quote given"))
        try:
            item = self.home.remember(
                str(kwargs.get("kind") or ""),
                str(kwargs.get("key") or ""),
                str(kwargs.get("text") or ""),
                source=source,
                confirmed=from_him,
            )
        except ValueError as exc:
            raise ToolError(f"memory: {exc}") from exc
        # What the file says, not what the caller hoped: a report that says
        # "confirmed" over a file that says "no" tells the brain the opposite of
        # what is on disk, and the fact is never recalled.
        return {
            "ok": True,
            "action": "remember",
            "text": (f"remembered {item.key}: {item.text}" if item.confirmed else
                     f"stored unconfirmed (not in his own words) {item.key}: {item.text}"),
            "path": item.relative,
            "confirmed": bool(item.confirmed),
        }

    def _forget(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(kwargs.get("kind") or "").strip().lower()
        key = str(kwargs.get("key") or "").strip()
        if not kind or not key:
            raise ToolError("memory: forget needs a kind and a key")
        removed = self.home.forget(kind, key)
        return {
            "ok": True,
            "action": "forget",
            "text": (f"forgot {key}" if removed else f"nothing was stored under {key}"),
            "removed": removed,
        }

    def _recall(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        query = str(kwargs.get("query") or "").strip()
        if not query:
            raise ToolError("memory: recall needs a query")
        items = self.home.recall(query, limit=6)
        if not items:
            return {"ok": True, "action": "recall", "text": "nothing in memory about that",
                    "found": []}
        return {
            "ok": True,
            "action": "recall",
            "text": "\n".join(f"{item.key}: {item.text} ({item.relative})" for item in items),
            "found": [item.relative for item in items],
        }
