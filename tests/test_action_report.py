import runpy
from pathlib import Path


def test_scheduled_verification(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    path = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    report = runpy.run_path(str(Path(__file__).parents[1] / ".github/verify_scrape.py"))["report"]
    row = dict(source="AWS", status="ok", found=2, inserted=1, updated=1,
               inserted_ids=["a" * 24], finished="2027-01-01T01:43:00Z")
    state = dict(running=True, registry={"AWS": {}}, completed=dict(
        sources=[row], inserted=1, updated=1, started="2027-01-01T01:41:00Z"))
    assert not report(state, {"a" * 24})
    assert "1 new listings confirmed" in path.read_text(encoding="utf8")
    assert report(state, {"b" * 24})
    assert report(state, None)
    row["status"] = "failed"
    assert report(state, {"a" * 24})
    row["status"] = "ok"
    state["registry"]["missing"] = {}
    assert report(state, {"a" * 24})


def test_retry_only_skips_a_verified_scheduled_cycle():
    mod = runpy.run_path(str(Path(__file__).parents[1] / ".github/verify_scrape.py"))
    stamp = mod["stamp"]
    slot = mod["cycle_slot"](stamp("2027-01-02T00:05:00Z"))
    assert slot == stamp("2027-01-01T19:41:00Z")
    assert mod["cycle_slot"](stamp("2027-01-01T20:57:00Z")) == slot
    good = dict(event="schedule", conclusion="success", created_at="2027-01-01T19:44:00Z")
    runs = [dict(good, event="push"), dict(good, conclusion="failure"),
            dict(good, created_at="2027-01-01T13:41:00Z")]
    assert mod["successful_run"](runs, slot) is None
    assert mod["successful_run"](runs + [good], slot) == good
