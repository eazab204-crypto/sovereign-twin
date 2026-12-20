"""Phase 6 item 4: research in hops, with verification done by code.

No network: the pages are fixtures. The point of the file is that agreement and
disagreement are decided by the claim table, not by the prose, and that a report
claiming more than its sources support is withheld rather than delivered.
"""

from __future__ import annotations

import asyncio
import unittest

from core.research import (cross_check, extract_claims, prose_findings, render_claims,
                           unresolved_entities, verified_report)
from tools.research_tutor import ResearchTutorTool

PRICING = "Acme Pro costs 1,200 USD per year. Acme Pro is available in Cairo."
RESELLER = "Acme Pro costs 1,150 USD per year. Shipping takes 3 days."
THIRD = "Acme Pro costs 1,200 USD per year."


def claims_for(*pages):
    found = []
    for url, text in pages:
        found.extend(extract_claims(text, url=url))
    return cross_check(found)


class TestTheClaimTable(unittest.TestCase):
    def test_two_domains_with_one_value_are_supported(self):
        groups = claims_for(("https://docs.acme.com/p", PRICING),
                            ("https://acme.org/plans", THIRD))
        pricing = next(group for group in groups if group.key.startswith("acme pro costs"))
        self.assertEqual(pricing.status, "supported")
        self.assertEqual(len(pricing.domains), 2)

    def test_two_domains_with_two_values_conflict_and_keep_both(self):
        groups = claims_for(("https://docs.acme.com/p", PRICING),
                            ("https://shop.acme.co.uk/p", RESELLER))
        pricing = next(group for group in groups if group.key.startswith("acme pro costs"))
        self.assertEqual(pricing.status, "conflicting")
        self.assertEqual(set(pricing.values), {"1200usd", "1150usd"})
        self.assertIn("CONFLICTING", render_claims(groups))

    def test_one_page_is_one_source_and_says_so(self):
        groups = claims_for(("https://docs.acme.com/p", PRICING))
        rendered = render_claims(groups)
        self.assertIn("single source", rendered)
        self.assertIn("not corroborated", rendered)

    def test_two_pages_on_one_site_are_one_witness(self):
        groups = claims_for(("https://acme.com/a", PRICING), ("https://acme.com/b", PRICING))
        pricing = next(group for group in groups if group.key.startswith("acme pro costs"))
        self.assertEqual(pricing.status, "single_source")

    def test_numbers_are_normalised_before_comparison(self):
        groups = claims_for(("https://a.com/x", "Acme Pro costs 1,200 USD per year."),
                            ("https://b.com/y", "Acme Pro costs 1200 USD per year."))
        pricing = next(group for group in groups if group.key.startswith("acme pro costs"))
        self.assertEqual(pricing.status, "supported")

    def test_an_unsettled_name_becomes_the_second_hop(self):
        groups = claims_for(("https://docs.acme.com/p", PRICING))
        entities = unresolved_entities(groups)
        self.assertTrue(entities)
        self.assertIn("Acme Pro", entities)


class TestTheProseCannotClaimMore(unittest.TestCase):
    def groups(self):
        return claims_for(("https://docs.acme.com/p", PRICING),
                          ("https://shop.acme.co.uk/p", RESELLER))

    def test_a_report_that_picks_one_value_is_withheld(self):
        outcome = verified_report("Acme Pro costs 1200 USD per year.", self.groups())
        self.assertTrue(outcome["rejected"])
        self.assertIn("withheld", outcome["report"])
        self.assertIn("CONFLICTING", outcome["report"])

    def test_a_report_that_names_the_conflict_is_kept(self):
        report = ("Sources disagree: Acme Pro costs 1200 USD on the vendor page and 1150 USD "
                  "on the reseller page. https://docs.acme.com/p")
        outcome = verified_report(report, self.groups())
        self.assertFalse(outcome["rejected"])
        self.assertEqual(outcome["report"], report)

    def test_a_single_source_claim_presented_as_settled_is_withheld(self):
        groups = claims_for(("https://shop.acme.co.uk/p", RESELLER))
        outcome = verified_report("Shipping takes 3 days.", groups)
        self.assertTrue(outcome["rejected"])
        self.assertTrue(any(finding["status"] == "single_source"
                            for finding in outcome["findings"]))


