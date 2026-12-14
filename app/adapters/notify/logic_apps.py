"""Sending emails (R3d): through an Azure Logic App, or into a local outbox file.

The Logic App's trigger URL carries an access key (`sig=`): anyone holding it can make the Logic
App send email. So it is kept as a secret and never appears in an error, a log or a job record.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.core.config import Settings

OUTBOX = Path("logs/outbox.jsonl")


class NotifyError(Exception):
    pass


class LogicAppNotifier:
    def __init__(self, url: str, client: httpx.Client | None = None):
        self._url = url
        self._client = client or httpx.Client(timeout=10)  # redirects are not followed

    def send(self, message: dict) -> None:
        try:
            response = self._client.post(self._url, json=message)
        except httpx.HTTPError as exc:
            # `from None`: the original error may quote the URL, and with it the key
            raise NotifyError(f"Logic App not reachable ({type(exc).__name__})") from None
        if response.status_code >= 300:
            raise NotifyError(f"Logic App answered HTTP {response.status_code}")


class OutboxNotifier:
    """No Logic App configured: each email becomes one JSON line in a local file instead."""

    def __init__(self, path: Path = OUTBOX):
        self.path = path

    def send(self, message: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        sent = {"sent_at": datetime.now(UTC).isoformat(timespec="seconds"), **message}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(sent) + "\n")


def build_notifier(settings: Settings) -> LogicAppNotifier | OutboxNotifier:
    if settings.logic_app_url is None:
        return OutboxNotifier()
    url = settings.logic_app_url.get_secret_value()
    if not url.startswith("https://"):
        raise ValueError("LOGIC_APP_URL must start with https://")  # the value itself is not shown
    return LogicAppNotifier(url)
