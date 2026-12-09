"""미리보기 생략 배치의 orchestrator·대기열 규칙(2026-12-08 dms-k8s 91472de0·dddb2903, 2026-12-09 ssc 이식 --
batch_orchestrator 모듈 docstring 「미리보기 생략」).

- Previewing: 생략 유효 ∧ Queued 있음 ∧ PreviewRunning·도장 없는 ConfirmPending 없음 → 아무것도 만들지 않고 동의 절 CAS + 감사
  batch/skip_preview_run 으로 Running. 넘김 CAS 0 행이 같은 회차 연속 3회면 미리보기 경로로 물러선다(정체 없음).
- Running: 생략 유효면 Queued 를 슬롯만큼 바로 만들고(도장 찍힌 ConfirmPending 이 슬롯을 먼저), 미리보기를 실제로 거치는
  자식이 보이면 Previewing 으로 되돌린다. 생략이 무효면 기존과 같다.
- 보류는 회차마다 경고 한 번(_SKIP_HELD_ROUND -- _HELD_ROUND 와 섞지 않는다). ssc 고유 보류 둘(요청자 자격·경로 바인딩)도 같은
  물러섬이다.
- 진행 중 생략 배치에 항목이 새로 대기열에 들어가면 Running 을 유지하고 같은 트랜잭션에 감사 batch/skip_preview_items_queued.
- 수렴: stepper·orchestrator 를 함께 돈 다중 틱에서 물러선 자식·브레이크가 섞여도 Completed 로 끝나고 넘김 감사 수에 상한이
  있다(핑퐁 없음).

ssc 픽스처: 생략 배치는 요청자 ops(env 특권 목록 + 활성 관리자) + 세션이고, 켤 때처럼 스토리지 경로 바인딩
(skip_preview_binding)을 찍는다 -- 둘 중 하나라도 빠지면 ssc 고유 단계(skip_preview_requester_not_privileged·
auto_confirm_storage_changed)에서 보류된다(그 두 경우는 보류 매트릭스가 따로 고정한다).
"""
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from dms import batch_orchestrator
from dms.batch_orchestrator import BatchOrchestrator
from dms.config import Settings
from dms.domain import DataJobState, RequestState
from dms.execution import StubExecutionAdapter
from dms.repositories import Repositories
from dms.stepper import JobStepper

TOKEN = {"Authorization": "Bearer tok-shared"}
SYNC = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}
RM_ITEM = {"storage": "s1", "target": "old"}
_MARKS = ("_HELD_ROUND", "_SKIP_HELD_ROUND", "_TRANSITION_LOST")


class _S:
    preview_ttl_seconds = 86400
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})
    agent_report_stale_seconds = 300
    artifact_base_uri = "file:///art"
    vcjob_ttl_seconds = 86400


@pytest.fixture(autouse=True)
def _fresh_marks():
    # 보류·넘김 표식은 모듈 수준(틱마다 새 인스턴스) -- 테스트끼리 새지 않게 비운다. 수정 전 코드에는 없는 이름이 있어 getattr 로
    # 가린다(그때의 실패가 픽스처 오류가 아니라 각 시험의 단언으로 드러나게).
    for name in _MARKS:
        d = getattr(batch_orchestrator, name, None)
        if d is not None:
            d.clear()
    yield
    for name in _MARKS:
        d = getattr(batch_orchestrator, name, None)
        if d is not None:
            d.clear()


def _seed(repos):
    if repos.accounts.get("ops") is None:
        repos.accounts.create("ops", "p", "admin", actor="t")
    for name in ("s1", "s2"):
        if repos.storages.get(name) is None:
            repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                                  backend_type="cephfs", actor="t")


@pytest.fixture
def repos(db):
    r = Repositories(db)
    _seed(r)
    return r


def _binding(repos, items):
    from dms.batch_scheduler import storage_binding
    return storage_binding(repos, [{"payload": it} for it in items])


def _batch(repos, *, status="Previewing", n=2, op="sync", auto_by="ops", skip_by="ops", mc=2, options=None,
           requester="ops", auth="session", bind=True):
    """생략 배치(기본: 켠 사람·요청자 ops, 세션, 켤 때처럼 스토리지 경로 바인딩). bind=False 면 바인딩 없는 행."""
    item = SYNC if op == "sync" else RM_ITEM
    key = "destination" if op == "sync" else "target"
    items = [{**item, key: f"{item[key]}{i}"} for i in range(n)]
    if options is None:
        options = {"recursive": True} if op == "rm" else {}
    binding = _binding(repos, items) if skip_by is not None and bind else None
    return repos.batches.create(operation=op, requester_id=requester, actor=requester, max_concurrency=mc,
                                options=options, items=items, note=None, status=status, auth_method=auth,
                                auto_confirm_by=auto_by, skip_preview_by=skip_by, skip_preview_binding=binding)


def _child(repos, bid, seq, state, *, stamped=False, fp="sha256:fp"):
    """배치 항목 seq 를 materialize 하고 자식 잡을 state 로 만든다(ConfirmPending 은 미리보기 지문, stamped 면 확인 도장)."""
    payload = repos.batches.get_item(bid, seq)["payload"]
    rid = repos.requests.create(operation="sync", requester_id="ops", actor="ops", resource_key=f"k-{uuid.uuid4().hex}",
                                payload=payload, priority="mid", batch_id=bid, auth_method="session")
    repos.batches.set_item_materialized(bid, seq, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination=payload["destination"],
                                     options={}, tool="dsync", worker_pool={}, precondition={}, actor="planner")
    if state == "ConfirmPending":
        repos.data_jobs.set_preview(jid, fingerprint=fp, expires_at="2099-01-01T00:00:00Z", artifact_uri="x",
                                    summary={"files": 1, "bytes": None, "returncode": 0})
        if stamped:
            repos.data_jobs.set_confirmed(jid, fp)
    if state != "Pending":
        repos.data_jobs.set_job_state(jid, DataJobState(state), actor="stepper")
    return rid, jid


def _orch(repos, settings=None):
    return BatchOrchestrator(repos, settings=settings or _S())


def _audit(db, operation):
    return db.query("SELECT target_key, actor, before_state, after_state FROM audit_log "
                    "WHERE mutation_class = 'batch' AND operation = :o ORDER BY id", {"o": operation})


def _events(db, kind):
    return db.query("SELECT severity, message FROM events WHERE event_type = :t ORDER BY id", {"t": kind})


def _children(db, bid):
    return db.query_one("SELECT COUNT(*) AS n FROM requests WHERE batch_id = :b", {"b": bid})["n"]


# --- Previewing 넘김 -------------------------------------------------------------------------------------------------

def test_previewing_skip_batch_hands_over_to_running_first_without_creating_children(repos, db):
    bid = _batch(repos)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert _children(db, bid) == 0                                  # 그 틱에는 자식을 만들지 않는다
    [row] = _audit(db, "skip_preview_run")
    assert (row["target_key"], row["actor"]) == (bid, "system:skip-preview")
    assert json.loads(row["before_state"]) == {"status": "Previewing"}
    assert json.loads(row["after_state"]) == {"status": "Running", "skip_preview_by": "ops", "round_seq": 0,
                                              "items": 2, "queued": 2, "options": {}}
    assert [e["severity"] for e in _events(db, "batch_skip_preview_started")] == ["info"]
    assert _audit(db, "confirm") == []
    _orch(repos).run_once()                                         # 다음 틱: Running 에서 슬롯만큼 바로 만든다
    assert _children(db, bid) == 2
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.batches.get(bid)["preview_round"] == 0             # 확인 대기를 한 번도 거치지 않았다


def test_hand_over_audit_carries_the_round_of_the_last_rescan(repos, db):
    # round_seq = 같은 트랜잭션의 MAX(batch_rounds.round_seq) -- 사람의 :rescan 회차 경계(_rescan_locked)와 맞물린다.
    bid = _batch(repos, status="Completed", n=1)
    repos.batches.set_item_status(bid, 0, "Succeeded")
    assert repos.batches.rescan_if_terminal(bid, actor="ops")["status"] == "Previewing"
    _orch(repos).run_once()
    [row] = _audit(db, "skip_preview_run")
    assert json.loads(row["after_state"])["round_seq"] == 1
    assert repos.batches.current_round_seq(bid) == 1


def test_previewing_without_queued_items_does_not_hand_over(repos, db):
    # Queued 가 없으면 「실행 시작」 감사를 남기지 않는다 -- 기존 갈래(실행 중 자식만이면 Running 복귀, 도장 자식이면 확인 대기).
    bid = _batch(repos, n=1)
    _child(repos, bid, 0, "Executing")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running"            # 기존 갈래(set_status_if) -- 감사 없음
    assert _audit(db, "skip_preview_run") == []
    bid2 = _batch(repos, n=1)
    _child(repos, bid2, 0, "ConfirmPending", stamped=True)
    _orch(repos).run_once()
    assert repos.batches.get(bid2)["status"] == "PreviewReady"
    assert _audit(db, "skip_preview_run") == []


