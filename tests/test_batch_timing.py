"""배치 단계별 소요 시간(batch_timing · BatchesRepository.timing_overview · GET /api/admin/batches/{id}?view=timing, 2026-12-15).

항목 하나의 규칙은 포탈과 같이 쓰는 사례 파일(frontend/src/features/batches/timingCases.json)로 검사한다 -- 순수 함수만이 아니라 DB
에 그 이력을 넣고 저장소 질의까지 거쳐서(전이를 접는 SQL 이 규칙의 절반이다)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dms import batch_timing
from dms.repositories import batches as batches_module
from dms.repositories import Repositories

SHARED = json.loads((Path(__file__).resolve().parents[1] / "frontend/src/features/batches/timingCases.json").read_text())
T0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
ROUND0 = {"seq": 0, "started_at": "2026-12-15T10:00:00Z", "via": None}


def at(sec):
    return (T0 + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _batch(repos, n, *, operation="sync"):
    items = [{"source_storage": "s1", "source": f"a{i}", "destination_storage": "s2", "destination": f"b{i}"} for i in range(n)]
    return repos.batches.create(operation=operation, requester_id="admin", actor="admin", max_concurrency=2, options={},
                                note=None, status="Running", items=items)


def _child(repos, db, bid, seq, *, created, state="Planned", ended=None, job=None):
    """자식 요청 하나(+잡 하나)를 그 이력 그대로 넣는다. seq None = 지금 항목이 가리키지 않는 앞선 시도."""
    rid = repos.requests.create(operation="sync", requester_id="admin", actor="admin", resource_key="k", payload={},
                                priority="mid", batch_id=bid)
    db.execute("UPDATE requests SET created_at = :c, state = :s WHERE request_id = :r", {"c": created, "s": state, "r": rid})
    if seq is not None:
        db.execute("UPDATE batch_items SET status = 'Materialized', request_id = :r WHERE batch_id = :b AND seq = :q",
                   {"r": rid, "b": bid, "q": seq})
    if ended is not None:
        db.execute("INSERT INTO results (request_id, terminal_state, completed_at) VALUES (:r, :s, :e)",
                   {"r": rid, "s": state, "e": ended})
    if job is not None:
        _job(repos, db, rid, job, created=created)
    return rid


def _job(repos, db, rid, job, *, created):
    jid = repos.data_jobs.create_job(rid, "p", operation="sync", priority="mid", options={}, tool="dsync", worker_pool={},
                                     precondition={}, actor="t")
    db.execute("DELETE FROM state_transitions WHERE entity_id = :j", {"j": jid})
    db.execute("""UPDATE data_jobs SET state = :s, reason_code = :r, created_at = :c, exec_submitted_at = :e, sched_wait_seconds = :w,
                          path_hold_at = :ha, path_hold_seconds = :hs, phase_refs = :refs WHERE job_id = :j""",
               {"j": jid, "s": job["state"], "r": job.get("reason_code"), "c": created, "e": job["exec_submitted_at"],
                "w": job["sched_wait_seconds"], "ha": job.get("path_hold_at"), "hs": job.get("path_hold_seconds"),
                "refs": json.dumps(job.get("phase_refs"))})
    for t in job["transitions"]:
        db.execute("""INSERT INTO state_transitions (entity_kind, entity_id, from_state, to_state, actor, at)
                      VALUES ('data_job', :j, NULL, :s, 't', :a)""", {"j": jid, "s": t["to_state"], "a": t["at"]})
    return jid


def _done(*, pre, start, end, state="Succeeded", sched=0):
    """scan 모양의 끝난 잡(사전 점검 → 실행)."""
    return {"state": state, "exec_submitted_at": at(start), "sched_wait_seconds": sched, "transitions": [
        {"to_state": "Preflight", "at": at(pre)}, {"to_state": "Running", "at": at(start)}, {"to_state": state, "at": at(end)}]}


def _sync(*, confirm, start, end):
    """sync 모양의 끝난 잡(미리보기 → 확인 → 실행 -- Running 에는 들어가지 않는다)."""
    return {"state": "Succeeded", "exec_submitted_at": at(start), "sched_wait_seconds": 0, "transitions": [
        {"to_state": s, "at": at(t)} for s, t in (("Preflight", 1), ("PreviewRunning", 2), ("ConfirmPending", 2 + confirm),
                                                  ("Executing", start - 1), ("Executing", start), ("Succeeded", end))]}


def _phase(got, key):
    return next(p for p in got["phases"] if p["key"] == key)


@pytest.fixture
def repos(db):
    return Repositories(db)


def _overview(repos, bid, monkeypatch, now):
    monkeypatch.setattr(batches_module, "utc_now_iso", lambda: now)
    return repos.batches.timing_overview(bid, created_at=at(0))


def test_phases_are_the_shared_list():
    assert list(batch_timing.PHASES) == SHARED["phases"]
    assert list(batch_timing.WORK_PHASES) == SHARED["work"]


@pytest.mark.parametrize("case", SHARED["cases"], ids=lambda c: c["name"])
def test_shared_cases_through_the_database(repos, db, monkeypatch, case):
    bid = _batch(repos, 1)
    _child(repos, db, bid, 0, created=case["request_created_at"], state=case["request_state"], ended=case["request_ended_at"],
           job=case["job"])
    got = _overview(repos, bid, monkeypatch, case["now"])
    if case["expect"] is None:
        assert (got["attempts"], got["unknown"], got["phases"], got["started_at"]) == (1, 1, [], None)
        return
    # 시도가 하나면 단계마다 구간이 하나다 -- 흐름 순으로 늘어놓은 segments 다(앞선 작업 대기만 점검 뒤에 올 수 있다).
    segments = [[p["key"], *p["spans"][0]] for p in got["phases"]]
    want = case["expect"]["segments"]
    assert segments == sorted(want, key=lambda s: SHARED["phases"].index(s[0]))
    assert [p["key"] for p in got["phases"] if p["unsplit"]] == (["execution"] if case["expect"]["unsplit"] else [])
    assert got["live"] == int(case["expect"]["live"]) and (got["ended_at"] is None) == case["expect"]["live"]
    # 겹침도 빈틈도 없다: 합 = 전체 시간
    assert sum(e - s for _, s, e in segments) == got["wall_s"] == got["span_s"] == want[-1][2]
    assert [p["key"] for p in got["phases"] if p["live"]] == ([want[-1][0]] if case["expect"]["live"] else [])
    assert [s["phase"] for s in got["slowest"]] in ([], [want[-1][0]])


def test_wall_is_the_union_and_sum_is_the_total(repos, db, monkeypatch):
    # 둘이 60초씩 겹쳐 돌면 사람이 기다린 시간은 90초, 합은 120초다.
    bid = _batch(repos, 3)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_done(pre=0, start=10, end=70))
    _child(repos, db, bid, 1, created=at(0), state="Succeeded", job=_done(pre=0, start=40, end=100))
    _child(repos, db, bid, 2, created=at(200), state="Failed", job=_done(pre=200, start=200, end=204, state="Failed"))
    got = _overview(repos, bid, monkeypatch, at(999))
    ex = next(p for p in got["phases"] if p["key"] == "execution")
    assert (ex["wall_s"], ex["sum_s"], ex["count"], ex["live"]) == (94, 124, 3, 0)
    assert (ex["median_s"], ex["max_s"], ex["max_seq"]) == (60, 60, 0)          # 같은 길이면 작은 seq(폴링마다 흔들리지 않게)
    assert ex["spans"] == [[10, 100], [200, 204]] and (ex["first_s"], ex["last_s"]) == (10, 204)
    # 100~200 초에는 아무것도 돌지 않았다 -- 처음부터 끝까지(span)와 돈 시간(wall)의 차가 그 사이다.
    assert (got["wall_s"], got["span_s"]) == (104, 204)
    assert (got["started_at"], got["ended_at"], got["as_of"]) == (at(0), at(204), at(999))


def test_only_the_current_round_and_every_attempt_in_it(repos, db, monkeypatch):
    bid = _batch(repos, 1)
    _child(repos, db, bid, None, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=50))
    floor = db.query_one("SELECT MAX(commit_order) AS n FROM requests")["n"]
    db.execute("INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor) "
               "VALUES (:b, 1, :s, :f, 'schedule', 't')", {"b": bid, "s": at(100), "f": floor})
    _child(repos, db, bid, None, created=at(100), state="Failed", job=_done(pre=101, start=102, end=110, state="Failed"))
    rid = _child(repos, db, bid, 0, created=at(200), state="Succeeded", job=_done(pre=201, start=202, end=210))
    got = _overview(repos, bid, monkeypatch, at(999))
    assert got["round"] == {"seq": 1, "started_at": at(100), "via": "schedule"}
    # 앞 회차의 48초 실행은 세지 않고, 이번 회차에서 다시 돌리기 전의 시도는 센다(retries 로 말한다).
    assert (got["attempts"], got["retries"]) == (2, 1)
    ex = next(p for p in got["phases"] if p["key"] == "execution")
    assert (ex["sum_s"], ex["max_seq"]) == (16, 0)
    assert [(s["seq"], s["request_id"]) for s in got["slowest"]] == [(0, rid)]   # 앞선 시도는 갈 항목이 없어 싣지 않는다


def test_round_floor_null_means_no_earlier_children(repos, db, monkeypatch):
    bid = _batch(repos, 1)
    db.execute("INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor) "
               "VALUES (:b, 1, :s, NULL, 'rescan', 't')", {"b": bid, "s": at(5)})
    _child(repos, db, bid, 0, created=at(10), state="Succeeded", job=_done(pre=11, start=12, end=20))
    assert _overview(repos, bid, monkeypatch, at(999))["attempts"] == 1


def test_other_batches_are_not_counted(repos, db, monkeypatch):
    a, b = _batch(repos, 1), _batch(repos, 1)
    _child(repos, db, a, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=50))
    got = _overview(repos, b, monkeypatch, at(999))
    assert (got["attempts"], got["phases"], got["wall_s"], got["started_at"], got["slowest"]) == (0, [], 0, None, [])


def test_newest_job_of_a_request_wins(repos, db, monkeypatch):
    bid = _batch(repos, 1)
    rid = _child(repos, db, bid, 0, created=at(0), state="Succeeded")
    _job(repos, db, rid, _done(pre=301, start=302, end=310), created=at(300))
    _job(repos, db, rid, _done(pre=1, start=2, end=300, state="Failed"), created=at(1))          # 늦게 넣었어도 옛 잡이다
    got = _overview(repos, bid, monkeypatch, at(999))
    assert next(p for p in got["phases"] if p["key"] == "execution")["sum_s"] == 8


def test_slowest_ranks_by_work_not_by_waiting(repos, db, monkeypatch):
    bid = _batch(repos, 8)
    for i in range(7):
        _child(repos, db, bid, i, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=10 + i))
    # 오래 기다렸지만 일은 거의 하지 않은 항목 -- 「오래 걸린 항목」이 아니다
    _child(repos, db, bid, 7, created=at(0), state="Succeeded", job=_done(pre=500, start=501, end=502))
    db.execute("DELETE FROM batch_items WHERE batch_id = :b AND seq = 0", {"b": bid})      # 지운 항목이 있어도 자리(index)가 맞다
    got = _overview(repos, bid, monkeypatch, at(999))
    assert [(s["seq"], s["index"], s["work_s"]) for s in got["slowest"]] == [(6, 5, 15), (5, 4, 14), (4, 3, 13), (3, 2, 12), (2, 1, 11)]
    assert got["slowest"][0]["payload"]["source"] == "a6"
    assert got["slowest"][0]["phases"] == {"start_wait": 1, "preflight": 1, "sched_wait": 0, "execution": 14}
    assert got["slowest"][0]["total_s"] == 16 and got["slowest"][0]["live"] is False


def test_spans_are_capped_by_filling_the_narrowest_gaps():
    # 틈 = 1..49 초. 상한 40 구간이면 가장 넓은 틈 39개만 남는다 -- 합계(wall)는 합치기 전 값 그대로.
    spans, cursor = [], 0
    for gap in range(0, 50):
        cursor += gap
        spans.append([cursor, cursor + 1])
        cursor += 1
    capped = batch_timing._capped(spans)
    assert len(capped) == batch_timing.SPAN_CAP and capped[0][0] == 0 and capped[-1][1] == spans[-1][1]
    assert min(b[0] - a[1] for a, b in zip(capped, capped[1:])) == 11
    assert batch_timing._capped(spans[:40]) == spans[:40]


@pytest.mark.parametrize("bad", [None, 3, "", "2026-12-15", "2026-12-15 10:00:00Z", "2026-13-45T10:00:00Z", "2026-12-15T10:00:00+", "x" * 20,
                                 "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"])
def test_garbage_timestamps_never_raise(bad):
    row = {"request_id": "r", "request_created_at": bad, "job_state": "Running"}
    assert batch_timing.attempt_segments(row, 100) is None
    ok = {"request_id": "r", "request_created_at": at(0), "job_state": "Running", "exec_submitted_at": bad, "running_at": bad,
          "preflight_at": bad, "sched_wait_seconds": bad if not isinstance(bad, int) else -1}
    out = batch_timing.overview([row, ok], as_of=at(9), round_info=ROUND0, items={})
    assert (out["unknown"], out["live"], [p["key"] for p in out["phases"]]) == (1, 1, ["start_wait"])


def test_route_serves_the_view(client, monkeypatch):
    client.app.state.repos.accounts.create("admin", "pw", "admin", actor="t")
    client.post("/api/auth/login", json={"username": "admin", "password": "pw"})
    repos = client.app.state.repos
    bid = _batch(repos, 1)
    r = client.get(f"/api/admin/batches/{bid}", params={"view": "timing"})
    assert r.status_code == 200 and r.json()["attempts"] == 0 and r.json()["round"]["seq"] == 0
    assert r.json()["round"]["started_at"] == repos.batches.get(bid)["created_at"]
    assert client.get("/api/admin/batches/nope", params={"view": "timing"}).status_code == 404


def test_more_children_than_one_in_chunk(repos, db, monkeypatch):
    # IN 조각(_SEQ_CHUNK)을 넘어도 빠지는 시도가 없다
    monkeypatch.setattr(batches_module, "_SEQ_CHUNK", 3)
    bid = _batch(repos, 8)
    for i in range(8):
        _child(repos, db, bid, i, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=10))
    got = _overview(repos, bid, monkeypatch, at(99))
    assert [p["count"] for p in got["phases"]] == [8] * 4 and len(got["slowest"]) == 5
    assert all(s["payload"] for s in got["slowest"])


def test_unsplit_execution_is_drawn_but_not_measured(repos, db, monkeypatch):
    """도는 것을 못 본 채 길게 걸려 끝난 실행은 대기가 얼마인지 모른다(모름 ≠ 0) -- 막대·합에는 들고 보통·가장 오래·순위에서는 빠진다."""
    bid = _batch(repos, 3)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=12))
    _child(repos, db, bid, 1, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=602, sched=None))
    _child(repos, db, bid, 2, created=at(0), state="Succeeded", job=_done(pre=1, start=4, end=12))
    got = _overview(repos, bid, monkeypatch, at(999))
    ex = _phase(got, "execution")
    assert (ex["count"], ex["unsplit"], ex["wall_s"], ex["sum_s"]) == (3, 1, 600, 618)
    assert (ex["median_s"], ex["max_s"], ex["max_seq"]) == (9, 10, 0)
    assert [(s["seq"], s["work_s"], s["unsplit"], s["phases"]["execution"]) for s in got["slowest"]] == [
        (0, 11, False, 10), (2, 11, False, 8), (1, 1, True, 600)]
    # 잰 것이 하나도 없으면 지어내지 않는다
    solo = _batch(repos, 1)
    _child(repos, db, solo, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=602, sched=None))
    ex = _phase(_overview(repos, solo, monkeypatch, at(999)), "execution")
    assert (ex["median_s"], ex["max_s"], ex["max_seq"], ex["max_live"], ex["unsplit"]) == (None, None, None, False, 1)


def test_running_attempts_next_to_finished_ones(repos, db, monkeypatch):
    bid = _batch(repos, 3)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=12))
    _child(repos, db, bid, 1, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=22))
    _child(repos, db, bid, 2, created=at(0), state="Planned", job={
        "state": "Running", "exec_submitted_at": at(2), "sched_wait_seconds": 1,
        "transitions": [{"to_state": "Preflight", "at": at(1)}, {"to_state": "Running", "at": at(2)}]})
    got = _overview(repos, bid, monkeypatch, at(100))
    ex = _phase(got, "execution")
    assert (ex["live"], ex["median_s"]) == (1, 15)                              # 보통은 끝난 둘만(10·20의 가운데)
    assert (ex["max_s"], ex["max_seq"], ex["max_live"]) == (97, 2, True)
    assert (got["live"], got["ended_at"], got["slowest"][0]["seq"], got["slowest"][0]["live"]) == (1, None, 2, True)
    assert [s["live"] for s in got["slowest"][1:]] == [False, False]


def test_attempts_no_current_item_points_to(repos, db, monkeypatch):
    # 항목을 지워도 그 작업이 쓴 시간은 센다. 가장 오래 걸린 것이 그 작업이면 번호는 모른다(-1 이나 0 을 지어내지 않는다).
    bid = _batch(repos, 2)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=500))
    _child(repos, db, bid, 1, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=10))
    db.execute("DELETE FROM batch_items WHERE batch_id = :b AND seq = 0", {"b": bid})
    got = _overview(repos, bid, monkeypatch, at(999))
    assert (got["attempts"], got["retries"], got["wall_s"]) == (2, 1, 500)
    assert (_phase(got, "execution")["max_s"], _phase(got, "execution")["max_seq"]) == (498, None)
    assert [(s["seq"], s["index"]) for s in got["slowest"]] == [(1, 0)]


def test_waiting_overnight_for_the_confirm_is_not_work(repos, db, monkeypatch):
    # 다음 날 확인한 항목: 전체 시간은 길지만 일한 시간이 아니다 -- 순위에도, 「기다리기만 한 시간」에도 드러난다.
    bid = _batch(repos, 2)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_sync(confirm=60, start=70_000, end=70_100))
    _child(repos, db, bid, 1, created=at(0), state="Succeeded", job=_sync(confirm=300, start=400, end=500))
    got = _overview(repos, bid, monkeypatch, at(99_999))
    assert [(s["seq"], s["work_s"]) for s in got["slowest"]] == [(1, 1 + 300 + 1 + 100), (0, 1 + 60 + 1 + 100)]
    assert got["wall_s"] == 70_100
    # 일한 사이 = 1~302(점검·미리보기) + 399~500(seq 1 재점검·실행) + 69999~70100(seq 0)
    assert got["wait_s"] == 70_100 - (301 + 101 + 101)


def test_a_child_made_between_the_reads_is_not_called_a_rerun(repos, db, monkeypatch):
    """요청과 항목의 연결은 한 트랜잭션으로 선다 -- 두 읽기 사이에 첫 시도가 생겨도 「지금 항목에 없는 작업」으로 세지 않는다."""
    bid = _batch(repos, 2)
    _child(repos, db, bid, 0, created=at(0), state="Succeeded", job=_done(pre=1, start=2, end=10))
    real, made = db.query, []

    def query(sql, params=None):
        out = real(sql, params) if params is not None else real(sql)
        if not made and ("FROM requests" in sql or "FROM batch_items" in sql):
            made.append(1)
            _child(repos, db, bid, 1, created=at(0))
        return out
    monkeypatch.setattr(db, "query", query)
    assert _overview(repos, bid, monkeypatch, at(99))["retries"] == 0 and made


def test_items_carry_the_request_created_at(repos, db):
    # 항목 펼침이 시작 대기를 재는 시각(포탈 timingModel) -- 아직 만들지 않은 항목은 null
    bid = _batch(repos, 2)
    _child(repos, db, bid, 0, created=at(7))
    assert [i["request_created_at"] for i in repos.batches.list_items_detail(bid)] == [at(7), None]


def test_one_unreadable_phase_refs_does_not_take_the_whole_batch_down(repos, db):
    bid = _batch(repos, 1)
    rid = _child(repos, db, bid, 0, created=at(0), job={"state": "Executing", "exec_submitted_at": None, "sched_wait_seconds": None,
                 "path_hold_at": at(20), "transitions": [{"to_state": "Preflight", "at": at(3)}, {"to_state": "Executing", "at": at(18)},
                                                                                 {"to_state": "Cancelled", "at": at(100)}]}, state="Cancelled")
    db.execute("UPDATE data_jobs SET state = 'Cancelled', phase_refs = '{broken' WHERE request_id = :r", {"r": rid})
    got = repos.batches.timing_overview(bid, created_at=at(0))
    assert _phase(got, "path_wait")["wall_s"] == 82
