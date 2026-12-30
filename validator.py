"""Step 2 - check an extraction against master data and decide the status.

Customer, conversion factor and price come ONLY from master data. Nothing an
email says can approve an order or change a price.
"""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from email.utils import parseaddr

import config as cfg
from extractor import Line, extract

CENT = Decimal("0.01")


def find_customer(sender, customers):
    address = parseaddr(str(sender or ""))[1].strip().lower()
    hits = [c for c in customers if address and c["authorized_sender"].strip().lower() == address]
    return hits[0] if len(hits) == 1 else None


def show_price(price):
    """At least 2 decimals, without rounding: 1.2 -> 1.20, 0.375 -> 0.375"""
    return f"{price:.2f}" if price == round(price, 2) else str(price)


def check_line(line, customer, data):
    """Return (draft values or None, list of reasons)."""
    code, reasons = line.item_code, list(line.problems)
    item = next((i for i in data["items"] if i["item_code"].upper() == code), None)
    if item is None:
        reasons.append("Unknown item code")
    elif item["status"].upper() != "ACTIVE":
        reasons.append("Inactive item")

    qty, unit = line.quantity, (line.unit or "").lower()
    qty_pcs = None
    if not line.has_quantity:
        reasons.append("Missing quantity")
    elif qty is None or qty <= 0 or qty.as_tuple().exponent < 0:
        reasons.append(f"Quantity is not a clear positive whole number ('{line.source_text}')")
    elif not unit:
        reasons.append("Missing quantity unit")
    elif unit in cfg.PIECE_UNITS:
        qty_pcs = int(qty)
    elif unit in cfg.CARTON_UNITS:
        if item:
            qty_pcs = int(qty) * int(item["pcs_per_carton"])
    else:
        reasons.append(f"Unsupported unit '{line.unit}'")

    price = None
    if customer and item:
        prices = [p for p in data["approved_prices"]
                  if p["customer_id"] == customer["customer_id"] and p["item_code"].upper() == code]
        if len(prices) != 1 or prices[0]["price_uom"].upper() != "PCS":
            reasons.append(f"Missing approved USD/PCS price for {customer['customer_id']}")
        else:
            price = Decimal(str(prices[0]["unit_price_usd"]))
            if line.requested_price is not None and line.requested_price != price:
                reasons.append(f"Requested price USD {line.requested_price} differs from approved USD {show_price(price)}")

    reasons = [f"{code}: {r}" for r in reasons]
    if reasons or qty_pcs is None or price is None:
        return None, reasons
    return {
        "item_code": code,
        "original_quantity": int(qty),
        "original_unit": line.unit,
        "quantity_pcs": qty_pcs,
        "approved_unit_price_usd": price,
        "line_total_usd": (qty_pcs * price).quantize(CENT, ROUND_HALF_UP),
        "source_text": " ".join(line.source_text.split()),
    }, []


def apply_correction(ex, c):
    """Replace the extracted values with a reviewer's values. Security flags always stay."""
    ex.po_reference = c["po_reference"] or None
    ex.lines = []
    for l in c["lines"]:
        qty = None if l["quantity"] in (None, "") else Decimal(str(l["quantity"]))
        price = None if l["requested_price"] in (None, "") else Decimal(str(l["requested_price"]))
        ex.lines.append(Line(l["item_code"].upper(), qty, l["unit"] or None, price,
                             "Corrected by reviewer", qty is not None))
    ex.intent, ex.problems = "ORDER", []


def usable_id(message):
    """A message_id must be text or a number. Anything else counts as missing and goes to REVIEW."""
    mid = message.get("message_id")
    return str(mid) if isinstance(mid, (str, int)) and str(mid).strip() else None


def process(data, corrections=None):
    """Return one result per inbox occurrence, in inbox order.

    corrections: optional {inbox position: reviewer's values}, checked by the same rules.
    """
    corrections = corrections or {}
    results, first_seen = [], {}
    id_variants = {}
    codes = [i["item_code"] for i in data["items"]]
    for m in data["inbox"]:
        variants = id_variants.setdefault(usable_id(m), [])
        if m not in variants:
            variants.append(m)

    for position, message in enumerate(data["inbox"], start=1):
        mid = usable_id(message)
        customer = find_customer(message.get("sender"), data["customers"])
        ex = extract(message, codes)
        if position in corrections:
            apply_correction(ex, corrections[position])
        r = {"position": position, "message_id": mid, "customer": customer,
             "po_reference": ex.po_reference, "status": None, "reasons": [], "lines": [], "extraction": ex,
             "corrected": position in corrections}
        results.append(r)

        # Exact repeat: identical id AND identical contents
        earlier = next((p for p, m in first_seen.items() if m == message), None)
        if mid and earlier:
            r["status"], r["reasons"] = "DUPLICATE", [f"Identical to message at inbox position {earlier}"]
            continue
        first_seen[position] = message

        reasons = r["reasons"]
        reasons += [f"Security: email {flag}" for flag in ex.security_flags]
        if ex.intent != "ORDER" and not reasons:
            r["status"] = "IGNORE"
            reasons.append("Quotation enquiry only, not an order" if ex.intent == "QUOTATION" else "Not an order")
            continue

        if not mid:
            reasons.append("Missing message_id")
        elif len(id_variants[mid]) > 1:
            reasons.append("Same message_id used with different contents")
        if customer is None:
            reasons.append("Unknown sender - not an authorised customer address")
        elif customer["status"].upper() != "ACTIVE":
            reasons.append(f"Customer {customer['customer_id']} is inactive")
        if ex.po_reference is None and not any("Conflicting PO" in p for p in ex.problems):
            reasons.append("Missing PO reference")
        reasons += ex.problems
        if not ex.lines:
            reasons.append("No item code found")
        repeated = [c for c, n in Counter(l.item_code for l in ex.lines).items() if n > 1]
        reasons += [f"{c}: Item appears more than once" for c in repeated]
        for line in ex.lines:
            draft, line_reasons = check_line(line, customer, data)
            reasons += line_reasons
            if draft:
                r["lines"].append(draft)

    # Two different emails for the same customer PO: hold both, a person decides
    open_orders = [r for r in results if r["status"] is None]
    po_count = Counter(po_key(r) for r in open_orders if po_key(r))
    for r in open_orders:
        if po_key(r) and po_count[po_key(r)] > 1:
            r["reasons"].append("Same PO reference appears in more than one message")
        finalise(r)
    return results


def po_key(r):
    return (r["customer"]["customer_id"], r["po_reference"].removeprefix("PO-")) if r["customer"] and r["po_reference"] else None


def finalise(r):
    """All or nothing: one reason is enough to hold the entire PO."""
    r["status"] = "REVIEW" if r["reasons"] else "READY"
    if r["reasons"]:
        r["lines"] = []
