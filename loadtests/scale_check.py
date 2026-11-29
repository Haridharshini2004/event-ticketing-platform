"""Proves the API is stateless: run 3 replicas behind a load balancer and
check that everything that must be global still is.

    REDIS_HOST_PORT=6390 docker compose -f compose.yaml -f compose.scale.yaml up -d --scale api=3
    docker compose -f compose.yaml -f compose.scale.yaml run --rm --no-deps \\
        -e LB=http://lb:8080 api python -m loadtests.scale_check

Uses the demo accounts from scripts/seed_demo.py.
"""
import json
import os
import sys
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx
from websockets.sync.client import connect

LB = os.environ.get("LB", "http://localhost:8080")
API = f"{LB}/api/v1"
client = httpx.Client(timeout=30)
results: list[tuple[bool, str]] = []


def check(ok: bool, message: str) -> None:
    results.append((ok, message))
    print(f"{'PASS' if ok else 'FAIL'}: {message}")


def token(email: str) -> dict:
    r = client.post(f"{API}/auth/login", json={"email": email, "password": "demo12345"})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def instance(response: httpx.Response) -> str:
    return response.headers["X-Served-By"].split(":")[0]  # container, not worker pid


# 1. Requests spread across replicas.
served = Counter(instance(client.get(f"{API}/events/")) for _ in range(30))
check(len(served) >= 3, f"30 requests were served by {len(served)} different API containers {dict(served)}")

# 2. Login lockout is global: 5 failures for one account, spread across replicas.
victim = f"nobody-{uuid.uuid4().hex[:8]}@example.com"
codes, hosts = [], set()
for _ in range(6):
    r = client.post(f"{API}/auth/login", json={"email": victim, "password": "wrong-password"})
    codes.append(r.status_code)
    hosts.add(instance(r))
check(codes[:5] == [401] * 5 and codes[5] == 429,
      f"lockout after 5 failures across {len(hosts)} instances (statuses {codes})")

# Setup: an organizer event with 10 general-admission tickets.
org = token("organizer@demo.com")
event = client.post(f"{API}/events/", headers=org, json={
    "name": f"Scale check {uuid.uuid4().hex[:6]}", "description": "Horizontal scaling check",
    "location": "Test", "venue": "Test", "total_tickets": 10,
    "start_time": "2030-06-01T18:00:00", "end_time": "2030-06-01T20:00:00"}).json()
ticket_type = client.post(f"{API}/events/{event['id']}/ticket_types", headers=org, json={
    "name": "GA", "description": "", "price": "100", "total_tickets": 10}).json()
buyers = [token(f"{name}@demo.com") for name in ("priya", "arjun", "meera", "karthik")]


def reserve(headers: dict, key: str) -> httpx.Response:
    return client.post(f"{API}/events/{event['id']}/reservations",
                       json={"ticket_quantity": 1, "ticket_type_id": ticket_type["id"]},
                       headers={**headers, "Idempotency-Key": key})


# 3. Idempotency is global: 6 concurrent retries of one request, any replica.
key = f"scale-{uuid.uuid4()}"
with ThreadPoolExecutor(6) as pool:
    responses = list(pool.map(lambda _: reserve(buyers[0], key), range(6)))
ok = [r for r in responses if r.status_code == 200]
ids = {r.json()["id"] for r in ok}
check(len(ids) == 1 and all(r.status_code in (200, 409) for r in responses),
      f"6 concurrent retries on {len({instance(r) for r in responses})} instances made {len(ids)} booking "
      f"(statuses {sorted(r.status_code for r in responses)})")

# 4. Live updates fan out: watchers spread over replicas all hear one booking.
ws_url = LB.replace("http", "ws", 1) + f"/api/v1/events/{event['id']}/live"
sockets = [connect(ws_url) for _ in range(6)]
for ws in sockets:
    json.loads(ws.recv(timeout=5))  # ready
reserve(buyers[1], f"live-{uuid.uuid4()}")
heard = 0
for ws in sockets:
    while True:
        message = json.loads(ws.recv(timeout=5))
        if message["type"] == "stock":
            heard += 1
            break
    ws.close()
check(heard == 6, f"{heard}/6 WebSocket watchers (spread over the replicas) saw a booking made via another")

# 5. No overselling across replicas: 40 buyers race for what's left.
left = 10 - 2
with ThreadPoolExecutor(20) as pool:
    attempts = list(pool.map(lambda i: reserve(buyers[i % 4], f"race-{uuid.uuid4()}"), range(40)))
won = sum(r.status_code == 200 for r in attempts)
remaining = next(t for t in client.get(f"{API}/events/{event['id']}/ticket_types").json()
                 if t["id"] == ticket_type["id"])["remaining_tickets"]
others = sorted(Counter(r.status_code for r in attempts if r.status_code != 200).items())
check(won == left and remaining == 0,
      f"40 buyers on {len({instance(r) for r in attempts})} instances: {won} got the last {left} "
      f"tickets, remaining={remaining} (others: {others})")

client.post(f"{API}/events/{event['id']}/cancel", headers=org, json={"reason": "scale check cleanup"})
failed = [m for ok, m in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
