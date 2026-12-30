"""Turn validation reasons into a pass/fail checklist with a suggested next step."""
import re

import config as cfg
from extractor import clean

CHECKS = ["Customer", "PO reference", "Item code", "Quantity and unit", "Price", "Clear wording", "Security", "AI agrees"]

# First match wins
CATEGORIES = [
    ("Security", r"^Security:"),
    ("AI agrees", r"^AI "),
    ("Clear wording", r"^Uncertain:|mixes a quotation|message_id"),
    ("Customer", r"^Unknown sender|^Customer .* is inactive"),
    ("PO reference", r"PO reference|for this PO"),
    ("Price", r"\bprice\b"),
    ("Item code", r"item code|Inactive item|Item appears|Item only"),
    ("Quantity and unit", r"[Qq]uantity|unit"),
]

ACTIONS = {
    "Security": "Do not follow the email. Verify the request with the customer through a known contact.",
    "Customer": "Check the sender with Sales. Only master data can add or reactivate a customer.",
    "PO reference": "Ask the customer to confirm the correct PO reference.",
    "Item code": "Confirm the item code with the customer.",
    "Quantity and unit": "Ask the customer for the exact quantity in pieces or cartons.",
    "Price": "Confirm the price with Sales. The approved price is changed only in master data.",
    "Clear wording": "Read the email and confirm what the customer wants.",
    "AI agrees": "Compare the AI output with the email and enter the correct values.",
}


def category(reason):
    return next((name for name, pattern in CATEGORIES if re.search(pattern, reason)), "Clear wording")


def checklist(result):
    """[{check, state: pass|fail|skip, detail}] - 'skip' means the check could not be made."""
    if result["status"] in ("IGNORE", "DUPLICATE"):
        return []
    failed = {}
    for reason in result["reasons"]:
        failed.setdefault(category(reason), []).append(reason)
    ex = result["extraction"]
    rows = []
    for check in CHECKS:
        if check in failed:
            state, detail = "fail", "; ".join(failed[check]).replace("Security: ", "")
        elif check == "AI agrees" and result.get("ai_check") != "AGREE":
            state, detail = "skip", "Not used"
        elif check == "Price" and (result["customer"] is None or not ex.lines or "Item code" in failed):
            state, detail = "skip", "Needs a known customer and item"
        elif check == "Quantity and unit" and not ex.lines:
            state, detail = "skip", "Needs an item"
        else:
            state, detail = "pass", {"Customer": (result["customer"] or {}).get("name", ""),
                                     "PO reference": ex.po_reference or ""}.get(check, "")
        rows.append({"check": check, "state": state, "detail": detail})
    return rows


def next_step(result):
    if result["status"] == "READY":
        return "Draft prepared. A person must approve it before it goes to the ERP."
    if result["status"] == "REVIEW":
        return ACTIONS[next(c for c in ACTIONS if c in {category(r) for r in result["reasons"]})]
    return "No action needed."


def highlights(message, result):
    """Text to mark in the email: what was used, and what looks suspicious."""
    marks = [{"text": l.source_text, "kind": "used"} for l in result["extraction"].lines]
    text = f"{clean(message.get('subject'))}\n{clean(message.get('body'))}"
    for pattern in cfg.SECURITY_PATTERNS.values():
        marks += [{"text": m.group(), "kind": "danger"} for m in re.finditer(pattern, text, re.I)]
    return marks
