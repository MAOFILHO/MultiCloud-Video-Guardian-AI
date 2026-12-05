"""
GET /queue on the human-review service must give every item a
`submitted_at` timestamp: the review queue page reads that field, and
"Submitted: Invalid Date" is what it shows when the field is missing.

Runs without cloud credentials: the DynamoDB table is replaced with a stub.
"""
import asyncio
import importlib.util
import os
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent
APP_PATH = PROJECT_ROOT / "services" / "human-review" / "app.py"


def load_service():
    # openai is only needed for the optional reviewer copilot; CI does not install it.
    sys.modules.setdefault("openai", types.SimpleNamespace(AzureOpenAI=object))
    os.environ.setdefault("AWS_REGION", "us-east-1")
    spec = importlib.util.spec_from_file_location("human_review_app", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeTable:
    def __init__(self, items):
        self.items = items

    def scan(self, **kwargs):
        return {"Items": [dict(i) for i in self.items]}


def get_queue(items):
    service = load_service()
    service.videos_table = FakeTable(items)
    return asyncio.run(service.get_queue())["items"]


def test_queued_by_reviewer_uses_review_submitted_at():
    items = get_queue([{"video_id": "a", "status": "review",
                        "review_submitted_at": "2026-12-05T17:00:00",
                        "decided_at": "2026-12-05T16:00:00"}])
    assert items[0]["submitted_at"] == "2026-12-05T17:00:00"


def test_flagged_by_policy_engine_uses_decided_at():
    items = get_queue([{"video_id": "b", "decision": "review",
                        "decided_at": "2026-12-05T16:00:00",
                        "uploaded_at": "2026-12-05T15:00:00"}])
    assert items[0]["submitted_at"] == "2026-12-05T16:00:00"


def test_falls_back_to_upload_time():
    items = get_queue([{"video_id": "c", "status": "review",
                        "uploaded_at": "2026-12-05T15:00:00"}])
    assert items[0]["submitted_at"] == "2026-12-05T15:00:00"
