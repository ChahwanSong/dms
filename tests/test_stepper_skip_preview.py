"""미리보기 생략 배치 자식의 stepper 결정점(2026-12-08 -- JobStepper._skip_preview · DataJobsRepository.enter_execution_skipping_preview).

생략 배치(batches.skip_preview_by = auto_confirm_by)의 sync·rm 자식은 Preflight 가 성공한 바로 그 지점에서 원자 승인을 받아
PreviewRunning·ConfirmPending 없이 Executing 으로 간다(그 뒤는 확인받은 자식과 같다 -- GATE_START → exec_preflight → GATE_EXECUTION
→ 실행). 판정은 payload 가 아니라 배치 행·계정·Materialized 연결·요청의 잡 행 수로만 하고, 하나라도 어긋나면 지금처럼 미리보기를
낸다(물러서는 방향이 늘 안전 쪽 -- 단, 취소와 겹치면 Cancelled, 컨펌해도 막혔을 원인(recheck_request)이면 Rejected).
"""
import json
import uuid

import pytest

from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter
from dms.repositories import Repositories
from dms.stepper import JobStepper

SYNC = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})
    vcjob_ttl_seconds = 86400


@pytest.fixture
def repos(db):
    r = Repositories(db)
    r.accounts.create("ops", "p", "admin", actor="t")
    for name in ("s1", "s2"):
        r.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                          backend_type="cephfs", actor="t")
    return r


def _batch(repos, *, op="sync", status="Running", auto_by="ops", skip_by="ops", n=1):
    item = SYNC if op == "sync" else {"storage": "s1", "target": "old"}
    key = "destination" if op == "sync" else "target"
    items = [{**item, key: f"{item[key]}{i}"} for i in range(n)]
    return repos.batches.create(operation=op, requester_id="ops", actor="ops", max_concurrency=2,
                                options={"recursive": True} if op == "rm" else {}, items=items, note=None,
                                status=status, auth_method="session", auto_confirm_by=auto_by, skip_preview_by=skip_by)


def _wp(tool):
    return {"tool": tool, "identity": {"uid": 0, "gid": 0, "username": "ops", "groups": [], "privileged": True},
            "candidates": {"primary": ["n1"]}, "process_count": 8, "queue": "dms-data", "priority_class": "dms-mid"}