@pytest.mark.parametrize("state, stamped", [("PreviewRunning", False), ("ConfirmPending", False)])
def test_previewing_with_a_child_going_through_the_preview_does_not_hand_over(repos, db, state, stamped):
    bid = _batch(repos, n=2)
    _child(repos, bid, 0, state, stamped=stamped)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert _audit(db, "skip_preview_run") == []
    assert _children(db, bid) == 2                                  # 기존 갈래가 Queued 를 미리보기 경로로 만든다


def test_previewing_with_only_a_stamped_confirmpending_hands_over(repos, db):
    bid = _batch(repos, n=2)
    _rid, jid = _child(repos, bid, 0, "ConfirmPending", stamped=True)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running" and len(_audit(db, "skip_preview_run")) == 1
    _orch(repos).run_once()                                         # Running: 도장 자식 컨펌 + 남은 슬롯에 Queued
    assert repos.data_jobs.get_job(jid)["state"] == "Executing"
    assert _children(db, bid) == 2


def test_an_old_job_row_on_a_request_does_not_stall_the_hand_over(repos, db):
    # 1차 설계의 정체 재현: 요청에 옛 ConfirmPending 잡 + 최신 Executing 잡 -- Python(최신 잡 하나)과 SQL 이 갈리지 않는다.
    bid = _batch(repos, n=2)
    rid, old = _child(repos, bid, 0, "ConfirmPending")
    db.execute("UPDATE data_jobs SET created_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": old})
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    new = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination="b0", options={}, tool="dsync",
                                     worker_pool={}, precondition={}, actor="planner")
    repos.data_jobs.set_job_state(new, DataJobState.EXECUTING, actor="stepper")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running" and len(_audit(db, "skip_preview_run")) == 1


# --- Running 분기 ----------------------------------------------------------------------------------------------------

def test_running_skip_batch_materializes_queued_after_stamped_children_take_their_slots(repos, db):
    bid = _batch(repos, status="Running", n=4, mc=2)
    _rid, stamped = _child(repos, bid, 0, "ConfirmPending", stamped=True)
    _orch(repos).run_once()
    assert repos.data_jobs.get_job(stamped)["state"] == "Executing"
    assert _children(db, bid) == 2                                  # 슬롯 2 = 도장 자식 1 + Queued 1
    assert repos.batches.get(bid)["status"] == "Running"


def test_running_skip_batch_keeps_running_with_pending_and_preflight_children(repos, db):
    bid = _batch(repos, status="Running", n=3, mc=3)
    _child(repos, bid, 0, "Pending")
    _child(repos, bid, 1, "Preflight")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert _children(db, bid) == 3


@pytest.mark.parametrize("state, stamped", [("PreviewRunning", False), ("ConfirmPending", False)])
def test_running_skip_batch_reverts_when_a_child_goes_through_the_preview(repos, db, state, stamped):
    bid = _batch(repos, status="Running", n=2)
    _child(repos, bid, 0, state, stamped=stamped)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert _children(db, bid) == 1


def test_running_without_skip_behaves_like_before(repos, db):
    # 생략이 꺼진 배치의 Running 분기는 기존 그대로 -- Queued 가 보이면 만들지 않고 Previewing 으로 되돌린다.
    bid = _batch(repos, status="Running", n=1, skip_by=None)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing" and _children(db, bid) == 0


def test_running_skip_batch_with_a_moved_storage_reverts_and_does_not_materialize(repos, db):
    # (ssc) 경로 바인딩: 켤 때의 경로와 지금 경로가 다르면 생략 무효 -- Running 분기는 기존처럼 Queued 를 만들지 않고 되돌린다.
    bid = _batch(repos, status="Running", n=1)
    db.execute("UPDATE storages SET managed_root = '/s1/elsewhere' WHERE storage_name = 's1'")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing" and _children(db, bid) == 0


# --- 보류 ------------------------------------------------------------------------------------------------------------

def _off(**kw):
    return type("S2", (_S,), kw)()


