"""미리보기 생략 배치 자식의 stepper 결정점(2026-12-08 dms-k8s 91472de0, 2026-12-09 ssc 이식 -- JobStepper._skip_preview ·
DataJobsRepository.enter_execution_skipping_preview).

생략 배치(batches.skip_preview_by = auto_confirm_by)의 sync·rm 자식은 Preflight 가 성공한 바로 그 지점에서 원자 승인을 받아
PreviewRunning·ConfirmPending 없이 Executing 으로 간다(그 뒤는 확인받은 자식과 같다 -- exec_preflight → 실행). 판정은 payload 가
아니라 배치 행·계정·요청 행·Materialized 연결·요청의 잡 행 수로만 하고, 하나라도 어긋나면 지금처럼 미리보기를 낸다(물러서는 방향이
늘 안전 쪽 -- 취소와 겹치면 Cancelled). ssc 는 k8s 의 컨펌 관문 재확인(recheck_request)이 없다 -- 결정점 실패는 Rejected 를 만들지
않는다(T-C2).

ssc 고유(이식 설계 §5-2): 승인 틱은 LDAP 를 부르지 않고(T-L1·T-L6), D1/D2 는 승인 뒤 첫 제출(exec_preflight)부터 그대로 돈다 --
서킷·간격·streak·3회 종단(T-L2..T-L4), 물러섬 이벤트는 감속(T-L5). 신원 불변(T-I1)·요청자 자격 상실 = 생략 보류 → 미리보기 → 자동
확인(T-I2)·켠 사람 자격 상실(T-I3)·confirm 동의 절 패리티(T-C1)·요청 종단 승인 0(T-Q1)·승인 뒤 관문 실패 = Failed(T-F1)·rm 종류
묶기 없음(T-G1)·claim 순환 공존(T-R1·T-R2)·PG FOR SHARE(§5-3).

LDAP 경로 시험의 자식은 요청자 자격 있는 배치에서 worker_pool.identity 를 직접 비 root(LDAP uid/gid + gids [10010])로 만든다(설계
§5-2 「LDAP 가짜」 -- 요청자 자격 상실로 강등된 자식은 이제 생략 보류라 이 경로에 오지 않는다). 리졸버·시계는 D1/D2 시험의 가짜를
쓴다(tests/test_stepper_supplementary_groups.py).
"""
import inspect
import itertools
import json
import uuid

import pytest

from dms import stepper as stepper_mod
from dms.batch_orchestrator import BatchOrchestrator, auto_confirm_hold
from dms.db import dump_json
from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter
from dms.identity import ResolvedIdentity
from dms.repositories import Repositories
from dms.stepper import JobStepper

from test_stepper_supplementary_groups import _Clock, _CountingResolver, _Mono, _fresh, _ident

SYNC = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}
ROOT = {"uid": 0, "gid": 0, "username": "ops", "groups": [], "privileged": True}
_keys = itertools.count()


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})
    vcjob_ttl_seconds = 86400
    planner_identity_grace_seconds = 300
    identity_supplementary_groups = True      # T-I2 의 planner 가 보조 gid 를 싣는다(운영 기본과 같다 -- D9)


@pytest.fixture(autouse=True)
def _fresh_throttle(monkeypatch):
    # 물러섬 이벤트 감속 표식(_throttle_marks)은 모듈 전역(프로세스 메모리)이다 -- 시험 사이에 새지 않게 비운다(T-L5).
    if getattr(stepper_mod, "_throttle_marks", None) is not None:
        monkeypatch.setattr(stepper_mod, "_throttle_marks", {})


class _Adapter(StubExecutionAdapter):
    """running 에 든 ref 는 늘 RUNNING(claim 상한을 채우는 장기 잡), 나머지는 스텁 기본."""

    def __init__(self):
        super().__init__()
        self.running = set()

    def poll(self, ref):
        if ref in self.running:
            return ExecStatus.RUNNING
        return super().poll(ref)


class _K:
    """실 DB + 스텁 어댑터 + D1/D2 가짜 리졸버·시계. tick 마다 새 JobStepper(컨트롤러와 같다)."""

    def __init__(self, db, users=None):
        self.db = db
        self.repos = Repositories(db)
        self.adapter = _Adapter()
        self.clock = _Clock()
        self.mono = _Mono()
        self.res = _CountingResolver(users if users is not None else
                                     {"alice": _fresh(), "bob": _fresh("bob", uid=10002)}, mono=self.mono)
        if self.repos.accounts.get("ops") is None:
            self.repos.accounts.create("ops", "p", "admin", actor="t")
        for name in ("s1", "s2"):
            if self.repos.storages.get(name) is None:
                self.repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                                           backend_type="cephfs", actor="t")

    def stepper(self, settings=None):
        return JobStepper(self.repos, self.adapter, settings=settings or _Settings(), identity_resolver=self.res,
                          clock=self.clock, monotonic=self.mono)

    def tick(self, settings=None):
        return self.stepper(settings).run_once()

    def job(self, jid):
        return self.repos.data_jobs.get_job(jid)

    def state(self, jid):
        return self.job(jid)["state"]

    def phases(self, jid):
        return [s.phase for s in self.adapter.submitted_specs() if s.job_id == jid]

    def spec(self, jid, phase):
        [s] = [s for s in self.adapter.submitted_specs() if s.job_id == jid and s.phase == phase]
        return s

    def transitions(self, jid):
        return [(t["from_state"], t["to_state"]) for t in self.repos.data_jobs.job_transitions(jid)]

    def events(self, kind, rid=None):
        rows = self.db.query("SELECT severity, message, request_id, payload FROM events WHERE event_type = :t "
                             "ORDER BY id", {"t": kind})
        out = []
        for r in rows:
            if rid is not None and r["request_id"] != rid:
                continue
            r["payload"] = json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]
            out.append(r)
        return out

    def updated_at(self, jid):
        return self.db.query_one("SELECT updated_at FROM data_jobs WHERE job_id = :j", {"j": jid})["updated_at"]

    def set_updated_at(self, jid, at):
        self.db.execute("UPDATE data_jobs SET updated_at = :a WHERE job_id = :j", {"a": at, "j": jid})


