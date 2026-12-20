"""Research and teaching: free web research, and a tutor that explains well.

Two modes:

* ``deep_research``  search DuckDuckGo (HTML endpoint, no API key), read the top
  pages, clean them with BeautifulSoup, then have the brain write a report that
  cites the sources it actually read.
* ``pro_tutor``      explain any topic in four moves: first principles, analogies
  and memory hooks, a comparison table, and a quiz with an answer key.

Nothing here needs a paid search API. If the brain is unavailable the research
still returns the sources it collected, so the work is never thrown away.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from core.creative_director import CreativeDirector
from tools.base_tool import BaseTool, ToolError

try:
    from bs4 import BeautifulSoup

    _HAS_BS4 = True
except Exception:  # pragma: no cover
    _HAS_BS4 = False

ACTIONS = ("deep_research", "multi_hop", "pro_tutor")

DEFAULT_SEARCH_ENDPOINT = "https://html.duckduckgo.com/html/"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36 sovereign-twin/1.0"
)

STRIP_TAGS = ("script", "style", "noscript", "nav", "footer", "header", "form", "svg", "iframe")

RESEARCH_SYSTEM = """You are a research analyst writing for a demanding reader.
Use only the numbered sources you are given. Cite them inline as [1], [2].
If the sources disagree, say so. If they do not answer something, say that
instead of guessing. Finish with a short "Sources" list."""

TUTOR_SYSTEM = """You are an expert teacher who makes hard things click.
You always answer in exactly these four sections, with these headings:
## 1. From first principles
## 2. Analogies and memory hooks
## 3. Comparison table
## 4. Quiz with answer key
Be concrete, short-winded and example-driven. No filler."""


def _resolve_result_url(href: str) -> str:
    """Unwrap DuckDuckGo's redirect links."""
    if not href:
        return ""
    if href.startswith("//"):
        href = f"https:{href}"
    if "duckduckgo.com/l/" in href:
        query = parse_qs(urlparse(href).query)
        target = query.get("uddg") or query.get("u")
        if target:
            return unquote(target[0])
    return href


