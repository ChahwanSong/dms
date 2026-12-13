"""배치 일시중단·재시작(2026-12-12 사용자 요청: 「기존 진행되고 있던 것들은 끄고 (표시는 stopped) 재시작 버튼 눌리면 stopped 잡들은
처음부터 다시 시작할것. 일시정지된 상태에서 취소되면 일괄취소 및 상태변경」 -- batch_cancel 모듈 docstring 「일시중단」).

여기서 고정하는 것:
  1) 중단: 진행 중 자식은 k8s 에서 끝나고 항목은 Stopped, 대기 항목은 Queued 그대로, 끝난 항목은 결과 그대로. 집계는 움직이지 않는다.
  2) Paused 는 끈 자식의 파드가 사라진 뒤에만(모름이면 머문다). 종료가 실패한 자식은 그물이 유예 뒤 다시 끈다.
  3) 재시작: Stopped → Queued(새 자식), sync·rm 은 Previewing 부터 -- 확인 없이 실행되지 않는다. 새 회차가 아니다.
  4) 중단 중 취소: 멈춘·대기 항목이 한꺼번에 Cancelled, 배치 Cancelled.
  5) 경합: 중단 도중 생기는 자식, 고아 스윕, 늦은 기록, 취소·항목 변경과의 겹침.
  6) 중단된 배치를 모르던 가드(스토리지 경로·계정 삭제·스케줄)와 화면 재료(보류 사유·누가 언제·stopped_by_pause)."""
import pytest
from fastapi.testclient import TestClient

from dms.batch_cancel import (CANCEL_SWEEP_GRACE_SECONDS, PAUSE_REASON, finish_pause, record_item_terminal,
                              reterminate_jobs, settle_child, sweep_cancelled)
from dms.batch_orchestrator import BatchOrchestrator
from dms.batch_scheduler import storage_binding
from dms.config import Settings
from dms.controller import build_loops
from dms.db import iso_plus, utc_now_iso
from dms.domain import DataJobState, RequestState
from dms.execution import ExecutionError, JobSpec
from dms.identity import StubIdentityResolver
from dms.planner import Planner
from dms.repositories import Repositories
from dms.repositories.batches import PAUSING

from test_batch_confirm_gate import RM_ITEM, SYNC_ITEM, TOKEN, _app, _confirmpending_child, _login
from test_controller_stepper import _Settings as _LoopSettings


class _S:
    preview_ttl_seconds = 900
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})


@pytest.fixture
def ops(db):
    """특권 세션 관리자 ops 로 로그인한 클라이언트(재시작은 특권 게이트를 거친다)."""
    client = TestClient(_app(db, DMS_ALLOW_PRIVILEGED_REQUESTERS="true", DMS_PRIVILEGED_REQUESTERS="ops"))
    _login(client, "ops")
    return client


def _later(seconds=CANCEL_SWEEP_GRACE_SECONDS + 5):
    return iso_plus(utc_now_iso(), seconds)


def _batch(repos, *, op="scan", n=3, status=None, conc=2, **kw):
    item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, {"storage": "s1", "target": "a"})
    items = [{**item, ("destination" if op == "sync" else "target"): f"d{i}"} for i in range(n)]
    if kw.get("skip_preview_by") is not None:
        # ssc: 생략을 켤 때처럼 그 순간의 스토리지 경로를 묶는다 -- 바인딩이 없으면 hold 가 auto_confirm_storage_changed 로 물러선다.
        for name in ("s1", "s2"):
            if repos.storages.get(name) is None:
                repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/d",
                                      backend_type="cephfs", actor="t")
        kw["skip_preview_binding"] = storage_binding(repos, [{"payload": it} for it in items])
    return repos.batches.create(operation=op, requester_id="ops", actor="ops", max_concurrency=conc,
                                options={"recursive": True} if op == "rm" else {}, items=items, note=None,
                                status=status or ("Running" if op == "scan" else "Previewing"), auth_method="session", **kw)


def _tick(repos, adapter=None):
    BatchOrchestrator(repos, settings=_S(), execution_adapter=adapter).run_once()


def _run_child(repos, adapter, rid, target="a"):
    """자식 요청에 실행 중인 scan 잡을 붙인다(스텁 어댑터에 실제 ref)."""
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target=target,
                                     options={}, tool="dscan", worker_pool={}, precondition={}, actor="planner")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.data_jobs.set_job_state(jid, DataJobState.RUNNING, actor="planner")
    ref = adapter.submit(JobSpec(job_id=jid, phase="execution", operation="scan", tool="dscan", dryrun=False,
                                 identity={"uid": 0}, paths={"target": target}, options={}, candidates={"primary": ["n1"]},
                                 process_count=1, queue="q", priority_class="p", artifact_base="file:///art"))
    repos.data_jobs.set_phase_ref(jid, "execution", ref)
    return jid, ref


def _items(repos, bid):
    return {i["seq"]: i for i in repos.batches.list_items(bid)}


def _statuses(repos, bid):
    return [i["status"] for i in repos.batches.list_items(bid)]


def _audit(db, bid, operation):
    return db.query("SELECT actor, before_state, after_state FROM audit_log WHERE mutation_class = 'batch' "
                    "AND target_key = :b AND operation = :o ORDER BY id", {"b": bid, "o": operation})


def _post(client, bid, verb, **kw):
    return client.post(f"/api/admin/batches/{bid}:{verb}", **kw)


def _mixed(client, *, op="scan"):
    """끝난 항목 0 · 실행 중 1 · 계획 전(Pending) 자식 2 · 대기 3 인 scan 배치."""
    repos, adapter = client.app.state.repos, client.app.state.execution_adapter
    bid = _batch(repos, n=4, conc=3)
    _tick(repos)
    its = _items(repos, bid)
    assert [its[i]["status"] for i in range(4)] == ["Materialized"] * 3 + ["Queued"]
    j0, _ = _run_child(repos, adapter, its[0]["request_id"], "d0")
    repos.data_jobs.set_job_state(j0, DataJobState.SUCCEEDED, actor="stepper")
    repos.requests.finalize_from_job(its[0]["request_id"], DataJobState.SUCCEEDED, actor="stepper")
    assert record_item_terminal(repos, bid, 0, its[0]["request_id"], "Succeeded")
    j1, ref1 = _run_child(repos, adapter, its[1]["request_id"], "d1")
    return bid, its, j1, ref1


# --- 1) 중단 ----------------------------------------------------------------------------------------------------------

def test_pause_stops_running_children_and_keeps_queued_and_finished_items(ops, db):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    r = _post(ops, bid, "pause")
    assert r.status_code == 200 and r.json() == {"status": "Paused", "stopped": 2, "pending": 0}
    assert _statuses(repos, bid) == ["Succeeded", "Stopped", "Stopped", "Queued"]
    now = _items(repos, bid)
    # 끈 항목은 끈 작업을 계속 가리킨다(화면이 이어 준다) -- 사유도 남는다
    assert [now[i]["request_id"] for i in (1, 2)] == [its[1]["request_id"], its[2]["request_id"]]
    assert now[1]["reason_code"] == PAUSE_REASON and now[3]["reason_code"] is None
    b = repos.batches.get(bid)
    assert (b["succeeded_count"], b["failed_count"]) == (1, 0)                       # 멈춤은 성공도 실패도 아니다
    # 자식: 잡·요청은 Cancelled + 일시중단 사유, 파드는 지웠다
    assert adapter._jobs[ref1]["terminated"] is True
    assert (repos.data_jobs.get_job(j1)["state"], repos.data_jobs.get_job(j1)["reason_code"]) == ("Cancelled", PAUSE_REASON)
    for seq in (1, 2):
        rid = its[seq]["request_id"]
        assert repos.requests.get(rid)["state"] == "Cancelled" and repos.requests.result(rid)["reason_code"] == PAUSE_REASON
    [row] = _audit(db, bid, "pause")
    assert row["actor"] == "ops" and '"Running"' in row["before_state"]
    # 꺼진 배치는 아무도 굴리지 않는다
    _tick(repos, adapter)
    assert _statuses(repos, bid) == ["Succeeded", "Stopped", "Stopped", "Queued"]
    assert repos.batches.get(bid)["status"] == "Paused"


def test_pause_from_every_driven_state_and_nothing_else(ops):
    repos = ops.app.state.repos
    for status in ("Previewing", "PreviewReady", "Running"):
        bid = _batch(repos, op="sync", n=1, status=status)
        assert _post(ops, bid, "pause").json()["status"] == "Paused", status
    for status in ("Paused", "Pausing", "Cancelling", "Cancelled", "Completed"):
        bid = _batch(repos, n=1, status=status)
        r = _post(ops, bid, "pause")
        assert r.status_code == 409 and r.json()["detail"] == "batch_not_pausable", status
        assert repos.batches.get(bid)["status"] == status
    bid = _batch(repos, n=1, status="Deleting")
    assert _post(ops, bid, "pause").json()["detail"] == "batch_deleting"
    assert _post(ops, "nope", "pause").status_code == 404


