"""Read an input file and explain clearly what is wrong if it cannot be used."""
import json
from decimal import Decimal, InvalidOperation

REQUIRED = {
    "inbox": ("message_id", "sender", "subject", "body"),
    "customers": ("customer_id", "name", "authorized_sender", "status"),
    "items": ("item_code", "pcs_per_carton", "status"),
    "approved_prices": ("customer_id", "item_code", "unit_price_usd", "price_uom"),
}


def _no_constant(name):
    raise ValueError(f"{name} is not allowed")


def load_dataset(raw):
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_float=Decimal, parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise ValueError("The file is not valid JSON.") from e
    if not isinstance(data, dict):
        raise ValueError("The JSON must contain inbox, customers, items and approved_prices.")
    for section, fields in REQUIRED.items():
        rows = data.get(section)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError(f"'{section}' is missing or is not a list of records.")
        if section == "inbox":
            continue                                    # incomplete emails go to REVIEW, not to an error
        for n, row in enumerate(rows, 1):
            missing = [f for f in fields if row.get(f) in (None, "")]
            if missing:
                raise ValueError(f"'{section}' record {n} has no {', '.join(missing)}.")
            for f in ("customer_id", "name", "authorized_sender", "status", "item_code", "price_uom"):
                if f in row and not isinstance(row[f], str):
                    raise ValueError(f"'{section}' record {n}: {f} must be text.")
    for n, item in enumerate(data["items"], 1):
        if type(item["pcs_per_carton"]) is not int or item["pcs_per_carton"] <= 0:
            raise ValueError(f"'items' record {n}: pcs_per_carton must be a positive whole number.")
    for n, p in enumerate(data["approved_prices"], 1):
        try:
            valid = not isinstance(p["unit_price_usd"], bool) and Decimal(str(p["unit_price_usd"])) > 0
        except InvalidOperation:
            valid = False
        if not valid:
            raise ValueError(f"'approved_prices' record {n}: unit_price_usd must be a positive number.")
    return data