class ResearchTutorTool(BaseTool):
    """Free web research with sources, and a structured professional tutor."""

    name = "research_tutor"
    description = (
        "Research a topic on the free web and write a sourced report, or teach a "
        "topic properly: first principles, analogies and mnemonics, comparison "
        "table, and a quiz with an answer key."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "query": {"type": "string", "description": "Research question (deep_research)."},
            "topic": {"type": "string", "description": "What to explain (pro_tutor)."},
            "level": {
                "type": "string",
                "description": "Audience for the explanation, e.g. '4th year medical student'.",
            },
            "max_sources": {
                "type": "integer",
                "description": "How many pages to read (default 4, max 8).",
            },
            "urls": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional explicit sources; skips the web search.",
            },
            "focus": {"type": "string", "description": "Angle to emphasise in the report."},
            "hops": {
                "type": "integer",
                "description": "Follow-up hops for multi_hop (default 2, max 2).",
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        settings: Any,
        router: Any = None,
        search_endpoint: Optional[str] = None,
        user_agent: Optional[str] = None,
        page_chars: int = 4000,
        director: Optional[CreativeDirector] = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.router = router
        self.director = director if director is not None else CreativeDirector()
        self.search_endpoint = search_endpoint or DEFAULT_SEARCH_ENDPOINT
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.page_chars = int(page_chars)

    # ------------------------------------------------------------- routing
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "").strip()
        if action not in ACTIONS:
            raise ToolError(
                f"research_tutor: unknown action {action!r}; choose one of {', '.join(ACTIONS)}"
            )
        if action == "deep_research":
            return await self._deep_research(kwargs)
        if action == "multi_hop":
            return await self._multi_hop(kwargs)
        return await self._pro_tutor(kwargs)

    # --------------------------------------------------------------- brain
    async def _complete(
        self,
        prompt: str,
        system: str,
        max_tokens: int = 2500,
        mode: Optional[str] = None,
    ) -> str:
        if self.router is None:
            raise ToolError("research_tutor: no brain router is wired in")
        options: Dict[str, Any] = {
            "system": system,
            "temperature": 0.2,
            "max_output_tokens": max_tokens,
        }
        if mode:
            options["mode"] = mode
        if hasattr(self.router, "acomplete"):
            return await self.router.acomplete(prompt, **options)
        return await asyncio.to_thread(self.router.complete, prompt, **options)

    def _headers(self) -> Dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept-Language": "en-US,en;q=0.9",
        }

    # -------------------------------------------------------------- search
    async def search(self, query: str, limit: int = 6) -> List[Dict[str, str]]:
        """Query DuckDuckGo's HTML endpoint and return title/url/snippet rows."""
        _require_bs4()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0), follow_redirects=True, headers=self._headers()
        ) as client:
            response = await client.post(self.search_endpoint, data={"q": query})
        if response.status_code >= 400:
            raise ToolError(
                f"research_tutor: the search endpoint returned HTTP {response.status_code}"
            )
        soup = BeautifulSoup(response.text, "html.parser")
        results: List[Dict[str, str]] = []

        for block in soup.select("div.result"):
            link = block.select_one("a.result__a")
            if link is None:
                continue
            snippet = block.select_one(".result__snippet")
            results.append(
                {
                    "title": link.get_text(" ", strip=True),
                    "url": _resolve_result_url(link.get("href", "")),
                    "snippet": snippet.get_text(" ", strip=True) if snippet else "",
                }
            )

        if not results:  # the lite layout
            for link in soup.select("a.result-link"):
                results.append(
                    {
                        "title": link.get_text(" ", strip=True),
                        "url": _resolve_result_url(link.get("href", "")),
                        "snippet": "",
                    }
                )

        cleaned = [row for row in results if row["url"].startswith("http")]
        return cleaned[:limit]

    async def fetch_page(self, url: str) -> str:
        """Fetch one page and return its readable text."""
        _require_bs4()
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0), follow_redirects=True, headers=self._headers()
        ) as client:
            response = await client.get(url)
        if response.status_code >= 400:
            return ""
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and "text" not in content_type:
            return ""
        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(STRIP_TAGS):
            tag.decompose()
        for tag in soup.select("div.nav, div.sidebar, div.cookie, div.advertisement"):
            tag.decompose()
        text = soup.get_text("\n", strip=True)
        text = re.sub(r"\n{2,}", "\n", text)
        return text[: self.page_chars]

    # ------------------------------------------------------- deep research
    async def _deep_research(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        query = str(kwargs.get("query") or "").strip()
        if not query:
            raise ToolError("research_tutor: deep_research needs a 'query'")
        limit = max(1, min(int(kwargs.get("max_sources") or 4), 8))

        explicit = [str(url).strip() for url in (kwargs.get("urls") or []) if str(url).strip()]
        sources: List[Dict[str, Any]] = []

        if explicit:
            for url in explicit[:limit]:
                text = await self.fetch_page(url)
                sources.append({"title": url, "url": url, "snippet": "", "text": text})
        else:
            found = await self.search(query, limit=limit)
            for row in found:
                text = await self.fetch_page(row["url"])
                sources.append({**row, "text": text})
            sources = [row for row in sources if row.get("text") or row.get("snippet")]

        if not sources:
            return {
                "ok": False,
                "action": "deep_research",
                "query": query,
                "error": "no readable sources were found for this query",
            }

        blocks = []
        for index, source in enumerate(sources, start=1):
            body = (source.get("text") or source.get("snippet") or "").strip()
            blocks.append(
                f"[{index}] {source['title']}\nURL: {source['url']}\n{body[: self.page_chars]}"
            )
        focus = str(kwargs.get("focus") or "").strip()
        prompt = (
            f"Research question: {query}\n"
            + (f"Emphasis: {focus}\n" if focus else "")
            + "\nSources:\n\n"
            + "\n\n".join(blocks)
            + "\n\nWrite the report now: a short direct answer, the evidence with [n] "
            "citations, what is still uncertain, and the Sources list."
        )

        public_sources = [
            {"title": source["title"], "url": source["url"]} for source in sources
        ]
        try:
            report = await self._complete(prompt, RESEARCH_SYSTEM, mode="precise")
        except Exception as exc:  # noqa: BLE001 - sources are still worth returning
            return {
                "ok": False,
                "action": "deep_research",
                "query": query,
                "error": f"the sources were collected but the brain could not write the report: {exc}",
                "sources": public_sources,
                "excerpts": [
                    {"url": source["url"], "text": (source.get("text") or "")[:600]}
                    for source in sources
                ],
            }

        return {
            "ok": True,
            "action": "deep_research",
            "query": query,
            "report": report.strip(),
            "sources": public_sources,
            "source_count": len(sources),
            "provider": getattr(self.router, "last_provider", None),
        }

    # --------------------------------------------------------- multi hop
    async def _multi_hop(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """Research in hops, and verify each claim against independent sources.

        Hop one answers the question from the pages it can find. The claims those
        pages make are grouped and compared by :mod:`core.research`, and anything
        that rests on a single page or contradicts another becomes the seed of hop
        two: a follow-up query about the unresolved name. The model then writes the
        report from the claim table - and if the prose claims more than the table
        supports, the table is delivered instead and the report says why.
        """
        from core.research import (cross_check, extract_claims, follow_up_query,
                                   render_claims, unresolved_entities, verified_report)

        query = str(kwargs.get("query") or "").strip()
        if not query:
            raise ToolError("research_tutor: multi_hop needs a 'query'")
        hops = max(1, min(int(kwargs.get("hops") or 2), 2))
        limit = max(1, min(int(kwargs.get("max_sources") or 6), 8))
        explicit = [str(url).strip() for url in (kwargs.get("urls") or []) if str(url).strip()]

        sources: List[Dict[str, Any]] = []
        claims: List[Any] = []
        chain: List[Dict[str, Any]] = []

        #: Hop one fills ``limit``; hop two may add two more, because a follow-up
        #: that is refused for space is not a second hop at all. The overall cap is
        #: still bounded and stated.
        total_cap = min(8, limit + 2)

        async def read(urls: List[str], cap: int) -> None:
            for url in urls:
                if len(sources) >= cap:
                    return
                if any(source["url"] == url for source in sources):
                    continue
                try:
                    text = await self.fetch_page(url)
                except Exception:  # noqa: BLE001 - one dead page is not a failed hop
                    continue
                sources.append({"url": url, "title": url, "text": text})
                claims.extend(extract_claims(text, url=url))

        if explicit:
            chain.append({"hop": 1, "query": "", "urls": explicit[:limit]})
            await read(explicit[:limit], limit)
        else:
            found = await self.search(query, limit=limit)
            chain.append({"hop": 1, "query": query,
                          "urls": [row["url"] for row in found][:limit]})
            await read([row["url"] for row in found], limit)

        if not sources:
            return {"ok": False, "action": "multi_hop", "query": query,
                    "error": "no readable sources were found for this query"}

        groups = cross_check(claims)
        if hops > 1:
            for entity in unresolved_entities(groups, limit=2):
                follow_up = follow_up_query(entity, query)
                try:
                    found = await self.search(follow_up, limit=2)
                except Exception:  # noqa: BLE001 - a failed hop is recorded, not fatal
                    chain.append({"hop": 2, "query": follow_up, "urls": [], "error": "search failed"})
                    continue
                urls = [row["url"] for row in found][:2]
                before = len(sources)
                await read(urls, total_cap)
                chain.append({"hop": 2, "query": follow_up, "urls": urls,
                              "fetched": [source["url"] for source in sources[before:]]})
            groups = cross_check(claims)

        table = render_claims(groups)
        blocks = []
        for index, source in enumerate(sources, start=1):
            blocks.append(f"[{index}] {source['url']}\n"
                          f"{(source.get('text') or '')[: self.page_chars]}")
        focus = str(kwargs.get("focus") or "").strip()
        prompt = (
            f"Research question: {query}\n"
            + (f"Emphasis: {focus}\n" if focus else "")
            + "\nThe claims below were extracted and compared by code. A CONFLICTING "
              "claim must be reported as a conflict with both values; a single-source "
              "claim must be labelled as resting on one source. Do not resolve a "
              "conflict and do not upgrade a single source.\n\n"
            + table
            + "\n\nExcerpts:\n\n" + "\n\n".join(blocks)
            + "\n\nWrite the report now: a short direct answer, the evidence with [n] "
              "citations, the conflicts and the single-source claims named as such, and "
              "the Sources list."
        )
        public_sources = [{"title": source["url"], "url": source["url"]} for source in sources]
        try:
            report = await self._complete(prompt, RESEARCH_SYSTEM, mode="precise")
        except Exception as exc:  # noqa: BLE001 - the table is still the answer
            return {"ok": True, "action": "multi_hop", "query": query,
                    "report": table, "claims": table,
                    "claim_groups": [group.as_dict() for group in groups],
                    "rejected": False, "findings": [],
                    "note": f"the prose could not be written ({exc}); the claim table is the report",
                    "sources": public_sources, "source_count": len(sources), "chain": chain}
        outcome = verified_report(report, groups)
        return {"ok": True, "action": "multi_hop", "query": query,
                "report": outcome["report"], "claims": table,
                "claim_groups": [group.as_dict() for group in groups],
                "rejected": outcome["rejected"], "findings": outcome["findings"],
                "sources": public_sources, "source_count": len(sources), "chain": chain,
                "provider": getattr(self.router, "last_provider", None)}

    # ---------------------------------------------------------- pro tutor
    async def _pro_tutor(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        topic = str(kwargs.get("topic") or kwargs.get("query") or "").strip()
        if not topic:
            raise ToolError("research_tutor: pro_tutor needs a 'topic'")
        level = str(kwargs.get("level") or "an ambitious university student").strip()
        focus = str(kwargs.get("focus") or "").strip()

        style_guide = self.director.tutor_style_guide()
        prompt = (
            f"Topic: {topic}\n"
            f"Audience: {level}\n"
            + (f"Emphasis: {focus}\n" if focus else "")
            + f"\n{style_guide}\n"
            + "\nWrite the four sections now. In section 3 use a real markdown table. "
            "In section 4 write 5 exam-style questions, then the answer key with the "
            "reasoning for each."
        )
        lesson = await self._complete(prompt, TUTOR_SYSTEM, max_tokens=3000, mode="creative")
        return {
            "ok": True,
            "action": "pro_tutor",
            "topic": topic,
            "level": level,
            "mode": "creative",
            "lesson": lesson.strip(),
            "sections": split_sections(lesson),
            "style_guide": style_guide,
            "provider": getattr(self.router, "last_provider", None),
        }


def _require_bs4() -> None:
    if not _HAS_BS4:
        raise ToolError(
            "research_tutor needs beautifulsoup4; install it with "
            "`pip install beautifulsoup4`"
        )


def split_sections(markdown: str) -> Dict[str, str]:
    """Split a markdown lesson into {heading: body} on level-2 headings."""
    sections: Dict[str, str] = {}
    current: Optional[str] = None
    buffer: List[str] = []
    for line in (markdown or "").splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = line[3:].strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections
