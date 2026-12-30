"""Step 3 - write the outputs. The summary is calculated from the exported lines."""
import csv
import io
import json
import re
import zipfile
from collections import Counter
from decimal import Decimal
from html import escape

STATUSES = ["READY", "REVIEW", "IGNORE", "DUPLICATE"]
MEANING = {"READY": "All checks passed", "REVIEW": "A person must check it", "IGNORE": "Not an order",
           "DUPLICATE": "Same email received again"}


def cell(value):
    """Stop text from an email being run as a formula when the CSV is opened in Excel."""
    text = "" if value is None else str(value)
    return "'" + text if isinstance(value, str) and text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_bytes(rows, columns):
    f = io.StringIO(newline="")
    w = csv.writer(f)
    w.writerow(columns)
    w.writerows([[cell(row.get(c)) for c in columns] for row in rows])
    return f.getvalue().encode("utf-8-sig")


NUMERIC = {"position", "quantity", "quantity_pcs", "approved_price_usd", "line_total_usd"}
EXCEL_COLS = ["status", "position", "message_id", "customer_id", "customer_name", "sender", "po_reference", "item_code",
              "quantity", "unit", "quantity_pcs", "approved_price_usd", "line_total_usd", "reason", "email_subject",
              "email_text", "ai_check"]
WRAP = {"reason": 50, "email_text": 70}


def message_data(results, inbox):
    """The same shape the web page keeps, so saved runs can be exported again later."""
    return [{**{k: m.get(k) for k in ("message_id", "sender", "subject", "body")},
             "position": r["position"], "status": r["status"], "customer": r["customer"], "reasons": r["reasons"],
             "extraction": {"po_reference": r["po_reference"], "lines": [
                 {"item_code": l.item_code, "quantity": l.quantity, "unit": l.unit} for l in r["extraction"].lines]},
             "drafts": r["lines"], "ai_check": r.get("ai_check")} for r, m in zip(results, inbox)]


def excel_rows(messages):
    """One row per ordered item. A message without items still gets one row, so nothing is left out."""
    rows = []
    for m in messages:
        customer = m.get("customer") or {}
        base = {"status": m["status"], "position": m["position"], "message_id": m["message_id"],
                "customer_id": customer.get("customer_id"), "customer_name": customer.get("name"),
                "sender": m["sender"], "po_reference": m["extraction"]["po_reference"],
                "reason": "; ".join(m["reasons"]) or MEANING[m["status"]], "email_subject": m["subject"],
                "email_text": m["body"], "ai_check": m.get("ai_check") or "Not used"}
        prices = {d["item_code"]: d for d in m["drafts"]}
        for l in m["extraction"]["lines"] or [{}]:
            d = prices.get(l.get("item_code"), {})          # empty unless the order is READY
            rows.append({**base, "item_code": l.get("item_code"), "quantity": l.get("quantity"), "unit": l.get("unit"),
                         "quantity_pcs": d.get("quantity_pcs"), "approved_price_usd": d.get("approved_unit_price_usd"),
                         "line_total_usd": d.get("line_total_usd")})
    return rows