def _child(repos, bid, seq=0, *, op="sync", tool=None, materialize=True, payload_extra=None, job_op=None):
    """배치 항목 seq 의 자식(요청 + 계획 + Pending 잡)을 만든다. materialize=False 면 항목에 묶지 않는다(batch_id 만 단 요청)."""
    item = repos.batches.get_item(bid, seq)["payload"] if bid is not None else dict(SYNC)
    payload = {**item, **(payload_extra or {})}
    if op == "rm":
        payload["options"] = {"recursive": True}
    rid = repos.requests.create(operation=op, requester_id="ops", actor="ops", resource_key=f"k-{uuid.uuid4().hex}",
                                payload=payload, priority="mid", batch_id=bid, auth_method="session")
    if materialize and bid is not None:
        assert repos.batches.set_item_materialized(bid, seq, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    jid = _job(repos, rid, op=job_op or op, tool=tool, payload=payload)
    return rid, jid


def _job(repos, rid, *, op, tool=None, payload):
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    tool = tool or {"sync": "dsync", "rm": "drm"}[op]
    if op == "sync":
        paths = dict(source_storage=payload["source_storage"], source=payload["source"],
                     destination_storage=payload["destination_storage"], destination=payload["destination"])
    else:
        paths = dict(storage_name=payload["storage"], target=payload["target"])
    return repos.data_jobs.create_job(rid, plan, operation=op, priority="mid", options=payload.get("options", {}),
                                      tool=tool, worker_pool=_wp(tool), precondition={}, actor="planner", **paths)


def _stepper(repos, adapter, settings=None):
    return JobStepper(repos, adapter, settings=settings or _Settings())


def _phases(adapter, jid):
    return [s.phase for s in adapter.submitted_specs() if s.job_id == jid]


def _transitions(repos, jid):
    return [(t["from_state"], t["to_state"]) for t in repos.data_jobs.job_transitions(jid)]


def _events(repos, kind):
    return repos.db.query("SELECT severity, message, request_id FROM events WHERE event_type = :t", {"t": kind})


def _to_preflight_success(repos, adapter, jid, settings=None):
    """Pending → Preflight 한 틱. 다음 틱에 preflight 가 성공으로 읽힌다(스텁 기본)."""
    st = _stepper(repos, adapter, settings)
    st.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "Preflight"
    return st


# --- 승인 경로 -------------------------------------------------------------------------------------------------------

def test_skip_batch_child_goes_from_preflight_straight_to_executing_with_a_grant(repos):
    bid = _batch(repos)
    rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()                                                   # Preflight 성공 → 원자 승인
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "Executing"
    grant = job["skip_preview_grant"]
    assert set(grant) == {"batch_id", "by", "at", "round_seq", "env_listed"}
    assert (grant["batch_id"], grant["by"], grant["round_seq"], grant["env_listed"]) == (bid, "ops", 0, True)
    assert job["confirmed_fingerprint"] is None and job["preview_fingerprint"] is None
    assert set(job["phase_refs"]) == {"preflight"}                  # 미리보기 vcjob 은 없다
    assert _phases(adapter, jid) == ["preflight"]
    assert _transitions(repos, jid)[-1] == ("Preflight", "Executing")
    assert _transitions(repos, jid).count(("Preflight", "Executing")) == 1
    st.run_once()                                                   # Executing → exec_preflight(재점검) 제출
    assert _phases(adapter, jid) == ["preflight", "exec_preflight"]
    st.run_once()                                                   # 재점검 성공 → 실행 제출
    st.run_once()                                                   # 실행 성공
    assert repos.data_jobs.get_job(jid)["state"] == "Succeeded"
    assert repos.requests.get(rid)["state"] == "Succeeded"
    assert _phases(adapter, jid) == ["preflight", "exec_preflight", "execution"]
    assert not any(t[1] in ("PreviewRunning", "ConfirmPending") for t in _transitions(repos, jid))


def test_skip_rm_child_is_approved_with_drm(repos):
    bid = _batch(repos, op="rm")
    _rid, jid = _child(repos, bid, op="rm")
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "Executing"


def test_grant_records_the_current_round_and_root_grant_path(repos, db):
    # env 목록 밖이어도 root 부여(root_granted)가 있으면 승인한다 -- 기록의 env_listed 는 False. round_seq 는 그 순간의
    # MAX(batch_rounds.round_seq).
    repos.accounts.create("ops2", "p", "admin", actor="t")
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops2'")
    bid = _batch(repos, auto_by="ops2", skip_by="ops2")
    db.execute("INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor, requeued) "
               "VALUES (:b, 3, 't', NULL, 'rescan', 'ops', 1)", {"b": bid})
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    grant = repos.data_jobs.get_job(jid)["skip_preview_grant"]
    assert (grant["by"], grant["round_seq"], grant["env_listed"]) == ("ops2", 3, False)


def test_gate_start_still_holds_a_skip_child_behind_an_earlier_overlapping_rm(repos):
    # exec_preflight 를 남겨 두는 이유: 생략 자식도 실행 관문(GATE_START)을 지난다 -- 앞선 겹치는 rm 이 실행 중이면 기다린다.
    rm_rid = repos.requests.create(operation="rm", requester_id="ops", actor="ops", resource_key="k-rm",
                                   payload={"run_as_root": True, "storage": "s2", "target": "b0",
                                            "options": {"recursive": True}}, priority="mid", auth_method="session")
    repos.requests.set_state(rm_rid, RequestState.PLANNED, actor="planner")
    rm_jid = _job(repos, rm_rid, op="rm", payload={"storage": "s2", "target": "b0", "options": {"recursive": True}})
    repos.data_jobs.set_job_state(rm_jid, DataJobState.EXECUTING, actor="test")
    repos.data_jobs.set_phase_ref(rm_jid, "execution", f"stub-execution-{rm_jid}")
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)                                  # 목적지 s2:b0 -- rm 대상과 겹친다
    adapter = StubExecutionAdapter()
    adapter.script(f"stub-execution-{rm_jid}", [ExecStatus.RUNNING] * 10)
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "Executing"
    st.run_once()
    assert _phases(adapter, jid) == ["preflight"]                   # 보류 -- exec_preflight 를 내지 않았다
    assert repos.data_jobs.get_job(jid)["worker_pool"]["overlap_hold"]["request_id"] == rm_rid


