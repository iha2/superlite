import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
from runs_model import RunsModel, needs_you

NOW = 1_000_000.0
D = 86400


def run(ref, status="running", updated=NOW, waiting_on=None, **kw):
    d = {"name": ref, "ref": ref, "status": status, "waiting_on": waiting_on,
         "updated": updated}
    d.update(kw)
    return d


def model(runs, now=NOW, **kw):
    m = RunsModel(now, **kw)
    m.load(runs, now)
    return m


def refs(m, now=NOW):
    return [r["ref"] for r in m.visible(now)]


def test_default_7d_recency():
    m = model([run("old", "done", NOW - 8 * D), run("a", "done", NOW - 2 * D),
               run("b", "done", NOW - 1 * D)])
    assert refs(m) == ["b", "a"]


def test_live_and_1d_combined():
    m = model([run("a", "running", NOW - 100), run("b", "done", NOW - 100),
               run("c", "running", NOW - 2 * D)])
    m.toggle_live()
    m.cycle_window()  # 7d -> 30d
    assert refs(m) == ["a", "c"]
    m.cycle_window()  # all
    m.cycle_window()  # 1d
    assert m.filters["window"] == "1d"
    assert refs(m) == ["a"]


def test_needs_you_filter():
    m = model([run("a", "waiting", waiting_on="plan"), run("b"),
               run("c", "waiting", waiting_on="question", updated=NOW - 5)])
    m.toggle_needs_you()
    assert refs(m) == ["a", "c"]


def test_counts():
    runs = [run("a", "running"), run("b", "waiting", waiting_on="plan"),
            run("c", "waiting", waiting_on="question"), run("d", "running"),
            run("e", "done", NOW - 30 * D)]
    c = model(runs).counts()
    assert c["shown"] == 4 and c["total"] == 5
    assert c["running"] == 2 and c["waiting"] == 2


def test_new_mark():
    m = model([run("a")])
    assert m.apply({"ref": "b", "status": "running", "updated": NOW}, NOW + 1) == "new"
    b = [r for r in m.visible(NOW + 1) if r["ref"] == "b"][0]
    assert m.marks(b, NOW + 59) == {"new"}
    assert m.marks(b, NOW + 62) == set()


def test_changed_mark():
    m = model([run("a")])
    assert m.apply({"ref": "a", "status": "done", "updated": NOW}, NOW + 1) == "changed"
    a = m.visible(NOW + 1)[0]
    assert m.marks(a, NOW + 5) == {"changed"}
    assert m.marks(a, NOW + 7) == set()
    assert m.apply({"ref": "a", "status": "done", "updated": NOW}, NOW + 8) is None


def test_needs_you_kinds():
    assert needs_you(run("a", "waiting", waiting_on="plan")) == "plan"
    assert needs_you(run("a", "waiting", waiting_on="question")) == "question"
    assert needs_you(run("a", "running")) is None
    assert needs_you(run("a", "done")) is None


def test_idle_countdown():
    m = model([run("a", "done")], idle_s=1200)
    assert m.idle_left(NOW + 200) == 1000
    m.touch(NOW + 300)
    assert m.idle_left(NOW + 400) == 1100
    assert m.idle_left(NOW + 5000) == 0


def test_idle_zero():
    m = model([run("a", "done")], idle_s=0)
    assert m.idle_left(NOW + 9999) is None


def test_idle_resets_on_live():
    m = model([run("a", "running")], idle_s=1200)
    assert m.idle_left(NOW + 5000) is None
    m.apply({"ref": "a", "status": "done", "updated": NOW}, NOW + 6000)
    assert m.idle_left(NOW + 6100) == 1100


def test_selection_sticks_to_ref():
    m = model([run("a", updated=NOW - 10), run("b", updated=NOW - 20),
               run("c", updated=NOW - 30)])
    m.select(1)
    assert m.selected()["ref"] == "b"
    m.apply({"ref": "c", "status": "running", "updated": NOW + 5}, NOW + 5)
    assert refs(m, NOW + 5)[0] == "c"
    assert m.selected()["ref"] == "b"
    m.select(-1)
    assert m.selected()["ref"] == "a"


def test_window_boundaries():
    m = model([run("edge", "done", NOW - 7 * D), run("out", "done", NOW - 7 * D - 1)])
    assert refs(m) == ["edge"]
    m.filters["window"] = "1d"
    m2 = model([run("e", "done", NOW - D), run("o", "done", NOW - D - 1)])
    m2.cycle_window(); m2.cycle_window(); m2.cycle_window()
    assert m2.filters["window"] == "1d"
    assert refs(m2) == ["e"]


