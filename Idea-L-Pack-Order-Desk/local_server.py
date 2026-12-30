"""Local web app:  python app.py   then open http://127.0.0.1:8000

Only this computer can open it. It uses the same modules as run.py, so both give the same results.
"""
import argparse
import os
import getpass
import json
import threading
import webbrowser
from collections import Counter, defaultdict
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ai_check
import explain
import report
import review
import store
from dataset import load_dataset
from validator import process

HERE = Path(__file__).parent
SAMPLE = HERE / "data" / "ILP_Assessment_02_Synthetic_Data.json"
RECORDED = HERE / "ai" / "raw_ai_output.json"
MAX_UPLOAD = 5 * 1024 * 1024
STATIC = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


def values(ex):
    return {"po_reference": ex.po_reference, "lines": [
        {"item_code": l.item_code, "quantity": None if l.quantity is None else str(l.quantity),
         "unit": l.unit, "requested_price": None if l.requested_price is None else str(l.requested_price)}
        for l in ex.lines]}


def describe(message, r):
    """Everything the page needs to explain one message."""
    return {"position": r["position"], "status": r["status"], "reasons": r["reasons"],
            "customer": r["customer"], "extraction": values(r["extraction"]), "intent": r["extraction"].intent,
            "drafts": r["lines"], "ai_output": r.get("ai_output"), "ai_check": r.get("ai_check"),
            "checks": explain.checklist(r), "next_step": explain.next_step(r),
            "highlights": explain.highlights(message, r), "corrected": r["corrected"],
            "locked": bool(r["extraction"].security_flags)}


class Workspace:
    """The dataset that is open now. One user, one dataset at a time. Starts empty."""

    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        self.db = folder / "app_register.db"
        self.lock = threading.RLock()
        self.sample_inbox = load_dataset(SAMPLE.read_bytes())["inbox"]
        self.close()

    def close(self):
        """Back to the empty upload screen. Saved drafts and corrections stay on disk."""
        self.data, self.name, self.is_sample = None, None, False
        self.results, self.ai_mode, self.ai_outputs, self.registered = None, "off", {}, None

    def need_data(self):
        if self.data is None:
            raise ValueError("Upload a JSON file first.")

    def open(self, raw, name):
        data = load_dataset(raw)                            # raises ValueError with a clear message
        self.data, self.name = data, name
        self.is_sample = data["inbox"] == self.sample_inbox
        self.results, self.ai_mode, self.ai_outputs, self.registered = None, "off", {}, None

    def run(self, ai_mode="auto", progress=None):
        if ai_mode == "auto":
            ai_mode = "groq" if os.getenv("GROQ_API_KEY","").strip() else "off"
        self.need_data()
        if ai_mode == "replay" and not self.is_sample:
            raise ValueError("The recorded AI output belongs to the supplied data only.")
        if ai_mode not in ("off", "replay", "groq"):
            raise ValueError("Unknown AI option.")
        outputs = {}
        if ai_mode != "off":
            outputs = ai_check.collect(process(self.data), self.data, ai_mode, RECORDED, progress=progress)
        self.ai_mode, self.ai_outputs = ai_mode, outputs
        self.refresh()

    def refresh(self):
        """Validate again with the latest corrections. AI answers are reused, not requested again."""
        corrections, _ = review.load(self.db, self.data)
        results = process(self.data, corrections)
        if self.ai_mode != "off":
            ai_check.apply(results, self.data, self.ai_outputs)
        self.registered = store.register(results, self.db)
        self.results = results

    def correct(self, form):
        position = form.get("position")
        if self.results is None or type(position) is not int or not 1 <= position <= len(self.results):
            raise ValueError("Process the orders first.")
        r = self.results[position - 1]
        if r["status"] != "REVIEW":
            raise ValueError("Only messages in REVIEW can be corrected.")
        if r["extraction"].security_flags:
            raise ValueError("Security-flagged emails cannot be released here. Ask the customer for a clean order.")
        reviewer = review.text(form.get("reviewer"), "Your name", 80)
        evidence = review.text(form.get("evidence"), "Evidence", 500)
        corrected = review.parse(form)
        message = self.data["inbox"][position - 1]
        trial = process(self.data, {**review.load(self.db, self.data)[0], position: corrected})[position - 1]
        outcome = trial["status"] + (": " + "; ".join(trial["reasons"]) if trial["reasons"] else "")
        review.save(self.db, message, values(r["extraction"]), corrected, reviewer, evidence, outcome)
        self.refresh()
        return self.results[position - 1]["status"]

    def state(self):
        if self.data is None:
            return {"dataset": None, "processed": False, "messages": [],
                    "saved_drafts": store.count_orders(self.db)}
        inbox = [{k: str(m.get(k) or "") for k in ("message_id", "sender", "subject", "body")} | {"position": p}
                 for p, m in enumerate(self.data["inbox"], 1)]
        out = {"groq_enabled": bool(os.getenv("GROQ_API_KEY", "").strip()),
               "mode": self.ai_mode,
               "responses": sum(e.get("output") is not None for e in self.ai_outputs.values()),
               "failures": sum(bool(e.get("error")) for e in self.ai_outputs.values()),
               "dataset": self.name, "is_sample": self.is_sample, "messages": inbox, "processed": False,
               "customers": self.data["customers"], "items": [i["item_code"] for i in self.data["items"]],
               "history": review.load(self.db, self.data)[1]}
        if self.results is None:
            return out
        for m, message, r in zip(inbox, self.data["inbox"], self.results):
            m.update(describe(message, r))
        _, drafts, summary = report.build(self.results)
        by_customer = defaultdict(Decimal)
        names = {c["customer_id"]: c["name"] for c in self.data["customers"]}
        for d in drafts:
            by_customer[names[d["customer_id"]]] += d["line_total_usd"]
        problems = Counter(c for r in self.results if r["status"] == "REVIEW"
                           for c in {explain.category(x) for x in r["reasons"]})
        out.update(processed=True, summary=summary, registered=self.registered,
                   by_customer=sorted(by_customer.items(), key=lambda x: -x[1]), problems=problems.most_common())
        return out

    def download(self, name):
        log, drafts, summary = report.build(self.results)
        return {"draft_orders.csv": lambda: report.csv_bytes(drafts, report.DRAFT_COLS),
                "order_log.csv": lambda: report.csv_bytes(log, report.LOG_COLS),
                "orders.xlsx": lambda: report.excel_bytes(report.message_data(self.results, self.data["inbox"]))}[name]()