@pytest.fixture
def h(db):
    return _K(db)


def _binding(repos, items):
    from dms.batch_scheduler import storage_binding
    return storage_binding(repos, [{"payload": it} for it in items])


def _batch(h, *, op="sync", status="Running", auto_by="ops", skip_by="ops", n=1, requester="ops", auth="session",
           bind=True, owner=None):
    item = SYNC if op == "sync" else {"storage": "s1", "target": "old"}
    key = "destination" if op == "sync" else "target"
    items = [{**item, key: f"{item[key]}{i}"} for i in range(n)]
    binding = _binding(h.repos, items) if skip_by is not None and bind else None
    return h.repos.batches.create(operation=op, requester_id=requester, actor=requester, max_concurrency=2,
                                  options={"recursive": True} if op == "rm" else {}, items=items, note=None,
                                  status=status, auth_method=auth, auto_confirm_by=auto_by, skip_preview_by=skip_by,
                                  skip_preview_binding=binding, owner_username=owner)


def _wp(tool, ident=None):
    return {"tool": tool, "identity": dict(ROOT if ident is None else ident), "candidates": {"primary": ["n1"]},
            "process_count": 8, "queue": "dms-data", "priority_class": "dms-mid"}


def _child(h, bid, seq=0, *, op="sync", tool=None, materialize=True, payload_extra=None, job_op=None, ident=None,
           requester="ops"):
    """배치 항목 seq 의 자식(요청 + 계획 + Pending 잡)을 만든다. materialize=False 면 항목에 묶지 않는다(batch_id 만 단 요청)."""
    item = h.repos.batches.get_item(bid, seq)["payload"] if bid is not None else dict(SYNC)
    payload = {**item, **(payload_extra or {})}
    if op == "rm":
        payload["options"] = {"recursive": True}
    rid = h.repos.requests.create(operation=op, requester_id=requester, actor=requester,
                                  resource_key=f"k-{uuid.uuid4().hex}", payload=payload, priority="mid",
                                  batch_id=bid, auth_method="session")
    if materialize and bid is not None:
        assert h.repos.batches.set_item_materialized(bid, seq, rid)
    h.repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    h.repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    jid = _job(h, rid, op=job_op or op, tool=tool, payload=payload, ident=ident)
    return rid, jid


def _job(h, rid, *, op, tool=None, payload, ident=None):
    plan = h.repos.data_jobs.create_plan(rid, actor="planner")
    tool = tool or {"sync": "dsync", "rm": "drm", "scan": "dscan"}[op]
    if op == "sync":
        paths = dict(source_storage=payload["source_storage"], source=payload["source"],
                     destination_storage=payload["destination_storage"], destination=payload["destination"])
    else:
        paths = dict(storage_name=payload["storage"], target=payload["target"])
    return h.repos.data_jobs.create_job(rid, plan, operation=op, priority="mid", options=payload.get("options", {}),
                                        tool=tool, worker_pool=_wp(tool, ident), precondition={}, actor="planner",
                                        **paths)


def _to_preflight_success(h, jid, settings=None):
    """Pending → Preflight 한 틱. 다음 틱에 preflight 가 성공으로 읽힌다(스텁 기본)."""
    h.tick(settings)
    assert h.state(jid) == "Preflight"


def _assert_previewed(h, jid):
    job = h.job(jid)
    assert job["state"] == "PreviewRunning", job["state"]
    assert job["skip_preview_grant"] is None
    assert "preview" in h.phases(jid)


def _approve_directly(h, rid, jid, bid, op="sync"):
    h.repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    assert h.repos.data_jobs.enter_execution_skipping_preview(jid, request_id=rid, batch_id=bid, operation=op,
                                                              by="ops", env_listed=True) is True


# --- 승인 경로 -------------------------------------------------------------------------------------------------------

def test_skip_batch_child_goes_from_preflight_straight_to_executing_with_a_grant(h):
    bid = _batch(h)
    rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.tick()                                                         # Preflight 성공 → 원자 승인
    job = h.job(jid)
    assert job["state"] == "Executing"
    grant = job["skip_preview_grant"]
    assert set(grant) == {"batch_id", "by", "at", "round_seq", "env_listed"}
    assert (grant["batch_id"], grant["by"], grant["round_seq"], grant["env_listed"]) == (bid, "ops", 0, True)
    assert job["confirmed_fingerprint"] is None and job["preview_fingerprint"] is None
    assert set(job["phase_refs"]) == {"preflight"}                   # 미리보기 vcjob 은 없다
    assert h.phases(jid) == ["preflight"]
    assert h.transitions(jid)[-1] == ("Preflight", "Executing")
    assert h.transitions(jid).count(("Preflight", "Executing")) == 1
    h.tick()                                                         # Executing → exec_preflight(재점검) 제출
    assert h.phases(jid) == ["preflight", "exec_preflight"]
    h.tick()                                                         # 재점검 성공 → 실행 제출
    h.tick()                                                         # 실행 성공
    assert h.state(jid) == "Succeeded"
    assert h.repos.requests.get(rid)["state"] == "Succeeded"
    assert h.phases(jid) == ["preflight", "exec_preflight", "execution"]
    assert not any(t[1] in ("PreviewRunning", "ConfirmPending") for t in h.transitions(jid))


def test_skip_rm_child_is_approved_with_drm(h):
    bid = _batch(h, op="rm")
    _rid, jid = _child(h, bid, op="rm")
    _to_preflight_success(h, jid)
    h.tick()
    assert h.state(jid) == "Executing"


def test_grant_records_the_current_round_and_root_grant_path(h):
    # env 목록 밖이어도 root 부여(root_granted)가 있으면 승인한다 -- 기록의 env_listed 는 False. round_seq 는 그 순간의
    # MAX(batch_rounds.round_seq).
    h.repos.accounts.create("ops2", "p", "admin", actor="t")
    h.db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops2'")
    bid = _batch(h, auto_by="ops2", skip_by="ops2")
    h.db.execute("INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor, requeued) "
                 "VALUES (:b, 3, 't', NULL, 'rescan', 'ops', 1)", {"b": bid})
    _rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.tick()
    grant = h.job(jid)["skip_preview_grant"]
    assert (grant["by"], grant["round_seq"], grant["env_listed"]) == ("ops2", 3, False)


# --- 미리보기로 물러서는 경우 -----------------------------------------------------------------------------------------

def test_single_sync_with_a_skip_flag_in_its_payload_still_previews(h):
    # 단건(batch_id NULL) -- payload 의 skip_preview 는 읽지 않는다.
    _rid, jid = _child(h, None, payload_extra={"skip_preview": True, "run_as_root": True})
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


def test_request_with_a_skip_batch_id_but_no_materialized_item_previews(h):
    # 무검증 INSERT 로 생략 배치의 batch_id 를 단 요청 -- Materialized 연결이 없다.
    bid = _batch(h)
    _rid, jid = _child(h, bid, materialize=False)
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


@pytest.mark.parametrize("status", ["Previewing", "PreviewReady"])
def test_batch_not_running_previews(h, status):
    # 배치가 Running 이 아니다(Previewing 넘김 전·물러선 회차의 확인 대기).
    bid = _batch(h, status=status)
    _rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


@pytest.mark.parametrize("tamper", [
    "UPDATE batches SET auto_confirm_by = 'ops2' WHERE batch_id = :b",              # 두 칸이 다르다
    "UPDATE batches SET auto_confirm_by = NULL WHERE batch_id = :b",
    "UPDATE batches SET operation = 'scan' WHERE batch_id = :b",                    # 배치 연산 변조
    "UPDATE batches SET skip_preview_by = NULL, auto_confirm_by = NULL WHERE batch_id = :b",   # 꺼짐
    # ssc 고유 둘: 경로 바인딩(켠 뒤 경로가 바뀜·바인딩 없음)과 배치 요청자의 지금 자격(토큰 배치)
    "UPDATE storages SET managed_root = '/s2/elsewhere' WHERE storage_name = 's2'",
    "UPDATE batches SET skip_preview_binding = NULL WHERE batch_id = :b",
    "UPDATE batches SET auth_method = 'token' WHERE batch_id = :b",
])
def test_tampered_or_off_batch_rows_preview(h, tamper):
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    h.db.execute(tamper, {"b": bid})
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


@pytest.mark.parametrize("change", [
    "UPDATE accounts SET disabled = 1 WHERE username = 'ops'",
    "UPDATE accounts SET role = 'user' WHERE username = 'ops'",
])
def test_lost_qualification_previews(h, change):
    # 켠 사람이 비활성·강등(요청자도 같은 사람 -- 어느 단계에서 걸려도 미리보기).
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    h.db.execute(change)
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


def test_revoked_root_grant_outside_the_env_list_previews(h):
    # env 목록 밖에서 부여가 없다(회수).
    h.repos.accounts.create("ops2", "p", "admin", actor="t")
    bid = _batch(h, auto_by="ops2", skip_by="ops2")
    _rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.tick()
    _assert_previewed(h, jid)


def test_site_privilege_switch_off_previews(h):
    # 사이트 특권(root) 실행 꺼짐 -- SQL 밖의 설정이라 Python 술어가 본다. (root 자식은 그 뒤 제출 관문에서 따로 다뤄진다 --
    # 여기서는 승인되지 않았다는 것만 본다.)
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    off = type("Off", (_Settings,), {"allow_privileged_requesters": False})()
    _to_preflight_success(h, jid, settings=off)
    h.tick(off)
    job = h.job(jid)
    assert job["skip_preview_grant"] is None and job["state"] != "Executing"


@pytest.mark.parametrize("kw", [{"job_op": "rm", "tool": "drm"}, {"tool": "drm"}])
def test_job_operation_or_tool_mismatch_is_not_approved(h, kw):
    # 잡 operation ≠ 배치 operation, 또는 도구가 연산의 짝이 아니다(sync 인데 drm).
    bid = _batch(h)
    _rid, jid = _child(h, bid, payload_extra={"storage": "s2", "target": "b0"}, **kw)
    _to_preflight_success(h, jid)
    h.tick()
    job = h.job(jid)
    assert job["skip_preview_grant"] is None and job["state"] == "PreviewRunning"


def test_two_job_rows_on_one_request_are_both_refused(h):
    # 같은 요청에 잡 행이 둘(create_job 두 번째 행 -- 변조·옛 emit 잔재) -- 어느 쪽도 승인되지 않는다.
    bid = _batch(h)
    rid, j1 = _child(h, bid)
    j2 = _job(h, rid, op="sync", payload=h.repos.requests.get(rid)["payload"])
    h.tick()
    h.tick()
    for jid in (j1, j2):
        _assert_previewed(h, jid)


# --- 끝나는 경우 -----------------------------------------------------------------------------------------------------

def test_cancelling_batch_child_is_cancelled_before_any_approval(h):
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.repos.batches.set_status(bid, "Cancelling")
    h.tick()
    job = h.job(jid)
    assert job["state"] == "Cancelled" and job["skip_preview_grant"] is None
    assert h.phases(jid) == ["preflight"]


def test_cancel_committed_inside_the_approval_ends_cancelled_without_a_preview(h, monkeypatch):
    # (T-X) 승인 트랜잭션과 취소가 겹쳤다(PG 에선 FOR SHARE 가 그 커밋을 기다린 뒤 0 행) -- 0 행 뒤 취소를 다시 보고 Cancelled.
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    real = h.repos.data_jobs.enter_execution_skipping_preview

    def cancel_then_approve(*a, **kw):
        assert h.repos.batches.begin_cancel(bid, from_states=("Running",))
        return real(*a, **kw)
    monkeypatch.setattr(h.repos.data_jobs, "enter_execution_skipping_preview", cancel_then_approve)
    h.tick()
    job = h.job(jid)
    assert job["state"] == "Cancelled" and job["skip_preview_grant"] is None
    assert "preview" not in h.phases(jid)


