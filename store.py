"""Draft register (SQLite). Prevents duplicate drafts when a file is run again."""
import sqlite3
from datetime import datetime, timezone

from validator import finalise, po_key

SCHEMA = """CREATE TABLE IF NOT EXISTS draft_lines (
  customer_id TEXT, po_reference TEXT, item_code TEXT, message_id TEXT,
  quantity_pcs INTEGER, unit_price_usd TEXT, line_total_usd TEXT, created_at TEXT,
  -- po_reference is stored without the "PO-" prefix so A100 and PO-A100 cannot both be drafted
  PRIMARY KEY (customer_id, po_reference, item_code))"""


def count_orders(db_path):
    """Number of draft orders saved in earlier runs."""
    db = sqlite3.connect(db_path)
    try:
        db.execute(SCHEMA)
        return db.execute("SELECT COUNT(*) FROM (SELECT DISTINCT customer_id, po_reference FROM draft_lines)").fetchone()[0]
    finally:
        db.close()


def register(results, db_path):
    """Add new READY drafts. Returns counts of new and already registered orders."""
    created = existing = 0
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = sqlite3.connect(db_path)
    try:
        with db:                                    # one transaction: all or nothing
            db.execute(SCHEMA)
            for r in results:
                if r["status"] != "READY":
                    continue
                customer_id, po = po_key(r)
                new = sorted((l["item_code"], r["message_id"], l["quantity_pcs"],
                              str(l["approved_unit_price_usd"]), str(l["line_total_usd"])) for l in r["lines"])
                old = sorted(db.execute(
                    "SELECT item_code, message_id, quantity_pcs, unit_price_usd, line_total_usd "
                    "FROM draft_lines WHERE customer_id=? AND po_reference=?", (customer_id, po)))
                if not old:
                    db.executemany("INSERT INTO draft_lines VALUES (?,?,?,?,?,?,?,?)",
                                   [(customer_id, po, *line, now) for line in new])
                    created += 1
                elif old == new:
                    existing += 1                   # same file again: nothing to add
                else:                               # never overwrite silently
                    r["reasons"].append("A different draft for this PO already exists in the register")
                    finalise(r)
        total = db.execute("SELECT COUNT(*) FROM draft_lines").fetchone()[0]
    finally:
        db.close()
    return {"new_orders": created, "already_registered": existing, "lines_in_register": total}
