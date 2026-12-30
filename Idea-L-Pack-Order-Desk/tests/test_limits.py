"""Groq limits: what the server tells the browser, and what the command line does. No real key is used."""
import json
import os
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import ai_check
from app import app, calls, SAMPLE, HERE

REPLY = json.loads((HERE / "ai/raw_ai_output.json").read_text("utf8"))["results"][0]["output"]
GOOD = {"choices": [{"message": {"content": json.dumps(REPLY)}}]}


def limit(seconds):
    return HTTPError("", 429, "", {"Retry-After": str(seconds)}, None)


class Limits(TestCase):
    def setUp(self):
        calls.clear()
        env = patch.dict(os.environ, GROQ_API_KEY="test-only")
        env.start()
        self.addCleanup(env.stop)
        self.web = app.test_client()
        self.message = json.loads(SAMPLE.read_bytes())["inbox"][0]

    def extract(self, effect):
        with patch("ai_check.post", side_effect=effect):
            return self.web.post("/api/extract", json={"message": self.message}).json

    def test_minute_limit_can_be_retried(self):
        r = self.extract([limit(7)])
        self.assertEqual((r["ok"], r["fatal"], r["retry_after"]), (False, False, 7))
        self.assertTrue(self.extract([GOOD])["ok"])

    def test_daily_limit_and_wrong_key_stop(self):
        self.assertTrue(self.extract([limit(3600)])["fatal"])
        self.assertTrue(self.extract([HTTPError("", 401, "", {}, None)])["fatal"])

    def test_one_timeout_does_not_stop_the_rest(self):
        self.assertFalse(self.extract([TimeoutError()])["fatal"])

    def test_replaced_key_asks_again(self):
        ticket = self.extract([GOOD])["ticket"]
        os.environ["GROQ_API_KEY"] = "another-key"
        r = self.web.post("/api/process", json={"source": {"sample": True}, "method": "ai", "tickets": {"1": ticket}})
        self.assertEqual((r.status_code, r.json["state"]["responses"]), (200, 0))

    def test_command_line_waits_only_for_short_limits(self):
        with patch("ai_check.post", side_effect=[limit(7), GOOD]), patch("ai_check.time.sleep") as sleep:
            ai_check.ask_groq(self.message, "m", "u")
            sleep.assert_called_once_with(7)
        with patch("ai_check.post", side_effect=limit(3600)), patch("ai_check.time.sleep") as sleep:
            self.assertRaises(HTTPError, ai_check.ask_groq, self.message, "m", "u")
            sleep.assert_not_called()