def test_brake_between_the_python_check_and_the_cas_falls_back_to_the_preview(h, monkeypatch):
    # Python 판정 뒤 SQL 전에 :skip-preview-off 가 커밋됐다 -- 승인 0 행, 정보 이벤트, 미리보기로(물러섬).
    bid = _batch(h)
    rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    real = h.repos.data_jobs.enter_execution_skipping_preview

    def brake_then_approve(*a, **kw):
        assert h.repos.batches.disable_skip_preview(bid, actor="ops")
        return real(*a, **kw)
    monkeypatch.setattr(h.repos.data_jobs, "enter_execution_skipping_preview", brake_then_approve)
    h.tick()
    _assert_previewed(h, jid)
    fallback = h.events("batch_child_skip_preview_fallback")
    assert [e["request_id"] for e in fallback] == [rid] and fallback[0]["severity"] == "info"


def test_scan_children_are_untouched(h):
    bid = h.repos.batches.create(operation="scan", requester_id="ops", actor="ops", max_concurrency=1, options={},
                                 items=[{"storage": "s1", "target": "a"}], note=None, status="Running",
                                 auth_method="session")
    rid = h.repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="k-scan",
                                  payload={"storage": "s1", "target": "a"}, priority="mid", batch_id=bid,
                                  auth_method="session")
    h.repos.batches.set_item_materialized(bid, 0, rid)
    h.repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    jid = _job(h, rid, op="scan", payload={"storage": "s1", "target": "a"})
    _to_preflight_success(h, jid)
    h.tick()
    job = h.job(jid)
    assert job["state"] == "Running" and job["skip_preview_grant"] is None


# --- 저장소 원자 승인 직접 -------------------------------------------------------------------------------------------

def test_approval_sql_refuses_each_broken_condition(h):
    bid = _batch(h)
    rid, jid = _child(h, bid)
    h.repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    dj = h.repos.data_jobs
    kw = dict(request_id=rid, batch_id=bid, operation="sync", by="ops", env_listed=True)
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "operation": "scan"}) is False   # 생략 집합 밖
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "by": "ops2"}) is False          # 켠 사람이 다르다
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "env_listed": False}) is False   # env 밖·부여 없음
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "batch_id": "nope"}) is False
    assert dj.enter_execution_skipping_preview(jid, **{**kw, "request_id": "nope"}) is False
    assert h.state(jid) == "Preflight"
    assert dj.enter_execution_skipping_preview(jid, **kw) is True
    assert dj.enter_execution_skipping_preview(jid, **kw) is False                           # 이미 Executing -- 멱등
    assert json.loads(h.db.query_one("SELECT skip_preview_grant FROM data_jobs WHERE job_id = :j",
                                     {"j": jid})["skip_preview_grant"])["by"] == "ops"
    assert [(t["from_state"], t["to_state"], t["actor"]) for t in dj.job_transitions(jid)][-1] == \
        ("Preflight", "Executing", "stepper")


@pytest.mark.parametrize("change", [
    "UPDATE requests SET state = 'Cancelled' WHERE request_id = :r",
    "UPDATE requests SET state = 'Rejected' WHERE request_id = :r",
    "UPDATE requests SET batch_id = 'other-batch' WHERE request_id = :r",
])
def test_approval_sql_refuses_a_terminal_or_foreign_request(h, change):
    # (T-Q1) 잡 Preflight·항목 Materialized·배치 Running·by 자격 있음인데 요청 행만 종단이거나 다른 배치를 가리킨다 -- 승인 0
    # (자동 확인 쪽 _child_state 가 종단 요청을 먼저 거르는 것과 같은 결).
    bid = _batch(h)
    rid, jid = _child(h, bid)
    h.repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    h.db.execute(change, {"r": rid})
    assert h.repos.data_jobs.enter_execution_skipping_preview(
        jid, request_id=rid, batch_id=bid, operation="sync", by="ops", env_listed=True) is False
    assert h.state(jid) == "Preflight" and h.job(jid)["skip_preview_grant"] is None


# --- PG 동시성(실제 행 잠금 -- PostgreSQL 일 때만; tests/test_batch_round_prune.py 의 하네스 복사) ----------------------

def _pg_or_skip(repos):
    if repos.db.dialect != "postgresql":
        pytest.skip("PG 동시성 -- 운영 방언에서만(sqlite 는 한 커넥션 RLock 이 직렬화한다)")
    repos.db.execute("SET lock_timeout = '2s'")      # 교착·무한 대기를 실패로 드러낸다


def _second(tmp_path):
    from dms.db import Database
    other = Database.connect(f"sqlite:///{tmp_path}/test.db")     # conftest db 와 같은 URL(PG 플러그인 = 같은 스키마)
    assert other.dialect == "postgresql"
    other.execute("SET lock_timeout = '2s'")
    return other


def _in_thread(fn):
    import threading
    box = {}

    def body():
        try:
            box["result"] = fn()
        except BaseException as exc:                  # noqa: BLE001 -- 스레드 예외를 본 스레드로 옮긴다
            box["error"] = exc
    t = threading.Thread(target=body)
    t.start()
    return t, box


def test_pg_approval_waits_for_a_brake_holding_the_batch_row(h, tmp_path):
    """승인은 batches 행 FOR SHARE 를 쥔다 -- 브레이크가 배치 행을 쥔(UPDATE, 아직 커밋 전) 동안 승인은 기다리고, 브레이크 커밋
    뒤에는 새 행을 보고 0 행이다(「브레이크 200 뒤의 승인 = 0 행」). 잠금을 안 쥐는 구현이면 기다리지 않고 옛 스냅숏으로 승인한다
    (data_jobs 만 UPDATE 하므로 batches 행 잠금과 충돌하지 않는다)."""
    _pg_or_skip(h.repos)
    bid = _batch(h)
    rid, jid = _child(h, bid)
    h.repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    other = _second(tmp_path)
    kw = dict(request_id=rid, batch_id=bid, operation="sync", by="ops", env_listed=True)
    with other.transaction():
        other.execute("UPDATE batches SET skip_preview_by = NULL WHERE batch_id = :b", {"b": bid})
        th, box = _in_thread(lambda: h.repos.data_jobs.enter_execution_skipping_preview(jid, **kw))
        th.join(0.8)
        assert th.is_alive(), box                     # 배치 행 잠금을 기다린다
    th.join(5)
    assert "error" not in box, box.get("error")
    assert box["result"] is False                      # 브레이크 커밋 뒤 -- 0 행
    assert h.state(jid) == "Preflight"