def test_pause_is_a_brake_open_to_any_admin_and_during_maintenance(db):
    client = TestClient(_app(db, DMS_ALLOW_PRIVILEGED_REQUESTERS="true", DMS_PRIVILEGED_REQUESTERS="ops"))
    repos = client.app.state.repos
    bid = _batch(repos, n=1)
    db.execute("UPDATE control_state SET maintenance = 1 WHERE id = 1")
    assert _post(client, bid, "pause", headers=TOKEN).status_code == 200              # 공유 토큰·유지보수 중에도 멈출 수 있다
    r = _post(client, bid, "resume", headers=TOKEN)
    assert r.status_code == 503 and r.json()["detail"] == "maintenance_mode"
    db.execute("UPDATE control_state SET maintenance = 0 WHERE id = 1")
    r = _post(client, bid, "resume", headers=TOKEN)                                   # 재시작은 root 실행을 일으킨다
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    assert repos.batches.get(bid)["status"] == "Paused"


def test_pause_with_nothing_left_to_stop_completes_the_batch(ops):
    # 마지막 자식이 중단 직전에 성공했다(orchestrator 는 아직 기록 전) -- 재시작할 것 없는 Paused 를 만들지 않는다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=1)
    _tick(repos)
    rid = _items(repos, bid)[0]["request_id"]
    jid, _ = _run_child(repos, adapter, rid)
    repos.data_jobs.set_job_state(jid, DataJobState.SUCCEEDED, actor="stepper")
    repos.requests.finalize_from_job(rid, DataJobState.SUCCEEDED, actor="stepper")
    assert _post(ops, bid, "pause").json() == {"status": "Completed", "stopped": 0, "pending": 0}
    assert _statuses(repos, bid) == ["Succeeded"] and repos.batches.get(bid)["succeeded_count"] == 1


# --- 2) Paused 의 조건 ------------------------------------------------------------------------------------------------

def test_paused_only_after_the_stopped_pods_are_gone(ops, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    live, asked = {j1}, []

    def probe(job_ids):
        asked.append(set(job_ids))
        return live & set(job_ids)
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", probe)
    r = _post(ops, bid, "pause")
    assert r.json() == {"status": "Pausing", "stopped": 2, "pending": 0}              # 파드가 아직 Terminating
    assert asked[-1] == {j1}                                                          # 잡 없이 끈 자식(Pending)은 볼 파드가 없다
    # 끄는 중엔 재시작도 항목 변경도 받지 않는다
    assert _post(ops, bid, "resume").json()["detail"] == "batch_pausing"
    url = f"/api/admin/batches/{bid}/items"
    assert ops.post(url, json={"storage": "s1", "target": "new"}).json()["detail"] == "batch_pausing"
    assert ops.put(f"{url}/3", json={"storage": "s1", "target": "new"}).json()["detail"] == "batch_pausing"
    assert ops.delete(f"{url}/3").json()["detail"] == "batch_pausing"
    _tick(repos, adapter)
    assert repos.batches.get(bid)["status"] == "Pausing"
    live.clear()
    _tick(repos, adapter)                                                             # 유예를 기다리지 않는다
    assert repos.batches.get(bid)["status"] == "Paused"


def test_unknown_pods_keep_the_batch_pausing_and_warn_once(ops, db, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, *_ = _mixed(ops)

    def boom(job_ids):
        raise RuntimeError("apiserver down")
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", boom)
    assert _post(ops, bid, "pause").json()["status"] == "Pausing"
    _tick(repos, adapter)
    _tick(repos, adapter)
    assert repos.batches.get(bid)["status"] == "Pausing"
    assert len(db.query("SELECT 1 AS x FROM events WHERE event_type = 'batch_pause_pod_check_failed'")) == 1   # 쿨다운
    assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"                  # 갇히지 않는다


def test_failed_terminate_leaves_the_child_to_the_sweep(ops, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    adapter._fail_terminate_refs.add(ref1)
    r = _post(ops, bid, "pause")
    assert r.json() == {"status": "Pausing", "stopped": 1, "pending": 1}
    assert _items(repos, bid)[1]["status"] == "Materialized"                          # 파드가 돌 수 있는데 Stopped 로 쓰지 않는다
    assert repos.data_jobs.get_job(j1)["state"] == "Running"
    sweep_cancelled(repos, adapter)                                                   # 유예 안 -- 라우트와 겹치지 않는다
    assert repos.batches.get(bid)["status"] == "Pausing"
    adapter._fail_terminate_refs.clear()
    assert sweep_cancelled(repos, adapter, now=_later()) == 1
    assert repos.batches.get(bid)["status"] == "Paused" and _items(repos, bid)[1]["status"] == "Stopped"
    assert repos.data_jobs.get_job(j1)["reason_code"] == PAUSE_REASON                  # 사유는 배치 상태에서 고른다


def _late_object(repos, adapter, monkeypatch, jid, *, recorded):
    """중단이 잡을 끝내는 사이 stepper 가 다음 단계를 제출했다(객체 late-ref). recorded=False = ref 기록이 끊겼다(라벨로만 찾는다).
    첫 삭제만 실패한다. 돌려주는 dict 의 alive 가 그 객체의 생사다. ssc 의 취소 커밋 뒤 회수(sweep_after_cancel)는 ref 밖의 객체를 찾지
    않으므로 recorded=False 의 실패한 첫 삭제는 stepper 쪽(_reclaim_if_terminal) 몫으로 센다 -- 다시 찾는 길은 reterminate_jobs 뿐이다."""
    late = {"alive": True, "calls": 0 if recorded else 1}
    ref = "vcjob/late"
    real_terminate, real_state = adapter.terminate, repos.data_jobs.set_job_state

    def terminate(r):
        if r != ref:
            return real_terminate(r)
        late["calls"] += 1
        if late["calls"] == 1:
            raise ExecutionError("terminate_failed", "503")
        late["alive"] = False

    def set_job_state(job_id, state, **kw):
        if recorded and job_id == jid and state == DataJobState.CANCELLED:
            repos.data_jobs.set_phase_ref(jid, "preview", ref)
        return real_state(job_id, state, **kw)
    monkeypatch.setattr(adapter, "terminate", terminate)
    monkeypatch.setattr(repos.data_jobs, "set_job_state", set_job_state)
    if not recorded:
        monkeypatch.setattr(adapter, "unrecorded_refs", lambda j, known: [ref] if j == jid and late["alive"] else [])
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", lambda ids: {jid} & set(ids) if late["alive"] else set())
    return late


@pytest.mark.parametrize("recorded", [True, False])
def test_an_object_whose_only_delete_failed_after_the_commit_is_deleted_again(ops, db, monkeypatch, recorded):
    # 잡은 이미 Cancelled, 항목은 Stopped 라 「살아 있는 자식」을 보는 그물에는 안 잡힌다 -- 다시 지우지 않으면 rm·sync 가 끝까지 돌고
    # 배치는 그동안 Pausing 에 갇힌다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    late = _late_object(repos, adapter, monkeypatch, j1, recorded=recorded)
    assert _post(ops, bid, "pause").json() == {"status": "Pausing", "stopped": 2, "pending": 0}
    assert late == {"alive": True, "calls": 1}
    sweep_cancelled(repos, adapter)                                                   # 유예 안 -- 종료 유예 중인 파드를 또 지우지 않는다
    assert late["calls"] == 1 and repos.batches.get(bid)["status"] == "Pausing"
    sweep_cancelled(repos, adapter, now=_later())
    assert late == {"alive": False, "calls": 2}
    sweep_cancelled(repos, adapter, now=_later())
    assert repos.batches.get(bid)["status"] == "Paused"


@pytest.mark.parametrize("recorded", [True, False])
def test_cancelling_a_pausing_batch_deletes_the_leftover_again(ops, monkeypatch, recorded):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    late = _late_object(repos, adapter, monkeypatch, j1, recorded=recorded)
    assert _post(ops, bid, "pause").json()["status"] == "Pausing"
    assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"
    assert late == {"alive": False, "calls": 2}                                       # 취소 뒤엔 아무도 이 잡을 다시 보지 않는다


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("then", ["resume", "cancel"])
def test_an_object_that_lands_after_paused_is_deleted_before_anything_restarts(ops, monkeypatch, then, edited):
    """중단과 겹친 stepper 의 제출이 Paused 가 된 뒤에 닿았고 그 한 번의 삭제가 실패했다 -- 그물은 Paused 배치를 다시 보지 않는다. 그대로
    재시작하면 옛 쓰기와 새 쓰기가 같은 목적지에서 겹친다. 그 사이 항목을 고쳐 작업과의 연결이 끊겼어도 찾아야 한다."""
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    late = _late_object(repos, adapter, monkeypatch, j1, recorded=False)              # stepper 의 삭제 한 번은 이미 실패했다
    if edited:
        assert ops.put(f"/api/admin/batches/{bid}/items/1", json={"storage": "s1", "target": "fixed"}).status_code == 200
        assert _items(repos, bid)[1]["request_id"] is None
    if then == "cancel":
        assert _post(ops, bid, "cancel").json()["status"] == "Cancelled" and late["alive"] is False
        return
    r = _post(ops, bid, "resume")
    assert r.status_code == 409 and r.json()["detail"] == "batch_pausing"
    assert late["alive"] is False and repos.batches.get(bid)["status"] == "Paused"
    assert _post(ops, bid, "resume").json()["status"] == "Running"                    # 다 꺼졌으면 된다


def test_deleting_the_last_items_of_a_paused_batch_also_deletes_a_late_object(ops, monkeypatch):
    """Paused 를 벗어나는 셋째 길(남은 항목을 모두 지워 Completed) -- 그 뒤엔 재시작도 취소도 그물도 끈 잡을 다시 보지 않는다."""
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    late = _late_object(repos, adapter, monkeypatch, j1, recorded=False)
    late["calls"] = 1                                                                 # stepper 의 삭제 한 번은 이미 실패했다
    left = [s for s, i in sorted(_items(repos, bid).items()) if i["status"] in ("Queued", "Stopped")]
    for seq in left[:-1]:
        assert ops.delete(f"/api/admin/batches/{bid}/items/{seq}").status_code == 200
        assert repos.batches.get(bid)["status"] == "Paused" and late["alive"] is True
    assert ops.delete(f"/api/admin/batches/{bid}/items/{left[-1]}").json() == {"deleted": left[-1]}
    assert repos.batches.get(bid)["status"] == "Completed" and late["alive"] is False


def test_resume_is_refused_while_the_cluster_cannot_be_read(ops, db, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, *_ = _mixed(ops)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"

    def unreadable(ids):
        raise ExecutionError("list_failed", "503")
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", unreadable)
    assert _post(ops, bid, "resume").json()["detail"] == "batch_pausing"
    assert len(db.query("SELECT id FROM events WHERE event_type = 'batch_pause_pod_check_failed'")) == 1
    assert repos.batches.get(bid)["status"] == "Paused"
    assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"                  # 멈추는 쪽은 막지 않는다


def test_a_job_that_cannot_be_deleted_does_not_hold_back_the_others(ops, db, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=2)
    _tick(repos)
    jobs = [_run_child(repos, adapter, i["request_id"], f"d{seq}") for seq, i in _items(repos, bid).items()]
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    seen = []

    def terminate(ref):
        seen.append(ref)
        raise ExecutionError("terminate_failed", "403")
    monkeypatch.setattr(adapter, "terminate", terminate)
    for _ in range(3):
        reterminate_jobs(repos, adapter, {j for j, _ in jobs} | {"no-such-job"}, component="t")
    assert {ref for _, ref in jobs} <= set(seen)
    assert len(db.query("SELECT 1 AS x FROM events WHERE event_type = 'terminate_failed'")) == 2     # 잡마다 한 번(쿨다운)


@pytest.mark.parametrize("leave", ["cancel", "delete_last_item"])
def test_leaving_the_pause_while_the_cluster_cannot_be_read_still_deletes_the_stopped_jobs(ops, monkeypatch, leave):
    """모름은 「없음」이 아니다(2026-12-13 이식 검토 재현): 끈 잡의 첫 삭제가 실패해 남아 있는데 목록 조회까지 실패한 순간 취소하면(또는 남은
    항목을 모두 지우면) 아무도 그 잡을 다시 보지 않는다 -- 끈 잡 전부를 지워 본다(없는 것을 지우는 것은 무해하다)."""
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    late = _late_object(repos, adapter, monkeypatch, j1, recorded=False)
    late["calls"] = 1                                                                 # stepper 의 삭제 한 번은 이미 실패했다

    def unreadable(ids):
        raise ExecutionError("list_failed", "503")
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", unreadable)
    if leave == "cancel":
        assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"
    else:
        for seq in [s for s, i in sorted(_items(repos, bid).items()) if i["status"] in ("Queued", "Stopped")]:
            assert ops.delete(f"/api/admin/batches/{bid}/items/{seq}").status_code == 200
        assert repos.batches.get(bid)["status"] == "Completed"
    assert late["alive"] is False


def test_a_never_paused_batch_is_cancelled_without_asking_the_cluster(ops, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, *_ = _mixed(ops)
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", lambda ids: pytest.fail("끈 잡이 없는데 클러스터에 물었다"))
    assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"


def test_one_object_that_cannot_be_deleted_does_not_shield_the_rest_of_its_job(ops, db, monkeypatch):
    # 잡 하나의 phase_refs 가 여럿이다(Preflight 파드·미리보기·실행). 앞의 것이 계속 실패해도 뒤의 실행 vcjob 은 지운다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    repos.data_jobs.set_phase_ref(j1, "preflight", "pod/stuck")
    monkeypatch.setattr(adapter, "unrecorded_refs", lambda jid, known: (_ for _ in ()).throw(ExecutionError("list_failed", "503")))
    seen = []

    def terminate(ref):
        seen.append(ref)
        if ref == "pod/stuck":
            raise ExecutionError("terminate_failed", "403")
    monkeypatch.setattr(adapter, "terminate", terminate)
    reterminate_jobs(repos, adapter, {j1}, component="t")
    assert sorted(seen) == sorted(["pod/stuck", ref1])
    assert len(db.query("SELECT 1 AS x FROM events WHERE event_type = 'terminate_failed'")) == 1     # 잡마다 하나


def test_a_dead_apiserver_does_not_hold_the_route_for_every_stopped_job(ops, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=8, conc=8)
    _tick(repos)
    for seq, i in _items(repos, bid).items():
        _run_child(repos, adapter, i["request_id"], f"d{seq}")
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    tried = []

    def dead(*a):
        tried.append(a)
        raise ExecutionError("terminate_failed", "timed out")
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", dead)
    monkeypatch.setattr(adapter, "terminate", lambda ref: dead(ref))
    assert _post(ops, bid, "cancel").json()["status"] == "Cancelled"
    assert len(tried) == 1 + 3                                                        # 조회 한 번 + 잇달아 실패한 잡 셋에서 그만둔다


def test_reterminate_never_touches_a_job_that_is_not_cancelled(ops, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    monkeypatch.setattr(adapter, "terminate", lambda ref: pytest.fail(f"살아 있는 잡의 {ref} 를 지웠다"))
    reterminate_jobs(repos, adapter, {j1}, component="t")


def test_interrupted_route_is_finished_by_the_sweep(ops, monkeypatch):
    # API 파드가 begin_pause 직후 죽었다 -- 그물이 유예 뒤 자식을 끄고 기록하고 넘긴다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    assert repos.batches.begin_pause(bid, actor="ops")
    assert repos.batches.begin_pause(bid, actor="ops") is False
    sweep_cancelled(repos, adapter, now=_later())
    assert _statuses(repos, bid) == ["Succeeded", "Stopped", "Stopped", "Queued"]
    assert repos.batches.get(bid)["status"] == "Paused" and adapter._jobs[ref1]["terminated"] is True


def test_sweep_requeues_an_item_whose_request_row_is_gone(ops, db):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=2)
    db.execute("UPDATE batch_items SET status = 'Materialized', request_id = 'lost' WHERE batch_id = :b AND seq = 0", {"b": bid})
    assert repos.batches.begin_pause(bid, actor="ops")
    sweep_cancelled(repos, adapter, now=_later())
    it = _items(repos, bid)[0]
    assert (it["status"], it["request_id"], it["reason_code"]) == ("Queued", None, None)    # 이을 작업이 없다 -- 취소로 닫지 않는다
    assert repos.batches.get(bid)["status"] == "Paused"


def test_late_materialized_leftover_in_a_paused_batch_is_stopped(ops):
    # 재확인이 없는 옛 컨트롤러가 겹쳐 돌아 Paused 뒤에 자식을 만든 배포 순간 -- 유예 없이 끈다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=2)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    rid = repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="late", payload={},
                                priority="mid", batch_id=bid, auth_method="session")
    assert repos.batches.set_item_materialized(bid, 0, rid)
    assert _post(ops, bid, "resume").json()["detail"] == "batch_pausing"              # 살아 있는 자식이 있으면 재시작하지 않는다
    sweep_cancelled(repos, adapter)
    assert _items(repos, bid)[0]["status"] == "Stopped" and repos.requests.get(rid)["state"] == "Cancelled"
    assert _post(ops, bid, "resume").status_code == 200


# --- 3) 재시작 --------------------------------------------------------------------------------------------------------

def test_resume_reruns_stopped_items_from_the_start_with_new_children(ops, db):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)
    _post(ops, bid, "pause")
    r = _post(ops, bid, "resume")
    assert r.status_code == 200 and r.json() == {"status": "Running", "requeued": 2}
    assert _statuses(repos, bid) == ["Succeeded", "Queued", "Queued", "Queued"]
    assert all(_items(repos, bid)[i]["request_id"] is None and _items(repos, bid)[i]["reason_code"] is None for i in (1, 2))
    assert db.query("SELECT 1 AS x FROM batch_rounds WHERE batch_id = :b", {"b": bid}) == []     # 새 회차가 아니다
    [row] = _audit(db, bid, "resume")
    assert row["actor"] == "ops" and '"requeued":2' in row["after_state"].replace(" ", "")
    _tick(repos)
    now = _items(repos, bid)
    assert [now[i]["status"] for i in (1, 2, 3)] == ["Materialized"] * 3
    assert {now[1]["request_id"], now[2]["request_id"]}.isdisjoint({its[1]["request_id"], its[2]["request_id"]})
    assert _post(ops, bid, "resume").json()["detail"] == "batch_not_resumable"


@pytest.mark.parametrize("op", ["sync", "rm"])
def test_resumed_confirm_gated_batch_goes_back_to_preview(ops, op):
    """확인까지 받은 Running 배치를 중단했다가 재시작해도 확인 없이 실행되지 않는다 -- 끈 자식의 도장은 새 자식에 붙지 않는다."""
    repos = ops.app.state.repos
    bid = _batch(repos, op=op, n=2, status="PreviewReady")
    for seq in (0, 1):
        _confirmpending_child(repos, bid, seq, op=op)
    r = _post(ops, bid, "confirm", json={"preview_round": 0, "acknowledge_irreversible": True})
    assert r.status_code == 200, r.text
    assert _post(ops, bid, "pause").json() == {"status": "Paused", "stopped": 2, "pending": 0}
    r = _post(ops, bid, "resume")
    assert r.json() == {"status": "Previewing", "requeued": 2}
    _tick(repos)
    now = _items(repos, bid)
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert all(now[s]["status"] == "Materialized" and repos.requests.get(now[s]["request_id"])["state"] == "Pending"
               for s in (0, 1))
    assert _post(ops, bid, "confirm", json={"preview_round": 0, "acknowledge_irreversible": True}).status_code == 409


def test_resume_only_from_paused_and_rechecks_options(ops, db):
    repos = ops.app.state.repos
    for status in ("Running", "Previewing", "PreviewReady", "Completed", "Cancelled"):
        bid = _batch(repos, n=1, status=status)
        r = _post(ops, bid, "resume")
        assert r.status_code == 409 and r.json()["detail"] == "batch_not_resumable", status
    assert _post(ops, _batch(repos, n=1, status="Cancelling"), "resume").json()["detail"] == "batch_cancelling"
    bid = _batch(repos, op="rm", n=1, status="Paused")
    db.execute("UPDATE batches SET options = '{}' WHERE batch_id = :b", {"b": bid})
    r = _post(ops, bid, "resume")
    assert r.status_code == 422 and r.json()["detail"] == "rm_recursive_required"
    assert repos.batches.get(bid)["status"] == "Paused"


def test_resume_outside_the_privileged_list_is_refused(db):
    client = TestClient(_app(db, DMS_ALLOW_PRIVILEGED_REQUESTERS="true", DMS_PRIVILEGED_REQUESTERS="ops"))
    _login(client, "other")
    bid = _batch(client.app.state.repos, n=1, status="Paused")
    assert _post(client, bid, "resume").json()["detail"] == "privileged_not_authorized"


# --- 4) 중단 중 취소 --------------------------------------------------------------------------------------------------

def test_cancel_while_paused_cancels_everything_at_once(ops, db):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)
    _post(ops, bid, "pause")
    r = _post(ops, bid, "cancel")
    assert r.status_code == 200 and r.json()["status"] == "Cancelled"
    assert _statuses(repos, bid) == ["Succeeded", "Cancelled", "Cancelled", "Cancelled"]
    now = _items(repos, bid)
    assert {now[i]["reason_code"] for i in (1, 2, 3)} == {"cancelled_by_batch"}
    assert now[1]["request_id"] == its[1]["request_id"]                               # 끈 작업으로 가는 길은 남는다
    b = repos.batches.get(bid)
    assert (b["status"], b["succeeded_count"], b["failed_count"]) == ("Cancelled", 1, 0)


def test_cancel_while_pausing_finishes_the_rest(ops):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, ref1 = _mixed(ops)
    adapter._fail_terminate_refs.add(ref1)
    assert _post(ops, bid, "pause").json()["status"] == "Pausing"
    adapter._fail_terminate_refs.clear()
    r = _post(ops, bid, "cancel")
    assert r.json()["status"] == "Cancelled"
    assert _statuses(repos, bid) == ["Succeeded", "Cancelled", "Cancelled", "Cancelled"]
    assert repos.data_jobs.get_job(j1)["state"] == "Cancelled"


# --- 5) 경합 ----------------------------------------------------------------------------------------------------------

def test_tick_during_the_pause_makes_no_new_child(ops, db, monkeypatch):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, *_ = _mixed(ops)
    real = repos.requests.finalize_from_job

    def finalize_then_tick(*a, **kw):
        out = real(*a, **kw)
        _tick(repos, adapter)                                                         # 끄는 도중의 컨트롤러 틱
        return out
    monkeypatch.setattr(repos.requests, "finalize_from_job", finalize_then_tick)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    assert db.query_one("SELECT COUNT(*) AS n FROM requests WHERE batch_id = :b", {"b": bid})["n"] == 3
    assert _items(repos, bid)[3]["status"] == "Queued"


def test_materialize_rolls_back_when_the_batch_was_paused_after_the_claim(ops, db, monkeypatch):
    # Queued 항목은 막지 않으므로 claim 은 이긴다 -- 배치 행 재확인이 유일한 둑이다.
    repos = ops.app.state.repos
    bid = _batch(repos, n=1)
    real = repos.batches.claim_queued_item

    def claim_then_pause(*a, **kw):
        out = real(*a, **kw)
        db.execute("UPDATE batches SET status = 'Pausing' WHERE batch_id = :b", {"b": bid})
        return out
    monkeypatch.setattr(repos.batches, "claim_queued_item", claim_then_pause)
    _tick(repos)
    assert db.query("SELECT 1 AS x FROM requests WHERE batch_id = :b", {"b": bid}) == []
    it = _items(repos, bid)[0]
    assert (it["status"], it["request_id"]) == ("Queued", None)


def test_orphan_sweep_during_the_pause_keeps_the_pause_reason(ops, db, monkeypatch):
    """잡을 Cancelled 로 쓴 뒤 요청을 끝내기 전(k8s 왕복)에 컨트롤러의 고아 스윕이 요청을 먼저 끝낸다 -- 사유가 orphan_recovery 로
    굳으면 항목이 종단 Cancelled 가 되어 재시작에서 조용히 빠진다(설계 검토에서 재현). ssc 는 이 왕복에서 어댑터의 unrecorded_refs 를
    부르지 않으므로 커밋 뒤 회수(sweep_after_cancel) 자리에 스윕을 끼운다."""
    import dms.batch_cancel as batch_cancel
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    step = next(l for l in build_loops(_LoopSettings(), repos, execution_adapter=adapter) if l.name == "job-stepper").fn

    real, hits = batch_cancel.sweep_after_cancel, []

    def sweep_in_between(r, a, job):
        if job["job_id"] == j1:
            step()
            hits.append(repos.requests.get(its[1]["request_id"])["state"])            # 스윕이 라우트보다 먼저 끝냈다(헛돌지 않는다)
        return real(r, a, job)
    monkeypatch.setattr(batch_cancel, "sweep_after_cancel", sweep_in_between)
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    assert hits == ["Cancelled"]
    assert repos.requests.result(its[1]["request_id"])["reason_code"] == PAUSE_REASON
    assert _items(repos, bid)[1]["status"] == "Stopped"


def test_orphan_recovery_reason_is_unchanged_for_other_endings(ops):
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    step = next(l for l in build_loops(_LoopSettings(), repos, execution_adapter=adapter) if l.name == "job-stepper").fn
    out = {}
    for state, reason in ((DataJobState.FAILED, "execution_failed"), (DataJobState.CANCELLED, None)):
        rid = repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key=f"k{state}", payload={},
                                    priority="mid")
        jid, _ = _run_child(repos, adapter, rid)
        repos.data_jobs.set_job_state(jid, state, reason_code=reason, actor="t")
        out[state.value] = rid
    step()
    assert {s: repos.requests.result(r)["reason_code"] for s, r in out.items()} == {
        "Failed": "orphan_recovery", "Cancelled": "orphan_recovery"}


def test_late_record_of_the_old_child_does_not_touch_the_new_one(ops):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)
    old = its[1]["request_id"]
    _post(ops, bid, "pause")
    _post(ops, bid, "resume")
    _tick(repos)
    new = _items(repos, bid)[1]["request_id"]
    for state in ("Cancelled", "Succeeded", "Failed", "Rejected"):
        assert record_item_terminal(repos, bid, 1, old, state, reason_code=PAUSE_REASON if state == "Cancelled" else None) is False
    it = _items(repos, bid)[1]
    assert (it["status"], it["request_id"]) == ("Materialized", new)
    b = repos.batches.get(bid)
    assert (b["succeeded_count"], b["failed_count"]) == (1, 0)


