"""마커가 없을 때 summary.json 의 도구 사유로 물러난다(2026-12-09 배치 사유 분석 F2 -- dms-k8s 6149d550 이식).

실 배치(dms-ssc 프로덕션 「gpu1 전체 sync」)에서 summary.json 에는 reason(tool_aborted·destination_full)이 있는데 잡 사유는
execution_failed 인 Failed 6건이 있었다 -- launcher 로그(마커)는 파드와 함께 사라질 수 있지만 summary 는 공유 스토리지에 남는다.
폴백은 단계·화이트리스트를 대조하고(execution_manifests.summary_failure_reason), 마커가 늘 이기며, 실패한 워커 파드가 있거나
시간초과면 쓰지 않는다.

ssc 픽스처: 기본은 LDAP 신원(uid 10001·privileged False -- test_stepper_execution_reason 과 같은 모양, payload 에 run_as_root 없음)
이고 root 변형을 하나 둔다(폴백은 신원을 보지 않는다 -- summary 의 단계·사유만). ssc 고유 경로(워커 셸 마커
identity_groups_not_applied·러너의 도구 전 거부 3키 summary·unknown tool·runuser 실패·LDAP 신원의 속성 EPERM)는 맨 아래 묶음이다.
그 아래 「모양이 틀린 summary 가 종단을 막지 않는다」(2026-12-10 dms-k8s 579f0d55 이식)는 LDAP 기본 신원 그대로다 -- 실행 신원이
쓴 summary 라는 ssc 위협 모형과 맞는다."""
import json

import pytest

from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, ExecutionError, StubExecutionAdapter
from dms.execution_manifests import (EXECUTION_REASONS, PREVIEW_ONLY_TOOL_REASONS, TOOL_FAILURE_REASONS,
                                     summary_failure_reason)
from dms.repositories import Repositories
from dms.stepper import JobStepper


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = False
    privileged_requesters = frozenset()
    vcjob_ttl_seconds = 86400


# ssc 의 기본 실행 신원은 LDAP 사용자(비 root)다. root 변형은 요청의 명시 run_as_root 짝이 있어야 _build_spec 의 root 근거
# 재확인(identity.privilege_policy)을 지난다.
LDAP = {"uid": 10001, "gid": 10000, "username": "alice", "groups": [], "privileged": False}
ROOT = {"uid": 0, "gid": 0, "username": "alice", "groups": [], "privileged": True}


def _seed(repos, name):
    if repos.storages.get(name) is None:
        repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                              backend_type="cephfs", actor="test")


def _pool(tool, identity):
    return {"tool": tool, "identity": dict(identity), "candidates": {"primary": ["n1"]}, "process_count": 8,
            "queue": "dms-data", "priority_class": "dms-mid"}


def _payload(base, root):
    return {**base, "run_as_root": True} if root else dict(base)


def _sync_job(repos, *, root=False):
    _seed(repos, "src")
    _seed(repos, "dst")
    payload = _payload({"source_storage": "src", "source": "a", "destination_storage": "dst", "destination": "b"}, root)
    rid = repos.requests.create(operation="sync", requester_id="alice", actor="alice", resource_key="k-sync",
                                payload=payload, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan_id, operation="sync", priority="mid", source_storage="src",
                                     source="a", destination_storage="dst", destination="b", options={},
                                     tool="dsync", worker_pool=_pool("dsync", ROOT if root else LDAP),
                                     precondition={}, actor="planner")
    return rid, jid


def _scan_job(repos, key, *, root=False):
    # 실행 경로(미리보기 없이 Preflight → 실행)를 타는 잡 -- 폴백은 도구 이름을 보지 않는다(summary 의 단계·사유만).
    _seed(repos, "s1")
    rid = repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key=key,
                                payload=_payload({"storage": "s1", "target": "a"}, root), priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan_id, operation="scan", priority="mid", storage_name="s1", target="a",
                                     options={}, tool="dscan", worker_pool=_pool("dscan", ROOT if root else LDAP),
                                     precondition={}, actor="planner")
    return rid, jid


def _summary(reason, *, dryrun=False, rc=255, **extra):
    return {"returncode": rc, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": dryrun,
            "reason": reason, **extra}


def _fail_preview(repos, jid, *, summary, log, status=ExecStatus.FAILED, adapter=None):
    adapter = adapter or StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_Settings())
    stepper.run_once()                                   # Pending -> Preflight
    ref = f"stub-preview-{jid}"
    adapter.script(ref, [status])
    adapter.set_summary(ref, summary)
    if log is not None:
        adapter.set_log(ref, log)
    stepper.run_once()                                   # Preflight ok -> PreviewRunning
    stepper.run_once()                                   # Preview 종단
    return repos.data_jobs.job_transitions(jid)[-1]["reason_code"]


def _fail_execution(repos, jid, *, summary, log, status=ExecStatus.FAILED):
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_Settings())
    stepper.run_once()                                   # Pending -> Preflight
    stepper.run_once()                                   # Preflight ok -> Running(execution 제출)
    ref = f"stub-execution-{jid}"
    adapter.script(ref, [status])
    adapter.set_summary(ref, summary)
    adapter.set_log(ref, log)
    stepper.run_once()
    return repos.data_jobs.get_job(jid), repos.data_jobs.job_transitions(jid)[-1]["reason_code"]