def excel_bytes(messages):
    """All data on the first sheet, then one sheet per status. Standard library only (.xlsx is a zip of XML files)."""
    rows = excel_rows(messages)
    groups = [(s, [row for row in rows if row["status"] == s], EXCEL_COLS) for s in STATUSES]
    sheets = [("All data", [row for _, group, _ in groups for row in group], EXCEL_COLS)] + groups

    def xml_cell(value, column, heading=False):
        if value is None or value == "":
            return '<c s="2"/>'
        if column in NUMERIC and not heading:
            try:
                number = Decimal(str(value))
                if number.is_finite():
                    return f'<c s="2"><v>{number:f}</v></c>'
            except ArithmeticError:
                pass
        style = 1 if heading else 3 + STATUSES.index(value) if column == "status" else 2
        text = escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(value))[:32000])
        return f'<c t="inlineStr" s="{style}"><is><t xml:space="preserve">{text}</t></is></c>'

    fills = "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{c}"/></patternFill></fill>'
                    for c in ("DCE6F1", "D5F0E2", "FCE8CB", "E3E8EE", "E4E0FA"))      # heading, then one per status
    align = '<alignment vertical="top" wrapText="1"/>'
    formats = "".join(f'<xf xfId="0" fontId="{font}" fillId="{fill}" applyFont="1" applyFill="1" applyAlignment="1">{align}</xf>'
                      for font, fill in ((1, 2), (0, 0), (1, 3), (1, 4), (1, 5), (1, 6)))

    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006"
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    n = range(1, len(sheets) + 1)
    files = {
        "[Content_Types].xml": f'<Types xmlns="{pkg}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in n) + "</Types>",
        "_rels/.rels": f'<Relationships xmlns="{pkg}/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{main}" xmlns:r="{rel}"><bookViews><workbookView/></bookViews><sheets>' + "".join(
            f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _, _) in enumerate(sheets, 1)) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{pkg}/relationships">' + "".join(
            f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in n)
            + f'<Relationship Id="rId9" Type="{rel}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'<styleSheet xmlns="{main}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="7"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>{fills}</fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="7"><xf xfId="0"/>{formats}</cellXfs></styleSheet>',
    }
    for i, (_, rows, cols) in enumerate(sheets, 1):
        widths = "".join(
            f'<col min="{j}" max="{j}" customWidth="1" width="{WRAP.get(c) or min(45, max([len(c)] + [len(str(r.get(c) or "")) for r in rows]) + 3)}"/>'
            for j, c in enumerate(cols, 1))
        body = "<row>" + "".join(xml_cell(c.replace("_", " "), c, True) for c in cols) + "</row>"
        body += "".join("<row>" + "".join(xml_cell(r.get(c), c) for c in cols) + "</row>" for r in rows)
        files[f"xl/worksheets/sheet{i}.xml"] = (
            f'<worksheet xmlns="{main}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
            f'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>{widths}</cols>'
            f'<sheetData>{body}</sheetData></worksheet>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            z.writestr(name, head + content)
    return buffer.getvalue()


LOG_COLS = ["position", "message_id", "customer_id", "customer_name", "po_reference", "status", "reason", "ai_check"]
DRAFT_COLS = ["message_id", "customer_id", "po_reference", "item_code", "original_quantity", "original_unit",
              "quantity_pcs", "approved_unit_price_usd", "line_total_usd", "source_text", "draft_status"]


def build(results):
    log, drafts = [], []
    for r in results:
        c = r["customer"] or {}
        log.append({"position": r["position"], "message_id": r["message_id"], "customer_id": c.get("customer_id"),
                    "customer_name": c.get("name"), "po_reference": r["po_reference"], "status": r["status"],
                    "reason": "; ".join(r["reasons"]) or "All checks passed",
                    "ai_check": r.get("ai_check", "NOT RUN")})
        if r["status"] == "READY":
            drafts += [{"message_id": r["message_id"], "customer_id": c["customer_id"],
                        "po_reference": r["po_reference"], **line,
                        "approved_unit_price_usd": f"{line['approved_unit_price_usd']:.2f}"
                        if line["approved_unit_price_usd"].as_tuple().exponent >= -2 else str(line["approved_unit_price_usd"]),
                        "draft_status": ("DRAFT - CORRECTED BY REVIEWER" if r["corrected"] else "DRAFT")
                        + " - AWAITING HUMAN APPROVAL"} for line in r["lines"]]
    counts = Counter(row["status"] for row in log)
    summary = {
        "messages_total": len(log),
        "messages_by_status": {s: counts[s] for s in STATUSES},
        "ready_orders": len({(d["customer_id"], d["po_reference"]) for d in drafts}),
        "ready_lines": len(drafts),
        "ready_value_usd": str(sum((d["line_total_usd"] for d in drafts), Decimal("0.00"))),
    }
    return log, drafts, summary


def table(rows, columns):
    head = "".join(f"<th>{escape(c.replace('_', ' '))}</th>" for c in columns)
    body = "".join("<tr>" + "".join(
        f'<td class="{escape(str(row[c])) if c == "status" else ""}">{escape("" if row.get(c) is None else str(row.get(c)))}</td>'
        for c in columns) + "</tr>" for row in rows)
    return f'<div class="wrap"><table><tr>{head}</tr>{body}</table></div>'


def write_all(results, out, inbox):
    log, drafts, summary = build(results)
    out.mkdir(parents=True, exist_ok=True)
    (out / "order_log.csv").write_bytes(csv_bytes(log, LOG_COLS))
    (out / "draft_orders.csv").write_bytes(csv_bytes(drafts, DRAFT_COLS))
    (out / "orders.xlsx").write_bytes(excel_bytes(message_data(results, inbox)))
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    tiles = [(s, summary["messages_by_status"][s]) for s in STATUSES] + [
        ("READY orders", summary["ready_orders"]), ("READY lines", summary["ready_lines"]),
        ("READY value", f"USD {Decimal(summary['ready_value_usd']):,.2f}")]
    tiles = "".join(f"<div><b>{v}</b><span>{k}</span></div>" for k, v in tiles)
    (out / "report.html").write_text(f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Draft sales order report</title><style>
body{{font:15px/1.45 system-ui,sans-serif;margin:32px auto;max-width:1240px;padding:0 20px;color:#1c2430;background:#fff}}
h1{{font-size:24px;margin:0}}h2{{font-size:18px;margin:32px 0 8px}}p{{color:#566070;margin:4px 0 20px}}
.tiles{{display:flex;flex-wrap:wrap;gap:12px}}.tiles div{{border:1px solid #d9dee6;border-radius:6px;padding:10px 16px}}
.tiles b{{display:block;font-size:22px}}.tiles span{{color:#566070;font-size:13px}}.wrap{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:13.5px}}th,td{{text-align:left;padding:7px 10px;border-bottom:1px solid #e3e7ed;vertical-align:top}}
th{{background:#f3f5f8}}.READY{{color:#11693a;font-weight:600}}.REVIEW{{color:#a34700;font-weight:600}}.IGNORE,.DUPLICATE{{color:#566070;font-weight:600}}
</style><h1>Draft sales order report</h1><p>{summary['messages_total']} inbox messages. Drafts only: nothing is approved, sent or written to an ERP.</p>
<div class="tiles">{tiles}</div><h2>Draft order lines (READY only)</h2>{table(drafts, DRAFT_COLS[:9])}
<h2>Message log</h2>{table(log, LOG_COLS)}</html>""", encoding="utf-8")
    return summary