@pytest.mark.parametrize("batch_status,expected,linked", [
    ("Pausing", "Stopped", True), ("Paused", "Stopped", True),
    ("Running", "Queued", False), ("Previewing", "Queued", False), ("PreviewReady", "Queued", False),
    ("Cancelling", "Cancelled", True), ("Cancelled", "Cancelled", True), ("Completed", "Cancelled", True),
    (None, "Cancelled", True)])
def test_stopped_child_is_recorded_by_the_batch_state_of_that_moment(db, batch_status, expected, linked):
    repos = Repositories(db)
    bid = _batch(repos, n=1)
    rid = repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="k", payload={},
                                priority="mid", batch_id=bid)
    repos.batches.set_item_materialized(bid, 0, rid)
    if batch_status is None:
        db.execute("DELETE FROM batches WHERE batch_id = :b", {"b": bid})
    else:
        repos.batches.set_status(bid, batch_status)
    assert repos.batches.record_paused_child(bid, 0, rid) == expected
    it = _items(repos, bid)[0]
    assert it["status"] == expected and it["request_id"] == (rid if linked else None)
    if batch_status == "PreviewReady":
        assert repos.batches.get(bid)["status"] == "Previewing"                        # 확인 대기는 Queued 를 집지 않는다
    assert repos.batches.record_paused_child(bid, 0, rid) is None                      # 한 번만