# --- ssc: LDAP D1/D2 (T-L*) ------------------------------------------------------------------------------------------

def test_approval_tick_calls_no_ldap_and_exec_preflight_rechecks(h):
    # (T-L1) 승인 틱은 LDAP 무호출 -- 재확인 지점은 preflight·exec_preflight·실행이다(미리보기 제출 한 번만큼 준다).
    bid = _batch(h)
    rid, jid = _child(h, bid, ident=_ident())
    _to_preflight_success(h, jid)
    assert h.res.names() == ["alice"]                                # preflight 제출의 D1
    checked = h.events("identity_groups_checked", rid)
    assert [e["payload"]["phase"] for e in checked] == ["preflight"]
    h.res.calls.clear()
    h.tick()                                                         # 승인 틱
    assert h.res.calls == []
    job = h.job(jid)
    assert job["state"] == "Executing" and set(job["phase_refs"]) == {"preflight"}
    assert [e["payload"]["phase"] for e in h.events("identity_groups_checked", rid)] == ["preflight"]
    h.tick()                                                         # exec_preflight 제출 -- D1 이 그대로 돈다
    assert h.res.names() == ["alice"]
    assert [e["payload"]["phase"] for e in h.events("identity_groups_checked", rid)] == ["preflight", "exec_preflight"]
    assert "exec_preflight" in h.job(jid)["phase_refs"]


def test_circuit_open_holds_an_approved_child_uncounted_while_another_is_still_approved(h):
    # (T-L2) 같은 틱에서 앞 잡이 LDAP 장애를 보면(서킷) 뒤의 승인된 생략 자식은 리졸버 호출 없이 미계수 보류다. 같은 틱의 다른
    # 생략 자식 승인은 LDAP 와 무관하게 성립한다.
    bid = _batch(h, n=2)
    rid_a, a = _child(h, bid, 0, ident=_ident())
    _approve_directly(h, rid_a, a, bid)                              # Executing, exec_preflight 전
    rid_b, b = _child(h, bid, 1, ident=_ident())
    h.repos.data_jobs.set_job_state(b, DataJobState.PREFLIGHT, actor="test")
    h.repos.data_jobs.set_phase_ref(b, "preflight", f"stub-preflight-{b}")
    front = h.repos.requests.create(operation="sync", requester_id="bob", actor="bob", resource_key="k-bob",
                                    payload=dict(SYNC), priority="mid")
    h.repos.requests.set_state(front, RequestState.PLANNED, actor="planner")
    h.repos.requests.set_state(front, RequestState.RUNNING, actor="planner")
    f = _job(h, front, op="sync", payload=dict(SYNC), ident=_ident("bob", uid=10002))
    for jid, at in ((f, "2000-01-01T00:00:00Z"), (a, "2000-01-01T00:00:01Z"), (b, "2000-01-01T00:00:02Z")):
        h.set_updated_at(jid, at)
    h.res.down_users.add("bob")
    h.tick()
    assert h.res.names() == ["bob"]                                  # 서킷이 열린 뒤 alice 는 부르지 않았다
    assert len(h.events("identity_recheck_deferred", front)) == 1   # 앞 잡: 계수 보류
    assert h.events("identity_recheck_deferred", rid_a) == []       # 생략 자식: 미계수
    assert h.state(a) == "Executing" and "exec_preflight" not in (h.job(a)["phase_refs"] or {})
    assert h.updated_at(a) > "2000-01-01T00:00:01Z"                 # 보류 touch(큐 뒤로)
    assert h.state(b) == "Executing" and h.job(b)["skip_preview_grant"]["by"] == "ops"


def test_ldap_down_after_the_approval_holds_three_times_then_fails_not_rejects(h):
    # (T-L3) 승인 뒤 exec_preflight 제출에서 LDAP 불가 4번 -- deferred 1·2·3(Executing 유지, exec_preflight ref 없음) → 4번째
    # identity_recheck_failed + Failed(ldap_unavailable). 승인 뒤라 Rejected 가 아니라 Failed 다(_EXEC_STATES 대칭).
    bid = _batch(h)
    rid, jid = _child(h, bid, ident=_ident())
    _to_preflight_success(h, jid)
    h.tick()
    assert h.state(jid) == "Executing"
    h.res.down = True
    for attempt in (1, 2, 3):
        h.tick()
        assert h.state(jid) == "Executing" and "exec_preflight" not in h.job(jid)["phase_refs"]
        deferred = h.events("identity_recheck_deferred", rid)
        assert [e["payload"]["attempt"] for e in deferred] == list(range(1, attempt + 1))
        assert deferred[-1]["payload"]["phase"] == "exec_preflight"
        h.clock.advance(60)
    h.tick()
    assert h.state(jid) == "Failed"
    assert h.repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "ldap_unavailable"
    assert h.repos.requests.get(rid)["state"] == "Failed"
    assert len(h.events("identity_recheck_failed", rid)) == 1