class Handler(BaseHTTPRequestHandler):
    space = None

    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith(("text", "application/json")) else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        """Refuse requests that other websites try to send to this app."""
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts})

    def do_GET(self):
        if not self.local():
            return self.reply(403, {"error": "Not allowed"})
        if self.path == "/favicon.ico":
            return self.reply(204, b"")
        if self.path in STATIC:
            name, kind = STATIC[self.path]
            return self.reply(200, (HERE / "web" / name).read_bytes(), kind)
        with self.space.lock:
            if self.path == "/api/state":
                return self.reply(200, self.space.state())
            name = self.path.removeprefix("/download/")
            if self.path.startswith("/download/") and self.space.results is not None and name in (
                    "draft_orders.csv", "order_log.csv", "orders.xlsx"):
                return self.reply(200, self.space.download(name), "application/octet-stream",
                                  {"Content-Disposition": f'attachment; filename="{name}"'})
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        if not self.local() or self.headers.get("Content-Type") != "application/json":
            return self.reply(403, {"error": "Not allowed"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= MAX_UPLOAD:
                return self.reply(413, {"error": "The file is larger than 5 MB."})
            form = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(form, dict):
                raise ValueError("Invalid request.")
            with self.space.lock:
                self.route(form)
        except ValueError as e:
            self.reply(400, {"error": str(e)})

    def route(self, form):
        space = self.space
        if self.path == "/api/upload":
            space.open(str(form.get("content") or "").encode(), str(form.get("name") or "upload.json")[:120])
            self.reply(200, space.state())
        elif self.path == "/api/new":
            space.close()
            self.reply(200, space.state())
        elif self.path == "/api/sample":
            space.open(SAMPLE.read_bytes(), SAMPLE.name)
            self.reply(200, space.state())
        elif self.path == "/api/process":
            self.stream("auto" if form.get("ai") != "replay" else "replay")
        elif self.path == "/api/correct":
            status = space.correct(form)
            self.reply(200, {"status": status, "state": space.state()})
        elif self.path == "/api/reset":
            space.db.unlink(missing_ok=True)
            space.results = None
            self.reply(200, space.state())
        else:
            self.reply(404, {"error": "Not found"})

    def stream(self, ai_mode):
        """One JSON object per line, so the page shows the real progress of the AI calls."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def send(obj):
            self.wfile.write(json.dumps(obj, default=str).encode() + b"\n")
            self.wfile.flush()
        try:
            self.space.run(ai_mode, lambda done, total: send({"done": done, "total": total}))
            send({"state": self.space.state()})
        except ValueError as e:
            send({"error": str(e)})


def make_server(port=8000, folder=HERE / "outputs"):
    handler = type("BoundHandler", (Handler,), {"space": Workspace(folder)})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Order desk web app (local only)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--groq", action="store_true", help="Prompt privately for a Groq API key if needed")
    args = p.parse_args()
    if args.groq and not os.getenv("GROQ_API_KEY", "").strip():
        import sys
        if not sys.stdin.isatty():
            p.error("Run --groq from an interactive terminal.")
        secret = getpass.getpass("Groq API key (hidden, session only): ").strip()
        if not secret or not secret.isascii() or not secret.isprintable() or " " in secret:
            p.error("Enter a valid key, or start without --groq for local rules.")
        os.environ["GROQ_API_KEY"] = secret
        del secret
    server = make_server(args.port)
    address = f"http://127.0.0.1:{args.port}"
    print(f"Order desk is running at {address}   (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