def test_expired_preview_in_a_pausing_batch_is_stopped_not_failed(ops, db):
    # 종료 실패로 Pausing 에 남은 확인 대기 자식의 미리보기가 만료됐다 -- 실패로 세면 재시작에서 빠진다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, op="sync", n=1, status="PreviewReady")
    rid, jid = _confirmpending_child(repos, bid, 0, expires="2000-01-01T00:00:00Z")
    assert repos.batches.begin_pause(bid, actor="ops")
    assert repos.data_jobs.expire_previews(now_iso=utc_now_iso()) == [jid]
    repos.requests.finalize_from_job(rid, DataJobState.PREVIEW_EXPIRED, reason_code="preview_expired", actor="stepper")
    sweep_cancelled(repos, adapter, now=_later())
    assert _items(repos, bid)[0]["status"] == "Stopped" and repos.batches.get(bid)["failed_count"] == 0
    # 중단과 무관한 배치에서는 종전처럼 실패다
    bid2 = _batch(repos, op="sync", n=1, status="Running")
    rid2, _ = _confirmpending_child(repos, bid2, 0)
    assert record_item_terminal(repos, bid2, 0, rid2, "Rejected", reason_code="preview_expired")
    assert _items(repos, bid2)[0]["status"] == "Rejected" and repos.batches.get(bid2)["failed_count"] == 1


def test_preview_that_expired_a_moment_before_the_pause_is_stopped_too(ops):
    # 컨트롤러는 만료된 **잡**을 모두 커밋한 뒤 요청을 하나씩 끝낸다 -- 그 사이의 일시중단이 요청을 orphan_recovery 로 끝내면 항목이 실패로
    # 세어지고 재시작에서 빠졌다(2026-12-13 이식 검토).
    repos = ops.app.state.repos
    bid = _batch(repos, op="sync", n=2)
    _confirmpending_child(repos, bid, 0, expires="2000-01-01T00:00:00Z")
    assert len(repos.data_jobs.expire_previews(now_iso=utc_now_iso())) == 1
    assert _post(ops, bid, "pause").json()["status"] == "Paused"
    b = repos.batches.get(bid)
    assert _statuses(repos, bid) == ["Stopped", "Queued"] and b["failed_count"] == 0
    assert _post(ops, bid, "resume").json() == {"status": "Previewing", "requeued": 1}


def test_a_broken_batch_does_not_keep_another_one_pausing(ops, db, monkeypatch):
    # 일시중단은 정상 경로에서도 그물이 Paused 로 넘긴다 -- 앞선 배치의 깨진 행이 그 틱을 끝내도 그물은 돈다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    broken = _batch(repos, n=1)
    bid, *_ = _mixed(ops)
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", lambda ids: set(ids))         # 아직 Terminating
    assert _post(ops, bid, "pause").json()["status"] == "Pausing"
    monkeypatch.setattr(adapter, "jobs_still_in_cluster", lambda ids: set())
    db.execute("UPDATE batch_items SET payload = '[1' WHERE batch_id = :b", {"b": broken})
    with pytest.raises(ValueError):
        _tick(repos, adapter)
    assert repos.batches.get(bid)["status"] == "Paused"


def test_individually_cancelled_child_stays_cancelled(ops):
    # 사람이 그 작업만 취소했다 -- 배치를 중단해도 재시작이 되살리지 않는다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid, its, j1, _ = _mixed(ops)
    rid = its[1]["request_id"]
    repos.data_jobs.set_job_state(j1, DataJobState.CANCELLED, reason_code="cancelled_by_user", actor="ops")
    repos.requests.finalize_from_job(rid, DataJobState.CANCELLED, reason_code="cancelled_by_user", actor="ops")
    _post(ops, bid, "pause")
    assert _items(repos, bid)[1]["status"] == "Cancelled" and _items(repos, bid)[1]["reason_code"] == "cancelled_by_user"


def test_planner_ends_pending_children_of_a_paused_batch(ops):
    repos = ops.app.state.repos
    for status in ("Pausing", "Paused"):
        bid = _batch(repos, n=1)
        _tick(repos)
        rid = _items(repos, bid)[0]["request_id"]
        repos.batches.set_status(bid, status)
        # 리졸버가 아는 사용자가 없다 -- 계획하면 ldap_identity_not_found 로 거부된다. 멈춘 배치의 자식은 신원을 풀기 전에 끝난다.
        Planner(repos, StubIdentityResolver({}),
                settings=Settings(database_url="x", shared_token="x", admin_token="x", session_secret="x")).run_once()
        assert repos.requests.get(rid)["state"] == "Cancelled"
        assert repos.requests.result(rid)["reason_code"] == PAUSE_REASON
        assert repos.data_jobs.list_jobs(request_id=rid) == []


def test_stepper_records_a_killed_vcjob_as_stopped_only_with_the_mark(ops):
    from dms.batch_cancel import mark_cancel_reached
    from dms.stepper import JobStepper
    from dms.execution import ExecStatus
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    for marked, state, reason in ((True, "Cancelled", PAUSE_REASON), (False, "Failed", "execution_failed")):
        bid, its, j1, ref1 = _mixed(ops)
        rid = its[1]["request_id"]
        repos.batches.set_status(bid, "Pausing")
        if marked:
            mark_cancel_reached(repos, rid, bid, component="api", reason=PAUSE_REASON)
        adapter.script(ref1, [ExecStatus.FAILED])
        JobStepper(repos, adapter, settings=_LoopSettings()).run_once()
        job = repos.data_jobs.get_job(j1)
        assert (job["state"], job["reason_code"]) == (state, reason)


def test_stepper_submits_no_next_phase_for_a_pausing_batch(ops):
    from dms.stepper import JobStepper
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=1)
    _tick(repos)
    rid = _items(repos, bid)[0]["request_id"]
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target="d0", options={},
                                     tool="dscan", worker_pool={}, precondition={}, actor="planner")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.batches.set_status(bid, "Pausing")
    JobStepper(repos, adapter, settings=_LoopSettings()).run_once()
    job = repos.data_jobs.get_job(jid)
    assert (job["state"], job["reason_code"]) == ("Cancelled", PAUSE_REASON) and adapter._submitted == []


def test_leftover_stopped_item_in_a_driven_batch_heals_itself(ops):
    repos = ops.app.state.repos
    for status in ("Running", "Previewing", "PreviewReady"):
        bid = _batch(repos, op="sync" if status != "Running" else "scan", n=2, status=status)
        repos.batches.set_item_status(bid, 0, "Succeeded")
        repos.batches.set_item_status(bid, 1, "Stopped", reason_code=PAUSE_REASON)
        _tick(repos)
        assert _items(repos, bid)[1]["status"] == "Queued", status
        assert repos.batches.get(bid)["status"] == ("Running" if status == "Running" else "Previewing")
    _tick(repos)
    assert _items(repos, bid)[1]["status"] == "Materialized"


def test_adding_an_item_never_revives_a_paused_batch(ops):
    repos = ops.app.state.repos
    bid = _batch(repos, op="sync", n=1, status="Paused")
    r = ops.post(f"/api/admin/batches/{bid}/items", json=dict(SYNC_ITEM, destination="new"))
    assert r.status_code == 202 and r.json() == {"seq": 1, "status": "Paused"}
    # 저장소의 원자 가드: 라우트가 읽은 뒤 중단이 시작됐다
    repos.batches.set_status(bid, "Pausing")
    assert repos.batches.add_item(bid, dict(SYNC_ITEM, destination="x")) == PAUSING
    assert repos.batches.update_item_payload(bid, 0, SYNC_ITEM, only_queued=True) == PAUSING
    assert repos.batches.delete_item(bid, 0, only_queued=True) == PAUSING
    assert len(_items(repos, bid)) == 2


def test_items_of_a_paused_batch_can_be_edited_and_removed(ops):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)
    _post(ops, bid, "pause")
    url = f"/api/admin/batches/{bid}/items"
    r = ops.put(f"{url}/1", json={"storage": "s1", "target": "moved"})                # Stopped 를 고치면 새 대기 항목이다
    assert r.status_code == 200 and (r.json()["status"], r.json()["request_id"]) == ("Queued", None)
    assert ops.put(f"{url}/0", json={"storage": "s1", "target": "x"}).json()["detail"] == "batch_item_not_editable"    # 끝난 항목
    for verb, body in (("items:rerun", {"seqs": [0]}),):
        assert ops.post(f"/api/admin/batches/{bid}/{verb}", json=body).json()["detail"] == "batch_paused"
    assert _post(ops, bid, "rerun-failed").json()["detail"] == "batch_paused"
    assert repos.batches.get(bid)["status"] == "Paused"
    for seq in (1, 2, 3):
        assert ops.delete(f"{url}/{seq}").status_code == 200
    assert repos.batches.get(bid)["status"] == "Completed"                            # 재시작할 것이 없는 Paused 를 남기지 않는다


def test_terminal_only_routes_stay_closed_while_paused(ops):
    repos = ops.app.state.repos
    bid = _batch(repos, n=1, status="Paused")
    assert _post(ops, bid, "rescan").json()["detail"] == "batch_not_rescannable"
    assert ops.delete(f"/api/admin/batches/{bid}").status_code == 409
    assert ops.patch(f"/api/admin/batches/{bid}", json={"note": "왜 멈췄나"}).status_code == 200      # 메모는 남길 수 있다


# --- 6) 가드·화면 재료 ------------------------------------------------------------------------------------------------

def test_storage_and_account_guards_see_a_paused_batch(ops):
    repos = ops.app.state.repos
    repos.storages.create(storage_name="s1", mount_path="/s1", managed_root="/s1/d", backend_type="cephfs", actor="t")
    repos.accounts.create("owner", "p", "admin", actor="t")
    bid = repos.batches.create(operation="rm", requester_id="owner", actor="owner", max_concurrency=1,
                               options={"recursive": True}, items=[RM_ITEM], note=None, status="Paused", auth_method="session")
    body = {"mount_path": "/elsewhere", "managed_root": "/elsewhere/d", "backend_type": "cephfs", "enabled": True}
    r = ops.put("/api/admin/storages/s1", json=body)                                   # 배치 쪽 가드(비종단 배치의 항목 전체)가 본다
    assert r.status_code == 409 and r.json()["detail"] == "storage_in_use"
    assert ops.delete("/api/admin/storages/s1").json()["detail"] == "storage_in_use"
    assert ops.delete("/api/admin/accounts/owner").json()["detail"] == "account_has_active_requests"
    assert repos.batches.active_referencing_storage("s2") is False
    repos.batches.set_status(bid, "Pausing")
    assert repos.batches.active_referencing_storage("s1") is True and repos.requests.has_active_for_requester("owner") is True
    repos.batches.set_status(bid, "Cancelled")
    assert repos.batches.active_referencing_storage("s1") is False and repos.requests.has_active_for_requester("owner") is False


def test_detail_tells_who_paused_and_what_a_restart_would_do(ops, db):
    repos = ops.app.state.repos
    bid = _batch(repos, op="sync", n=2, status="Running", auto_confirm_by="ops", skip_preview_by="ops")
    d = ops.get(f"/api/admin/batches/{bid}", params={"view": "summary"}).json()
    assert d["pause"] is None and d["status_counts"]["Stopped"] == 0
    _post(ops, bid, "pause")
    for params in ({"view": "summary"}, {}):
        d = ops.get(f"/api/admin/batches/{bid}", params=params).json()
        assert d["status"] == "Paused" and d["pause"]["by"] == "ops" and d["pause"]["at"]
        assert d["auto_confirm_hold"] is None and d["skip_preview_hold"] is None       # 지금 재시작하면 그대로 실행된다
    db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
    from dms.api.routes_batches import _auto_confirm_hold_for, _skip_preview_hold_for
    req = type("R", (), {"app": ops.app})()
    b = repos.batches.get(bid)
    assert _auto_confirm_hold_for(req, b) == _skip_preview_hold_for(req, b) == "auto_confirm_not_admin"


@pytest.mark.parametrize("skip", [True, False])
def test_resuming_hands_the_batch_back_to_its_own_confirm_path(ops, db, skip):
    # 재시작은 Running 으로 직행하지 않는다 -- 생략 배치도 orchestrator 의 넘김 CAS(감사 skip_preview_run)를 거치고, 직접 확인 배치는 미리보기에 머문다.
    repos = ops.app.state.repos
    by = {"auto_confirm_by": "ops", "skip_preview_by": "ops"} if skip else {}
    bid = _batch(repos, op="rm", n=2, status="Paused", **by)
    assert _post(ops, bid, "resume").json()["status"] == "Previewing"
    assert _audit(db, bid, "skip_preview_run") == []
    _tick(repos)
    assert repos.batches.get(bid)["status"] == ("Running" if skip else "Previewing")
    assert len(_audit(db, bid, "skip_preview_run")) == (1 if skip else 0)


@pytest.mark.parametrize("broken, hold", [("path", "auto_confirm_storage_changed"),
                                          ("requester", "skip_preview_requester_not_privileged")])
def test_resumed_skip_preview_batch_falls_back_to_the_preview_when_ssc_holds(ops, db, broken, hold):
    """(ssc 고유) 중단해 둔 사이 묶어 둔 스토리지 경로가 바뀌었거나(API 는 비종단 배치가 쓰는 스토리지를 막는다 -- DB 변조) 배치 요청자가
    자격을 잃었다: 재시작은 되지만 미리보기 없이 실행되지 않는다. 상세는 중단 중에도 그 보류를 말한다."""
    repos = ops.app.state.repos
    bid = _batch(repos, op="rm", n=2, status="Running", auto_confirm_by="ops", skip_preview_by="ops")
    _post(ops, bid, "pause")
    if broken == "path":
        db.execute("UPDATE storages SET managed_root = '/s1/other' WHERE storage_name = 's1'")
    else:
        db.execute("UPDATE batches SET requester_id = 'gone' WHERE batch_id = :b", {"b": bid})
    d = ops.get(f"/api/admin/batches/{bid}", params={"view": "summary"}).json()
    assert d["status"] == "Paused" and d["skip_preview_hold"] == hold
    assert d["auto_confirm_hold"] == (hold if broken == "path" else None)
    assert _post(ops, bid, "resume").json()["status"] == "Previewing"
    _tick(repos)
    assert repos.batches.get(bid)["status"] == "Previewing" and _audit(db, bid, "skip_preview_run") == []


@pytest.mark.parametrize("change, problem, outcome", [
    (None, None, ("Planned", None, 0, True)),
    ("UPDATE accounts SET role = 'user' WHERE username = 'op2'", "not_privileged", ("Planned", None, 10009, False)),
    ("UPDATE accounts SET root_granted = NULL WHERE username = 'op2'", "not_privileged", ("Planned", None, 10009, False)),
    ("UPDATE accounts SET disabled = 1 WHERE username = 'op2'", "not_privileged", ("Rejected", "requester_disabled", None, None)),
])
def test_resumed_children_run_as_the_requester_stands_now(ops, db, change, problem, outcome):
    """(ssc 고유) 재시작은 누른 사람(ops)이 아니라 배치 요청자(op2)의 **지금** 신원으로 다시 계획한다 -- 중단해 둔 사이 자격을 잃었으면 root 가
    아니라 요청자 LDAP 신원이고(비활성이면 거부), 재시작 자체는 막지 않는다. 화면이 「(root)」 라고 하지 않게 상세가 requester_problem 으로
    말한다. 생략·자동 확인을 켜지 않은 배치라 다른 보류 사유는 없다."""
    from dms.identity import ResolvedIdentity
    repos = ops.app.state.repos
    repos.storages.create(storage_name="s1", mount_path="/s1", managed_root="/s1/d", backend_type="cephfs", actor="t")
    repos.storages.set_status("s1", "Ready", "ready_nodes=1")
    repos.agents.ingest("n1", {"node_name": "n1", "mounts": [{"storage_name": "s1", "mount_path": "/s1", "status": "Ready", "writable": True}],
                               "tools": [{"name": "dscan", "status": "Ready"}], "identities": [{"username": "op2", "status": "Ready"}]})
    repos.accounts.create("op2", password="pw-op2-123456", role="admin", actor="t")
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'op2'")
    bid = _batch(repos, op="scan", n=1, status="Running")
    db.execute("UPDATE batches SET requester_id = 'op2' WHERE batch_id = :b", {"b": bid})
    assert _post(ops, bid, "pause").status_code == 200
    if change:
        db.execute(change)
    d = ops.get(f"/api/admin/batches/{bid}", params={"view": "summary"}).json()
    assert (d["status"], d["requester_problem"], d["auto_confirm_hold"], d["skip_preview_hold"]) == ("Paused", problem, None, None)
    assert _post(ops, bid, "resume").status_code == 200
    _tick(repos)
    rid = _items(repos, bid)[0]["request_id"]
    Planner(repos, StubIdentityResolver({"op2": ResolvedIdentity("op2", 10009, 10000, ("dmsusers",), False)}),
            settings=Settings(database_url="x", shared_token="x", admin_token="x", session_secret="x",
                              allow_privileged_requesters=True, privileged_requesters=frozenset({"ops"}))).run_once()
    state, reason, uid, privileged = outcome
    assert (repos.requests.get(rid)["state"], (repos.requests.result(rid) or {}).get("reason_code")) == (state, reason)
    jobs = repos.data_jobs.list_jobs(request_id=rid)
    if state == "Rejected":
        assert jobs == []
    else:
        who = repos.data_jobs.get_job(jobs[0]["job_id"])["worker_pool"]["identity"]
        assert (who["uid"], who["privileged"]) == (uid, privileged)
    db.execute("UPDATE batches SET status = 'Completed' WHERE batch_id = :b", {"b": bid})
    assert ops.get(f"/api/admin/batches/{bid}").json()["requester_problem"] is None    # 끝난 배치에는 판정할 다음 자식이 없다


def test_editing_a_paused_skip_preview_batch_stays_inside_the_bound_storages(ops, db):
    """(ssc 고유) 중단 중 항목 편집도 생략을 켤 때 묶은 스토리지 이름 밖으로 나가지 못하고, 들어간 항목은 감사에 남는다."""
    repos = ops.app.state.repos
    bid = _batch(repos, op="rm", n=1, status="Paused", auto_confirm_by="ops", skip_preview_by="ops")
    url = f"/api/admin/batches/{bid}/items"
    r = ops.post(url, json=dict(RM_ITEM, storage="s2", target="x"))
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_storage_mismatch"
    assert ops.post(url, json=dict(RM_ITEM, target="x")).json() == {"seq": 1, "status": "Paused"}
    [row] = _audit(db, bid, "skip_preview_items_queued")
    assert row["actor"] == "ops" and '"Paused"' in row["after_state"]


