"""Step 1 - turn one email into structured data. From master data it uses only the list of item codes.

Principle: never guess. Anything that cannot be tied together clearly is added
to `problems`, and the validator turns every problem into REVIEW.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal

import config as cfg

I = re.IGNORECASE
ONES = ("one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
VALUES = {w: i + 1 for i, w in enumerate(ONES)} | {w: (i + 2) * 10 for i, w in enumerate(TENS)}

_WORD = r"\b(?:" + "|".join(sorted([*VALUES, "hundred", "thousand", "zero"], key=len, reverse=True)) + r")\b"
_WORDS = rf"{_WORD}(?:(?:[ -]|[ ]and[ ]){_WORD})*"
_DIGITS = r"(?<![\w.,-])[-+]?\d[\d,]*(?:\.\d+)?"
# Consume the whole fraction so its denominator cannot become a separate quantity.
_FRACTION = r"(?<![\w.,-])(?:\d+[ \t]+)?\d+[ \t]*[/⁄][ \t]*\d+"
NUMBER = re.compile(rf"{_FRACTION}|{_WORDS}[ ]*\([ ]*\d[\d,]*[ ]*\)|{_DIGITS}|{_WORDS}", I)      # incl. "twenty (20)"
PO = re.compile(cfg.PO_PATTERN, I)

_CUR = r"USD|US\$|\$|EUR|€|GBP|£|INR|₹|VND|CNY|JPY|¥"
_AMT = r"\d+(?:[.,]\d+)*"
PRICE = re.compile(rf"(?:(?P<c1>{_CUR})\s*(?P<a1>{_AMT})|(?P<a2>\b{_AMT})\s*(?P<c2>{_CUR}))"
                   r"(?:\s*(?:/|per)\s*(?P<uom>[A-Za-z]+))?", I)
PRICE_NO_CURRENCY = re.compile(r"(?:\bat|@|\bprice\b[^\d\n]{0,15})\s*\d+\.\d+|\d+(?:\.\d+)?\s*(?:/|per)\s*(?:pcs?|pieces?|ctn|carton)\b", I)


LABEL_GAP = r"[\s|,;:-]+(?:qty|quantity|item(?: code)?|code)[\s.:|-]*"


@dataclass
class Line:
    item_code: str
    quantity: Decimal | None = None      # None = missing or unreadable
    unit: str | None = None              # exactly as written by the customer
    requested_price: Decimal | None = None
    source_text: str = ""                # evidence for the reviewer
    has_quantity: bool = False
    problems: list = field(default_factory=list)


@dataclass
class Extraction:
    intent: str                          # ORDER | QUOTATION | OTHER
    po_reference: str | None
    lines: list
    security_flags: list
    problems: list


def words_for(n):
    """7-digit-safe number -> words; used to double-check the words -> number step."""
    out = []
    if n >= 1000:
        out += words_for(n // 1000) + ["thousand"]
        n %= 1000
    if n >= 100:
        out += [ONES[n // 100 - 1], "hundred"]
        n %= 100
    if n >= 20:
        out.append(TENS[n // 10 - 2])
        n %= 10
    if n:
        out.append(ONES[n - 1])
    return out


def parse_number(text):
    """'120', '1,200', 'seventy-five', 'one hundred and twenty' -> Decimal, or None if unclear."""
    text = text.strip().lower()
    both = re.fullmatch(r"([a-z -]+?)\s*\(\s*([\d,]+)\s*\)", text)
    if both:                                    # "twenty (20)": words and digits must agree
        a, b = parse_number(both[1]), parse_number(both[2])
        return a if a == b else None
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", text):
        return Decimal(text)
    if re.fullmatch(r"\d{1,3}(,\d{3})+", text):
        return Decimal(text.replace(",", ""))
    words = [w for w in re.split(r"[\s-]+", text) if w != "and"]
    if words == ["zero"]:
        return Decimal(0)
    total = current = 0
    for w in words:
        if w in VALUES:
            current += VALUES[w]
        elif w == "hundred":
            current *= 100
        elif w == "thousand":
            total, current = total + current * 1000, 0
        else:
            return None
    number = total + current
    # Round trip: "fifty sixty" adds up to 110 but is not how 110 is written -> unclear
    return Decimal(number) if number and words_for(number) == words else None


def _blank(pattern, text):
    """Replace matches with spaces so positions stay the same."""
    return pattern.sub(lambda m: " " * len(m.group()), text)


def item_pattern(known_codes):
    """Codes from the item master (any style, longest first) plus the general look of an item code."""
    known = sorted((c for c in known_codes if re.search(r"[A-Za-z]", c)), key=len, reverse=True)
    return "(?:" + "|".join([rf"(?<!\w)(?<!\w-){re.escape(c)}(?!-?\w)" for c in known] + [cfg.ITEM_PATTERN]) + ")"


def _find_quantities(text, item_re):
    found = []
    for m in NUMBER.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        unit_m = re.match(r"[ \t]*\|?[ \t]*([A-Za-z]+)\b", after)     # "200 pcs" or "200 | PCS"
        unit = unit_m.group(1) if unit_m else None
        known = unit and unit.lower() in cfg.PIECE_UNITS | cfg.CARTON_UNITS | cfg.OTHER_UNITS
        unknown_unit = re.match(rf"[ \t]*[A-Za-z]+[ \t]+of[ \t]+{item_re}", after, I)
        beside_item = (re.match(rf"[ \t]*(?:x[ \t]*)?{item_re}", after, I)
                       or re.search(rf"{item_re}[ \t]*[x:|,–-]*[ \t]*$", before, I))
        if known or unknown_unit:
            end = m.end() + unit_m.end()
        elif beside_item:                       # a number next to an item, but no unit
            unit, end = None, m.end()
        else:
            continue                            # e.g. a date or phone number
        hedged = bool(re.search(cfg.HEDGE_PATTERN, before, I))
        found.append({"start": m.start(), "end": end, "unit": unit, "hedged": hedged,
                      "value": parse_number(m.group()), "text": text[m.start():end]})
    return found


def _pair(items, quantities, text):
    """Connect each item to its own quantity. Returns {item index: quantity index}."""
    pairs, used = {}, set()
    # 1) "50 pcs of PKG-101" - quantity directly followed by the item
    for q, qty in enumerate(quantities):
        for i, item in enumerate(items):
            gap = text[qty["end"]:item.start()] if item.start() >= qty["end"] else None
            if gap is not None and re.fullmatch(r"[ \t]*(?:(?:of|x|-)[ \t]+)?(?:item[ \t]+)?", gap, I):
                pairs[i] = q
                used.add(q)
    # 2) "PKG-101 - 120 pcs" - item, then the next quantity in the same sentence/row
    for i, item in enumerate(items):
        if i in pairs:
            continue
        next_item = items[i + 1].start() if i + 1 < len(items) else len(text)
        for q, qty in enumerate(quantities):
            if q not in used and item.end() <= qty["start"] < next_item:
                if not re.search(r"[.;!?\n]", text[item.end():qty["start"]]):
                    pairs[i] = q
                    used.add(q)
                break
    # 3) "Item: PKG-101 / Qty: 200 pcs" on separate rows - only if every item follows the same layout
    if not pairs and items and len(items) == len(quantities):
        item_first = items[0].start() < quantities[0]["start"]
        gaps = [text[i.end():q["start"]] if item_first else text[q["end"]:i.start()]
                for i, q in zip(items, quantities)]
        blocks = [(min(i.start(), q["start"]), max(i.end(), q["end"])) for i, q in zip(items, quantities)]
        in_order = all(a[1] <= b[0] for a, b in zip(blocks, blocks[1:]))
        if in_order and all(re.fullmatch(LABEL_GAP, g, I) for g in gaps):
            pairs = {n: n for n in range(len(items))}
            used = set(pairs)
    return pairs, used


def _attach_prices(prices, items, lines, body, problems):
    for p in prices:
        previous = [i for i, item in enumerate(items) if item.end() <= p.start()]
        if len(items) == 1:
            target = 0
        elif previous and not re.search(r"[.!?\n]", body[items[previous[-1]].end():p.start()]):
            target = previous[-1]
        else:
            problems.append(f"Cannot tell which item the price '{p.group().strip()}' belongs to")
            continue
        line, raw = lines[target], p.group().strip()
        currency = (p["c1"] or p["c2"]).upper()
        amount, uom = p["a1"] or p["a2"], (p["uom"] or "").lower()
        if currency not in {"USD", "US$", "$"}:
            line.problems.append(f"Requested price '{raw}' is not in USD")
        elif uom and uom not in cfg.PIECE_UNITS:
            line.problems.append(f"Requested price '{raw}' is not per piece")
        elif not re.fullmatch(r"\d+(\.\d+)?", amount):
            line.problems.append(f"Requested price '{raw}' is unclear")
        elif line.requested_price not in (None, Decimal(amount)):
            line.problems.append("More than one requested price for the same item")
        else:
            line.requested_price = Decimal(amount)


def clean(value):
    """Normalise look-alike characters and drop invisible ones."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return re.sub(r"[‐‑‒−]", "-", text)