def _rm_job(repos, key):
    # rm 은 미리보기 → 컨펌 → 실행 전 재점검 → 실행을 탄다 -- rm 전용 도구 전 거부 마커(6c 대상 봉쇄·6d 종류 묶기)를 실제 rm 잡
    # 모양(tool drm)으로 지난다. 신원은 ssc 기본 LDAP(비 root).
    _seed(repos, "s1")
    rid = repos.requests.create(operation="rm", requester_id="alice", actor="alice", resource_key=key,
                                payload={"storage": "s1", "target": "team/x", "options": {"recursive": True}},
                                priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan_id, operation="rm", priority="mid", storage_name="s1",
                                     target="team/x", options={"recursive": True}, tool="drm",
                                     worker_pool=_pool("drm", LDAP), precondition={}, actor="planner")
    return rid, jid


def _fail_sync_execution(repos, jid, *, summary, log):
    # sync·rm 의 실행 경로(미리보기 → 컨펌 흉내 → 실행 전 재점검 → 실행) -- test_stepper_artifact_uri._to_executing 과 같은 흐름.
    adapter = StubExecutionAdapter()
    adapter.set_summary(f"stub-preview-{jid}", {"files": 4, "bytes": 16})
    stepper = JobStepper(repos, adapter, settings=_Settings())
    stepper.run_once(); stepper.run_once(); stepper.run_once()          # -> ConfirmPending
    repos.data_jobs.set_confirmed(jid, repos.data_jobs.get_job(jid)["preview_fingerprint"])
    repos.data_jobs.set_job_state(jid, DataJobState.EXECUTING, actor="test")
    stepper.run_once()                                                   # exec_preflight 제출
    stepper.run_once()                                                   # exec_preflight ok -> execution 제출
    ref = f"stub-execution-{jid}"
    adapter.script(ref, [ExecStatus.FAILED])
    adapter.set_summary(ref, summary)
    adapter.set_log(ref, log)
    stepper.run_once()
    return repos.data_jobs.get_job(jid), repos.data_jobs.job_transitions(jid)[-1]["reason_code"]


def _events(repos, rid, kind):
    return [e for e in repos.observability.events_for_request(rid) if e["event_type"] == kind]


NO_MARKER = [("j-launcher-0", "mpirun noise\n", None)]


@pytest.mark.parametrize("log, state", [([], "no_launcher"),
                                        ([("j-launcher-0", None, None)], "launcher_log_missing"),
                                        (NO_MARKER, "no_marker")])
def test_preview_falls_back_to_the_summary_reason_when_the_marker_is_missing(db, log, state):
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    reason = _fail_preview(repos, jid, summary=_summary("preview_source_link_unreadable", dryrun=True, rc=1), log=log)
    assert reason == "preview_source_link_unreadable"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["payload"]["used"] is True
    assert ev[0]["payload"]["log_state"] == state and ev[0]["payload"]["failed_workers"] == 0


class _ReadLogFails(StubExecutionAdapter):
    def read_log(self, ref):
        raise ExecutionError("log_read_failed", ref)


def test_preview_fallback_when_read_log_fails_records_unknown_workers(db):
    # read_log 실패면 워커를 볼 수 없다 -- failed_workers 는 null(모름 ≠ 0), 폴백은 쓴다(2026-12-09 리뷰).
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    reason = _fail_preview(repos, jid, summary=_summary("preview_source_link_unreadable", dryrun=True, rc=1), log=None,
                           adapter=_ReadLogFails())
    assert reason == "preview_source_link_unreadable"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["payload"]["log_state"] == "read_failed"
    assert ev[0]["payload"]["used"] is True and ev[0]["payload"]["failed_workers"] is None
    assert _events(repos, rid, "diag_archive_failed")


def test_stub_default_launcher_entry_takes_the_fallback(db):
    # 스텁의 기본 read_log 항목은 launcher 이름이다 -- summary 만 둔 시험이 「실패 워커」로 오인되지 않는다.
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    assert _fail_preview(repos, jid, summary=_summary("tool_aborted", dryrun=True), log=None) == "tool_aborted"
    payload = _events(repos, rid, "exec_reason_from_summary")[0]["payload"]
    # 빈 문자열 로그("")는 「읽었는데 마커가 없다」(no_marker)이지 「로그 없음」(None -- launcher_log_missing)이 아니다.
    assert payload["failed_workers"] == 0 and payload["log_state"] == "no_marker"