def test_request_list_and_detail_mark_children_stopped_by_the_pause(ops):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)

    def marks():
        rows = {r["request_id"]: r["stopped_by_pause"] for r in ops.get("/api/user/requests", params={"batch_id": bid}).json()}
        detail = ops.get(f"/api/user/requests/{its[1]['request_id']}").json()["stopped_by_pause"]
        return [rows[its[i]["request_id"]] for i in (0, 1, 2)], detail
    assert marks() == ([False, False, False], False)
    _post(ops, bid, "pause")
    assert marks() == ([False, True, True], True)
    _post(ops, bid, "resume")
    assert marks() == ([False, True, True], True)                                      # 끈 사실은 남는다(새 자식이 이어 돈다)
    _post(ops, bid, "pause")
    _post(ops, bid, "cancel")
    assert marks() == ([False, False, False], False)                                   # 취소했으면 재시작할 수 없다 -- Cancelled
    assert ops.delete(f"/api/admin/batches/{bid}").status_code == 200
    assert marks() == ([False, False, False], False)                                   # 기록을 지워도 되돌아가지 않는다


def test_children_of_a_batch_being_deleted_are_not_marked_stopped(ops, db):
    repos = ops.app.state.repos
    bid, its, *_ = _mixed(ops)
    _post(ops, bid, "pause")
    ids = [its[1]["request_id"]]
    assert repos.requests.stopped_by_pause_ids(ids) == set(ids)
    db.execute("UPDATE batches SET status = 'Deleting' WHERE batch_id = :b", {"b": bid})
    assert repos.requests.stopped_by_pause_ids(ids) == set()


def test_volcano_adapter_reports_the_jobs_still_in_the_cluster():
    from dms.execution_volcano import VolcanoExecutionAdapter
    a, b, c, d, e, f = (x * 32 for x in "abcdef")
    pods = {
        "volcano.sh/job-name": [
            # launcher 는 dms 라벨이 없다 -- vcjob 이름 끝 12자로 가른다
            {"name": "l", "phase": "Running", "deleting": True, "labels": {"volcano.sh/job-name": f"dms-sync-execution-{a[:12]}"}},
            {"name": "w", "phase": "Succeeded", "labels": {"volcano.sh/job-name": f"dms-sync-execution-{b[:12]}",
                                                           "dms.io/job-id": b}},
            {"name": "x", "phase": "Running", "labels": {"volcano.sh/job-name": "dms-rm-execution-ffffffffffff"}}],
        "dms.io/job-id,dms.io/phase": [
            {"name": "p", "phase": "Succeeded", "labels": {"dms.io/job-id": b, "dms.io/phase": "preflight"}},
            {"name": "q", "phase": "Pending", "labels": {"dms.io/job-id": c, "dms.io/phase": "preflight"}}]}
    asked = []

    class _K8s:
        def list_pod_briefs(self, ns, selector, field_selector=None):
            assert field_selector == "status.phase!=Succeeded,status.phase!=Failed"      # 끝난 파드 수천 개를 받아 버리지 않는다
            asked.append((ns, selector))
            return pods[selector]

        def list_vcjob_briefs(self, ns, selector):
            asked.append((ns, selector))
            return [{"name": "v1", "deleting": False, "phase": phase, "labels": {"dms.io/job-id": j}}
                    for j, phase in ((b, "Completed"), (d, "Pending"), (f, None), ("9" * 32, "Running"))] + [
                {"name": "v2", "deleting": True, "phase": "Running", "labels": {"dms.io/job-id": e}}]
    adapter = VolcanoExecutionAdapter(_K8s(), job_image=lambda: "r/i:t", namespace="dms", storages_lookup=lambda n: None,
                                      read_text=lambda p: None, artifact_base="file:///art")
    # 끝난 파드·끝난 vcjob(b)과 이미 지우는 vcjob(e)은 세지 않는다. 큐에서 기다려 파드가 아직 없는 vcjob(d·f)은 나중에 돌 수 있으니 센다.
    assert adapter.jobs_still_in_cluster([a, b, c, d, e, f]) == {a, c, d, f}
    assert len(asked) == 3
    assert adapter.jobs_still_in_cluster([]) == set() and len(asked) == 3              # 물을 것이 없으면 묻지 않는다


def test_the_kubernetes_client_passes_the_field_selector_only_when_asked():
    from types import SimpleNamespace
    from dms.execution_volcano import KubernetesClient
    seen = []
    c = KubernetesClient.__new__(KubernetesClient)
    c._ensure = lambda: None
    c._core = SimpleNamespace(list_namespaced_pod=lambda ns, **kw: seen.append(kw) or SimpleNamespace(items=[]))
    assert c.list_pod_briefs("dms", "a=b") == [] == c.list_pod_briefs("dms", "a=b", field_selector="status.phase!=Failed")
    assert ["field_selector" in kw for kw in seen] == [False, True] and seen[1]["field_selector"] == "status.phase!=Failed"


@pytest.mark.parametrize("broken", [False, True])
def test_the_vcjob_list_is_read_page_by_page_and_a_broken_page_is_not_a_short_list(broken):
    """끝난 vcjob 은 하루 남는다 -- 한 번에 받으면 1만 5천 개에서 호출 하나가 파드 메모리 상한에 닿는다. 가운데 쪽이 실패하면 모름(예외)이다."""
    from types import SimpleNamespace
    from dms.execution_volcano import KubernetesClient
    pages = {None: ("a", "t1"), "t1": ("b", "t2"), "t2": ("c", "")}
    asked = []

    def listing(group, version, ns, plural, label_selector, limit, _request_timeout, _continue=None):
        asked.append((_continue, limit))
        if broken and _continue == "t1":
            raise RuntimeError("410 Gone")
        name, token = pages[_continue]
        return {"metadata": {"continue": token}, "items": [{"metadata": {"name": name, "labels": {"dms.io/job-id": name}}}]}
    c = KubernetesClient.__new__(KubernetesClient)
    c._ensure = lambda: None
    c._custom = SimpleNamespace(list_namespaced_custom_object=listing)
    if broken:
        with pytest.raises(RuntimeError):
            c.list_vcjob_briefs("dms", "dms.io/job-id")
        return
    assert [v["name"] for v in c.list_vcjob_briefs("dms", "dms.io/job-id")] == ["a", "b", "c"]
    assert [t for t, _ in asked] == [None, "t1", "t2"] and {n for _, n in asked} == {500}


@pytest.mark.parametrize("verb", ["items:rerun", "rerun-failed"])
@pytest.mark.parametrize("paused", [False, True])
def test_a_rerun_that_lost_to_a_pause_writes_nothing(ops, monkeypatch, verb, paused):
    """라우트가 Running 을 읽은 뒤 일시중단이 먼저 커밋됐다 -- 저장소가 잠근 배치 상태로 다시 가른다. 쓰면 「재실행했습니다」라고 답하고
    아무것도 돌지 않는 배치가 된다(2026-12-13 이식 검토)."""
    repos = ops.app.state.repos
    bid = _batch(repos, n=2, status="Running")
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="destination_full")
    name = "reset_items_to_queued" if verb == "items:rerun" else "reset_failed_items"
    real = getattr(repos.batches, name)

    def after_the_pause(*a, **kw):
        assert repos.batches.begin_pause(bid, actor="other")
        if paused:
            assert finish_pause(repos, ops.app.state.execution_adapter, bid, component="t") == "Paused"
        return real(*a, **kw)
    monkeypatch.setattr(repos.batches, name, after_the_pause)
    before = _items(repos, bid)[0]
    r = ops.post(f"/api/admin/batches/{bid}/{verb}", json={"seqs": [0]}) if verb == "items:rerun" else _post(ops, bid, verb)
    assert (r.status_code, r.json()["detail"]) == (409, "batch_paused" if paused else "batch_pausing")
    assert _items(repos, bid)[0]["status"] == before["status"] == "Failed"


@pytest.mark.parametrize("op, want", [("scan", "Running"), ("sync", "Previewing")])
def test_item_added_while_the_paused_batch_completes_is_not_stranded(ops, monkeypatch, op, want):
    # 추가 라우트가 Paused 를 읽은 뒤 다른 관리자가 남은 마지막 항목을 지워 배치가 Completed 가 됐다 -- 새 항목이 끝난 배치에 갇히면 안 된다.
    repos = ops.app.state.repos
    bid = _batch(repos, op=op, n=2, status="Paused")
    repos.batches.set_item_status(bid, 0, "Succeeded")
    real = repos.batches.add_item

    def add_item(*a, **kw):
        assert repos.batches.delete_item(bid, 1, only_queued=True) is True
        assert repos.batches.get(bid)["status"] == "Completed"
        return real(*a, **kw)
    monkeypatch.setattr(repos.batches, "add_item", add_item)
    item = {**SYNC_ITEM, "destination": "new"} if op == "sync" else {"storage": "s1", "target": "new"}
    r = ops.post(f"/api/admin/batches/{bid}/items", json=item)
    assert r.status_code == 202 and r.json()["status"] == want
    assert repos.batches.get(bid)["status"] == want


def test_settle_child_defaults_to_the_cancel_reason(ops):
    # 취소 경로는 사유를 넘기지 않아도 종전 그대로다.
    repos, adapter = ops.app.state.repos, ops.app.state.execution_adapter
    bid = _batch(repos, n=1)
    _tick(repos)
    rid = _items(repos, bid)[0]["request_id"]
    assert settle_child(repos, adapter, rid, [], actor="t", component="api") == ("Cancelled", None)
    assert repos.requests.result(rid)["reason_code"] == "cancelled_by_batch"