def _runs(now):
    return [run(f"r{i}", status=st, updated=now - i)
            for i, st in enumerate(["running", "done", "succeeded", "failed", "canceled", "waiting"])]


def test_status_default_all():
    assert RunsModel(0).filters["status"] == "all"


def test_status_filter_groups_and_combines():
    m = model(_runs(NOW))
    m.filters["status"] = "done"
    assert {r["name"] for r in m.visible()} == {"r1", "r2"}
    m.filters["status"] = "cancelled"
    assert {r["name"] for r in m.visible()} == {"r4"}
    m.filters["status"] = "running"
    m.filters["live"] = True
    assert {r["name"] for r in m.visible()} == {"r0"}


def test_iso_dates_are_epoch_seconds():
    """F-FR-6: the cloud sends ISO-8601 strings; ages and the window need epoch floats."""
    from datetime import datetime, timezone
    import runs_model
    t = datetime(2026, 11, 27, 20, 22, 30, 446804, tzinfo=timezone.utc).timestamp()
    assert runs_model.epoch("2026-11-27T20:22:30.446804+00:00") == t
    assert runs_model.epoch("2026-11-27T20:22:30.446804Z") == t
    assert runs_model.epoch("2026-11-27T22:22:30.446804+02:00") == t
    assert runs_model.epoch(5) == 5.0 and runs_model.epoch(2.5) == 2.5 and runs_model.epoch("7.5") == 7.5
    assert runs_model.epoch("soon") is None and runs_model.epoch(None) is None and runs_model.epoch(True) is None
    now = t + 3 * D
    m = model([{"ref": "a", "status": "done", "updated": "2026-11-27T20:22:30.446804+00:00"},
               {"ref": "b", "status": "done", "created": "2026-11-29T20:22:30.446804Z"},
               {"ref": "c", "status": "done"},
               {"ref": "d", "status": "done", "updated": "bad", "created": t}], now)
    assert m._runs["a"]["updated"] == t and m._runs["b"]["updated"] == t + 2 * D
    assert m._runs["c"]["updated"] == 0 and m._runs["d"]["updated"] == t
    assert refs(m, now) == ["b", "a", "d"]  # c (no dates) is older than any window but "all"
    assert m.apply({"ref": "e", "status": "running", "updated": "2026-11-30T20:22:30.446804Z"}, now) == "new"
    assert m._runs["e"]["updated"] == t + 3 * D
    m.apply({"ref": "a", "updated": "2026-11-30T20:22:30.446804+00:00"}, now)
    assert m._runs["a"]["updated"] == t + 3 * D
    m.apply({"ref": "a", "status": "failed"}, now)
    assert m._runs["a"]["updated"] == t + 3 * D  # an update without dates keeps the run's time


def _decode_frame(text):
    import cloud_stream
    fr = next(cloud_stream._frames(text.encode().splitlines(keepends=True)))
    return {"id": 42, "kind": fr["event"], "data": cloud_stream._decode(fr, 0)[1]}


FULL = ('id: 42\nevent: status\ndata: {"run":"fix","ref":"ada/fix","owner_handle":"ada","started_by":"ada",'
        '"to":"waiting","status":"waiting","waiting_on":"plan","updated":"2026-12-14T10:00:00+00:00"}\n\n')
TO_ONLY = ('id: 42\nevent: status\ndata: {"run":"fix","ref":"ada/fix","owner_handle":"ada","started_by":"ada",'
           '"to":"waiting"}\n\n')


def test_apply_real_cloud_full_frame():
    m = model([run("ada/fix", "running", NOW - 100)])
    assert m.apply(_decode_frame(FULL), NOW) == "changed"
    r = m.visible(NOW)[0]
    assert r["status"] == "waiting" and r["waiting_on"] == "plan"
    assert r["updated"] == 1797242400.0


def test_apply_to_only_frame_sets_status_and_stamps_now():
    m = model([run("ada/fix", "running", NOW - 100)])
    assert m.apply(_decode_frame(TO_ONLY), NOW) == "changed"
    r = m.visible(NOW)[0]
    assert r["status"] == "waiting" and r["updated"] == NOW
    assert r["waiting_on"] is None  # left for the list refresh