class FixtureTool(ResearchTutorTool):
    """A research tool whose web is a dictionary."""

    def __init__(self, pages, *, report="A report.", search_results=None, **kwargs):
        super().__init__(settings=object(), router=None, **kwargs)
        self.pages = pages
        self.search_results = search_results or {}
        self.report = report
        self.queries = []

    async def search(self, query, limit=6):
        self.queries.append(query)
        rows = self.search_results.get(query, [])
        return [{"title": url, "url": url, "snippet": ""} for url in rows][:limit]

    async def fetch_page(self, url):
        return self.pages.get(url, "")

    async def _complete(self, prompt, system=None, max_tokens=2500, mode=None):
        self.prompt = prompt
        return self.report


class TestMultiHop(unittest.TestCase):
    def tool(self, **kwargs):
        pages = {"https://docs.acme.com/p": PRICING, "https://shop.acme.co.uk/p": RESELLER,
                 "https://wiki.example.org/acme": "Acme Pro is a subscription from Acme Corporation."}
        search = {"acme pro price": ["https://docs.acme.com/p", "https://shop.acme.co.uk/p"],
                  "Acme Pro acme pro price": ["https://wiki.example.org/acme"]}
        return FixtureTool(pages, search_results=search, **kwargs)

    def run_tool(self, tool, **kwargs):
        return asyncio.run(tool.execute(action="multi_hop", query="acme pro price", **kwargs))

    def test_the_first_hop_reads_and_the_table_is_built(self):
        result = self.run_tool(self.tool(), hops=1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["source_count"], 2)
        self.assertIn("CONFLICTING", result["claims"])
        self.assertEqual(len(result["chain"]), 1)

    def test_the_second_hop_follows_the_unsettled_name(self):
        tool = self.tool()
        result = self.run_tool(tool, hops=2)
        self.assertEqual(len(result["chain"]), 2)
        self.assertIn("Acme Pro", result["chain"][1]["query"])
        self.assertEqual(result["source_count"], 3)

    def test_the_hops_are_bounded_and_the_second_hop_still_fetches(self):
        result = self.run_tool(self.tool(), hops=5, max_sources=2)
        # Hop one fills max_sources; hop two may add two more, and the total stays
        # under the stated cap of eight. A second hop that is refused for space is
        # not a second hop, which is the defect this test now pins.
        self.assertLessEqual(result["source_count"], 4)
        second = [step for step in result["chain"] if step["hop"] == 2]
        self.assertLessEqual(len(second), 2)
        self.assertTrue(any(step.get("fetched") for step in second),
                        "the second hop fetched nothing")

    def test_a_report_that_resolves_the_conflict_is_replaced_by_the_table(self):
        tool = self.tool(report="Acme Pro costs 1200 USD per year.")
        result = self.run_tool(tool, hops=1)
        self.assertTrue(result["rejected"])
        self.assertIn("withheld", result["report"])
        self.assertIn("CONFLICTING", result["report"])

    def test_a_report_that_names_the_conflict_is_delivered(self):
        tool = self.tool(report="Sources conflict: 1200 USD on the vendor page, 1150 USD on "
                                "the reseller page.")
        result = self.run_tool(tool, hops=1)
        self.assertFalse(result["rejected"])
        self.assertEqual(result["report"], tool.report)

    def test_the_single_source_label_reaches_the_returned_output(self):
        tool = self.tool(report="Sources conflict on price; shipping is not corroborated.")
        result = self.run_tool(tool, hops=1)
        self.assertIn("single source", result["claims"])
        self.assertIn("not corroborated", result["claims"])

    def test_with_no_brain_the_table_is_the_report(self):
        class NoBrain(FixtureTool):
            async def _complete(self, *args, **kwargs):
                raise RuntimeError("no provider configured")

        tool = NoBrain({"https://docs.acme.com/p": PRICING},
                       search_results={"acme pro price": ["https://docs.acme.com/p"]})
        result = asyncio.run(tool.execute(action="multi_hop", query="acme pro price", hops=1))
        self.assertTrue(result["ok"])
        self.assertIn("single source", result["report"])
        self.assertIn("claim table is the report", result["note"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
