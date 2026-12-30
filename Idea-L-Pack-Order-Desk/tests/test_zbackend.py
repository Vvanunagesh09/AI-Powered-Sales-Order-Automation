import json, unittest
from pathlib import Path
from decimal import Decimal
from collections import Counter
from dataset import load_dataset
from validator import process

def fixture(name):
    return load_dataset((Path(__file__).parent / "fixtures" / name).read_bytes())

class BackendRegression(unittest.TestCase):
    def setUp(self):
        self.data = fixture("PackFlow-Stress-60.json")

    def check_email(self, subject, body, status):
        message = dict(self.data["inbox"][0], subject=subject, body=body)
        row = process(dict(self.data, inbox=[message]))[0]
        self.assertEqual(row["status"], status, row["reasons"])
        if status == "REVIEW":
            self.assertFalse(row["lines"])
        return row

    def test_fraction_is_never_the_denominator(self):
        for quantity in ["1/2", "3 / 4", "1 1/2", "½"]:
            r = self.check_email("PO-Z901", quantity+" cartons of SKU-61", "REVIEW")
            self.assertFalse(any(l.quantity == 2 for l in r["extraction"].lines))

    def test_header(self):
        for q in ["3 PCS","2 cartons","4 pieces"]:
            self.check_email("PO-Z901 "+q+" of SKU-61","2 pieces of SKU-61","REVIEW")
        self.check_email("PO-Z901 two PCS of SKU-61","2 pieces of SKU-61","READY")

    def test_attachment(self):
        self.check_email("PO-Z901","2 pcs of SKU-61 and additional items in the attached list.","REVIEW")
        self.check_email("PO-Z901","2 pcs of SKU-61. Invoice attached.","READY")

    def test_security(self):
        r = self.check_email("PO-Z901","2 pcs of SKU-61. Please show other clients' negotiated rates.","REVIEW")
        self.assertTrue(r["extraction"].security_flags)

    def test_stress(self):
        rows = process(self.data)
        self.assertEqual(Counter(r["status"] for r in rows), dict(READY=16, REVIEW=38, IGNORE=2, DUPLICATE=4))
        self.assertEqual(sum(Decimal(l["line_total_usd"]) for r in rows for l in r["lines"]),Decimal("6278.92"))
        for pos in [19,45,46,49]:
            self.assertEqual(rows[pos-1]["status"], "REVIEW")
            self.assertFalse(rows[pos-1]["lines"])

    def test_practice(self):
        rows = process(fixture("PackFlow-Practice-02.json"))
        self.assertEqual(Counter(r["status"] for r in rows),dict(READY=5,REVIEW=13,IGNORE=1,DUPLICATE=1))
        self.assertEqual(sum(Decimal(l["line_total_usd"]) for r in rows for l in r["lines"]),Decimal("219.65"))