@pytest.mark.parametrize("setup, settings, kw, reason", [
    ("UPDATE accounts SET role = 'user' WHERE username = 'ops'", None, {}, "auto_confirm_not_admin"),
    ("UPDATE accounts SET disabled = 1 WHERE username = 'ops'", None, {}, "auto_confirm_not_admin"),
    (None, {"allow_privileged_requesters": False}, {}, "auto_confirm_privileged_disabled"),
    (None, {"privileged_requesters": frozenset()}, {}, "auto_confirm_not_privileged"),
    ("UPDATE batches SET options = '{}' WHERE operation = 'rm'", None, {}, "rm_recursive_required"),
    ("UPDATE batches SET auto_confirm_by = 'ops2'", None, {}, "skip_preview_without_auto_confirm"),
    ("UPDATE batches SET operation = 'scan'", None, {}, "skip_preview_sync_rm_only"),
    # ssc 고유 둘: 경로 바인딩(켠 뒤 경로가 바뀜·바인딩 없는 행)과 배치 요청자의 지금 자격(목록 밖·토큰 배치)
    ("UPDATE storages SET managed_root = '/s1/elsewhere' WHERE storage_name = 's1'", None, {},
     "auto_confirm_storage_changed"),
    (None, None, {"bind": False}, "auto_confirm_storage_changed"),
    (None, None, {"requester": "ops2"}, "skip_preview_requester_not_privileged"),
    (None, None, {"auth": "token"}, "skip_preview_requester_not_privileged"),
])
def test_held_skip_batch_takes_the_preview_path_and_warns_once_per_round(repos, db, setup, settings, kw, reason):
    if repos.accounts.get("ops2") is None:
        repos.accounts.create("ops2", "p", "admin", actor="t")
    bid = _batch(repos, op="rm", **kw)
    if setup:
        db.execute(setup)
    orch_settings = _off(**settings) if settings else _S()
    _orch(repos, orch_settings).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"         # 넘기지 않았다
    # 기존 Previewing 갈래가 돌았다 -- 미리보기 경로로 자식을 만들거나(옵션이 무효면 그 항목을 거부)
    assert all(it["status"] != "Queued" for it in repos.batches.list_items(bid))
    _orch(repos, orch_settings).run_once()
    assert repos.batches.get(bid)["status"] != "Running"
    assert _audit(db, "skip_preview_run") == []
    held = _events(db, "batch_skip_preview_held")
    assert len(held) == 1 and held[0]["severity"] == "warning" and reason in held[0]["message"], held


def test_root_grant_revoked_outside_the_env_list_holds(repos, db):
    repos.accounts.create("ops2", "p", "admin", actor="t")
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops2'")
    bid = _batch(repos, auto_by="ops2", skip_by="ops2")
    db.execute("UPDATE accounts SET root_granted = 0 WHERE username = 'ops2'")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing" and _audit(db, "skip_preview_run") == []
    assert "auto_confirm_not_privileged" in _events(db, "batch_skip_preview_held")[0]["message"]


def test_root_granted_enabler_outside_the_env_list_hands_over(repos, db):
    # env 목록 밖이어도 부여(root_granted)가 있으면 넘긴다 -- SQL 동의 절의 root_granted 갈래.
    repos.accounts.create("ops2", "p", "admin", actor="t")
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops2'")
    bid = _batch(repos, auto_by="ops2", skip_by="ops2")
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    [row] = _audit(db, "skip_preview_run")
    assert json.loads(row["after_state"])["skip_preview_by"] == "ops2"


def test_two_held_rounds_warn_twice_even_with_an_auto_confirm_hold_in_between(repos, db):
    # _HELD_ROUND(키 preview_round)와 섞이면 물러선 회차의 PreviewReady 가 남긴 표식 때문에 다음 회차 경고가 빠진다.
    bid = _batch(repos, n=1)
    db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
    orch = _orch(repos)
    orch.run_once()                                                  # 회차 0: 생략 보류 경고 + 미리보기 경로(자식 생성)
    _plan_new_children(repos, bid)
    item = repos.batches.list_items(bid)[0]
    job = repos.data_jobs.list_jobs(request_id=item["request_id"])[0]
    repos.data_jobs.set_preview(job["job_id"], fingerprint="sha256:x", expires_at="2099-01-01T00:00:00Z",
                                artifact_uri="x", summary={"files": 1})
    repos.data_jobs.set_job_state(job["job_id"], DataJobState.CONFIRM_PENDING, actor="stepper")
    orch.run_once()                                                  # → PreviewReady
    orch.run_once()                                                  # 자동 확인 보류 경고(_HELD_ROUND)
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert len(_events(db, "batch_auto_confirm_held")) == 1
    # 회차를 끝내고(취소) 사람이 :rescan -- 회차 1
    repos.data_jobs.set_job_state(job["job_id"], DataJobState.CANCELLED, actor="t")
    repos.requests.finalize_from_job(item["request_id"], DataJobState.CANCELLED, actor="t")
    repos.batches.set_item_status(bid, 0, "Cancelled")
    repos.batches.set_status(bid, "Cancelled")
    assert repos.batches.rescan_if_terminal(bid, actor="ops")["status"] == "Previewing"
    orch.run_once()
    held = _events(db, "batch_skip_preview_held")
    assert len(held) == 2
    assert held[0]["message"].startswith(f"batch {bid} round 0: ") and held[1]["message"].startswith(
        f"batch {bid} round 1: "), held


# --- 넘김 CAS 경합 ---------------------------------------------------------------------------------------------------