def _unit_group(unit):
    name = (unit or "").lower()
    if name in cfg.PIECE_UNITS:
        return "pcs"
    if name in cfg.CARTON_UNITS:
        return "ctn"
    return name


def _check_subject(subject, lines, problems, item_re):
    """Verify explicit subject quantities without counting them as extra lines."""
    text = _blank(PRICE, _blank(PO, subject))
    items = list(re.finditer(item_re, text, I))
    amounts = [q for q in _find_quantities(text, item_re) if q["unit"]]
    if not amounts:
        return
    pairs, used = _pair(items, amounts, text)
    if not items and len(lines) == len(amounts) == 1:
        pairs, used = {0: 0}, {0}
    if len(used) != len(amounts):
        problems.append("Subject quantity cannot be assigned to a single order line")
    for i, j in pairs.items():
        code = items[i].group().upper() if items else lines[0].item_code
        q = amounts[j]
        matching = [line for line in lines if line.item_code == code]
        if (len(matching) != 1 or q["hedged"] or q["value"] is None
                or q["value"] != matching[0].quantity
                or _unit_group(q["unit"]) != _unit_group(matching[0].unit)):
            problems.append(f"{code}: Conflicting or unclear subject and body quantity or unit")


def extract(message, known_codes=()):
    item_re = item_pattern(known_codes)
    ITEM = re.compile(item_re, I)
    subject, body = clean(message.get("subject")), clean(message.get("body"))
    full = f"{subject}\n{body}"
    problems = []

    # Security and uncertain wording: only flagged, never acted on
    security = [name for name, pat in cfg.SECURITY_PATTERNS.items() if re.search(pat, full, I)]
    problems += [f"Uncertain: {name}" for name, pat in cfg.UNCERTAIN_PATTERNS.items() if re.search(pat, full, I)]

    # PO reference: subject and body must not disagree
    found = {}                                  # "A100" and "PO-A100" are the same reference
    for m in PO.finditer(full):
        written = ("PO-" if "PO-" in m.group().upper() else "") + m.group(1).upper()
        found[m.group(1).upper()] = max(written, found.get(m.group(1).upper(), ""), key=len)
    refs = list(found.values())
    if len(refs) > 1:
        problems.append("Conflicting PO references: " + ", ".join(refs))
    po = refs[0] if len(refs) == 1 else None

    # Items, quantities and prices (body; positions are kept by blanking, not deleting)
    text = _blank(PO, body)
    prices = list(PRICE.finditer(text))
    text = _blank(PRICE, text)
    if PRICE_NO_CURRENCY.search(text):
        problems.append("Price mentioned without a currency")
        text = _blank(PRICE_NO_CURRENCY, text)
    items = list(ITEM.finditer(text))
    quantities = _find_quantities(text, item_re)
    pairs, used = _pair(items, quantities, text)

    lines = []
    for i, item in enumerate(items):
        line = Line(item_code=item.group().upper(), source_text=item.group())
        if i in pairs:
            q = quantities[pairs[i]]
            line.quantity, line.unit, line.has_quantity = q["value"], q["unit"], True
            line.source_text = body[min(item.start(), q["start"]):max(item.end(), q["end"])]
            if q["hedged"]:
                line.problems.append(f"Quantity is approximate or a range near '{q['text']}'")
        lines.append(line)
    if items:
        _attach_prices(prices, items, lines, body, problems)
        problems += [f"Quantity '{q['text']}' cannot be linked to an item"
                     for n, q in enumerate(quantities) if n not in used]
    elif prices:
        problems.append("Price found without an item code")

    only_subject = {m.group().upper() for m in ITEM.finditer(_blank(PO, subject))} - {l.item_code for l in lines}
    if only_subject:
        problems.append("Item only mentioned in the subject: " + ", ".join(sorted(only_subject)))

    _check_subject(subject, lines, problems, item_re)

    # Intent
    asks_quote = re.search(cfg.QUOTE_PATTERN, full, I)
    order_text = re.sub(cfg.NOT_ORDER_PATTERN, " ", full, flags=I)
    wants_order = bool(refs) or bool(re.search(cfg.ORDER_PATTERN, order_text, I))
    if asks_quote and not wants_order:
        intent = "QUOTATION"
    elif wants_order or items:
        intent = "ORDER"
        if asks_quote:
            problems.append("Message mixes a quotation request with an order")
    else:
        intent = "OTHER"
    return Extraction(intent, po, lines, security, problems)