def test_finish_pause_without_a_pod_probe_is_db_only(ops):
    repos = ops.app.state.repos
    bid = _batch(repos, n=1, status="Pausing")
    assert finish_pause(repos, object(), bid, component="t") == "Paused"
    assert finish_pause(repos, object(), bid, component="t") is None


# --- PostgreSQL 실 경합 -------------------------------------------------------------------------------------------------
# sqlite 는 한 커넥션의 RLock 이 트랜잭션을 통째로 줄 세워 잠금 순서·읽기 시점의 잘못이 드러나지 않는다. DMS_TEST_DB=postgresql(conftest)
# 일 때만 돈다 -- 두 커넥션이 한 배치를 동시에 만진다.

def _second(db):
    from dms.db import Database
    schema = db.query_one("SELECT current_schema() AS s")["s"]
    import os
    url = os.environ["DMS_TEST_PG_URL"]
    return Repositories(Database.connect(f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}"))


def _together(*fns):
    """함께 출발시키고 (결과 | 예외) 를 모은다."""
    import threading
    gate, out = threading.Barrier(len(fns)), [None] * len(fns)

    def run(i, fn):
        gate.wait()
        try:
            out[i] = fn()
        except Exception as exc:  # noqa: BLE001 -- 교착(40P01)도 결과로 본다
            out[i] = exc
    threads = [threading.Thread(target=run, args=(i, f)) for i, f in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return out


@pytest.fixture
def pg2(db):
    if db.dialect != "postgresql":
        pytest.skip("PostgreSQL 전용(DMS_TEST_DB=postgresql)")
    other = _second(db)
    yield Repositories(db), other
    other.db._conn.close()


def test_pg_cancel_and_resume_pressed_together_never_deadlock(pg2):
    a, b = pg2
    for _ in range(15):
        bid = _batch(a, n=60, status="Paused")
        # 항목 행의 물리 순서를 seq 순서와 어긋나게 한다(스캔 순서로 잠그면 여기서 교착이 난다)
        for seq in range(0, 60, 2):
            a.batches.set_item_status(bid, seq, "Stopped", reason_code=PAUSE_REASON)
        got = _together(lambda: a.batches.begin_cancel(bid, from_states=("Paused", "Running")),
                        lambda: b.batches.resume_if_paused(bid, actor="x"))
        assert not any(isinstance(g, Exception) for g in got), got
        assert got[0] is True                                                          # 취소는 재시작 앞이든 뒤든 이긴다
        assert a.batches.get(bid)["status"] == "Cancelling"
        assert set(_statuses(a, bid)) == {"Cancelled"}


def test_pg_pause_and_materialize_leave_no_unseen_child(pg2):
    """자식을 만드는 틱과 중단이 겹친다: 중단이 커밋된 뒤 그 배치에 Materialized 가 새로 생기지 않는다."""
    a, b = pg2
    seen = set()
    for _ in range(30):
        bid = _batch(a, n=4, conc=4)
        state = {}

        def pause():
            assert a.batches.begin_pause(bid, actor="x")
            state["seen"] = {i["seq"] for i in a.batches.list_items(bid) if i["status"] == "Materialized"}
        got = _together(pause, lambda: _tick(b))
        assert not any(isinstance(g, Exception) for g in got), got
        assert {i["seq"] for i in a.batches.list_items(bid) if i["status"] == "Materialized"} == state["seen"]
        n = a.db.query_one("SELECT COUNT(*) AS n FROM requests WHERE batch_id = :b", {"b": bid})["n"]
        assert n == len(state["seen"])                                                 # 롤백된 자식은 요청도 없다
        seen.add(len(state["seen"]))
    assert len(seen) >= 1


def test_pg_record_and_cancel_together_leave_no_stopped_item(pg2):
    a, b = pg2
    for _ in range(30):
        bid = _batch(a, n=1)
        rid = a.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="k", payload={},
                                priority="mid", batch_id=bid)
        a.batches.set_item_materialized(bid, 0, rid)
        a.batches.set_status(bid, "Pausing")
        a.requests.finalize_from_job(rid, DataJobState.CANCELLED, reason_code=PAUSE_REASON, actor="t")
        got = _together(lambda: a.batches.record_paused_child(bid, 0, rid),
                        lambda: b.batches.begin_cancel(bid, from_states=("Pausing",)))
        assert got[1] is True and got[0] in ("Stopped", "Cancelled"), got
        assert _statuses(a, bid) == ["Cancelled"]                                      # 취소 중인 배치에 Stopped 가 남지 않는다
        assert a.batches.finish_cancel_if_settled(bid)


def test_pg_add_item_and_finish_pause_together_keep_one_truth(pg2):
    a, b = pg2
    outcomes = set()
    for _ in range(30):
        bid = _batch(a, n=1)
        a.batches.set_item_status(bid, 0, "Succeeded")
        a.batches.set_status(bid, "Pausing")
        got = _together(lambda: a.batches.add_item(bid, {"storage": "s1", "target": "new"}),
                        lambda: b.batches.finish_pause_if_settled(bid))
        assert got[1] == "Completed", got
        outcomes.add(got[0] if got[0] == PAUSING else "added")
        # 끄는 중엔 거부, 끝난 뒤면 「끝난 배치에 추가」(라우트가 다시 굴린다) -- 끄는 중에 받아들여 갇히는 일은 없다
        assert len(_items(a, bid)) == (1 if got[0] == PAUSING else 2)
    assert outcomes


@pytest.mark.parametrize("stop", ["pause", "cancel"])
@pytest.mark.parametrize("rerun", ["failed", "chosen"])
def test_pg_stop_pressed_during_a_rerun_never_deadlocks(pg2, monkeypatch, stop, rerun):
    """재실행은 항목을 하나씩 고치고 멈춤은 모든 항목을 seq 순으로 잠근다 -- 재실행이 실패한 순서·고른 순서로 잠그면 엇갈려 교착(500)이 났다.
    재실행이 항목 몇 개를 쥔 순간에 멈춤을 시작시켜 늘 같은 자리에서 겹치게 한다."""
    import random
    import threading
    import time
    a, b = pg2
    for scan in ("indexscan", "indexonlyscan", "bitmapscan"):      # 읽는 순서가 힙(= 끝난) 순서가 되게 -- 계획이 바뀌면 나오는 모양이다
        b.db.execute(f"SET enable_{scan} = off")
    bid = _batch(a, n=40)
    order = list(range(40))
    random.Random(7).shuffle(order)
    for seq in order:
        a.batches.set_item_status(bid, seq, "Failed", reason_code="x")
    a.batches.bump_counts(bid, failed=40)
    started, n = threading.Event(), [0]

    def slow(real):
        def run(sql, *args, **kw):
            out = real(sql, *args, **kw)
            if "UPDATE batch_items" in sql:
                n[0] += 1
                if n[0] == 10:
                    started.set()
                    time.sleep(0.3)                                                    # 멈춤이 앞쪽 항목을 잠글 시간
            return out
        return run
    monkeypatch.setattr(b.db, "execute", slow(b.db.execute))
    monkeypatch.setattr(b.db, "execute_count", slow(b.db.execute_count))

    def stopping():
        assert started.wait(10)
        return (a.batches.begin_pause(bid, actor="x") if stop == "pause"
                else a.batches.begin_cancel(bid, from_states=("Running",)))
    got = _together(lambda: b.batches.reset_failed_items(bid) if rerun == "failed"
                    else len(b.batches.reset_items_to_queued(bid, order)), stopping)
    assert got == [40, True], got


@pytest.mark.parametrize("net", ["bar", "requeue"])
def test_pg_the_bulk_nets_lock_items_in_seq_order(pg2, monkeypatch, net):
    """남은 항목을 한꺼번에 고치는 그물 둘(취소의 장벽 · 남은 Stopped 되돌리기)도 다른 항목 쓰기처럼 seq 순으로 잠근다. 조건에 맞는 행을
    물리 순서로 잠그는 UPDATE 하나로 두면, 모든 항목을 seq 순으로 잠그는 편집·멈춤과 엇갈려 교착(40P01 -- API 500)이 났다."""
    import threading
    import time
    a, b = pg2
    bid = _batch(a, n=40, status="Cancelling" if net == "bar" else "Running")
    for seq in reversed(range(40)):                                                    # 물리 순서 = seq 의 역순
        a.batches.set_item_status(bid, seq, "Queued" if net == "bar" else "Stopped")
    for scan in ("indexscan", "indexonlyscan", "bitmapscan"):                          # 색인을 타는 계획이면 우연히 seq 순이 된다
        a.db.execute(f"SET enable_{scan} = off")
    half, real = threading.Event(), b.db.query

    def slow(sql, *args, **kw):
        # 다른 항목 쓰기가 앞쪽 절반을 seq 순으로 쥔 순간을 만든다
        if "FOR UPDATE" in sql and "batch_items" in sql and not half.is_set():
            real("SELECT seq FROM batch_items WHERE batch_id = :b AND seq < 20 ORDER BY seq FOR UPDATE", {"b": bid})
            half.set()
            time.sleep(0.5)
        return real(sql, *args, **kw)
    monkeypatch.setattr(b.db, "query", slow)

    def editing():
        with b.db.transaction():
            return b.batches._lock_items_then_batch(bid, with_items=False)[0]["batch_id"]

    def sweeping():
        assert half.wait(10)
        return (a.batches.bar_queued_if_cancelling if net == "bar" else a.batches.requeue_stopped_items)(bid)
    assert _together(editing, sweeping) == [bid, 40]