def test_brake_between_the_check_and_the_hand_over_leaves_it_previewing(repos, db, monkeypatch):
    bid = _batch(repos)
    real = repos.batches.enter_running_skipping_preview

    def brake_first(*a, **kw):
        assert repos.batches.disable_skip_preview(bid, actor="ops")
        return real(*a, **kw)
    monkeypatch.setattr(repos.batches, "enter_running_skipping_preview", brake_first)
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert _audit(db, "skip_preview_run") == [] and _children(db, bid) == 0
    assert [e["severity"] for e in _events(db, "batch_skip_preview_transition_lost")] == ["info"]


def test_a_permanently_lost_hand_over_falls_back_to_the_preview_path_on_the_third_tick(repos, db, monkeypatch):
    bid = _batch(repos)
    monkeypatch.setattr(repos.batches, "enter_running_skipping_preview", lambda *a, **kw: False)
    _orch(repos).run_once()
    _orch(repos).run_once()
    assert _children(db, bid) == 0 and repos.batches.get(bid)["status"] == "Previewing"
    _orch(repos).run_once()                                          # 3틱째: 기존 갈래로 -- 정체 없음
    assert _children(db, bid) == 2
    lost = _events(db, "batch_skip_preview_transition_lost")
    assert [e["severity"] for e in lost] == ["info", "warning"]
    assert lost[1]["message"].startswith(f"batch {bid} round 0: ")


def test_brake_with_previewing_and_unstamped_children_runs_nothing_unseen_and_converges(repos, db):
    # 진행 중 브레이크(:skip-preview-off): 물러선 자식(PreviewRunning)·도장 없는 미리보기(ConfirmPending)·승인된 실행 중 자식이
    # 섞인 Running 생략 배치. 브레이크 뒤 orchestrator 는 Previewing 으로 되돌리고 어느 미리보기도 도장 없이 실행하지 않는다. 미리보기가
    # 끝나면 그 회차는 PreviewReady → 자동 확인(같은 사람 -- 생략만 꺼졌다, 도장 둘) → 도장 자식 컨펌으로 끝난다(넘김 감사는 없다).
    bid = _batch(repos, status="Running", n=3, mc=3)
    _r0, previewing = _child(repos, bid, 0, "PreviewRunning")
    _r1, unstamped = _child(repos, bid, 1, "ConfirmPending")
    _r2, _granted = _child(repos, bid, 2, "Executing")
    assert repos.batches.disable_skip_preview(bid, actor="ops") is True
    _orch(repos).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"
    _orch(repos).run_once()                                          # PreviewRunning 이 남았다 -- 넘김도 확인 대기도 없다
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert repos.data_jobs.get_job(unstamped)["state"] == "ConfirmPending"
    repos.data_jobs.set_preview(previewing, fingerprint="sha256:r", expires_at="2099-01-01T00:00:00Z",
                                artifact_uri="x", summary={"files": 2})
    repos.data_jobs.set_job_state(previewing, DataJobState.CONFIRM_PENDING, actor="stepper")
    _orch(repos).run_once()                                          # → PreviewReady
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    _orch(repos).run_once()                                          # 자동 확인(도장 둘) → Running
    assert repos.batches.get(bid)["status"] == "Running"
    _orch(repos).run_once()                                          # 도장 자식 컨펌
    assert {repos.data_jobs.get_job(j)["state"] for j in (previewing, unstamped)} == {"Executing"}
    assert _audit(db, "skip_preview_run") == []
    [confirm] = _audit(db, "confirm")
    assert json.loads(confirm["after_state"])["stamped"] == 2 and confirm["actor"] == "system:auto-confirm"


def test_hand_over_sql_rejects_a_lost_qualification(repos, db):
    # 동의 절(같은 문장): 계정이 강등되면 0 행 -- Python 판정 뒤의 변화도 막는다.
    bid = _batch(repos)
    db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
    assert repos.batches.enter_running_skipping_preview(bid, by="ops", env_listed=True, summary={}) is False
    db.execute("UPDATE accounts SET role = 'admin' WHERE username = 'ops'")
    assert repos.batches.enter_running_skipping_preview(bid, by="ops2", env_listed=True, summary={}) is False
    assert repos.batches.enter_running_skipping_preview(bid, by="ops", env_listed=False, summary={}) is False
    db.execute("UPDATE batches SET operation = 'scan' WHERE batch_id = :b", {"b": bid})
    assert repos.batches.enter_running_skipping_preview(bid, by="ops", env_listed=True, summary={}) is False
    db.execute("UPDATE batches SET operation = 'sync' WHERE batch_id = :b", {"b": bid})
    assert repos.batches.enter_running_skipping_preview(bid, by="ops", env_listed=True, summary={}) is True
    assert repos.batches.enter_running_skipping_preview(bid, by="ops", env_listed=True, summary={}) is False
    assert len(_audit(db, "skip_preview_run")) == 1


