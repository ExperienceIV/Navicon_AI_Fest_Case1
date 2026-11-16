"""Delivery boundary. No SMTP, messenger or external addresses in the pilot."""
from typing import Protocol


class NotificationAdapter(Protocol):
    def deliver(self, notification: dict) -> None: ...


class InternalCenter:
    def deliver(self, notification: dict) -> None:
        # A durable outbox row is the internal inbox. Acknowledge locally.
        # A future external adapter must be explicitly configured by an operator.
        return None