def test_recheck_streak_and_spacing_carry_across_the_approval(h):
    # (T-L4) 배치가 Previewing 인 틱에 preflight 가 성공 → 결정점 None → preview 제출에서 LDAP 불가로 계수 보류(streak 1,
    # Preflight 유지). 다음 틱 배치 Running → 승인(LDAP 무호출). 그 다음 exec_preflight 는 간격(60s) 안이면 미계수 보류, 지나면 계수
    # 시도(성공).
    bid = _batch(h, status="Previewing")
    rid, jid = _child(h, bid, ident=_ident())
    _to_preflight_success(h, jid)
    h.res.down = True
    h.tick()
    assert h.state(jid) == "Preflight"
    assert [e["payload"]["phase"] for e in h.events("identity_recheck_deferred", rid)] == ["preview"]
    h.repos.batches.set_status(bid, "Running")
    h.res.down = False
    h.res.calls.clear()
    h.clock.advance(10)
    h.tick()                                                         # 승인
    assert h.state(jid) == "Executing" and h.res.calls == []
    h.clock.advance(10)                                              # 계수 시도로부터 20s -- 간격 보류(미계수)
    h.tick()
    assert h.res.calls == [] and "exec_preflight" not in h.job(jid)["phase_refs"]
    assert len(h.events("identity_recheck_deferred", rid)) == 1
    h.clock.advance(60)
    h.tick()
    assert h.res.names() == ["alice"] and "exec_preflight" in h.job(jid)["phase_refs"]
    assert h.events("identity_groups_checked", rid)[-1]["payload"]["phase"] == "exec_preflight"


def test_fallback_event_is_throttled_while_the_preview_submission_keeps_holding(h):
    # (T-L5) 요청에 두 번째 잡 행(종단)이 있어 승인이 늘 0 행 + preview 제출이 늘 D2 보류 -- 같은 잡이 매 틱 결정점을 다시 지나도
    # batch_child_skip_preview_fallback 은 감속 창(600s)에 한 번.
    bid = _batch(h)
    rid, jid = _child(h, bid, ident=_ident())
    other = _job(h, rid, op="sync", payload=h.repos.requests.get(rid)["payload"], ident=_ident())
    h.repos.data_jobs.set_job_state(other, DataJobState.CANCELLED, actor="test")
    _to_preflight_success(h, jid)
    h.res.down = True
    for _ in range(3):
        h.tick()
        assert h.state(jid) == "Preflight"
        h.clock.advance(60)
    assert len(h.events("batch_child_skip_preview_fallback", rid)) == 1
    assert len(h.events("identity_recheck_deferred", rid)) == 3


def test_root_child_never_calls_ldap_from_approval_to_execution(h):
    # (T-L6) 정상 root 자식(보조 gid 없음)은 승인부터 실행까지 리졸버 호출 0회.
    bid = _batch(h)
    rid, jid = _child(h, bid)
    for _ in range(5):
        h.tick()
    assert h.state(jid) == "Succeeded" and h.res.calls == []


# --- ssc: 신원(T-I*) -------------------------------------------------------------------------------------------------

def test_approval_does_not_touch_the_planned_identity_or_paths(h):
    # (T-I1) 승인은 상태·승인 기록만 쓴다 -- worker_pool·options·경로가 같고, 승인 뒤 exec_preflight JobSpec 의 신원이 계획 신원이다.
    bid = _batch(h)
    _rid, jid = _child(h, bid, ident=_ident())
    _to_preflight_success(h, jid)
    keys = ("worker_pool", "options", "source", "destination", "target", "source_storage", "destination_storage",
            "tool", "operation")
    before = {k: h.job(jid)[k] for k in keys}
    h.tick()
    assert h.state(jid) == "Executing"
    assert {k: h.job(jid)[k] for k in keys} == before
    h.tick()
    assert h.spec(jid, "exec_preflight").identity == _ident()


def test_requester_losing_qualification_previews_and_then_auto_confirms_with_the_ldap_identity(h):
    # (T-I2) 요청자(rq)가 자격을 잃었다(env 밖·부여 없음), 켠 사람(ops)은 자격 있음. 생략 보류(요청자 단계) → 넘김 0 → 자식은
    # planner 가 비 root(LDAP 신원)로 계획 → 미리보기(D1 이 preview 에서도 돈다) → PreviewReady 에서 ops 의 자동 확인(요청자 단계는
    # auto_confirm_hold 에 없다) → 실행 JobSpec 은 LDAP uid/gid. 승인 기록 없음.
    from dms.planner import Planner
    from dms.skip_preview import skip_preview_hold
    h.repos.accounts.create("rq", "p", "admin", actor="t")
    h.res.users["rq"] = ResolvedIdentity("rq", 10005, 10000, ("dmsproj",), False, group_gids=(10010,))
    for name in ("s1", "s2"):
        h.repos.storages.set_status(name, "Ready", "ready_nodes=1")
    for tool in ("dsync", "nsync"):
        h.repos.control.upsert_policy(tool, max_nodes=3, procs_per_node=8, queue="dms-data", default_priority="mid",
                                      max_priority="high", preview_timeout_seconds=3600,
                                      execution_timeout_seconds=3600, enabled=True, actor="admin")
    h.repos.sync_pairs.add("s1", "s2", actor="ops")
    bid = _batch(h, status="Previewing", requester="rq")
    assert skip_preview_hold(h.repos, _Settings(), h.repos.batches.get(bid)) == "skip_preview_requester_not_privileged"
    orch = BatchOrchestrator(h.repos, settings=_Settings())
    planner = Planner(h.repos, h.res, settings=_Settings())
    for _ in range(25):
        from dms.db import utc_now_iso
        h.repos.agents.ingest("n1", {
            "node_name": "n1",
            "mounts": [{"storage_name": n, "mount_path": f"/{n}", "status": "Ready", "writable": True}
                       for n in ("s1", "s2")],
            "tools": [{"name": t, "status": "Ready"} for t in ("dsync", "nsync")],
            "identities": [{"username": "rq", "status": "Ready"}]}, reported_at=utc_now_iso())
        orch.run_once()
        planner.run_once()
        h.tick()
        if h.repos.batches.get(bid)["status"] == "Completed":
            break
    assert h.repos.batches.get(bid)["status"] == "Completed"
    [item] = h.repos.batches.list_items(bid)
    assert item["status"] == "Succeeded", item
    job = h.repos.data_jobs.list_jobs(request_id=item["request_id"])[0]
    assert job["skip_preview_grant"] is None and job["confirmed_fingerprint"] is not None
    ident = job["worker_pool"]["identity"]
    assert (ident["uid"], ident["privileged"], ident["supplementary_gids"]) == (10005, False, [10010])
    phases = h.phases(job["job_id"])
    assert phases == ["preflight", "preview", "exec_preflight", "execution"]
    assert h.spec(job["job_id"], "execution").identity["uid"] == 10005
    assert "preview" in [e["payload"]["phase"] for e in h.events("identity_groups_checked", item["request_id"])]
    held = h.events("batch_skip_preview_held")
    assert len(held) == 1 and "skip_preview_requester_not_privileged" in held[0]["message"]
    assert h.db.query("SELECT actor FROM audit_log WHERE operation = 'confirm'") == [{"actor": "system:auto-confirm"}]
    assert h.db.query("SELECT 1 FROM audit_log WHERE operation = 'skip_preview_run'") == []
    assert h.events("privilege_not_requested") == []


