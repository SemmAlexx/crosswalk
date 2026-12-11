"""Small explicit data contract shared by the owned reference services."""

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

KINDS = {"customer", "order"}


def implementation_hash():
    root = Path(__file__).resolve().parent
    value = hashlib.sha256()
    for name in ["common.py", "pipeline.py", "reference.py", "app.py"]:
        value.update(name.encode() + b"\0" + (root / name).read_bytes())
    return value.hexdigest()


def now():
    return datetime.now(UTC).isoformat()


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@contextmanager
def database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(path, timeout=8)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    path.chmod(0o600)
    try:
        with con:
            yield con
    finally:
        con.close()


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", value):
        raise ValueError("Record IDs use 1–48 letters, numbers, underscores or hyphens.")
    return value


def text(value, name, maximum=120):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError(f"{name} must contain 1–{maximum} printable characters.")
    return value.strip()


def mapped(kind, data):
    if not isinstance(data, dict):
        raise ValueError("Record must be a JSON object.")
    if kind == "customer":
        if set(data) != {"name", "email", "company"}:
            raise ValueError("Customer fields: name, email, company.")
        email = text(data["email"], "Email", 160)
        if not re.fullmatch(
            r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", email
        ):
            raise ValueError("Email must have an ASCII address shape; ownership is not checked.")
        return {
            "displayName": text(data["name"], "Name"),
            "email": email,
            "company": text(data["company"], "Company"),
        }
    if kind != "order" or set(data) != {"customerId", "reference", "amount", "currency"}:
        raise ValueError("Order fields: customerId, reference, amount, currency.")
    if data["currency"] not in {"USD", "EUR", "GBP"}:
        raise ValueError("Supported currencies: USD, EUR, GBP. No conversion is performed.")
    amount = data["amount"]
    if not isinstance(amount, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})\.[0-9]{2}", amount):
        raise ValueError(
            "Amount must be a decimal string with two fractional digits, from 0.00 to 99999999.99."
        )
    try:
        cents = int(Decimal(amount) * 100)
    except InvalidOperation as exc:
        raise ValueError("Invalid amount.") from exc
    return {
        "customerExternalId": identity(data["customerId"]),
        "reference": text(data["reference"], "Reference", 64),
        "amountMinor": cents,
        "currency": data["currency"],
    }


def validate_target(kind, payload):
    if (
        kind == "customer"
        and isinstance(payload, dict)
        and set(payload) == {"displayName", "email", "company"}
    ):
        if (
            mapped(
                kind,
                {
                    "name": payload["displayName"],
                    "email": payload["email"],
                    "company": payload["company"],
                },
            )
            != payload
        ):
            raise ValueError("Target payload is not canonical.")
        return
    if (
        kind == "order"
        and isinstance(payload, dict)
        and set(payload) == {"customerExternalId", "reference", "amountMinor", "currency"}
    ):
        n = payload["amountMinor"]
        if isinstance(n, bool) or not isinstance(n, int) or n < 0 or n > 9999999999:
            raise ValueError("Invalid minor-unit amount.")
        mapped(
            kind,
            {
                "customerId": payload["customerExternalId"],
                "reference": payload["reference"],
                "amount": f"{n // 100}.{n % 100:02d}",
                "currency": payload["currency"],
            },
        )
        return
    raise ValueError("Unexpected destination fields.")