# --- 대기열 감사·Running 유지(라우트) ---------------------------------------------------------------------------------

def _app(db):
    from dms.api.app import create_app
    app = create_app(Settings.from_env({
        "DMS_DATABASE_URL": "unused", "DMS_SHARED_TOKEN": "tok-shared", "DMS_ADMIN_TOKEN": "tok-admin",
        "DMS_SESSION_SECRET": "sess", "DMS_ALLOW_PRIVILEGED_REQUESTERS": "true",
        "DMS_PRIVILEGED_REQUESTERS": "ops"}), db)
    _seed(app.state.repos)
    return app


def _login(client, username="ops"):
    from dms.api.password_transport import seal_with_info
    if client.app.state.repos.accounts.get(username) is None:
        client.app.state.repos.accounts.create(username, "p", "admin", actor="t")
    info = client.get("/api/auth/transport-key").json()
    r = client.post("/api/auth/login", json={
        "username": username, "password_enc": seal_with_info(info, "p", purpose="login", username=username)})
    assert r.status_code == 200, r.text


def _api_batch(client, *, status="Running", skip=True, n=2):
    return _batch(client.app.state.repos, status=status, n=n, skip_by="ops" if skip else None)


def test_adding_an_item_to_a_running_skip_batch_keeps_running_and_audits_in_the_same_transaction(db):
    client = TestClient(_app(db))
    _login(client)
    bid = _api_batch(client)
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination": "late"})
    assert r.status_code == 202 and r.json()["status"] == "Running", r.text
    [a] = _audit(db, "skip_preview_items_queued")
    assert (a["target_key"], a["actor"], a["before_state"]) == (bid, "ops", None)
    assert json.loads(a["after_state"]) == {"via": "add", "seqs": [2], "count": 1, "operation": "sync",
                                            "skip_preview_by": "ops", "status": "Running"}
    # 검증 실패로 롤백되면 감사 행도 없다(같은 트랜잭션) -- 생략 배치는 바인딩 밖 스토리지가 먼저 걸린다(ssc).
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination_storage": "other"})
    assert r.status_code == 422
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination": "/abs"})
    assert r.status_code == 422
    assert len(_audit(db, "skip_preview_items_queued")) == 1


def test_edit_and_reruns_on_a_skip_batch_audit_each_route(db):
    client = TestClient(_app(db))
    _login(client)
    repos = client.app.state.repos
    bid = _api_batch(client, n=3)
    r = client.put(f"/api/admin/batches/{bid}/items/0", json={**SYNC, "destination": "edited"})
    assert r.status_code == 200, r.text
    assert repos.batches.get(bid)["status"] == "Running"
    for seq in (1, 2):
        repos.batches.set_item_status(bid, seq, "Failed")
    r = client.post(f"/api/admin/batches/{bid}/items:rerun", json={"seqs": [1]})
    assert r.status_code == 200 and r.json()["status"] == "Running", r.text
    r = client.post(f"/api/admin/batches/{bid}:rerun-failed")
    assert r.status_code == 200 and r.json()["status"] == "Running", r.text
    rows = [json.loads(a["after_state"]) for a in _audit(db, "skip_preview_items_queued")]
    assert [(r["via"], r["seqs"], r["count"]) for r in rows] == [("update", [0], 1), ("rerun", [1], 1),
                                                                  ("rerun_failed", [2], 1)]
    assert {a["actor"] for a in _audit(db, "skip_preview_items_queued")} == {"ops"}


def test_queued_audit_caps_the_seq_list_but_counts_everything(repos, db):
    # 실패분 재실행 수천 건에서 감사 행이 커지지 않게 seqs 는 앞 200 개, count 는 전체 수.
    bid = _batch(repos, status="Completed", n=205, mc=2)
    db.execute("UPDATE batch_items SET status = 'Failed' WHERE batch_id = :b", {"b": bid})
    assert repos.batches.reset_failed_items(bid, queued_audit_actor="ops") == 205
    [a] = _audit(db, "skip_preview_items_queued")
    after = json.loads(a["after_state"])
    assert after["count"] == 205 and after["seqs"] == list(range(200)) and after["via"] == "rerun_failed"