def test_execution_falls_back_to_the_summary_reason(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k1")
    job, reason = _fail_execution(repos, jid, summary=_summary("destination_full"), log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "destination_full"
    assert repos.requests.last_reason_code(rid) == "destination_full"
    # 진단 이벤트의 모양 전체 -- reason·ref 는 F2 원인 가르기(어느 vcjob 이 어떤 사유로 폴백했나)의 자료다.
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["severity"] == "warning" and ev[0]["component"] == "stepper"
    assert ev[0]["payload"] == {"phase": "execution", "ref": f"stub-execution-{jid}", "reason": "destination_full",
                                "used": True, "log_state": "no_marker", "failed_workers": 0}


def test_marker_wins_over_the_summary_and_a_mismatch_is_recorded(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k2")
    _, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"),
                                log=[("j-launcher-0", "DMS_EXEC_REASON=destination_full\n", None)])
    assert reason == "destination_full"
    mismatch = _events(repos, rid, "exec_reason_mismatch")
    assert len(mismatch) == 1 and mismatch[0]["severity"] == "warning"
    assert mismatch[0]["payload"] == {
        "phase": "execution", "ref": f"stub-execution-{jid}", "marker": "destination_full", "summary": "tool_aborted"}
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_marker_equal_to_the_summary_records_no_mismatch(db):
    # 보통의 도구 실패: 러너는 마커와 summary 에 **같은** 값을 쓴다 -- 어긋남 이벤트는 둘이 다를 때만의 신호라 여기서 남으면
    # 모든 도구 실패가 경고가 되어 이벤트의 뜻이 사라진다(리뷰 2026-12-09 변이 S03).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k2-eq")
    _, reason = _fail_execution(repos, jid, summary=_summary("destination_full"),
                                log=[("j-launcher-0", "DMS_EXEC_REASON=destination_full\n", None)])
    assert reason == "destination_full"
    assert _events(repos, rid, "exec_reason_mismatch") == []
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_failed_worker_pod_blocks_the_fallback(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k3")
    _, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"),
                                log=NO_MARKER + [("j-worker-1", "sshd: lost\n", None)])
    assert reason == "execution_failed"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert ev[0]["payload"]["used"] is False and ev[0]["payload"]["failed_workers"] == 1


def test_worker_only_log_is_no_launcher_and_blocks_the_fallback(db):
    # launcher 없이 실패 워커만 읽힌 로그 -- 워커는 launcher 가 아니다(log_state no_launcher, 리뷰 2026-12-09 변이 S09).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k3-w")
    _, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"),
                                log=[("j-worker-1", "sshd: lost\n", None)])
    assert reason == "execution_failed"
    p = _events(repos, rid, "exec_reason_from_summary")[0]["payload"]
    assert p["log_state"] == "no_launcher" and p["failed_workers"] == 1 and p["used"] is False


def test_timed_out_execution_never_takes_the_summary_reason(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k4")
    job, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"), log=NO_MARKER,
                                  status=ExecStatus.TIMED_OUT)
    assert job["state"] == "TimedOut" and reason == "execution_failed"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_timed_out_preview_never_takes_the_summary_reason(db):
    # 미리보기 시간초과도 같은 규칙이다 -- 시한으로 죽은 미리보기에 도구 사유(tool_aborted)를 붙이지 않는다(리뷰 2026-12-09 변이 S22).
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    reason = _fail_preview(repos, jid, summary=_summary("tool_aborted", dryrun=True), log=NO_MARKER,
                           status=ExecStatus.TIMED_OUT)
    assert reason == "preview_timed_out"
    assert repos.data_jobs.get_job(jid)["state"] == "TimedOut"
    assert _events(repos, rid, "exec_reason_from_summary") == []


@pytest.mark.parametrize("dryrun", [False, None, "yes", 1])
def test_preview_rejects_a_summary_whose_dryrun_is_not_exactly_true(db, dryrun):
    # 미리보기 단계는 dryrun is True 인 summary 만 받는다 -- 실행 summary(False)·모름(None)·이상한 모양을 미리보기 사유로 쓰지 않는다.
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    summary = _summary("tool_aborted", dryrun=dryrun, rc=1)
    assert _fail_preview(repos, jid, summary=summary, log=NO_MARKER) == "preview_failed"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_cancelled_batch_child_does_not_record_a_summary_fallback(db):
    # 배치 취소가 지운 vcjob(launcher 없음)을 FAILED 로 본 자식 -- _finalize 가 Cancelled 로 바꾸므로 폴백 진단 이벤트(F2 원인 가르기
    # 자료)에 취소 잡음을 남기지 않는다(2026-12-09 리뷰).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k6")
    bid = repos.batches.create(operation="scan", requester_id="admin", actor="admin", max_concurrency=1,
                               options={}, note=None, items=[{"storage": "s1", "target": "a"}],
                               status="Running", name="c", auth_method="session")
    db.execute("UPDATE requests SET batch_id = :b WHERE request_id = :r", {"b": bid, "r": rid})
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_Settings())
    stepper.run_once()
    stepper.run_once()
    repos.batches.set_status(bid, "Cancelling")
    from dms.batch_cancel import mark_cancel_reached
    mark_cancel_reached(repos, rid, bid, component="api")
    ref = f"stub-execution-{jid}"
    adapter.script(ref, [ExecStatus.FAILED])
    adapter.set_summary(ref, _summary("destination_full"))
    adapter.set_log(ref, [])
    stepper.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "Cancelled"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "cancelled_by_batch"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_cancelling_batch_child_the_cancel_has_not_reached_keeps_the_fallback(db):
    # 배치는 Cancelling 이지만 이 자식에는 취소가 아직 닿지 않았다(마크 없음) -- _finalize 의 「취소가 닿지 않은 자식의 진짜 실패는
    # 그대로 실패」와 같은 규칙으로 summary 사유를 잃지 않는다(취소 가드는 두 조건 모두일 때만, 리뷰 2026-12-09 변이 S07b·S07c).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k7")
    bid = repos.batches.create(operation="scan", requester_id="admin", actor="admin", max_concurrency=1,
                               options={}, note=None, items=[{"storage": "s1", "target": "a"}],
                               status="Running", name="c", auth_method="session")
    db.execute("UPDATE requests SET batch_id = :b WHERE request_id = :r", {"b": bid, "r": rid})
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_Settings())
    stepper.run_once()
    stepper.run_once()
    repos.batches.set_status(bid, "Cancelling")
    ref = f"stub-execution-{jid}"
    adapter.script(ref, [ExecStatus.FAILED])
    adapter.set_summary(ref, _summary("destination_full"))
    adapter.set_log(ref, NO_MARKER)
    stepper.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == "Failed"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "destination_full"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["payload"]["used"] is True


