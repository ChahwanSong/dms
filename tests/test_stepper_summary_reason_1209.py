"""마커가 없을 때 summary.json 의 도구 사유로 물러난다(2026-12-09 배치 사유 분석 F2).

실 배치에서 summary.json 에는 reason(tool_aborted·destination_full)이 있는데 잡 사유는 execution_failed 인 Failed 6건이 있었다 --
launcher 로그(마커)는 파드와 함께 사라질 수 있지만 summary 는 공유 스토리지에 남는다. 폴백은 단계·화이트리스트를 대조하고
(execution_manifests.summary_failure_reason), 마커가 늘 이기며, 실패한 워커 파드가 있거나 시간초과면 쓰지 않는다."""
import json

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
    # returncode 가 해시 안 되는 값(list·dict)이면 예전엔 `in` 이 TypeError -- 종단 전이 전에 던져 잡이 run_once 의 step_error
    # 루프에 매 스윕 꼈다(2026-12-10, dms-ssc 이식 검토). float 1.0 은 해시가 1 과 같아 통과하던 모양 -- 러너가 쓰지 않는다.
    _summary("tool_aborted", rc=[1]), _summary("tool_aborted", rc={"1": 1}), _summary("tool_aborted", rc=1.0),
])
def test_execution_fallback_rejects_odd_summaries(db, summary):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k5")
    job, reason = _fail_execution(repos, jid, summary=summary, log=NO_MARKER)
    assert job["state"] == "Failed" and reason == "execution_failed"
    assert _events(repos, rid, "step_error") == []                                       # 한 번에 종단했다(재시도 루프 없음)


@pytest.mark.parametrize("rc", [[1], {"1": 1}, 1.0])
def test_preview_fallback_with_an_odd_returncode_fails_once_instead_of_looping(db, rc):
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    reason = _fail_preview(repos, jid, summary=_summary("tool_aborted", dryrun=True, rc=rc), log=NO_MARKER)
    assert reason == "preview_failed" and repos.data_jobs.get_job(jid)["state"] == "Failed"
    assert _events(repos, rid, "step_error") == [] and _events(repos, rid, "exec_reason_from_summary") == []


def test_summary_failure_reason_matrix():
    for code in TOOL_FAILURE_REASONS:
        ex = summary_failure_reason(_summary(code), phase="execution")
        pv = summary_failure_reason(_summary(code, dryrun=True), phase="preview")
        assert ex == (None if code in PREVIEW_ONLY_TOOL_REASONS else code)
        assert pv == (code if code == "tool_aborted" or code in PREVIEW_ONLY_TOOL_REASONS else None)
    assert summary_failure_reason(_summary("tool_aborted"), phase="preflight") is None
    assert summary_failure_reason(_summary("sync_items_failed", rc=1), phase="execution") == "sync_items_failed"
    assert summary_failure_reason(_summary("destination_full", rc=205), phase="execution") is None
    for rc in ([1], [255], {"1": 1}, (1,), 1.0, 255.0, "1", b"1"):                         # int 가 아니면 대조하지 않는다(던지지 않는다)
        assert summary_failure_reason(_summary("tool_aborted", rc=rc), phase="execution") is None, rc
        assert summary_failure_reason(_summary("tool_aborted", dryrun=True, rc=rc), phase="preview") is None, rc
    assert PREVIEW_ONLY_TOOL_REASONS <= TOOL_FAILURE_REASONS


# --- 모양이 틀린 summary 가 종단을 막지 않는다(2026-12-10 -- rc 가드의 적대 검토가 찾은 같은 계열) ---------------------------
# 짝 없는 서로게이트(ASCII 파일 바이트의 \u 이스케이프라 엄격 UTF-8 관문을 지난다)와 BIGINT 를 넘는 수는 DB 쓰기에서 던진다.
# 예전엔 성공·실패·미리보기 모두 종단 전이 **전**에 던져 잡이 run_once 의 step_error 루프에 매 스윕 꼈다
# (stepper._read_summary·_summary_store_problem, data_jobs._as_count).

_BAD = json.loads('"/a/\\udcff"')


def _odd(**extra):
    return {"returncode": 1, "files": 2, "bytes": 3, "detail_version": 2, "tool": "dsync", "dryrun": False, **extra}


def _run_execution(repos, jid, tmp_path, *, status, summary):
    adapter = StubExecutionAdapter()
    settings = _Settings()
    settings.artifact_base_uri = f"file://{tmp_path}"                                   # base 가 보인다 -- 성공의 요약 없음은 즉시 확정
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


@pytest.mark.parametrize("status, reason", [(ExecStatus.SUCCEEDED, "empty_preview"), (ExecStatus.FAILED, "preview_failed"),
                                            (ExecStatus.TIMED_OUT, "preview_timed_out")])
def test_a_lone_surrogate_in_the_summary_does_not_block_the_preview(db, status, reason):
    repos = Repositories(db)
    rid, jid = _sync_job(repos)
    got = _fail_preview(repos, jid, log=NO_MARKER, status=status,
                        summary=_summary("tool_aborted", dryrun=True, rc=1, failure_samples=[{"path": _BAD}]))
    assert got == reason
    assert _events(repos, rid, "step_error") == [] and len(_events(repos, rid, "summary_unstorable")) == 1
    job = repos.data_jobs.get_job(jid)
    # 성공의 지문·사본도, 실패·시간초과의 보충 사본(result_summary)도 남기지 않는다(검토: preview_summary 만 보면 실패 둘은 빈 단언)
    assert job["preview_summary"] is None and job["result_summary"] is None
    assert job["files_count"] is None and job["bytes_count"] is None


# 포탈이 보여 줄 수 없는 summary(검토 실측: 그 요청의 잡 목록·배치 항목 화면이 500) -- NaN·Infinity·깊은 중첩도 모름으로 접는다.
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


@pytest.mark.parametrize("status, state", [(ExecStatus.FAILED, "Failed"), (ExecStatus.SUCCEEDED, "Succeeded")])
@pytest.mark.parametrize("key, value", [("files", 2 ** 64), ("bytes", 2 ** 63)])
def test_a_count_beyond_bigint_is_unknown_and_does_not_block_the_terminal(db, tmp_path, status, state, key, value):
    repos = Repositories(db)
    rid, jid = _scan_job(repos, "k8")
    job = _run_execution(repos, jid, tmp_path, status=status, summary=_odd(**{key: value}))
    assert job["state"] == state and _events(repos, rid, "step_error") == []
    assert job[f"{key}_count"] is None                                                   # 넘는 값은 모름(NULL) -- 0 이 아니다
    assert job["result_summary"][key] == value                                           # JSON 사본은 그대로 남는다
    other = "bytes" if key == "files" else "files"
    assert job[f"{other}_count"] == _odd()[other]
    assert _events(repos, rid, "summary_unstorable") == []                               # 큰 수는 JSON 으로는 쓸 수 있다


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
    assert _summary_store_problem(deep) == "TooDeep"                                    # 검사 자체가 재귀로 터지지 않는다
    assert _as_count(2 ** 63 - 1) == 2 ** 63 - 1 and _as_count(0) == 0                  # 0 은 정상값
    for v in (2 ** 63, 2 ** 64, -1, True, 1.0, "1", None):
        assert _as_count(v) is None, v
