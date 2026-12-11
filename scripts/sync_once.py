"""Optional external scheduler entry point. No daemon is enabled on app startup."""

import argparse
import time

import httpx

from crosswalk.pipeline import endpoint

parser = argparse.ArgumentParser()
parser.add_argument("--operator", default="http://127.0.0.1:8900")
parser.add_argument(
    "--watch",
    type=int,
    default=0,
    help="Repeat every 10–3600 seconds until stopped; zero runs once.",
)
args = parser.parse_args()
if args.watch and not 10 <= args.watch <= 3600:
    parser.error("watch must be zero or 10–3600 seconds")
url = endpoint(args.operator)
with httpx.Client(timeout=65, trust_env=False) as client:
    while True:
        state = client.get(url + "/api/workspace")
        state.raise_for_status()
        headers = {"X-Crosswalk-CSRF": state.json()["csrf"]}
        for action in ["pull", "deliver"]:
            response = client.post(url + "/api/" + action, headers=headers, json={})
            response.raise_for_status()
            print(action, response.json(), flush=True)
        if not args.watch:
            break
        time.sleep(args.watch)
