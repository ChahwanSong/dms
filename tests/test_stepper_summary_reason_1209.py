"""마커가 없을 때 summary.json 의 도구 사유로 물러난다(2026-12-09 배치 사유 분석 F2).

실 배치에서 summary.json 에는 reason(tool_aborted·destination_full)이 있는데 잡 사유는 execution_failed 인 Failed 6건이 있었다 --
launcher 로그(마커)는 파드와 함께 사라질 수 있지만 summary 는 공유 스토리지에 남는다. 폴백은 단계·화이트리스트를 대조하고
(execution_manifests.summary_failure_reason), 마커가 늘 이기며, 실패한 워커 파드가 있거나 시간초과면 쓰지 않는다."""
import pytest

from dms.domain import RequestState
from dms.execution import ExecStatus, ExecutionError, StubExecutionAdapter
from dms.execution_manifests import PREVIEW_ONLY_TOOL_REASONS, TOOL_FAILURE_REASONS, summary_failure_reason
from dms.repositories import Repositories
from dms.stepper import JobStepper


class _Settings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = False
    privileged_requesters = frozenset()
    vcjob_ttl_seconds = 86400


def _seed(repos, name):
    if repos.storages.get(name) is None:
        repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                              backend_type="cephfs", actor="test")


def _sync_job(repos):
    _seed(repos, "src")
    _seed(repos, "dst")
    rid = repos.requests.create(operation="sync", requester_id="alice", actor="alice", resource_key="k-sync",
                                payload={"run_as_root": True, "source_storage": "src", "source": "a",
                                         "destination_storage": "dst", "destination": "b"}, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    pool = {"tool": "dsync", "identity": {"uid": 0, "gid": 0, "username": "alice", "groups": [], "privileged": True},
            "candidates": {"primary": ["n1"]}, "process_count": 8, "queue": "dms-data", "priority_class": "dms-mid"}
    jid = repos.data_jobs.create_job(rid, plan_id, operation="sync", priority="mid", source_storage="src",
                                     source="a", destination_storage="dst", destination="b", options={},
                                     tool="dsync", worker_pool=pool, precondition={}, actor="planner")
    return rid, jid


def _scan_job(repos, key):
    # 실행 경로(미리보기 없이 Preflight → 실행)를 타는 잡 -- 폴백은 도구 이름을 보지 않는다(summary 의 단계·사유만).
    _seed(repos, "s1")
    rid = repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key=key,
                                payload={"run_as_root": True, "storage": "s1", "target": "a"}, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    pool = {"tool": "dscan", "identity": {"uid": 0, "gid": 0, "username": "alice", "groups": [], "privileged": True},
            "candidates": {"primary": ["n1"]}, "process_count": 8, "queue": "dms-data", "priority_class": "dms-mid"}
    jid = repos.data_jobs.create_job(rid, plan_id, operation="scan", priority="mid", storage_name="s1", target="a",
                                     options={}, tool="dscan", worker_pool=pool, precondition={}, actor="planner")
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
    assert _events(repos, rid, "exec_reason_from_summary")[0]["payload"]["failed_workers"] == 0


def test_execution_falls_back_to_the_summary_reason(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k1")
    job, reason = _fail_execution(repos, jid, summary=_summary("destination_full"), log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "destination_full"
    assert repos.requests.last_reason_code(rid) == "destination_full"


def test_marker_wins_over_the_summary_and_a_mismatch_is_recorded(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k2")
    _, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"),
                                log=[("j-launcher-0", "DMS_EXEC_REASON=destination_full\n", None)])
    assert reason == "destination_full"
    assert _events(repos, rid, "exec_reason_mismatch")[0]["payload"] == {
        "phase": "execution", "ref": f"stub-execution-{jid}", "marker": "destination_full", "summary": "tool_aborted"}
    assert _events(repos, rid, "exec_reason_from_summary") == []


def test_failed_worker_pod_blocks_the_fallback(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k3")
    _, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"),
                                log=NO_MARKER + [("j-worker-1", "sshd: lost\n", None)])
    assert reason == "execution_failed"
    ev = _events(repos, rid, "exec_reason_from_summary")
    assert ev[0]["payload"]["used"] is False and ev[0]["payload"]["failed_workers"] == 1


def test_timed_out_execution_never_takes_the_summary_reason(db):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k4")
    job, reason = _fail_execution(repos, jid, summary=_summary("tool_aborted"), log=NO_MARKER,
                                  status=ExecStatus.TIMED_OUT)
    assert job["state"] == "TimedOut" and reason == "execution_failed"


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


@pytest.mark.parametrize("summary", [
    _summary("rm_everything"), _summary("workers_unreachable"), _summary("source_path_redirected"),
    _summary("tool_aborted", rc=0), _summary("tool_aborted", rc=None), _summary("tool_aborted", rc=True),
    # 도구가 스스로 끝낸 코드(1·255)만 -- mpirun 205(orted 연락 끊김, 인프라 중단)·신호(음수)는 부분 출력의 사유라 믿지 않는다.
    _summary("destination_full", rc=205), _summary("sync_items_failed", rc=-9), _summary("tool_aborted", rc=2),
    {k: v for k, v in _summary("tool_aborted").items() if k != "detail_version"},
    _summary("tool_aborted", dryrun=True),                 # 단계가 다르다(실행 단계에 미리보기 summary)
    _summary("preview_scan_incomplete"),                   # 미리보기 전용 사유
    _summary(["tool_aborted"]), {"files": 0, "bytes": 0}, None, "x",
])
def test_execution_fallback_rejects_odd_summaries(db, summary):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k5")
    _, reason = _fail_execution(repos, jid, summary=summary, log=NO_MARKER)
    assert reason == "execution_failed"


def test_summary_failure_reason_matrix():
    for code in TOOL_FAILURE_REASONS:
        ex = summary_failure_reason(_summary(code), phase="execution")
        pv = summary_failure_reason(_summary(code, dryrun=True), phase="preview")
        assert ex == (None if code in PREVIEW_ONLY_TOOL_REASONS else code)
        assert pv == (code if code == "tool_aborted" or code in PREVIEW_ONLY_TOOL_REASONS else None)
    assert summary_failure_reason(_summary("tool_aborted"), phase="preflight") is None
    assert summary_failure_reason(_summary("sync_items_failed", rc=1), phase="execution") == "sync_items_failed"
    assert summary_failure_reason(_summary("destination_full", rc=205), phase="execution") is None
    assert PREVIEW_ONLY_TOOL_REASONS <= TOOL_FAILURE_REASONS
