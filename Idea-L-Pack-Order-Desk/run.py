"""Run the workflow:  python run.py            (see README.md for options)"""
import argparse
import json
from pathlib import Path

import ai_check
import config as cfg
import report
import store
from dataset import load_dataset
from validator import process

HERE = Path(__file__).parent


def main(argv=None):
    p = argparse.ArgumentParser(description="Customer emails -> reviewed draft sales orders")
    p.add_argument("--input", type=Path, default=HERE / "data" / "ILP_Assessment_02_Synthetic_Data.json")
    p.add_argument("--out", type=Path, default=HERE / "outputs")
    p.add_argument("--reset", action="store_true", help="start with an empty draft register (testing only)")
    p.add_argument("--ai", choices=["off", "replay", "groq"], default="off", help="AI second reader")
    p.add_argument("--ai-file", type=Path, default=HERE / "ai" / "raw_ai_output.json")
    p.add_argument("--model", help="Groq model name (default: see config.py)")
    args = p.parse_args(argv)

    data = load_dataset(args.input.read_bytes())
    args.out.mkdir(parents=True, exist_ok=True)
    db = args.out / "draft_register.db"
    if args.reset:
        db.unlink(missing_ok=True)

    results = process(data)
    if args.ai != "off":
        outputs = ai_check.cross_check(results, data, args.ai, args.ai_file, args.model)
        raw = [{"message_id": r["message_id"], "position": r["position"], "check": r["ai_check"],
                "output": r.get("ai_output")} for r in results]
        (args.out / "ai_check.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        used = ai_check.usage(outputs, args.model or cfg.GROQ_MODEL)
        if used:
            print(f"AI use       {used}\n")
    registered = store.register(results, db)
    summary = report.write_all(results, args.out, data["inbox"])

    for r in results:
        print(f"{r['position']:>3}  {str(r['message_id']):<9} {r['status']:<10} {str(r['po_reference'] or '-'):<9} "
              f"{'; '.join(r['reasons']) or 'All checks passed'}")
    print("\nStatus      ", "  ".join(f"{k}={v}" for k, v in summary["messages_by_status"].items()))
    print(f"READY        {summary['ready_orders']} orders, {summary['ready_lines']} lines, USD {summary['ready_value_usd']}")
    print(f"Register     {registered['new_orders']} new drafts, {registered['already_registered']} already registered, "
          f"{registered['lines_in_register']} lines in total")
    return summary, registered


if __name__ == "__main__":
    main()
