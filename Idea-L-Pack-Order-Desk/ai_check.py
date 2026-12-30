"""Optional AI second reader. The AI can only make the result stricter:
Disagreements hold orders. The web app can fall back to validated rules on outages.
It never supplies prices, customers, conversions or approvals.
"""
import json
import os
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

import config as cfg
from extractor import clean
from validator import finalise

PROMPT = (Path(__file__).parent / "ai" / "prompt.txt").read_text(encoding="utf-8")


def email_block(message):
    email = json.dumps({k: message.get(k) for k in ("subject", "body")}, ensure_ascii=False)
    return "<email>" + email.replace("<", "\\u003c") + "</email>"     # an email cannot close the tag


def post(url, payload, headers=None):
    request = urllib.request.Request(url, json.dumps(payload).encode(), {
        "Content-Type": "application/json", "User-Agent": "order-draft-prototype/1.0", **(headers or {})})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read())


MAX_WAIT = 90       # a per-minute limit clears within this time; a longer wait means the daily limit


def retry_after(error):
    """Seconds Groq asks us to wait after a 429."""
    try:
        return max(1.0, float((error.headers or {}).get("Retry-After", 20)))
    except ValueError:
        return 20.0


def ask_groq(message, model, url, fast=False):
    payload = {"model": model, "temperature": 0, "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": PROMPT},
                            {"role": "user", "content": email_block(message)}]}
    headers = {"Authorization": f"Bearer {os.environ.get('GROQ_API_KEY', '')}"}
    for attempt in range(3):
        try:
            reply = post(f"{url}/chat/completions", payload, headers)
            break
        except urllib.error.HTTPError as e:
            e.close()
            wait = retry_after(e)
            # 429 = rate limit: wait, then try again. In the web app (fast) the browser does the waiting.
            if fast or e.code != 429 or attempt == 2 or wait > MAX_WAIT:
                raise
            time.sleep(wait)
    usage = reply.get("usage", {})
    return json.loads(reply["choices"][0]["message"]["content"]), {
        "tokens_in": usage.get("prompt_tokens", 0), "tokens_out": usage.get("completion_tokens", 0)}


LIVE = {"groq": (ask_groq, "https://api.groq.com/openai/v1", cfg.GROQ_MODEL)}


def unit_class(unit):
    unit = (unit or "").lower()
    return "PCS" if unit in cfg.PIECE_UNITS else "CTN" if unit in cfg.CARTON_UNITS else unit


