"""The business team: margins, break-even, cash flow, invoices and a ledger match.

Every amount is a decimal string parsed strictly, every result is formatted back to
a decimal string, and nothing assumes a currency, a tax rate or an exchange rate.
An invoice that does not add up is blocked rather than corrected, and a ledger that
does not reconcile says exactly where.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.agents.contract import AgentResult, ContractError, SubAgentManifest
from core.agents.teams._common import (
    make_operation_resolver,
    money_str,
    parse_decimal,
    parse_iso_date,
    ratio_str,
    read_capped_utf8,
    read_table,
)

CENT = Decimal("0.01")
#: Anchored with \A and \Z, as marketing's is: with ^ and $, re.match accepts
#: "USD\n", because $ also matches before a trailing newline.
CURRENCY = re.compile(r"\A[A-Z]{3}\Z")

MANIFEST = SubAgentManifest(
    name="business",
    team="business",
    version="1.0.0",
    description="margins, break-even, cash flow, invoice checks and ledger reconciliation",
    capabilities=("margin_calc", "break_even", "cashflow_summary", "invoice_check",
                  "ledger_reconcile"),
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
            "currency": {"type": "string"},
            "revenue": {"type": "string"},
            "cogs": {"type": "string"},
            "opex": {"type": "string"},
            "tax_rate": {"type": "string"},
            "units": {"type": "integer"},
            "fixed_costs": {"type": "string"},
            "unit_price": {"type": "string"},
            "unit_variable_cost": {"type": "string"},
            "starting_cash": {"type": "string"},
            "periods": {"type": "integer"},
            "entries": {"type": "array", "items": {"type": "object"}},
            "source_path": {"type": "string"},
            "invoice_id": {"type": "string"},
            "issue_date": {"type": "string"},
            "due_date": {"type": "string"},
            "line_items": {"type": "array", "items": {"type": "object"}},
            "declared_subtotal": {"type": "string"},
            "declared_tax": {"type": "string"},
            "declared_total": {"type": "string"},
            "left_entries": {"type": "array", "items": {"type": "object"}},
            "right_entries": {"type": "array", "items": {"type": "object"}},
            "left_path": {"type": "string"},
            "right_path": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string"},
            "currency": {"type": "string"},
            "gross_profit": {"type": "string"},
            "gross_margin_ratio": {"type": "string"},
            "operating_profit": {"type": "string"},
            "operating_margin_ratio": {"type": "string"},
            "tax_amount": {"type": "string"},
            "net_profit": {"type": "string"},
            "unit_contribution": {"type": "string"},
            "contribution_margin": {"type": "string"},
            "break_even_units": {"type": "integer"},
            "break_even_revenue": {"type": "string"},
            "total_inflows": {"type": "string"},
            "total_outflows": {"type": "string"},
            "net_change": {"type": "string"},
            "ending_cash": {"type": "string"},
            # A positive cash flow has no burn and no runway, so these two are
            # the only fields in this schema that may be null: validate_payload
            # and the handoff's _types_agree both read a type list natively.
            "burn_per_period": {"type": ["string", "null"]},
            "runway_periods": {"type": ["string", "null"]},
            "discrepancies": {"type": "array", "items": {"type": "string"}},
            "matched": {"type": "array", "items": {"type": "string"}},
            "mismatched": {"type": "array", "items": {"type": "object"}},
            "only_left": {"type": "array", "items": {"type": "string"}},
            "only_right": {"type": "array", "items": {"type": "string"}},
            "left_total": {"type": "string"},
            "right_total": {"type": "string"},
            "difference": {"type": "string"},
            "computed_total": {"type": "string"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

OPERATION_CAPABILITIES: Dict[str, str] = {
    "margin_calc": "margin_calc",
    "break_even": "break_even",
    "cashflow_summary": "cashflow_summary",
    "invoice_check": "invoice_check",
    "ledger_reconcile": "ledger_reconcile",
}

resolve_business_capability = make_operation_resolver(OPERATION_CAPABILITIES,
                                                      field_label="action")


def _currency(value: Any) -> str:
    if not isinstance(value, str) or not CURRENCY.match(value):
        raise ContractError(f"currency has to be three uppercase letters, not {value!r}")
    return value


def _entries(inputs: Mapping[str, Any], entries_key: str, path_key: str,
             context: Any) -> Tuple[List[Dict[str, Any]], bool]:
    if inputs.get(entries_key) is not None:
        entries = inputs[entries_key]
        if not isinstance(entries, list):
            raise ContractError(f"{entries_key} has to be a list")
        for index, entry in enumerate(entries):
            # dict(entry) on a string is a TypeError from inside the loop, which
            # surfaced as "unavailable" - a dependency problem - instead of the
            # refusal it is.
            if not isinstance(entry, Mapping):
                raise ContractError(f"{entries_key}[{index}] is not an object")
        return [dict(entry) for entry in entries], False
    path = str(inputs.get(path_key) or "")
    if not path:
        raise ContractError(f"this action needs {entries_key} or {path_key}")
    text, truncated = read_capped_utf8(context.path(path, root="business"))
    if truncated:
        raise ContractError(f"{path} exceeds the read cap; refusing to compute partial "
                            "financial figures")
    # The same reader office uses: a duplicate header and a row with extra fields
    # are refused here too, instead of the last duplicate column silently winning.
    _headers, rows = read_table(text, path)
    return rows, True


def _margin(inputs: Mapping[str, Any]) -> Dict[str, Any]:
    currency = _currency(inputs.get("currency"))
    revenue = parse_decimal(inputs.get("revenue"), "revenue", allow_zero=False)
    cogs = parse_decimal(inputs.get("cogs"), "cogs")
    opex = parse_decimal(inputs.get("opex", "0"), "opex")
    tax_rate = parse_decimal(inputs.get("tax_rate", "0"), "tax_rate")
    if tax_rate > 1:
        raise ContractError(f"tax_rate is a ratio between 0 and 1, not {tax_rate}")
    units = inputs.get("units")
    if units is not None:
        if isinstance(units, bool) or not isinstance(units, int) or units <= 0:
            raise ContractError(f"units has to be a positive integer, not {units!r}")
    gross = revenue - cogs
    operating = gross - opex
    # A loss carries no tax credit here: this plugin models an operating period,
    # not a tax return, and a negative tax would raise net_profit above the loss
    # the period actually made. No test or spec asked for a credit.
    tax = ((operating * tax_rate) if operating > 0 else Decimal("0")).quantize(
        CENT, rounding=ROUND_HALF_UP)
    net = operating - tax
    output = {"action": "margin_calc", "currency": currency,
              "gross_profit": money_str(gross),
              "gross_margin_ratio": ratio_str(gross / revenue),
              "operating_profit": money_str(operating),
              "operating_margin_ratio": ratio_str(operating / revenue),
              "tax_amount": money_str(tax), "net_profit": money_str(net)}
    if units:
        output["unit_contribution"] = money_str(operating / Decimal(units))
    return output


def _break_even(inputs: Mapping[str, Any]) -> Dict[str, Any]:
    currency = _currency(inputs.get("currency"))
    fixed = parse_decimal(inputs.get("fixed_costs"), "fixed_costs")
    price = parse_decimal(inputs.get("unit_price"), "unit_price", allow_zero=False)
    variable = parse_decimal(inputs.get("unit_variable_cost"), "unit_variable_cost")
    contribution = price - variable
    if contribution <= 0:
        raise ContractError(
            f"unit_price {price} does not exceed unit_variable_cost {variable}, so no number "
            "of units breaks even")
    # Decimal, not math.ceil: a float division loses the units past 2**53, and the
    # answer is a number of units somebody buys.
    units = int((fixed / contribution).to_integral_value(rounding=ROUND_CEILING))
    return {"action": "break_even", "currency": currency,
            "contribution_margin": money_str(contribution),
            "break_even_units": units,
            "break_even_revenue": money_str(price * units)}


def _cashflow(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    currency = _currency(inputs.get("currency"))
    starting = parse_decimal(inputs.get("starting_cash"), "starting_cash",
                             allow_negative=True)
    periods = inputs.get("periods")
    if isinstance(periods, bool) or not isinstance(periods, int) or periods <= 0:
        raise ContractError(f"periods has to be a positive integer, not {periods!r}")
    entries, from_file = _entries(inputs, "entries", "source_path", context)
    inflows = Decimal("0")
    outflows = Decimal("0")
    for index, entry in enumerate(entries):
        amount = parse_decimal(entry.get("amount"), f"entries[{index}].amount",
                               allow_negative=True)
        if amount >= 0:
            inflows += amount
        else:
            outflows += -amount
    net = inflows - outflows
    ending = starting + net
    burn = None
    runway = None
    if net < 0:
        raw_burn = -net / Decimal(periods)
        burn = raw_burn.quantize(CENT, rounding=ROUND_HALF_UP)
        if ending < 0:
            runway = "0"
        elif burn > 0:
            runway = str(int(ending / burn))
        elif raw_burn > 0:
            # A net change that rounds to "0.00" is still a burn. Dividing by the
            # rounded figure would leave the runway unset, which reads as though
            # the cash flow were positive.
            runway = str(int(ending / raw_burn))
    output = {"action": "cashflow_summary", "currency": currency,
              "total_inflows": money_str(inflows), "total_outflows": money_str(outflows),
              "net_change": money_str(net), "ending_cash": money_str(ending),
              "burn_per_period": money_str(burn) if burn is not None else None,
              "runway_periods": runway}
    if from_file:
        output["untrusted"] = True
    return output


def _invoice(inputs: Mapping[str, Any]) -> Dict[str, Any]:
    invoice_id = str(inputs.get("invoice_id") or "").strip()
    if not invoice_id:
        raise ContractError("invoice_check needs an invoice_id")
    currency = _currency(inputs.get("currency"))
    issued = parse_iso_date(inputs.get("issue_date"), "issue_date")
    due = parse_iso_date(inputs.get("due_date"), "due_date")
    if due < issued:
        raise ContractError(f"due_date {due} is before issue_date {issued}")
    items = inputs.get("line_items")
    if not isinstance(items, list) or not items:
        raise ContractError("invoice_check needs at least one line item")
    discrepancies: List[str] = []
    subtotal = Decimal("0")
    tax_total = Decimal("0")
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ContractError(f"line item {index} is not an object")
        description = str(item.get("description") or "").strip()
        if not description:
            raise ContractError(f"line item {index} has no description")
        quantity = parse_decimal(item.get("quantity"), f"line_items[{index}].quantity",
                                 allow_zero=False)
        price = parse_decimal(item.get("unit_price"), f"line_items[{index}].unit_price")
        rate = parse_decimal(item.get("tax_rate", "0"), f"line_items[{index}].tax_rate")
        if rate > 1:
            raise ContractError(f"line_items[{index}].tax_rate is a ratio between 0 and 1")
        line = (quantity * price).quantize(CENT, rounding=ROUND_HALF_UP)
        subtotal += line
        tax_total += (line * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    total = subtotal + tax_total
    declared_subtotal = parse_decimal(inputs.get("declared_subtotal"), "declared_subtotal")
    declared_tax = parse_decimal(inputs.get("declared_tax"), "declared_tax")
    declared_total = parse_decimal(inputs.get("declared_total"), "declared_total")
    for label, declared, computed in (("subtotal", declared_subtotal, subtotal),
                                      ("tax", declared_tax, tax_total),
                                      ("total", declared_total, total)):
        if declared != computed:
            discrepancies.append(f"{label}: declared {money_str(declared)}, computed "
                                 f"{money_str(computed)}")
    output = {"action": "invoice_check", "currency": currency,
              "computed_total": money_str(total), "discrepancies": discrepancies}
    return output


def _ledger_date(value: Any, label: str) -> Optional[str]:
    """A calendar date as ISO, or None when the row carries none.

    Compared as a date, not as text: "2026-01-01" and "2026-1-1" are the same day,
    and a row with no date is not equal to another row with no date - two undated
    entries say nothing about when either happened, so they cannot be a match.
    """
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    # One guard, not two: the parse and the calendar check are the same refusal.
    # A shape that does not split into three numbers fails the unpacking, and a
    # number that is not a day fails date(); both are this one except clause.
    try:
        year, month, day = (int(part) for part in text.split("-"))
        return date(year, month, day).isoformat()
    except (ValueError, IndexError) as exc:
        raise ContractError(f"{label}.date is {value!r}, which is not a date: {exc}") from exc


def _ledger(context: Any, inputs: Mapping[str, Any]) -> Dict[str, Any]:
    currency = _currency(inputs.get("currency"))
    left, left_from_file = _entries(inputs, "left_entries", "left_path", context)
    right, right_from_file = _entries(inputs, "right_entries", "right_path", context)

    def index(side: List[Dict[str, Any]], label: str) -> Dict[str, Dict[str, Any]]:
        found: Dict[str, Dict[str, Any]] = {}
        for position, entry in enumerate(side):
            ref = str(entry.get("ref") or "").strip()
            if not ref:
                raise ContractError(f"{label} entry {position} has no ref")
            if ref in found:
                raise ContractError(f"{label} holds the ref {ref!r} twice")
            # An explicit empty currency is not "use the default": a row that says
            # its currency is "" is a row that does not say what it is.
            row_currency = (str(entry.get("currency") or "").strip().upper()
                            if "currency" in entry else currency)
            # One guard for both: a row in another currency and a row that says its
            # currency is "" are the same refusal, and two checks for it would let a
            # mutation on either one survive.
            if not row_currency or row_currency != currency:
                raise ContractError(
                    f"{label} entry {ref!r} is in {row_currency or 'no currency'} and the "
                    f"reconciliation is in {currency}; this plugin converts nothing")
            amount = parse_decimal(entry.get("amount"), f"{label}[{ref}].amount",
                                   allow_negative=True)
            found[ref] = {"amount": amount,
                          "date": _ledger_date(entry.get("date"), f"{label}[{ref}]")}
        return found

    left_index = index(left, "left")
    right_index = index(right, "right")
    matched: List[str] = []
    mismatched: List[Dict[str, Any]] = []
    for ref in sorted(set(left_index) & set(right_index)):
        # Both dates have to be there and be the same day. Two undated rows match
        # on nothing, so they are a mismatch with the date as the reason.
        same_date = (left_index[ref]["date"] is not None
                     and left_index[ref]["date"] == right_index[ref]["date"])
        if left_index[ref]["amount"] == right_index[ref]["amount"] and same_date:
            matched.append(ref)
        else:
            reasons = []
            if left_index[ref]["amount"] != right_index[ref]["amount"]:
                reasons.append("amount")
            if not same_date:
                reasons.append("date")
            mismatched.append({
                "ref": ref,
                "left": money_str(left_index[ref]["amount"]),
                "right": money_str(right_index[ref]["amount"]),
                "left_date": left_index[ref]["date"] or "",
                "right_date": right_index[ref]["date"] or "",
                # A date-only mismatch used to look like a match with two equal
                # amounts and no explanation of why it was listed at all.
                "reason": ",".join(reasons)})
    only_left = sorted(set(left_index) - set(right_index))
    only_right = sorted(set(right_index) - set(left_index))
    left_total = sum((row["amount"] for row in left_index.values()), Decimal("0"))
    right_total = sum((row["amount"] for row in right_index.values()), Decimal("0"))
    output = {"action": "ledger_reconcile", "currency": currency, "matched": matched,
              "mismatched": mismatched, "only_left": only_left, "only_right": only_right,
              "left_total": money_str(left_total), "right_total": money_str(right_total),
              "difference": money_str(left_total - right_total)}
    if left_from_file or right_from_file:
        output["untrusted"] = True
    return output


class BusinessAgent:
    manifest = MANIFEST

    def run(self, context: Any, inputs: Dict[str, Any]) -> AgentResult:
        action = str(inputs.get("action") or "")
        try:
            resolve_business_capability(
                action, requested=getattr(context, "capability", "") or None,
                allowed=context.manifest.capabilities)
            if action == "margin_calc":
                output = _margin(inputs)
            elif action == "break_even":
                output = _break_even(inputs)
            elif action == "cashflow_summary":
                output = _cashflow(context, inputs)
            elif action == "invoice_check":
                output = _invoice(inputs)
            else:
                output = _ledger(context, inputs)
        except ContractError as exc:
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="failed", output={"action": action}, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a missing root is a result
            return AgentResult(ok=False, agent=MANIFEST.name, team=MANIFEST.team,
                               status="unavailable", output={"action": action},
                               error=f"{type(exc).__name__}: {exc}")
        output.setdefault("action", action)
        blocked = bool(output.get("discrepancies")) or bool(output.get("mismatched")) or bool(
            output.get("only_left")) or bool(output.get("only_right"))
        return AgentResult(ok=not blocked, agent=MANIFEST.name, team=MANIFEST.team,
                           status="blocked" if blocked else "completed", output=output,
                           untrusted=bool(output.pop("untrusted", False)))
