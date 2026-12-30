"""Reviewer corrections. History is only ever added to; the original email is never changed."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone

SCHEMA = """CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, reviewer TEXT, evidence TEXT,
  fingerprint TEXT, message_id TEXT, original TEXT, corrected TEXT, result TEXT)"""


def fingerprint(message):
    """A correction belongs to one exact email. A changed email needs a new correction."""
    return hashlib.sha256(json.dumps(message, sort_keys=True, default=str).encode()).hexdigest()


def _connect(db_path):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute(SCHEMA)
    return db


def text(value, name, limit, required=True):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise ValueError(f"{name} is required.")
    if len(value) > limit:
        raise ValueError(f"{name} is too long.")
    return value


def parse(form):
    """Check the shape of a correction. Business rules are checked later by the validator."""
    po = text(form.get("po_reference"), "PO reference", 40, required=False).upper()
    if po and not re.fullmatch(r"[A-Z0-9][A-Z0-9/_-]*", po):
        raise ValueError("PO reference may contain only letters, numbers, - / and _.")
    lines = form.get("lines")
    if not isinstance(lines, list) or not 1 <= len(lines) <= 100 or not all(isinstance(l, dict) for l in lines):
        raise ValueError("Enter at least one order line.")
    clean_lines = []
    for l in lines:
        quantity = text(l.get("quantity"), "Quantity", 12, required=False)
        price = text(l.get("requested_price"), "Requested price", 12, required=False)
        for value, name in ((quantity, "Quantity"), (price, "Requested price")):
            if value and not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value):
                raise ValueError(f"{name} must be a number.")
        clean_lines.append({"item_code": text(l.get("item_code"), "Item code", 40).upper(), "quantity": quantity,
                            "unit": text(l.get("unit"), "Unit", 20, required=False), "requested_price": price})
    return {"po_reference": po, "lines": clean_lines}


def save(db_path, message, original, corrected, reviewer, evidence, result):
    db = _connect(db_path)
    try:
        with db:
            db.execute("INSERT INTO corrections (created_at, reviewer, evidence, fingerprint, message_id, original, "
                       "corrected, result) VALUES (?,?,?,?,?,?,?,?)",
                       (datetime.now(timezone.utc).isoformat(timespec="seconds"), reviewer, evidence,
                        fingerprint(message), str(message.get("message_id")), json.dumps(original),
                        json.dumps(corrected), result))
    finally:
        db.close()


def load(db_path, data):
    """Latest correction per email -> {inbox position: values}, plus the full history."""
    db = _connect(db_path)
    try:
        rows = [dict(r) for r in db.execute("SELECT * FROM corrections ORDER BY id")]
    finally:
        db.close()
    latest = {r["fingerprint"]: json.loads(r["corrected"]) for r in rows}
    found = {p: latest[fingerprint(m)] for p, m in enumerate(data["inbox"], 1) if fingerprint(m) in latest}
    history = [{**r, "original": json.loads(r["original"]), "corrected": json.loads(r["corrected"])}
               for r in reversed(rows)]
    return found, history