def number(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    return Decimal(str(value)).normalize()


def verify(ai, message, rules):
    """Return a list of differences. Empty list = AI output is valid, grounded and agrees."""
    try:
        body = " ".join(clean(message.get("body")).split())
        if ai["intent"] not in {"ORDER", "QUOTATION", "OTHER"} or not isinstance(ai["security_flag"], bool):
            return ["AI output has invalid values"]
        issues, ai_lines = [], []
        for l in ai["lines"]:
            evidence = " ".join(clean(l["evidence"]).split())
            if not evidence or evidence not in body or l["item_code"].upper() not in evidence.upper():
                issues.append(f"AI evidence for {l['item_code']} is not in the email")
            ai_lines.append((l["item_code"].upper(), str(number(l["quantity"])), unit_class(l["unit"]),
                             str(number(l["requested_unit_price_usd"]))))
        rule_lines = [(l.item_code, str(number(l.quantity)), unit_class(l.unit),
                       str(number(l.requested_price))) for l in rules.lines]
        if ai["intent"] != rules.intent:
            issues.append(f"AI intent {ai['intent']} vs rules {rules.intent}")
        if (ai["po_reference"] or None) != rules.po_reference:
            issues.append("AI and rules disagree on the PO reference")
        if sorted(ai_lines) != sorted(rule_lines):
            issues.append("AI and rules disagree on the order lines")
        if ai["security_flag"] != bool(rules.security_flags):
            issues.append("AI and rules disagree on the security flag")
        return issues
    except (KeyError, TypeError, AttributeError, ValueError, InvalidOperation) as e:
        return [f"AI output does not follow the schema ({type(e).__name__})"]


def ask_live(message, rules, mode, model=None, url=None, fast=False):
    """One call per email, so emails cannot influence each other. One retry for errors or a bad format."""
    ask, default_url, default_model = LIVE[mode]
    entry = {"output": None, "error": None, "tokens_in": 0, "tokens_out": 0, "seconds": 0.0, "fatal": False}
    for _ in range(2):
        started = time.perf_counter()
        try:
            entry["error"] = None
            entry["output"], usage = ask(message, model or default_model, url or default_url, fast=fast)
            entry["tokens_in"] += usage["tokens_in"]
            entry["tokens_out"] += usage["tokens_out"]
            if not any(i.startswith("AI output") for i in verify(entry["output"], message, rules)):
                break
        except urllib.error.HTTPError as e:
            e.close()
            entry["error"] = f"HTTP {e.code}"
            entry["fatal"] = e.code in (401, 403, 404)      # wrong key or model: no point in retrying
            if e.code == 429:
                entry["retry_after"] = retry_after(e)
                entry["fatal"] = not fast or entry["retry_after"] > MAX_WAIT
        except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
            entry["error"] = type(e).__name__
        finally:
            entry["seconds"] += time.perf_counter() - started
        if fast and entry["error"]:
            entry["output"] = None
            break
        if entry["fatal"]:
            break
    if fast and not entry["error"] and any(i.startswith("AI output") for i in verify(entry["output"], message, rules)):
        entry.update(error="Invalid Groq response",output=None)
    return entry


def collect(results, data, mode, replay_file=None, model=None, url=None, progress=None):
    """Get AI output for every message that is not a duplicate. Returns {position: entry}."""
    outputs, todo = {}, [r for r in results if r["status"] != "DUPLICATE"]
    recorded = {}
    if mode == "replay":
        for e in json.loads(Path(replay_file).read_text(encoding="utf-8"))["results"]:
            recorded[(e["message_id"], e["position"])] = e["output"]
    fatal = None
    for n, r in enumerate(todo, start=1):
        p = r["position"]
        if mode == "replay":
            output = recorded.get((r["message_id"], p))
            outputs[p] = {"output": output, "error": None if output else "no recorded output"}
        elif fatal:
            outputs[p] = {"output": None, "error": fatal}
        else:
            outputs[p] = ask_live(data["inbox"][p - 1], r["extraction"], mode, model, url)
            if outputs[p]["fatal"]:
                fatal = outputs[p]["error"]
        if progress:
            progress(n, len(todo))
    return outputs


def apply(results, data, outputs):
    """Keep validation decisions on web outages. Hold real disagreements."""
    for r in results:
        if r["status"] == "DUPLICATE":
            r["ai_check"] = "SKIPPED"
            continue
        entry = outputs.get(r["position"], {"output": None, "error": "no output"})
        r["ai_output"] = entry["output"]
        if r["corrected"]:
            r["ai_check"] = "NOT USED - CORRECTED BY REVIEWER"
            continue
        if entry.get("fallback"):
            r["ai_check"] = "Python rules (Groq fallback) - " + entry["error"]
            continue
        issues = ([f"AI extraction failed ({entry['error']})"] if entry["error"]
                  else verify(entry["output"], data["inbox"][r["position"] - 1], r["extraction"]))
        r["ai_check"] = "AGREE" if not issues else "; ".join(issues)
        if issues and r["status"] in {"READY", "IGNORE"}:
            if r["status"] == "IGNORE":
                r["reasons"] = []
            r["reasons"] += issues
            finalise(r)


def cross_check(results, data, mode, replay_file=None, model=None, url=None):
    outputs = collect(results, data, mode, replay_file, model, url)
    apply(results, data, outputs)
    return outputs


def usage(outputs, model):
    """Measured tokens and time; cost is tokens x the list price in config.py."""
    live = [e for e in outputs.values() if "seconds" in e]
    if not live:
        return None
    t_in, t_out = sum(e["tokens_in"] for e in live), sum(e["tokens_out"] for e in live)
    price = cfg.GROQ_PRICE_PER_MILLION.get(model)
    cost = f", about USD {(t_in * price[0] + t_out * price[1]) / 1e6:.4f}" if price else ""
    failed = sum(bool(e["error"]) for e in live)
    return (f"{model}, {len(live)} emails, {failed} failed, {sum(e['seconds'] for e in live):.1f} s, "
            f"{t_in} input + {t_out} output tokens{cost}")
