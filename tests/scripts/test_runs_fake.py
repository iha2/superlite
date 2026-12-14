"""Tests for the in-memory superlite-cloud stand-in (runs_fake.FakeFactory)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import pytest  # noqa: E402

import cloud_client  # noqa: E402
import cloud_watch  # noqa: E402
from runs_fake import FakeFactory  # noqa: E402

DAY = 86400
SWARM = "me/swarm-lint"
COST = "me/cost-report-rework"
DOCS = "me/docs-tools-table"


@pytest.fixture
def fake():
    return FakeFactory(clock=lambda: 1000.0)


def test_seed(fake):
    runs = fake.visible_runs()
    assert len(runs) == 61
    by_name = {r["name"]: r for r in runs}
    assert by_name["swarm-lint"]["status"] == "running"
    assert by_name["swarm-lint"]["step"] == 2
    assert by_name["fix-login-redirect"]["status"] == "running"
    assert by_name["cost-report-rework"]["waiting_on"] == "plan"
    assert by_name["migrate-db-index"]["waiting_on"] == "question"
    assert by_name["migrate-db-index"]["shared"] is True
    assert by_name["docs-tools-table"]["status"] == "done"
    assert by_name["cache-warmup"]["status"] == "failed"
    assert by_name["cache-warmup"]["given"] is True
    assert by_name["cache-warmup"]["updated"] == 1000.0 - DAY
    fields = {"name", "ref", "status", "waiting_on", "title", "doing", "step", "updated",
              "access", "owner_handle", "started_by", "url", "given", "shared", "has_plan"}
    assert all(set(r) == fields for r in runs)
    ended_old = [r for r in runs if r["status"] in ("done", "failed", "cancelled")
                 and r["updated"] < 1000.0 - 30 * DAY]
    assert len(ended_old) == 55


def test_tick_lifecycle(fake):
    first = fake.tick(1020.0)
    assert first["kind"] == "status"
    assert first["data"] == {"run": "tick-run-1", "ref": "me/tick-run-1", "to": "queued"}
    assert isinstance(first["id"], int)
    second = fake.tick(1040.0)
    assert second["data"]["to"] == "running"
    assert second["data"]["ref"] == "me/tick-run-1"
    third = fake.tick(1060.0)
    assert third["data"]["to"] == "done"
    fourth = fake.tick(1080.0)
    assert fourth["data"] == {"run": "tick-run-2", "ref": "me/tick-run-2", "to": "queued"}
    assert fake.task("me/tick-run-1")["status"] == "done"


def test_workspace_events_after(fake):
    seen = list(fake.workspace_events(0))
    ids = [e["id"] for e in seen]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    last = ids[-1]
    assert list(fake.workspace_events(last)) == []
    fresh = fake.tick(1020.0)
    assert list(fake.workspace_events(last)) == [fresh]


def test_respond_clears_wait(fake):
    fake.respond(COST, "approve")
    task = fake.task(COST)
    assert task["status"] == "queued"
    assert task["waiting_on"] is None


def test_cancel_ended_409(fake):
    with pytest.raises(cloud_client.CloudError) as exc:
        fake.cancel(DOCS)
    assert exc.value.status == 409


@pytest.mark.parametrize("call", [
    lambda f: f.visible_runs(),
    lambda f: f.task(SWARM),
    lambda f: f.events(SWARM),
    lambda f: f.workspace_events(),
    lambda f: f.nudge(SWARM, "hi"),
    lambda f: f.respond(COST, "approve"),
    lambda f: f.cancel(SWARM),
    lambda f: f.plan(COST),
])
def test_401_after_expire(fake, call):
    fake.expire()
    with pytest.raises(cloud_client.CloudError) as exc:
        call(fake)
    assert exc.value.status == 401


def test_plan_docs(fake):
    docs = fake.plan(COST)
    assert sorted(d["kind"] for d in docs) == ["feature", "review"]
    for doc in docs:
        assert isinstance(doc["path"], str) and isinstance(doc["markdown"], str)


def test_handle_input_accepts_fake(fake):
    assert cloud_watch.handle_input(fake, SWARM, "hi") == "nudge"
    assert ("nudge", SWARM, "hi") in fake.calls