@pytest.mark.parametrize("summary", [
    _summary("rm_everything"), _summary("workers_unreachable"), _summary("source_path_redirected"),
    # ssc 의 EXECUTION_REASONS 여분(워커 셸 마커·rm 종류 묶기)은 도구 전 거부라 마커로만 온다 -- summary 사유로 받지 않는다.
    _summary("identity_groups_not_applied"), _summary("target_changed_since_preview"),
    _summary("tool_aborted", rc=0), _summary("tool_aborted", rc=None), _summary("tool_aborted", rc=True),
    # 도구가 스스로 끝낸 코드(1·255)만 -- mpirun 205(orted 연락 끊김, 인프라 중단)·신호(음수)는 부분 출력의 사유라 믿지 않는다.
    _summary("destination_full", rc=205), _summary("sync_items_failed", rc=-9), _summary("tool_aborted", rc=2),
    # ssc 는 요청자가 자기 summary.json 을 바꿀 수 있다(summary_failure_reason docstring) -- 해시가 안 되는 returncode 가 TypeError 로
    # 실패 종단을 step_error 루프에 가두지 않는다(그러면 이 시험은 Failed 가 아니라 비종단에 머문다). float 은 러너가 쓰지 않는 모양.
    _summary("tool_aborted", rc=[1]), _summary("tool_aborted", rc={"rc": 255}), _summary("tool_aborted", rc=1.0),
    {k: v for k, v in _summary("tool_aborted").items() if k != "detail_version"},
    _summary("tool_aborted", dryrun=True),                 # 단계가 다르다(실행 단계에 미리보기 summary)
    _summary("preview_scan_incomplete"),                   # 미리보기 전용 사유
    _summary(["tool_aborted"]), {"files": 0, "bytes": 0}, None, "x",
])
def test_execution_fallback_rejects_odd_summaries(db, summary):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k5")
    job, reason = _fail_execution(repos, jid, summary=summary, log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "execution_failed"
    assert _events(repos, rid, "step_error") == []                                       # 한 번에 종단했다(재시도 루프 없음)


@pytest.mark.parametrize("rc", [[1], {"rc": 255}, 1.0])
def test_preview_fallback_with_an_odd_returncode_fails_once_instead_of_looping(db, rc):
    # 미리보기 실패 종단의 같은 가드(2026-12-10 dms-k8s 579f0d55 이식): 해시가 안 되는 returncode 가 TypeError 로 미리보기 실패
    # 종단을 step_error 루프에 가두지 않는다. float 1.0 은 러너가 쓰지 않는 모양이다.
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    reason = _fail_preview(repos, jid, summary=_summary("tool_aborted", dryrun=True, rc=rc), log=NO_MARKER)
    assert reason == "preview_failed" and repos.data_jobs.get_job(jid)["state"] == "Failed"
    assert _events(repos, rid, "step_error") == [] and _events(repos, rid, "exec_reason_from_summary") == []


# 기대값은 상수에서 계산하지 않고 손으로 적는다 -- 상수를 고치는 변경(예: 실행 사유를 미리보기 전용으로 잘못 넣기)이 기대값까지
# 같이 바꿔 조용히 통과하지 않게(리뷰 2026-12-09 변이 E15).
_EXECUTION_ONLY = ("destination_full", "destination_read_only", "sync_stopped_max_errors", "sync_type_change_refused",
                   "source_scan_incomplete", "sync_items_failed", "rm_items_failed", "destination_full_attributes")
_PREVIEW_ONLY = ("preview_scan_incomplete", "preview_source_link_unreadable")


def test_summary_failure_reason_matrix():
    assert PREVIEW_ONLY_TOOL_REASONS == frozenset(_PREVIEW_ONLY)
    assert TOOL_FAILURE_REASONS == frozenset(_EXECUTION_ONLY + _PREVIEW_ONLY + ("tool_aborted",))
    for code in _EXECUTION_ONLY:
        assert summary_failure_reason(_summary(code, rc=1), phase="execution") == code
        assert summary_failure_reason(_summary(code, rc=255), phase="execution") == code
        assert summary_failure_reason(_summary(code, dryrun=True), phase="preview") is None
    for code in _PREVIEW_ONLY:
        assert summary_failure_reason(_summary(code, dryrun=True, rc=1), phase="preview") == code
        assert summary_failure_reason(_summary(code), phase="execution") is None
    assert summary_failure_reason(_summary("tool_aborted", dryrun=True), phase="preview") == "tool_aborted"
    assert summary_failure_reason(_summary("tool_aborted"), phase="execution") == "tool_aborted"
    assert summary_failure_reason(_summary("tool_aborted"), phase="preflight") is None
    assert summary_failure_reason(_summary("destination_full", rc=205), phase="execution") is None
    for rc in ([1], [255], {"rc": 255}, (1,), 1.0, 255.0, "1", b"1"):                     # int 가 아니면 대조하지 않는다(던지지 않는다)
        assert summary_failure_reason(_summary("tool_aborted", rc=rc), phase="execution") is None, rc
        assert summary_failure_reason(_summary("tool_aborted", dryrun=True, rc=rc), phase="preview") is None, rc
    # 단계 대조는 dryrun 의 **정확한 bool** 로만 한다 -- null(모름)·키 없음·0·문자열을 어느 단계로도 접지 않는다(CLAUDE.md
    # 「null ≠ 실패」; 러너는 늘 bool(dryrun) 을 쓰므로 다른 모양은 엇놓였거나 바꿔친 summary 다).
    for dryrun in (False, None, 0, 1, "yes", "true"):
        assert summary_failure_reason(_summary("tool_aborted", dryrun=dryrun, rc=1), phase="preview") is None
    no_dryrun = {k: v for k, v in _summary("tool_aborted", dryrun=True).items() if k != "dryrun"}
    assert summary_failure_reason(no_dryrun, phase="preview") is None
    for dryrun in (True, None, 0, 1, "", "false"):
        assert summary_failure_reason(_summary("destination_full", dryrun=dryrun), phase="execution") is None
    no_dryrun = {k: v for k, v in _summary("destination_full").items() if k != "dryrun"}
    assert summary_failure_reason(no_dryrun, phase="execution") is None


def test_preview_only_reasons_match_the_runner_dryrun_branch():
    # 제어면의 미리보기 전용 집합은 러너 _derive_reason 의 dryrun 분기가 낼 수 있는 사유(tool_aborted 제외)와 같아야 한다 -- 러너가
    # 미리보기 사유를 더하면 제어면도 같은 커밋에서 알아야 한다(모르면 미리보기 폴백이 그 사유를 버린다).
    from dms_job_runner import runner
    assert PREVIEW_ONLY_TOOL_REASONS == frozenset({runner.PREVIEW_SCAN_INCOMPLETE, runner.PREVIEW_SOURCE_LINK_UNREADABLE})
    assert runner._derive_reason("nsync", {"scan_errors": 1}, dryrun=True) == "preview_scan_incomplete"
    assert runner._derive_reason("dsync", {"aborted": True}, dryrun=True) == "tool_aborted"


# ---- root 변형 -- 폴백은 신원을 보지 않는다 ----

def test_root_job_takes_the_same_summary_fallback(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k-root", root=True)
    assert repos.data_jobs.get_job(jid)["worker_pool"]["identity"]["uid"] == 0
    job, reason = _fail_execution(repos, jid, summary=_summary("destination_full"), log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "destination_full"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["payload"]["used"] is True and ev[0]["payload"]["log_state"] == "no_marker"


# ---- ssc 고유 -- LDAP 신원·워커 셸 마커·러너의 도구 전 거부 ----

def test_ldap_sync_edquot_summary_falls_back_to_destination_full(db):
    # 비 root(LDAP) sync 가 목적지 쿼터에 걸린 실행(EDQUOT 122): 러너는 mfu_abort 레코드로 destination_full 을 정해 summary 에
    # 쓴다(abort.errnos [122]). launcher 파드가 사라져 마커를 잃어도(read_log 에 launcher 없음) 같은 사유가 남는다.
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    assert repos.data_jobs.get_job(jid)["worker_pool"]["identity"]["uid"] == 10001
    summary = _summary("destination_full", abort={"op": "write", "errnos": [122], "site": "mfu_io.c:1068"},
                       metadata_errors=0)
    job, reason = _fail_sync_execution(repos, jid, summary=summary, log=[])
    assert job["state"] == "Failed" and reason == "destination_full"
    assert repos.requests.last_reason_code(rid) == "destination_full"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert len(ev) == 1 and ev[0]["payload"]["phase"] == "execution"
    assert ev[0]["payload"]["used"] is True and ev[0]["payload"]["log_state"] == "no_launcher"


def test_worker_shell_group_marker_beats_a_summary_tool_reason_without_a_mismatch(db):
    # 워커 셸(_identity_materialize_stmt)의 보조 그룹 마커는 실패 워커 파드 로그에만 있다. 같은 실행의 summary 에 도구 사유가
    # 있어도 마커가 이긴다 -- 이 마커는 도구 사유(TOOL_FAILURE_REASONS)가 아니라 러너가 같은 값을 쓰는 짝이 없으므로 「어긋남」
    # 이벤트를 남기지 않는다(그 이벤트는 같은 러너가 두 곳에 쓴 값이 다를 때만의 신호다).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k-groups")
    _, reason = _fail_execution(
        repos, jid, summary=_summary("tool_aborted"),
        log=[("j-launcher-0", "ORTE was unable to reliably start one or more daemons\n", None),
             ("j-worker-0", "dms: groups= 10000  expected= 10000 10010 \n"
                            "DMS_EXEC_REASON=identity_groups_not_applied\n", None)])
    assert reason == "identity_groups_not_applied"
    assert _events(repos, rid, "exec_reason_mismatch") == []
    assert _events(repos, rid, "exec_reason_from_summary") == []


# 러너가 도구를 띄우기 전에 끝내는 경로의 summary 는 returncode null 인 3키뿐이다(워커 준비 실패·rm 대상 봉쇄 6c·rm 종류 묶기 6d).
_PRE_TOOL = {"returncode": None, "files": None, "bytes": None}


@pytest.mark.parametrize("marker", ["workers_unreachable", "target_path_redirected", "target_changed_since_preview"])
def test_pre_tool_rejection_summary_never_takes_the_fallback(db, marker):
    assert summary_failure_reason(_PRE_TOOL, phase="execution") is None
    assert summary_failure_reason(_PRE_TOOL, phase="preview") is None
    repos = Repositories(db)
    log = [("j-launcher-0", f"DMS_EXEC_REASON={marker}\n", None)]
    if marker == "workers_unreachable":
        rid, jid = _scan_job(repos, f"k-{marker}")
        _, reason = _fail_execution(repos, jid, summary=dict(_PRE_TOOL), log=log)
    else:
        # rm 전용 마커(6c 대상 봉쇄·6d 종류 묶기)는 실제 rm 잡(drm)의 컨펌 뒤 실행에서 지난다.
        rid, jid = _rm_job(repos, f"k-{marker}")
        job, reason = _fail_sync_execution(repos, jid, summary=dict(_PRE_TOOL), log=log)
        assert job["tool"] == "drm" and job["state"] == "Failed"
    assert reason == marker
    assert _events(repos, rid, "exec_reason_mismatch") == []
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_pre_tool_rejection_with_the_launcher_gone_stays_execution_failed(db):
    # 마커를 담은 launcher 로그를 잃으면 3키 summary 에는 사유가 없다 -- 지어내지 않고 execution_failed(폴백 이벤트도 없다).
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k-pre-gone")
    _, reason = _fail_execution(repos, jid, summary=dict(_PRE_TOOL), log=[])
    assert reason == "execution_failed"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_unknown_tool_rc1_without_detail_version_is_not_a_fallback(db):
    # 러너 층3(allowlist 밖 도구)은 상세 없이 {"returncode": 1, ...} 3키만 쓴다 -- detail_version 이 없어 폴백 대상이 아니다.
    unknown = {"returncode": 1, "files": None, "bytes": None}
    assert summary_failure_reason(unknown, phase="execution") is None
    assert summary_failure_reason({**unknown, "reason": "tool_aborted"}, phase="execution") is None
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k-unknown")
    _, reason = _fail_execution(repos, jid, summary=unknown,
                                log=[("j-launcher-0", "DMS_JR_UNKNOWN_TOOL tool='rm' allowed=(...)\n", None)])
    assert reason == "execution_failed"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_runuser_failure_summary_without_a_reason_stays_execution_failed(db):
    # LDAP 사용자가 launcher 에 물질화되지 않아 runuser 자체가 rc 1 로 끝나면 도구 출력이 없어 러너 _derive_reason 이 None 이다 --
    # summary 는 v2 머리만 있고 reason 키가 없다. 폴백은 사유를 지어내지 않는다.
    runuser = {"returncode": 1, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": False}
    assert summary_failure_reason(runuser, phase="execution") is None
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    job, reason = _fail_sync_execution(
        repos, jid, summary=runuser, log=[("j-launcher-0", "runuser: user alice does not exist\n", None)])
    assert job["state"] == "Failed" and reason == "execution_failed"
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_ldap_attribute_eperm_only_failure_stays_execution_failed(db):
    # ssc 고유 결정(2026-12-09 이식): 비 root(LDAP) 잡은 --chown uid:gid 라 chown EPERM 은 피하지만, 갱신 단계에서 남의 소유인 기존
    # 목적지 항목의 utime·chmod 가 EPERM(1)으로 실패할 수 있다 -- rc 1·속성 줄만(metadata_errors > 0)·도구 사유 없음. 새 사유를
    # 만들지 않고 지금처럼 execution_failed 로 접는다(destination_full_attributes 는 ENOSPC·EDQUOT errno 가 있어야 한다). 속성 줄
    # 수는 result_summary 에 그대로 남아 포탈 결과 카드의 경고 줄이 쓴다.
    eperm = {"returncode": 1, "files": 3, "bytes": 30, "detail_version": 2, "tool": "dsync", "dryrun": False,
             "copy_failed": 0, "create_failed": 0, "metadata_errors": 4}
    assert summary_failure_reason(eperm, phase="execution") is None
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    job, reason = _fail_sync_execution(repos, jid, summary=eperm, log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "execution_failed"
    assert job["result_summary"]["metadata_errors"] == 4
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_ssc_execution_reason_extras_stay_markers_only():
    # ssc EXECUTION_REASONS 의 여분 둘은 살아 있는 마커다(k8s 는 identity_groups_not_applied 를 은퇴시켰다 -- 그 단정은 옮기지
    # 않는다). 둘 다 도구 사유가 아니라 summary 폴백이 받지 않는다.
    for code in ("identity_groups_not_applied", "target_changed_since_preview"):
        assert code in EXECUTION_REASONS and code not in TOOL_FAILURE_REASONS
        assert summary_failure_reason(_summary(code), phase="execution") is None


# --- 모양이 틀린 summary 가 종단을 막지 않는다(2026-12-10 dms-k8s 579f0d55 이식 -- rc 가드의 적대 검토가 찾은 같은 계열) ---------
# ssc 에선 summary.json 이 잡 실행 신원이 쓸 수 있는 파일이다(stepper._summary_store_problem docstring). 짝 없는 서로게이트(ASCII 파일
# 바이트의 \u 이스케이프라 엄격 UTF-8 관문을 지난다)와 BIGINT 를 넘는 수는 DB 쓰기에서 던진다. 예전엔 성공·실패·미리보기 모두 종단
# 전이 **전**에 던져 잡이 run_once 의 step_error 루프에 매 스윕 꼈다(stepper._read_summary·_summary_store_problem,
# data_jobs._as_count).

_BAD = json.loads('"/a/\\udcff"')


def _odd(**extra):
    return {"returncode": 1, "files": 2, "bytes": 3, "detail_version": 2, "tool": "dsync", "dryrun": False, **extra}


def _run_execution(repos, jid, tmp_path, *, status, summary):
    adapter = StubExecutionAdapter()
    settings = _Settings()
    settings.artifact_base_uri = f"file://{tmp_path}"     # base 가 보인다 -- 성공의 요약 없음은 즉시 확정(_defer_summary 로 미루지 않는다)
    stepper = JobStepper(repos, adapter, settings=settings)
    stepper.run_once()                                   # Pending -> Preflight
    stepper.run_once()                                   # Preflight ok -> Running(execution 제출)
    ref = f"stub-execution-{jid}"
    adapter.script(ref, [status])
    adapter.set_summary(ref, summary)
    adapter.set_log(ref, NO_MARKER)
    stepper.run_once()
    return repos.data_jobs.get_job(jid)


@pytest.mark.parametrize("status, state", [(ExecStatus.FAILED, "Failed"), (ExecStatus.TIMED_OUT, "TimedOut"),
                                           (ExecStatus.SUCCEEDED, "Succeeded")])
def test_a_lone_surrogate_in_the_summary_does_not_block_the_execution_terminal(db, tmp_path, status, state):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k7")
    job = _run_execution(repos, jid, tmp_path, status=status,
                         summary=_odd(reason="destination_full",
                                      failure_samples=[{"op": "write", "errno": 28, "path": _BAD}]))
    assert job["state"] == state
    assert _events(repos, rid, "step_error") == []
    ev = _events(repos, rid, "summary_unstorable")
    assert len(ev) == 1 and ev[0]["payload"] == {"ref": f"stub-execution-{jid}", "error": "UnicodeEncodeError"}
    # 쓰지 못한 summary 는 모름이다: 실패·시간초과는 기록하지 않고(사유 폴백도 없다), 성공은 지금의 「요약 없음」 표지
    assert job["result_summary"] == ({"summary_unavailable": True} if state == "Succeeded" else None)
    if state == "Failed":
        assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "execution_failed"
    if state == "Succeeded":
        # 접힌 성공은 「요약 없음」 경로 그대로라 summary_unreadable 도 남는다(dms-k8s 와 같은 동작 -- 이벤트 뜻 다듬기는 BACKLOG)
        kinds = [e["event_type"] for e in repos.observability.events_for_request(rid) if e["event_type"].startswith("summary_")]
        assert kinds == ["summary_unstorable", "summary_unreadable"], kinds


@pytest.mark.parametrize("status, reason", [(ExecStatus.SUCCEEDED, "empty_preview"), (ExecStatus.FAILED, "preview_failed"),
                                            (ExecStatus.TIMED_OUT, "preview_timed_out")])
def test_a_lone_surrogate_in_the_summary_does_not_block_the_preview(db, status, reason):
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    # 값을 소독해 저장하는 변이(접지 않고 서로게이트만 지우기)도 아래 result_summary is None 단언이 가른다(사본이 하나라도 남으면 빨강)
    got = _fail_preview(repos, jid, log=NO_MARKER, status=status,
                        summary=_summary("tool_aborted", dryrun=True, rc=1, files=5, bytes=7,
                                         failure_samples=[{"path": _BAD}]))
    assert got == reason
    assert _events(repos, rid, "step_error") == [] and len(_events(repos, rid, "summary_unstorable")) == 1
    job = repos.data_jobs.get_job(jid)
    # 성공의 지문·사본도, 실패·시간초과의 보충 사본(result_summary)도 남기지 않는다(preview_summary 만 보면 실패 둘은 빈 단언).
    # files_count·bytes_count 는 보지 않는다 -- 미리보기는 어느 종단이든 승격하지 않아(set_preview 는 그 칸을 쓰지 않고 실패 보강은
    # promote_counts=False) 늘 NULL 이다.
    assert job["preview_summary"] is None and job["result_summary"] is None


# 포탈이 보여 줄 수 없는 summary(그 요청의 잡 목록·배치 상세 항목 응답이 500) -- NaN·Infinity·깊은 중첩도 모름으로 접는다.
def _nested(depth):
    node = {"x": 1}
    for _ in range(depth - 1):
        node = {"n": node}
    return node


_UNRENDERABLE = [({"nan": float("nan")}, "ValueError"), ({"inf": float("inf")}, "ValueError"),
                 ({"failure_samples": [{"rate": float("-inf")}]}, "ValueError"), (_nested(40), "TooDeep")]


@pytest.mark.parametrize("extra, error", _UNRENDERABLE)
def test_a_summary_the_portal_cannot_render_is_folded_for_execution(db, tmp_path, extra, error):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k9")
    job = _run_execution(repos, jid, tmp_path, status=ExecStatus.SUCCEEDED, summary=_odd(**{"x": extra}))
    assert job["state"] == "Succeeded" and job["result_summary"] == {"summary_unavailable": True}
    ev = _events(repos, rid, "summary_unstorable")
    assert len(ev) == 1 and ev[0]["payload"]["error"] == error and _events(repos, rid, "step_error") == []


@pytest.mark.parametrize("extra, error", _UNRENDERABLE)
def test_a_summary_the_portal_cannot_render_is_folded_for_preview(db, extra, error):
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    got = _fail_preview(repos, jid, log=NO_MARKER, status=ExecStatus.SUCCEEDED,
                        summary=_summary("tool_aborted", dryrun=True, rc=0, x=extra))
    assert got == "empty_preview"
    ev = _events(repos, rid, "summary_unstorable")
    assert len(ev) == 1 and ev[0]["payload"]["error"] == error and _events(repos, rid, "step_error") == []
    assert repos.data_jobs.get_job(jid)["preview_summary"] is None


@pytest.mark.parametrize("status, state", [(ExecStatus.FAILED, "Failed"), (ExecStatus.TIMED_OUT, "TimedOut")])
@pytest.mark.parametrize("extra, error", [({"nan": float("nan")}, "ValueError"), (_nested(40), "TooDeep")])
def test_an_unrenderable_failed_summary_is_not_kept(db, tmp_path, status, state, extra, error):
    # 실패·시간초과 보강 자리(_surface_failed_artifact)도 그릴 수 없는 summary 를 접는다 -- 서로게이트만으로는 이 자리의 NaN·깊은
    # 중첩 회귀(DB 엔 들어가 포탈 잡 목록이 500)를 못 본다.
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k9f")
    job = _run_execution(repos, jid, tmp_path, status=status, summary=_odd(reason="tool_aborted", x=extra))
    assert job["state"] == state and job["result_summary"] is None and job["files_count"] is None
    ev = _events(repos, rid, "summary_unstorable")
    assert len(ev) == 1 and ev[0]["payload"]["error"] == error and _events(repos, rid, "step_error") == []
    if state == "Failed":
        assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "execution_failed"   # 접힌 summary 로 사유 폴백 없음


@pytest.mark.parametrize("status, state", [(ExecStatus.FAILED, "Failed"), (ExecStatus.TIMED_OUT, "TimedOut"),
                                           (ExecStatus.SUCCEEDED, "Succeeded")])
@pytest.mark.parametrize("key, value", [("files", 2 ** 64), ("bytes", 2 ** 63)])
def test_a_count_beyond_bigint_is_unknown_and_does_not_block_the_terminal(db, tmp_path, status, state, key, value):
    # ssc: dscan files·bytes 는 러너가 int64 로 자르지 않는다(parsers.parse_scan_counts·_scan_total_bytes) -- 실행 신원이 쓰는
    # dscan-report.json 만으로도 이 값에 닿는다.
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k8")
    job = _run_execution(repos, jid, tmp_path, status=status, summary=_odd(**{key: value}))
    assert job["state"] == state and _events(repos, rid, "step_error") == []
    assert job[f"{key}_count"] is None                                                   # 넘는 값은 모름(NULL) -- 0 이 아니다
    assert job["result_summary"][key] == value                                           # JSON 사본은 그대로 남는다
    other = "bytes" if key == "files" else "files"
    assert job[f"{other}_count"] == _odd()[other]
    assert _events(repos, rid, "summary_unstorable") == []                               # 큰 수는 JSON 으로는 쓸 수 있다


def test_a_count_at_the_bigint_limit_is_promoted(db, tmp_path):
    # 양성 대조: 상한 그 값(2**63-1)은 DB 까지 승격된다 -- 상한을 하나 모자라게 바꾸는 회귀를 DB 층에서 본다. 0 은 정상값.
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k8e")
    job = _run_execution(repos, jid, tmp_path, status=ExecStatus.SUCCEEDED, summary=_odd(files=2 ** 63 - 1, bytes=0))
    assert job["state"] == "Succeeded" and job["files_count"] == 2 ** 63 - 1 and job["bytes_count"] == 0


def test_a_preview_count_beyond_bigint_reaches_confirm_pending_with_the_copy(db):
    # 회귀 가드(수정 전에도 통과): 미리보기는 계수 칸을 쓰지 않아(set_preview 는 preview_summary JSON 사본만) 큰 수도 그대로
    # ConfirmPending 이다 -- 배치 확인의 합(preview_files)이 _as_count 로 그 값을 모름으로 센다.
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    _fail_preview(repos, jid, log=NO_MARKER, status=ExecStatus.SUCCEEDED,
                  summary={"returncode": 0, "files": 2 ** 64, "bytes": 2 ** 63, "detail_version": 2, "tool": "dsync",
                           "dryrun": True})
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == "ConfirmPending" and _events(repos, rid, "step_error") == []
    assert (job["preview_summary"]["files"], job["preview_summary"]["bytes"]) == (2 ** 64, 2 ** 63)
    assert _events(repos, rid, "summary_unstorable") == []          # 정수 크기는 _summary_store_problem 이 보지 않는다(_as_count 몫)


def test_summary_store_problem_and_count_bounds():
    from dms.repositories.data_jobs import _as_count
    from dms.stepper import _summary_store_problem
    assert _summary_store_problem(None) is None
    assert _summary_store_problem({"files": 2 ** 64, "path": "/데이터/가", "x": "�"}) is None   # 큰 수·한글·대체 문자
    for bad in ({"p": _BAD}, {_BAD: 1}, [_BAD], {"a": [{"b": _BAD}]}):                   # 값·키·목록·중첩 어디든
        assert _summary_store_problem(bad) == "UnicodeEncodeError", bad
    assert _summary_store_problem({"rate": 1.5, "percent": 100.0}) is None              # 유한 float 은 정상값
    for bad in ({"v": float("nan")}, {"v": json.loads("1e999")}, [json.loads("-Infinity")]):
        assert _summary_store_problem(bad) == "ValueError", bad
    assert _summary_store_problem(_nested(32)) is None                                  # 상한 = 32 단까지
    assert _summary_store_problem(_nested(33)) == "TooDeep"
    deep = json.loads("[" * 900 + "]" * 900)                                            # json.loads 는 받지만 API 는 못 그린다
    assert _summary_store_problem(deep) == "TooDeep"
    # 검사 자체가 재귀로 터지지 않는다 -- 900 단은 재귀 한도(1000)보다 얕아 깊이를 끝까지 재는 재귀 구현도 통과하므로, 한도를 넘는
    # 깊이로 그런 구현(·json.dumps 의 RecursionError 에 기대는 구현)이 RecursionError 로 새는 회귀를 막는다.
    # 반복문으로 만든다(json.loads 의 깊이 한도는 파이썬 버전마다 다르다 -- 이미지 3.11 은 ~1000, venv 3.12 는 ~1만).
    deep_list = []
    for _ in range(3000):
        deep_list = [deep_list]
    assert _summary_store_problem(deep_list) == "TooDeep"
    assert _summary_store_problem(_nested(5000)) == "TooDeep"
    assert _as_count(2 ** 63 - 1) == 2 ** 63 - 1 and _as_count(0) == 0                  # 0 은 정상값
    for v in (2 ** 63, 2 ** 64, -1, True, 1.0, "1", None):
        assert _as_count(v) is None, v