def test_repository_callers_without_an_actor_write_no_queued_audit(repos, db):
    # 라우트 밖 호출자(시험 픽스처·다른 저장소 경로)는 actor 를 넘기지 않는다 -- 감사 행 없음(기존 호출 모양 그대로).
    bid = _batch(repos, status="Completed", n=2)
    db.execute("UPDATE batch_items SET status = 'Failed' WHERE batch_id = :b", {"b": bid})
    assert repos.batches.reset_items_to_queued(bid, [0]) == [0]
    assert repos.batches.reset_failed_items(bid) == 1
    assert repos.batches.add_item(bid, {**SYNC, "destination": "x"}) == 2
    assert _audit(db, "skip_preview_items_queued") == []


def test_held_skip_batch_still_returns_to_previewing_on_a_new_item_but_audits(db):
    client = TestClient(_app(db))
    _login(client)
    bid = _api_batch(client)
    db.execute("UPDATE batches SET auto_confirm_by = NULL WHERE batch_id = :b", {"b": bid})   # 불변식 위반 -- 보류
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination": "late"})
    assert r.status_code == 202 and r.json()["status"] == "Previewing"
    assert len(_audit(db, "skip_preview_items_queued")) == 1        # 켜진 배치에 들어간 사실은 남긴다


def test_preview_ready_skip_batch_returns_to_previewing_on_a_new_item(db):
    # 생략이 유효해도 PreviewReady(물러선 회차의 확인 대기)는 Previewing 으로 -- orchestrator 가 다시 넘긴다.
    client = TestClient(_app(db))
    _login(client)
    bid = _api_batch(client, status="PreviewReady")
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination": "late"})
    assert r.status_code == 202 and r.json()["status"] == "Previewing"


def test_plain_and_scan_batches_write_no_queued_audit(db):
    client = TestClient(_app(db))
    _login(client)
    repos = client.app.state.repos
    plain = _api_batch(client, skip=False)
    r = client.post(f"/api/admin/batches/{plain}/items", json={**SYNC, "destination": "late"})
    assert r.status_code == 202 and r.json()["status"] == "Previewing"     # 기존 그대로
    scan = repos.batches.create(operation="scan", requester_id="ops", actor="ops", max_concurrency=1, options={},
                                items=[{"storage": "s1", "target": "a"}], note=None, status="Running",
                                auth_method="session")
    assert client.post(f"/api/admin/batches/{scan}/items", json={"storage": "s1", "target": "b"}).status_code == 202
    assert _audit(db, "skip_preview_items_queued") == []


def test_terminal_skip_batch_revived_by_an_added_item_goes_through_previewing_then_hands_over(db):
    client = TestClient(_app(db))
    _login(client)
    repos = client.app.state.repos
    bid = _api_batch(client, status="Completed", n=1)
    repos.batches.set_item_status(bid, 0, "Succeeded")
    r = client.post(f"/api/admin/batches/{bid}/items", json={**SYNC, "destination": "late"})
    assert r.status_code == 202 and r.json()["status"] == "Previewing"
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert len(_audit(db, "skip_preview_run")) == 1 and len(_audit(db, "skip_preview_items_queued")) == 1


# --- 자동 확인 이벤트 문구(dddb2903) ----------------------------------------------------------------------------------

def test_fallen_back_round_auto_confirm_messages_name_the_round_and_the_preview_pass(repos, db):
    # 같은 배치의 생략 보류(round = 회차)와 자동 확인(같은 회차 + 미리보기 차수)이 같은 카운터로 「round N」을 말한다.
    bid = _batch(repos, status="PreviewReady", n=1)
    _child(repos, bid, 0, "ConfirmPending")
    db.execute("UPDATE batches SET preview_round = 3 WHERE batch_id = :b", {"b": bid})
    _orch(repos).run_once()
    [done] = _events(db, "batch_auto_confirmed")
    assert done["message"].startswith(f"batch {bid} round 0 (preview pass 3): auto-confirmed 1/1 "), done


# --- 수렴(stepper + orchestrator 다중 틱) -----------------------------------------------------------------------------

def _wp():
    return {"tool": "dsync", "identity": {"uid": 0, "gid": 0, "username": "ops", "groups": [], "privileged": True},
            "candidates": {"primary": ["n1"]}, "process_count": 8, "queue": "dms-data", "priority_class": "dms-mid"}


def _plan_new_children(repos, bid):
    """planner 흉내: 잡이 아직 없는 자식 요청에 Pending 잡을 만든다(root 배치 자식 -- 요청자 ops 가 자격 있음)."""
    for item in repos.batches.list_items(bid):
        rid = item.get("request_id")
        if item["status"] != "Materialized" or not rid or repos.data_jobs.list_jobs(request_id=rid):
            continue
        p = repos.requests.get(rid)["payload"]
        repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
        repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
        plan = repos.data_jobs.create_plan(rid, actor="planner")
        repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage=p["source_storage"],
                                   source=p["source"], destination_storage=p["destination_storage"],
                                   destination=p["destination"], options={}, tool="dsync", worker_pool=_wp(),
                                   precondition={}, actor="planner")