# --- 미리보기로 물러서는 경우 -----------------------------------------------------------------------------------------

def _assert_previewed(repos, adapter, jid):
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "PreviewRunning", job["state"]
    assert job["skip_preview_grant"] is None
    assert "preview" in _phases(adapter, jid)


def test_single_sync_with_a_skip_flag_in_its_payload_still_previews(repos):
    # ① 단건(batch_id NULL) -- payload 의 skip_preview 는 읽지 않는다.
    _rid, jid = _child(repos, None, payload_extra={"skip_preview": True, "run_as_root": True})
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


def test_request_with_a_skip_batch_id_but_no_materialized_item_previews(repos):
    # ② 무검증 INSERT 로 생략 배치의 batch_id 를 단 요청 -- Materialized 연결이 없다.
    bid = _batch(repos)
    _rid, jid = _child(repos, bid, materialize=False)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


@pytest.mark.parametrize("status", ["Previewing", "PreviewReady"])
def test_batch_not_running_previews(repos, status):
    # ③ 배치가 Running 이 아니다(Previewing 넘김 전·물러선 회차의 확인 대기).
    bid = _batch(repos, status=status)
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


@pytest.mark.parametrize("tamper", [
    "UPDATE batches SET auto_confirm_by = 'ops2' WHERE batch_id = :b",              # ④ 두 칸이 다르다
    "UPDATE batches SET auto_confirm_by = NULL WHERE batch_id = :b",
    "UPDATE batches SET operation = 'scan' WHERE batch_id = :b",                    # ⑧ 배치 연산 변조
    "UPDATE batches SET skip_preview_by = NULL, auto_confirm_by = NULL WHERE batch_id = :b",   # 꺼짐
])
def test_tampered_or_off_batch_rows_preview(repos, db, tamper):
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)
    db.execute(tamper, {"b": bid})
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


@pytest.mark.parametrize("change", [
    "UPDATE accounts SET disabled = 1 WHERE username = 'ops'",
    "UPDATE accounts SET role = 'user' WHERE username = 'ops'",
])
def test_lost_qualification_previews(repos, db, change):
    # ⑤ 켠 사람이 비활성·강등.
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)
    db.execute(change)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


def test_revoked_root_grant_outside_the_env_list_previews(repos, db):
    # ⑤ env 목록 밖에서 부여가 회수됐다.
    repos.accounts.create("ops2", "p", "admin", actor="t")
    bid = _batch(repos, auto_by="ops2", skip_by="ops2")
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    _assert_previewed(repos, adapter, jid)


def test_site_privilege_switch_off_previews(repos):
    # ⑥ 사이트 특권(root) 실행 꺼짐 -- SQL 밖의 설정이라 Python 술어가 본다.
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    off = type("Off", (_Settings,), {"allow_privileged_requesters": False})()
    st = _to_preflight_success(repos, adapter, jid, settings=off)
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["skip_preview_grant"] is None and job["state"] != "Executing"


@pytest.mark.parametrize("kw", [{"job_op": "rm", "tool": "drm"}, {"tool": "drm"}])
def test_job_operation_or_tool_mismatch_is_not_approved(repos, kw):
    # ⑦ 잡 operation ≠ 배치 operation, 또는 도구가 연산의 짝이 아니다(sync 인데 drm).
    bid = _batch(repos)
    _rid, jid = _child(repos, bid, payload_extra={"storage": "s2", "target": "b0"}, **kw)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["skip_preview_grant"] is None and job["state"] == "PreviewRunning"


