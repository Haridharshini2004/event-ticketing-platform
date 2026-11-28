"""Each simulated buyer tries once to reserve a ticket and pay for it."""
import json
import uuid
from pathlib import Path

import gevent
from locust import HttpUser, task
from locust.exception import StopUser

scenario = json.loads((Path(__file__).parent / "scenario.json").read_text())
tokens = list(scenario["tokens"])
remaining_buyers = len(tokens)


class Buyer(HttpUser):
    def on_start(self):
        self.headers = (
            {"Authorization": f"Bearer {tokens.pop()}"} if tokens else None)

    def headers_with_key(self):
        return {**self.headers, "Idempotency-Key": str(uuid.uuid4())}

    @task
    def buy(self):
        global remaining_buyers
        if self.headers is None:
            raise StopUser()
        try:
            with self.client.post(
                f"/api/v1/events/{scenario['event_id']}/reservations",
                json={"ticket_quantity": 1,
                      "ticket_type_id": scenario["ticket_type_id"]},
                headers=self.headers_with_key(),
                name="reserve", catch_response=True,
            ) as response:
                if response.status_code == 409:
                    response.success()  # sold out is a correct answer
                    return
                if response.status_code != 200:
                    response.failure(f"HTTP {response.status_code}")
                    return
                reservation_id = response.json()["id"]
            self.client.post(
                f"/api/v1/reservations/{reservation_id}/payments",
                json={"payment_method": "card", "amount": "10.00"},
                headers=self.headers_with_key(), name="pay")
        finally:
            remaining_buyers -= 1
            if remaining_buyers == 0:
                gevent.spawn_later(1, self.environment.runner.quit)
            raise StopUser()
