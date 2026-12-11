"""Load only the original fixture into an empty or matching owned source."""

import argparse
import json
from pathlib import Path

import httpx

from crosswalk.pipeline import endpoint

parser = argparse.ArgumentParser()
parser.add_argument("--source", default="http://127.0.0.1:8901")
args = parser.parse_args()

url = endpoint(args.source)
records = json.loads((Path(__file__).resolve().parent.parent / "samples/initial.json").read_text())
with httpx.Client(trust_env=False, timeout=5) as client:
    for row in records:
        current = client.get(f"{url}/records/{row['kind']}/{row['id']}")
        if current.status_code == 200:
            if current.json()["payload"] != row["payload"]:
                raise SystemExit("A fixture record was edited; existing source was preserved.")
            continue
        current.raise_for_status() if current.status_code != 404 else None
        response = client.put(
            f"{url}/source/{row['kind']}/{row['id']}",
            json={"expectedVersion": 0, "payload": row["payload"]},
        )
        response.raise_for_status()
print("Original nine-record fixture is present. No existing edits overwritten.")