def test_enabler_losing_the_root_grant_previews_and_holds_the_auto_confirm(h):
    # (T-I3) 켠 사람(ops2, env 밖)의 부여 회수 → skip_preview_hold = auto_confirm_not_privileged, stepper 결정점 None → 미리보기 →
    # PreviewReady 에서 batch_auto_confirm_held. 회수는 다음 판정부터다(진행 중 승인 문장은 대상이 아니다).
    from dms.skip_preview import skip_preview_hold
    h.repos.accounts.create("ops2", "p", "admin", actor="t")
    h.db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops2'")
    bid = _batch(h, auto_by="ops2", skip_by="ops2")
    rid, jid = _child(h, bid)
    h.db.execute("UPDATE accounts SET root_granted = 0 WHERE username = 'ops2'")
    assert skip_preview_hold(h.repos, _Settings(), h.repos.batches.get(bid)) == "auto_confirm_not_privileged"
    for _ in range(3):
        h.tick()
    assert h.state(jid) == "ConfirmPending" and h.job(jid)["skip_preview_grant"] is None
    orch = BatchOrchestrator(h.repos, settings=_Settings())
    for _ in range(3):
        orch.run_once()
    assert h.repos.batches.get(bid)["status"] == "PreviewReady"
    assert len(h.events("batch_auto_confirm_held")) == 1
    assert h.state(jid) == "ConfirmPending"


# --- ssc: confirm 동의 절 패리티·재확인 없음(T-C*) ---------------------------------------------------------------------

@pytest.mark.parametrize("case", ["ok", "demoted", "disabled", "by_mismatch", "scan", "request_terminal"])
def test_skip_approval_matches_the_auto_confirm_consent_clause(h, case):
    # (T-C1) 같은 계정·같은 by 로, 자동 확인 경로(PreviewReady 배치 -- auto_confirm_hold + confirm 의 동의 절 + _child_state)와
    # 생략 승인 경로(Running 배치 -- skip_preview_hold + 승인 CAS)가 같은 결론을 낸다.
    from dms.skip_preview import skip_preview_hold
    settings = _Settings()
    conf_bid = _batch(h, status="PreviewReady")
    conf_rid, conf_jid = _child(h, conf_bid)
    h.repos.data_jobs.set_preview(conf_jid, fingerprint="sha256:x", expires_at="2099-01-01T00:00:00Z",
                                  artifact_uri="x", summary={"files": 1})
    h.repos.data_jobs.set_job_state(conf_jid, DataJobState.CONFIRM_PENDING, actor="stepper")
    skip_bid = _batch(h, status="Running")
    skip_rid, skip_jid = _child(h, skip_bid)
    h.repos.data_jobs.set_job_state(skip_jid, DataJobState.PREFLIGHT, actor="stepper")
    by = "ops"
    if case == "demoted":
        h.db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
    elif case == "disabled":
        h.db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops'")
    elif case == "by_mismatch":
        by = "ops2"
        h.repos.accounts.create("ops2", "p", "admin", actor="t")
    elif case == "scan":
        h.db.execute("UPDATE batches SET operation = 'scan'")
    elif case == "request_terminal":
        h.db.execute("UPDATE requests SET state = 'Cancelled' WHERE request_id IN (:a, :b)",
                     {"a": conf_rid, "b": skip_rid})
    conf_batch = h.repos.batches.get(conf_bid)
    kind, _info = BatchOrchestrator(h.repos, settings=settings)._child_state(conf_rid)
    confirm_ok = (auto_confirm_hold(h.repos, settings, conf_batch) is None and kind == "previewed"
                  and h.repos.batches.confirm(conf_bid, actor="system:auto-confirm", summary={}, expected_round=0,
                                              expected_auto_confirm_by=by, auto_confirm_env_listed=True))
    skip_ok = (skip_preview_hold(h.repos, settings, h.repos.batches.get(skip_bid)) is None
               and h.repos.data_jobs.enter_execution_skipping_preview(
                   skip_jid, request_id=skip_rid, batch_id=skip_bid, operation="sync", by=by, env_listed=True))
    assert bool(confirm_ok) == bool(skip_ok) == (case == "ok"), (case, confirm_ok, skip_ok)


def test_cancelling_batch_satisfies_neither_the_confirm_nor_the_approval(h):
    conf_bid = _batch(h, status="PreviewReady")
    skip_bid = _batch(h, status="Running")
    skip_rid, skip_jid = _child(h, skip_bid)
    h.repos.data_jobs.set_job_state(skip_jid, DataJobState.PREFLIGHT, actor="stepper")
    for bid in (conf_bid, skip_bid):
        h.repos.batches.set_status(bid, "Cancelling")
    assert h.repos.batches.confirm(conf_bid, actor="system:auto-confirm", summary={}, expected_round=0,
                                   expected_auto_confirm_by="ops", auto_confirm_env_listed=True) is False
    assert h.repos.data_jobs.enter_execution_skipping_preview(
        skip_jid, request_id=skip_rid, batch_id=skip_bid, operation="sync", by="ops", env_listed=True) is False