def _simulate(repos, bid, adapter, *, ticks=40, on_tick=None):
    orch, seen = BatchOrchestrator(repos, settings=_S()), []
    for n in range(ticks):
        if on_tick is not None:
            on_tick(n)
        orch.run_once()
        _plan_new_children(repos, bid)
        JobStepper(repos, adapter, settings=_S()).run_once()
        status = repos.batches.get(bid)["status"]
        seen.append(status)
        if status == "Completed":
            break
    return seen


def _flips(seen):
    """Previewing ↔ Running 왕복 수(핑퐁 탐지)."""
    pairs = list(zip(seen, seen[1:]))
    return sum(1 for a, b in pairs if {a, b} == {"Previewing", "Running"})


def test_skip_batch_completes_without_ever_waiting_for_a_confirm(repos, db):
    bid = _batch(repos, n=3, mc=3)
    seen = _simulate(repos, bid, StubExecutionAdapter())
    assert seen[-1] == "Completed" and "PreviewReady" not in seen
    b = repos.batches.get(bid)
    assert (b["succeeded_count"], b["preview_round"]) == (3, 0)
    assert len(_audit(db, "skip_preview_run")) == 1 and _audit(db, "confirm") == []
    for item in repos.batches.list_items(bid):
        job = repos.data_jobs.list_jobs(request_id=item["request_id"])[0]
        assert job["skip_preview_grant"]["by"] == "ops" and job["preview_fingerprint"] is None


def test_a_fallen_back_child_still_converges_to_completed(repos, db, monkeypatch):
    # 자식 하나의 승인이 경합으로 0 행(미리보기로 물러섬) -- 회차는 미리보기 → PreviewReady → 자동 확인 → Running 으로 마저
    # 끝나고, 넘김 감사 행 수에 상한이 있다(핑퐁 없음).
    bid = _batch(repos, n=3, mc=3)
    real = repos.data_jobs.enter_execution_skipping_preview
    victim = {}

    def lose_once(job_id, **kw):
        if not victim:
            victim["job"] = job_id
            return False
        return real(job_id, **kw)
    monkeypatch.setattr(repos.data_jobs, "enter_execution_skipping_preview", lose_once)
    seen = _simulate(repos, bid, StubExecutionAdapter())
    assert seen[-1] == "Completed", seen
    assert repos.batches.get(bid)["succeeded_count"] == 3
    assert 1 <= len(_audit(db, "skip_preview_run")) <= 2
    assert len(_audit(db, "confirm")) == 1                           # 물러선 자식은 자동 확인 경로로
    assert _flips(seen) <= 3, seen
    vj = repos.data_jobs.get_job(victim["job"])
    assert vj["skip_preview_grant"] is None and vj["confirmed_fingerprint"] is not None


def test_brake_mid_run_with_previewing_children_converges_through_the_auto_confirm(repos, db):
    # 진행 중 「미리보기 생략 끄기」: 이미 승인된 자식은 끝까지 돌고, 아직 승인 전인 자식(Preflight·Pending)은 미리보기로 물러선다
    # -- 회차는 PreviewReady → 자동 확인(같은 사람, 생략만 꺼졌다) → Running → 도장 자식 컨펌으로 끝난다.
    bid = _batch(repos, n=4, mc=2)
    adapter = StubExecutionAdapter()
    braked = {}

    def brake_after_first_grant(_n):
        granted = db.query_one("SELECT COUNT(*) AS n FROM data_jobs WHERE skip_preview_grant IS NOT NULL")["n"]
        if granted >= 1 and not braked:
            braked["at"] = granted
            assert repos.batches.disable_skip_preview(bid, actor="ops") is True
    seen = _simulate(repos, bid, adapter, ticks=60, on_tick=brake_after_first_grant)
    assert seen[-1] == "Completed", seen
    b = repos.batches.get(bid)
    assert b["succeeded_count"] == 4 and b["skip_preview_by"] is None and b["auto_confirm_by"] == "ops"
    grants = db.query_one("SELECT COUNT(*) AS n FROM data_jobs WHERE skip_preview_grant IS NOT NULL")["n"]
    stamped = db.query_one("SELECT COUNT(*) AS n FROM data_jobs WHERE confirmed_fingerprint IS NOT NULL")["n"]
    assert grants >= 1 and stamped >= 1 and grants + stamped == 4     # 자식마다 근거는 승인 또는 도장 하나
    assert len(_audit(db, "skip_preview_run")) == 1 and len(_audit(db, "confirm")) >= 1
    assert _flips(seen) <= 3, seen
