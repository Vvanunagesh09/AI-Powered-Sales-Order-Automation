"""Tests for the web app, corrections, checklist, Groq connection and Excel file."""
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import ai_check
import local_server as app
import explain
from dataset import load_dataset
from realistic_emails import CASES
from test_workflow import DATA, one

FIX = {"position": 7, "po_reference": "PO-A102", "reviewer": "Tester", "evidence": "Customer reply",
       "lines": [{"item_code": "PKG-101", "quantity": "100", "unit": "pcs", "requested_price": ""}]}


class Server(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.server = app.make_server(0, Path(self.folder.name))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.start_state = json.loads(self.call("/api/state")[1])
        self.call("/api/sample", {})

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.folder.cleanup()

    def call(self, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body),
                  {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw

    def process(self, ai="off"):
        return json.loads(self.call("/api/process", {"ai": ai})[1].splitlines()[-1])

    def test_auto_keyless(self):
        with mock.patch("ai_check.post") as post:
            state = self.process()["state"]
            post.assert_not_called()
            self.assertEqual(state["mode"], "off")
            self.assertEqual(state["summary"]["ready_value_usd"], "521.00")

    def test_auto_groq(self):
        replies = [dict(choices=[dict(message=dict(content=json.dumps(x)))]) for x in Groq.RAW]
        with mock.patch.dict(os.environ, GROQ_API_KEY="mock-only"), mock.patch("ai_check.post",side_effect=replies) as post:
            state = self.process()["state"]
            self.assertEqual(state["mode"], "groq")
            self.assertEqual(state["responses"],16)
            self.assertEqual(post.call_count,16)
            self.assertEqual(state["summary"]["ready_value_usd"],"521.00")
            self.assertNotIn("mock-only",json.dumps(state))
            self.assertNotIn("approved_prices",str(post.call_args.args[1]))

    def test_same_result_as_command_line_and_no_duplicate_drafts(self):
        first, second = self.process()["state"], self.process("replay")["state"]
        self.assertEqual(first["summary"]["ready_value_usd"], "521.00")
        self.assertEqual((first["registered"]["new_orders"], second["registered"]["new_orders"]), (5, 0))

    def test_starts_empty_and_new_session_keeps_saved_drafts(self):
        self.assertEqual((self.start_state["dataset"], self.start_state["messages"]), (None, []))
        self.process()
        fresh = json.loads(self.call("/api/new", {})[1])
        self.assertEqual((fresh["dataset"], fresh["messages"], fresh["saved_drafts"]), (None, [], 5))
        self.assertIn("Upload", self.process()["error"])
        self.assertEqual(self.call("/api/correct", FIX)[0], 400)
        self.assertEqual(self.call("/download/orders.xlsx")[0], 404)
        self.call("/api/sample", {})
        self.assertEqual(self.process()["state"]["registered"]["new_orders"], 0)

    def test_correction_is_checked_again_and_recorded(self):
        self.process()
        status, raw = self.call("/api/correct", FIX)
        out = json.loads(raw)
        self.assertEqual((status, out["status"], out["state"]["summary"]["ready_value_usd"]), (200, "READY", "581.00"))
        self.assertIsNone(out["state"]["history"][0]["original"]["lines"][0]["quantity"])
        self.assertIn("confirm the quantity later", out["state"]["messages"][6]["body"])
        self.assertEqual(self.process()["state"]["registered"]["new_orders"], 0)

    def test_correction_cannot_break_the_rules(self):
        self.process()
        for change in ({"evidence": ""}, {"reviewer": " "}, {"position": 14}, {"position": 1}, {"lines": []},
                       {"position": 99}, {"lines": [{"item_code": "PKG-101", "quantity": "many"}]}):
            self.assertEqual(self.call("/api/correct", {**FIX, **change})[0], 400, change)
        # Unknown customer, inactive customer and missing approved price stay on hold
        for position, item in ((4, "PKG-101"), (5, "PKG-101"), (3, "PKG-104")):
            form = {**FIX, "position": position, "po_reference": f"PO-Z{position}",
                    "lines": [{**FIX["lines"][0], "item_code": item}]}
            self.assertEqual(json.loads(self.call("/api/correct", form)[1])["status"], "REVIEW")

    def test_other_websites_are_refused(self):
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("/api/reset", {}, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.call("/../config.py")[0], 404)

    def test_bad_upload_keeps_current_data(self):
        for content in ("not json", "[]", '{"inbox": []}'):
            self.assertEqual(self.call("/api/upload", {"name": "x", "content": content})[0], 400)
        self.assertEqual(len(json.loads(self.call("/api/state")[1])["messages"]), 17)

    def test_excel_download(self):
        self.process()
        z = zipfile.ZipFile(io.BytesIO(self.call("/download/orders.xlsx")[1]))
        # All data, READY, REVIEW, IGNORE, DUPLICATE: one row per ordered item, without the heading
        rows = [z.read(f"xl/worksheets/sheet{n}.xml").count(b"<row>") - 1 for n in range(1, 6)]
        self.assertEqual(rows, [22, 8, 11, 1, 2])
        self.assertIn(b"<v>82.50</v>", z.read("xl/worksheets/sheet2.xml"))


class Checklist(unittest.TestCase):
    def test_every_review_has_a_failed_check(self):
        for body, subject, status, _ in CASES:
            states = {c["state"] for c in explain.checklist(one(body, subject))}
            self.assertEqual("fail" in states, status == "REVIEW", body)


class Groq(unittest.TestCase):
    """The Groq format is simulated here; no real key is used."""

    def run_with(self, replies):
        seen = []

        class Fake(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.headers["Authorization"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                code, output = replies.pop(0)
                self.send_response(code)
                self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": json.dumps(output)}}],
                                             "usage": {"prompt_tokens": 500, "completion_tokens": 90}}).encode())

            def log_message(self, *a):
                pass
        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            data = {**DATA, "inbox": DATA["inbox"][:2]}
            results = app.process(data)
            with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}):
                outputs = ai_check.collect(results, data, "groq", url=f"http://127.0.0.1:{server.server_port}")
            ai_check.apply(results, data, outputs)
            return results, outputs, seen
        finally:
            server.shutdown()
            server.server_close()

    RAW = [r["output"] for r in json.loads((ROOT / "ai" / "raw_ai_output.json").read_text(encoding="utf-8"))["results"]]

    def test_success_after_rate_limit(self):
        results, outputs, seen = self.run_with([(429, {}), (200, self.RAW[0]), (200, self.RAW[1])])
        self.assertEqual([r["status"] for r in results], ["READY", "READY"])
        self.assertEqual((seen[0][0], outputs[1]["tokens_in"]), ("Bearer test-key", 500))
        self.assertNotIn("alpha.example", json.dumps(seen[0][1]))       # sender and prices are not sent

    def test_wrong_key_stops_and_holds(self):
        results, _, seen = self.run_with([(401, {})])
        self.assertEqual(([r["status"] for r in results], len(seen)), (["REVIEW", "REVIEW"], 1))

    def test_wrong_answer_holds(self):
        wrong = json.loads(json.dumps(self.RAW[0]))
        wrong["lines"][0]["quantity"] = 999
        results, _, _ = self.run_with([(200, wrong), (200, self.RAW[1])])
        self.assertEqual([r["status"] for r in results], ["REVIEW", "READY"])


class Dataset(unittest.TestCase):
    def test_clear_errors(self):
        good = json.loads(json.dumps(DATA, default=float))
        for section, field, value in (("items", "pcs_per_carton", 0), ("approved_prices", "unit_price_usd", "abc"),
                                      ("customers", "status", None)):
            bad = json.loads(json.dumps(good))
            bad[section][0][field] = value
            with self.assertRaises(ValueError):
                load_dataset(json.dumps(bad).encode())


if __name__ == "__main__":
    unittest.main()