def test_stepper_has_no_confirm_gate_recheck_function():
    # (T-C2) ssc 의 _confirm_child 는 도장·만료만 본다 -- 생략 결정점에도 k8s 의 recheck_request 같은 「컨펌해도 막혔을 원인」
    # 재확인이 없다(결정점 실패는 늘 미리보기로 물러서고 Rejected 를 만들지 않는다 -- 위 물러섬 시험들).
    src = inspect.getsource(stepper_mod)
    assert "recheck_request" not in src and "batch_child_recheck_rejected" not in src


# --- ssc: 승인 뒤 관문·rm 종류 묶기(T-F1·T-G1) -------------------------------------------------------------------------

def test_a_gate_failure_after_the_approval_ends_failed_not_rejected(h):
    # (T-F1) 승인 뒤 worker_pool.identity 가 깨지면(uid 삭제) 다음 틱 exec_preflight 제출에서 identity_missing_at_step + Failed.
    bid = _batch(h)
    rid, jid = _child(h, bid)
    _to_preflight_success(h, jid)
    h.tick()
    assert h.state(jid) == "Executing"
    wp = dict(h.job(jid)["worker_pool"])
    wp["identity"] = {k: v for k, v in wp["identity"].items() if k != "uid"}
    h.db.execute("UPDATE data_jobs SET worker_pool = :w WHERE job_id = :j", {"w": dump_json(wp), "j": jid})
    h.tick()
    assert h.state(jid) == "Failed"
    assert h.repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "identity_missing_at_step"
    assert len(h.events("identity_missing_at_step", rid)) == 1
    assert "exec_preflight" not in h.phases(jid)


def test_skip_rm_execution_carries_no_target_kind_binding_but_the_preview_path_does(h):
    # (T-G1) rm 종류 묶기(expect_target_kind)는 미리보기 summary 의 target_kind 에서만 온다 -- 생략 rm 자식은 미리보기가 없어
    # 묶지 않는다(이식 설계 D-6, 수용). 같은 조건의 미리보기 경로 자식(target_kind "dir")은 묶는다.
    bid = _batch(h, op="rm")
    _rid, jid = _child(h, bid, op="rm")
    for _ in range(4):
        h.tick()
    assert "expect_target_kind" not in h.spec(jid, "execution").paths
    plain = _batch(h, op="rm", skip_by=None)
    _rid2, jid2 = _child(h, plain, op="rm")
    h.repos.data_jobs.set_preview(jid2, fingerprint="sha256:k", expires_at="2099-01-01T00:00:00Z", artifact_uri="x",
                                  summary={"files": 1, "target_kind": "dir"})
    h.repos.data_jobs.set_confirmed(jid2, "sha256:k")
    h.repos.data_jobs.set_job_state(jid2, DataJobState.EXECUTING, actor="batch-orchestrator")
    h.tick()
    h.tick()
    assert h.spec(jid2, "execution").paths["expect_target_kind"] == "dir"


# --- ssc: claim 순환과 같이 살기(T-R*) --------------------------------------------------------------------------------

def _blocker(h, at):
    """execution vcjob 이 계속 RUNNING 인 scan(claim 상한을 채우는 장기 잡 -- 2026-12-07 사고 모양). 보조 gid 없는 비 root."""
    rid = h.repos.requests.create(operation="scan", requester_id="alice", actor="alice",
                                  resource_key=f"k-scan-{next(_keys)}", payload={"storage": "s1", "target": "a"},
                                  priority="mid")
    h.repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    jid = _job(h, rid, op="scan", payload={"storage": "s1", "target": "a"},
               ident={"uid": 10001, "gid": 10000, "username": "alice", "groups": [], "privileged": False})
    ref = f"x-exec-{jid}"
    h.db.execute("UPDATE data_jobs SET state = 'Running', phase_refs = :p, updated_at = :a WHERE job_id = :j",
                 {"p": dump_json({"execution": ref}), "a": at, "j": jid})
    h.adapter.running.add(ref)
    return jid


def test_skip_child_is_approved_on_a_saturated_tick_and_the_queue_order_holds(h):
    # (T-R1) steppable 11개(포화) 중 생략 자식 하나 -- 그 틱에 순환(스텝 전) 뒤 스텝에서 승인. 승인의 updated_at 은 순환 값 이상,
    # 다음 claim 은 (updated_at, job_id) 순이라 이번에 못 집힌 막는 잡이 맨 앞이다.
    bid = _batch(h)
    _rid, jid = _child(h, bid)
    h.repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="test")
    h.repos.data_jobs.set_phase_ref(jid, "preflight", f"stub-preflight-{jid}")
    h.set_updated_at(jid, "2000-01-01T00:00:00Z")
    blockers = [_blocker(h, f"2000-01-01T00:00:{i:02d}Z") for i in range(1, 11)]
    h.tick()
    job = h.job(jid)
    assert job["state"] == "Executing" and job["skip_preview_grant"] is not None
    rotated = h.updated_at(blockers[0])
    assert rotated > "2000-01-01T00:01:00Z" and h.updated_at(jid) >= rotated
    assert h.updated_at(blockers[-1]) == "2000-01-01T00:00:10Z"     # 이번 틱에 못 집혔다
    assert h.repos.data_jobs.claim_steppable(limit=10)[0]["job_id"] == blockers[-1]


def test_a_broken_grant_row_is_skipped_and_reported_while_others_progress(h):
    # (T-R2) skip_preview_grant 가 깨진 JSON(변조) -- claim 이 그 행을 건너뛰고 claim_row_unreadable 1건, 다른 잡은 진행.
    bid = _batch(h, n=2)
    _r1, broken = _child(h, bid, 0)
    _approve_directly(h, _r1, broken, bid)
    h.db.execute("UPDATE data_jobs SET skip_preview_grant = '{' WHERE job_id = :j", {"j": broken})
    _r2, other = _child(h, bid, 1)
    h.tick()
    h.tick()
    assert h.state(other) == "Executing"
    assert h.db.query_one("SELECT state FROM data_jobs WHERE job_id = :j", {"j": broken})["state"] == "Executing"
    unreadable = h.events("claim_row_unreadable")
    assert len(unreadable) == 1 and unreadable[0]["payload"]["job_id"] == broken
