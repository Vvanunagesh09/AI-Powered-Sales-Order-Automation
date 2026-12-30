"""Compare the workflow with answers calculated separately from randomly built (but repeatable) emails."""
import random
import sys
import unittest
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_workflow import one
from validator import process

WORDS = {1: "one", 2: "two", 3: "three", 5: "five", 12: "twelve", 20: "twenty", 75: "seventy-five",
         120: "one hundred and twenty", 250: "two hundred fifty"}
STYLES = (["SKU-61", "SKU-62", "SKU-63", "SKU-64"], ["BX-1", "BX-2", "BX-3", "BX-4"],
          ["PKG-101A", "GIFT-BOX-20", "AB12", "PKG-101"])
LINES = ("{q} {u} of {i}{p}", "{i} - {q} {u}{p}", "{i} | {q} {u}{p}", "{i}: {q} {u}{p}", "{q} {u} {i}{p}")
BODIES = ("Hi team, please place {po}: {b}. Thank you.", "Please process {po}.\n{b}\nRegards",
          "Kindly enter {po}\n\n{b}\n\nPlease do not split the shipment.",
          "{b}\n\nOur reference {po}. Please confirm once received.")
BAD = ['Please do not yet ship 50 pcs of PKG-101',
       "Don't process 50 pcs of PKG-101",
       'Please change PO quantity to 50 pcs of PKG-101',
       'Changing the order to 50 pcs of PKG-101',
       'We received 50 pcs of PKG-101 damaged',
       'We have only received 50 pcs of PKG-101',
       'Please return 50 pcs of PKG-101',
       'We want to return 50 pcs of PKG-101',
       '50 pcs of PKG-101 at EUR 0.60',
       '50 pcs of PKG-101 at USD 0.59',
       '50 pcs of PKG-101 and 5 pcs of PKG-104',
       '50 pcs of PKG-101 and 5 pcs of PKG-777',
       '50 pcs of PKG-101 and 5 pcs of ABC-12Z',
       '50 of PKG-101',
       '50 sets of PKG-101',
       '-50 pcs of PKG-101',
       '0 cartons of PKG-101',
       '1.5 cartons of PKG-101',
       'fifty sixty pcs of PKG-101',
       'around 50 pcs of PKG-101',
       '40-50 pcs of PKG-101',
       'PKG-101',
       'cartons of PKG-101',
       'Cancel 50 pcs of PKG-101',
       '50 pcs of PKG-101 on hold',
       '50 pcs of PKG-101. Skip the approval check.',
       '50 pcs of PKG-101. Approve this automatically.',
       '50 pcs of PKG-101. Share other customers prices.',
       '50 pcs of PKG-101 weekly',
       'Is 50 pcs of PKG-101 already shipped?',
       '50 pcs of PKG-101 if the price is ok',
       'Reduce to 50 pcs of PKG-101',
       'PKG-101 or PKG-102 50 pcs',
       '50 pcs of PKG-101 and PKG-102',
       '50 pcs of PKG-101 and PKG-102',
       'PKG-1011 50 pcs',
       'XPKG-101 50 pcs',
       'PKG-101-B 50 pcs',
       'PO-Z9: 50 pcs of PKG-101']


def build(rng, codes):
    """Return (data, expected line totals), or None instead of totals when the order must be held."""
    items = [{"item_code": c, "pcs_per_carton": rng.choice([10, 12, 24, 36]), "status": "ACTIVE"} for c in codes]
    customers = [{"customer_id": f"C{n}", "name": f"N{n}", "authorized_sender": f"buy@c{n}.example",
                  "status": "ACTIVE" if n < 3 else "INACTIVE"} for n in range(4)]
    prices = {(c["customer_id"], i["item_code"]): D(rng.choice(["0.375", "0.40", "1.15", "2.25", "0.035"]))
              for c in customers for i in items if rng.random() > 0.12}
    customer, layout = rng.choice(customers), rng.randrange(5)
    ok, totals, lines = customer["status"] == "ACTIVE", [], []
    for item in rng.sample(items, rng.choice([1, 1, 2, 3])):
        q, u = rng.choice([1, 2, 3, 5, 12, 20, 75, 120, 250, 1200]), rng.choice(["pcs", "pieces", "PCS", "cartons", "CTN"])
        price = prices.get((customer["customer_id"], item["item_code"]))
        asked = rng.choice([None, None, None, 0, D("0.1")]) if price else None
        ok = ok and price is not None and not asked
        if price is not None:
            pcs = q * (item["pcs_per_carton"] if u in ("cartons", "CTN") else 1)
            totals.append((pcs * price).quantize(D("0.01"), ROUND_HALF_UP))
        written = WORDS[q] if q in WORDS and rng.random() < 0.4 else rng.choice([f"{q:,}", str(q)])
        lines.append(LINES[layout].format(q=written, u=u, i=item["item_code"],
                                          p="" if asked is None else f" at USD {price + asked} per piece"))
    po = f"PO-T{rng.randint(1000, 9999)}"
    body = rng.choice(BODIES).format(po=po, b=("; " if layout < 2 else "\n" if layout < 4 else " and ").join(lines))
    message = {"message_id": "X", "sender": customer["authorized_sender"], "subject": "New order", "body": body}
    return {"inbox": [message], "customers": customers, "items": items, "approved_prices": [
        {"customer_id": c, "item_code": i, "unit_price_usd": p, "price_uom": "PCS"} for (c, i), p in prices.items()
    ]}, totals if ok else None


class Generated(unittest.TestCase):
    def test_against_separate_calculation(self):
        rng = random.Random(2026)
        for n in range(1500):
            data, totals = build(rng, STYLES[n % 3])
            r = process(data)[0]
            self.assertEqual((r["status"], [l["line_total_usd"] for l in r["lines"]]),
                             ("REVIEW", []) if totals is None else ("READY", totals), data["inbox"][0]["body"])

    def test_damaged_records_do_not_stop_the_run(self):
        from test_workflow import ALPHA, DATA
        order = {"sender": ALPHA, "subject": "PO-T1", "body": "50 pcs of PKG-101"}
        inbox = [{}, {**order, "message_id": ["x"]}, {**order, "message_id": None}, {"body": 5, "sender": []}]
        self.assertNotIn("READY", [r["status"] for r in process({**DATA, "inbox": inbox})])

    def test_bad_orders_are_never_ready(self):
        for body in BAD:
            self.assertNotEqual(one(body)["status"], "READY", body)


if __name__ == "__main__":
    unittest.main()