def test_two_job_rows_on_one_request_are_both_refused(repos):
    # ⑨ 같은 요청에 잡 행이 둘(create_job 두 번째 행 -- 변조·옛 emit 잔재) -- 어느 쪽도 승인되지 않는다.
    bid = _batch(repos)
    rid, j1 = _child(repos, bid)
    j2 = _job(repos, rid, op="sync", payload=repos.requests.get(rid)["payload"])
    adapter = StubExecutionAdapter()
    st = _stepper(repos, adapter)
    st.run_once()
    st.run_once()
    for jid in (j1, j2):
        _assert_previewed(repos, adapter, jid)


# --- 끝나는 경우 -----------------------------------------------------------------------------------------------------

def test_cancelling_batch_child_is_cancelled_before_any_approval(repos):
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    repos.batches.set_status(bid, "Cancelling")
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "Cancelled" and job["skip_preview_grant"] is None
    assert _phases(adapter, jid) == ["preflight"]


def test_cancel_committed_inside_the_approval_ends_cancelled_without_a_preview(repos, monkeypatch):
    # 승인 트랜잭션과 취소가 겹쳤다(PG 에선 FOR SHARE 가 그 커밋을 기다린 뒤 0 행) -- 0 행 뒤 취소를 다시 보고 Cancelled.
    bid = _batch(repos)
    _rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    real = repos.data_jobs.enter_execution_skipping_preview

    def cancel_then_approve(*a, **kw):
        assert repos.batches.begin_cancel(bid, from_states=("Running",))
        return real(*a, **kw)
    monkeypatch.setattr(repos.data_jobs, "enter_execution_skipping_preview", cancel_then_approve)
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "Cancelled" and job["skip_preview_grant"] is None
    assert "preview" not in _phases(adapter, jid)


def test_recheck_failure_rejects_like_the_batch_confirm(repos):
    # 컨펌 관문 재확인(k8s_access.recheck_request -- _confirm_child 와 같은 함수): 얼린 목적지 결과 소유가 지금 값과 다르다.
    bid = _batch(repos)
    rid, jid = _child(repos, bid, payload_extra={"dest_owner": {"rule": "storage", "owner": "5:5", "storage": "s2",
                                                                 "pv_root": None}})
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert (job["state"], job["reason_code"]) == ("Rejected", "storage_owner_changed")
    assert repos.requests.get(rid)["state"] == "Rejected"
    assert [e["request_id"] for e in _events(repos, "batch_child_recheck_rejected")] == [rid]
    assert "preview" not in _phases(adapter, jid)


def test_a_recheck_failure_on_a_stale_snapshot_leaves_the_running_child_alone(repos):
    # 겹친 stepper(2026-12-25): 다른 쪽이 이미 승인해 실행으로 넘어간 자식이다 -- 거부도, 거부했다는 이벤트도 남기지 않는다.
    bid = _batch(repos)
    rid, jid = _child(repos, bid, payload_extra={"dest_owner": {"rule": "storage", "owner": "5:5", "storage": "s2",
                                                                 "pv_root": None}})
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    stale = repos.data_jobs.claim_steppable()[0]
    repos.db.execute("UPDATE data_jobs SET state = 'Executing' WHERE job_id = :j", {"j": jid})
    st._step_one(stale)
    assert repos.data_jobs.get_job(jid)["state"] == "Executing" and repos.requests.get(rid)["state"] != "Rejected"
    assert _events(repos, "batch_child_recheck_rejected") == []


def test_brake_between_the_python_check_and_the_cas_falls_back_to_the_preview(repos, monkeypatch):
    # Python 판정 뒤 SQL 전에 :skip-preview-off 가 커밋됐다 -- 승인 0 행, 정보 이벤트, 미리보기로(물러섬).
    bid = _batch(repos)
    rid, jid = _child(repos, bid)
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    real = repos.data_jobs.enter_execution_skipping_preview

    def brake_then_approve(*a, **kw):
        assert repos.batches.disable_skip_preview(bid, actor="ops")
        return real(*a, **kw)
    monkeypatch.setattr(repos.data_jobs, "enter_execution_skipping_preview", brake_then_approve)
    st.run_once()
    _assert_previewed(repos, adapter, jid)
    assert [e["request_id"] for e in _events(repos, "batch_child_skip_preview_fallback")] == [rid]


def test_scan_children_are_untouched(repos):
    bid = repos.batches.create(operation="scan", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               items=[{"storage": "s1", "target": "a"}], note=None, status="Running",
                               auth_method="session")
    rid = repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="k-scan",
                                payload={"storage": "s1", "target": "a"}, priority="mid", batch_id=bid,
                                auth_method="session")
    repos.batches.set_item_materialized(bid, 0, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target="a",
                                     options={}, tool="dscan", worker_pool=_wp("dscan"), precondition={},
                                     actor="planner")
    adapter = StubExecutionAdapter()
    st = _to_preflight_success(repos, adapter, jid)
    st.run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "Running" and job["skip_preview_grant"] is None


# --- 저장소 원자 승인 직접 -------------------------------------------------------------------------------------------

def test_approval_sql_refuses_each_broken_condition(repos, db):
    bid = _batch(repos)
    rid, jid = _child(repos, bid)
    repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    dj = repos.data_jobs
    kw = dict(request_id=rid, batch_id=bid, operation="sync", by="ops", env_listed=True)
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "operation": "scan"}) is False   # 생략 집합 밖
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "by": "ops2"}) is False          # 켠 사람이 다르다
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "env_listed": False}) is False   # env 밖·부여 없음
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "batch_id": "nope"}) is False
    assert repos.data_jobs.get_job(jid)["state"] == "Preflight"
    assert dj.enter_execution_skipping_preview(jid, **kw) is True
    assert dj.enter_execution_skipping_preview(jid, **kw) is False                           # 이미 Executing -- 멱등
    assert json.loads(db.query_one("SELECT skip_preview_grant FROM data_jobs WHERE job_id = :j",
                                   {"j": jid})["skip_preview_grant"])["by"] == "ops"


def test_pg_approval_waits_for_a_brake_holding_the_batch_row(repos, db):
    """PG 갈래 전용(DMS_TEST_DB=postgresql): 승인은 batches 행 FOR SHARE 를 쥔다 -- 브레이크가 배치 행을 쥔(UPDATE, 아직 커밋 전)
    동안 승인은 기다리고, 브레이크 커밋 뒤에는 새 행을 보고 0 행이다(「브레이크 200 뒤의 승인 = 0 행」). lock_timeout 으로
    기다림 자체를 관측한다(잠금을 안 쥐는 구현이면 기다리지 않고 바로 옛 스냅숏으로 승인한다)."""
    if db.dialect != "postgresql":
        pytest.skip("PostgreSQL 갈래 전용(DMS_TEST_DB=postgresql)")
    import os
    import psycopg
    bid = _batch(repos)
    rid, jid = _child(repos, bid)
    repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    schema = db.query_one("SELECT current_schema() AS s")["s"]
    other = psycopg.connect(os.environ["DMS_TEST_PG_URL"], options=f"-csearch_path={schema}")
    kw = dict(request_id=rid, batch_id=bid, operation="sync", by="ops", env_listed=True)
    try:
        other.execute("UPDATE batches SET skip_preview_by = NULL WHERE batch_id = %s", (bid,))   # 열린 트랜잭션
        db.execute("SET lock_timeout = '1s'")
        with pytest.raises(Exception):
            repos.data_jobs.enter_execution_skipping_preview(jid, **kw)                  # 배치 행 잠금을 기다린다
        db.execute("SET lock_timeout = 0")
        other.commit()
    finally:
        other.close()
    assert repos.data_jobs.enter_execution_skipping_preview(jid, **kw) is False          # 브레이크 커밋 뒤 -- 0 행
    assert repos.data_jobs.get_job(jid)["state"] == "Preflight"
