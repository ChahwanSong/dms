"""배치 멈춤(취소·일시중단)의 자식 정리 -- API 라우트(routes_batches 의 :cancel·:pause)와 컨트롤러 그물(BatchOrchestrator →
sweep_cancelled)이 같은 규칙을 쓴다(2026-10-16 사용자 보고: 「배치작업 Cancel 했는데 몇분 후에 k8s 을 직접 확인해보니 아직 돌아가고 있는
launcher/worker pod 들이 보여」).

원인(스크래치 시험으로 재현): 취소는 자식마다 k8s 삭제를 **한 뒤에야** 항목·배치를 Cancelled 로 썼다. 그 사이 stepper 가
지워진 vcjob 을 실패로 보고 자식이 끝나 슬롯이 비면, 배치가 아직 Running/Previewing 이라 orchestrator 가 Queued 항목에서
**새 자식**을 만들었다. 취소는 스냅숏의 Queued/Materialized 항목을 Cancelled 로 덮을 뿐이라 그 자식 요청은 Pending 으로
남았고, planner 는 배치 상태를 보지 않아 계획했다 -- stepper 가 취소 **뒤에** 새 vcjob(launcher·worker)을 만들어 끝까지
돌렸다. 그래서:
  1) 취소 라우트가 먼저 한 트랜잭션으로 Queued 항목을 막고 배치를 **Cancelling**(비종단 -- orchestrator 가 굴리지 않고 종단
     전용 경로가 받지 않는다)으로 쓴 뒤 k8s 를 끝낸다(BatchesRepository.begin_cancel). 자식이 다 끝나면 Cancelled.
  2) planner 는 Cancelling·Cancelled 배치의 Pending 자식을 계획하지 않고 끝낸다. stepper 는 그 배치 자식의 다음 단계를
     제출하지 않고 끝내며, 취소가 지우러 온(CANCEL_MARK_EVENT -- 지우기 **전에** 남긴다) 자식의 실패(지워진 vcjob·파드를
     FAILED·REJECTED 로 본 것)를 Cancelled 로 기록한다 -- 취소가 죽인 자식이 실패 수에 들어가지 않게, 취소가 닿기 전의 진짜
     실패는 그대로.
  3) 컨트롤러(orchestrator 틱)가 유예(CANCEL_SWEEP_GRACE_SECONDS) 뒤에도 Cancelling 에 머문 배치(라우트가 끝내지 못한 취소 --
     종료 실패·API 재시작)와 살아 있는 자식이 남은 Cancelled 배치를 마저 끝낸다(sweep_cancelled). 자식마다 격리한다.

일시중단(2026-12-12 사용자 요청: 「기존 진행되고 있던 것들은 끄고 (표시는 stopped) 재시작 버튼 눌리면 stopped 잡들은 처음부터 다시
시작」)은 위 셋을 그대로 쓰고 다음만 다르다:
  - 배치는 Pausing(끄는 중) → Paused(꺼짐) -- 둘 다 비종단이고 orchestrator 가 굴리지 않는다. Queued 항목은 막지 않는다(굴리지 않으니
    자식이 생기지 않는다 -- 이미 자식을 만들던 틱은 _materialize 가 배치 행을 잠가 다시 보고 롤백한다).
  - 끈 자식의 요청·잡은 Cancelled 이고 사유만 stopped_by_batch_pause 다(새 요청·잡 상태를 만들지 않는다 -- 지표·보존·삭제·옛 이미지가
    모르는 값이 된다). 항목은 Stopped(비종단, 집계 없음) -- 재시작(BatchesRepository.resume_if_paused)이 Queued 로 되돌려 새 자식이 처음부터
    돈다.
  - 「중단이 껐다」의 근거는 **잡 행의 reason_code** 다(_stop_reason_of). 요청의 마지막 사유로 보면 안 된다: 잡을 Cancelled 로 쓴 뒤 요청을
    끝내기까지의 k8s 왕복 동안 컨트롤러의 고아 스윕이 요청을 먼저 끝낼 수 있다(설계 검토에서 재현 -- 그때 사유가 orphan_recovery 로 굳어
    항목이 종단 Cancelled 가 되고 재시작에서 조용히 빠졌다. 스윕도 이제 잡의 사유를 물려받는다).
  - Paused 는 **끈 자식의 파드·vcjob 이 클러스터에서 사라진 뒤**에만 된다(finish_pause): 지우기 요청은 파드가 사라지기 전에 돌아오므로,
    바로 재시작하면 옛 sync 파드와 새 sync 파드가 같은 목적지를 함께 쓴다. 조회하지 못하면 모름이라 Pausing 에 머물고, 유예 뒤에도 남았으면
    그물이 다시 지운다(reterminate_jobs). Paused 가 된 **뒤에** 나타나는 객체도 있다(중단과 겹친 stepper 의 제출이 늦게 닿고 그 한 번의 삭제가
    실패했거나 제출 결과를 모른다) -- 그래서 Paused 를 벗어나는 셋(재시작·취소·마지막 항목
    삭제)이 클러스터를 한 번 더 본다(leftovers·clear_leftovers). 그때도 못 지운 것은 job_reclaim 이 다시 지운다(취소 뒤 7일까지, 2026-12-25).
"""
import logging
import random
import time

from .api.cancel import sweep_after_cancel, terminate_job
from .db import dump_json, iso_plus, utc_now_iso
from .domain import DataJobState, RequestState, TERMINAL_DATA_JOB_STATES
from .execution import ExecutionError

logger = logging.getLogger(__name__)

CANCEL_REASON = "cancelled_by_batch"
PAUSE_REASON = "stopped_by_batch_pause"
# 멈추는 배치 상태 → 그 자식을 끝낼 때의 사유. 이 표가 「이 배치의 자식은 더 돌면 안 된다」의 정의다(stepper·그물 공용, stop_reason).
# planner 는 같은 판정을 리터럴로 쓴다(사유 코드 커버리지 추출기가 reason_code= 리터럴만 읽는다).
_STOP_REASONS = {"Cancelling": CANCEL_REASON, "Cancelled": CANCEL_REASON,
                 "Pausing": PAUSE_REASON, "Paused": PAUSE_REASON}
# 취소가 이 자식의 k8s 객체를 지우러 왔다는 증거(요청 단위 이벤트, 지우기 전에 남긴다) -- stepper 가 그 자식의 실패를 취소로
# 기록할지 가르는 유일한 근거다(모듈 docstring 2).
CANCEL_MARK_EVENT = "batch_cancel_terminate"
PAUSE_MARK_EVENT = "batch_pause_terminate"
_MARK_EVENTS = {CANCEL_REASON: CANCEL_MARK_EVENT, PAUSE_REASON: PAUSE_MARK_EVENT}
# 진행 중인 취소 라우트와 그물이 겹치지 않게(검증 지적: 라우트가 Cancelling 을 쓴 뒤 k8s 삭제에 몇 초를 쓰는 동안 그물이 같은
# 자식을 다시 끝내며 경고를 남겼다) -- 배치의 마지막 갱신 뒤 이만큼 지나야 그물이 손댄다.
CANCEL_SWEEP_GRACE_SECONDS = 60
# 다시 지우기(reterminate_jobs)의 틱당 잡 수 -- 잡마다 k8s 왕복이 여럿이라 컨트롤러 틱이 길어지지 않게.
_RETERMINATE_PER_TICK = 20
# 라우트가 끈 잡을 한 번 더 지울 때(clear_leftovers)의 시간 예산(초). 건수로 끊지 않는다: apiserver 가 답하면 수백 개도 금방이고, 답하지 않으면
# 호출마다 시한을 다 써 몇 개 만에 끝난다(라우트가 끝없이 매달리지 않게).
_CLEAR_LEFTOVERS_SECONDS = 20
# 같은 자식의 실패 이벤트는 이 간격에 한 번만(5초 틱마다 쌓이지 않게).
_EVENT_COOLDOWN_SECONDS = 600
_KILLED_BY_CANCEL = frozenset({DataJobState.FAILED.value, DataJobState.TIMED_OUT.value,
                               DataJobState.REJECTED.value})


def stop_reason(batch) -> "str | None":
    """이 배치의 자식을 끝내야 하면 그 사유, 아니면 None(배치 행이 없거나 굴러가는·끝난 배치)."""
    return None if batch is None else _STOP_REASONS.get(batch["status"])


def mark_cancel_reached(repos, request_id, batch_id, *, component, reason=CANCEL_REASON) -> None:
    """자식의 객체를 지우기 **전에** 남긴다(CANCEL_MARK_EVENT·PAUSE_MARK_EVENT). 기록 실패는 지우기를 막지 않는다(record_event 는 예외를
    올리지 않는다) -- 그때 그 자식의 실패는 실패로 남을 뿐(정확도 손실, 거짓 취소 아님)."""
    what = "pause" if reason == PAUSE_REASON else "cancel"
    repos.observability.record_event(component=component, severity="info", event_type=_MARK_EVENTS[reason],
                                     message=f"batch {batch_id}: terminating child for {what}"[:500],
                                     payload={"batch_id": batch_id}, request_id=request_id)


def stop_reached(repos, request_id) -> bool:
    """멈춤(취소 또는 일시중단)이 이 자식의 객체를 지우러 왔나 -- stepper 가 그 자식의 실패를 Cancelled 로 기록할지의 증거. 표지 둘을
    가르지 않는다: 일시중단이 지우다 만 자식이 있는 배치를 취소하면 상태는 Cancelling 인데 표지는 일시중단 것이다. 재시작은 새 요청을
    만들므로 옛 자식의 표지가 새 자식에 걸리지 않는다."""
    return repos.db.query_one(
        "SELECT 1 AS x FROM events WHERE request_id = :r AND event_type IN (:c, :p) LIMIT 1",
        {"r": request_id, "c": CANCEL_MARK_EVENT, "p": PAUSE_MARK_EVENT}) is not None


def _stop_reason_of(repos, request_id) -> "str | None":
    """Cancelled 로 끝난 자식이 멈춘 까닭: 잡이 Cancelled 면 **잡의** 사유, 잡이 없으면(계획 전 취소) 요청의 마지막 사유. 잡을 먼저 보는
    이유는 모듈 docstring 「일시중단」."""
    for job in repos.data_jobs.list_jobs(request_id=request_id):
        if job["state"] == DataJobState.CANCELLED.value and job.get("reason_code") is not None:
            return job["reason_code"]
    return repos.requests.last_reason_code(request_id)


def settle_child(repos, adapter, request_id, snapshot_jobs, *, actor, component,
                 batch_id=None, reason=CANCEL_REASON) -> "tuple[str | None, str | None]":
    """k8s 종료(terminate_job)를 마친 자식 요청 하나를 DB 에 기록하고 **항목에 옮길 (상태, 사유)** 를 돌려준다(상태 None =
    요청 행 없음, 사유 None = record_item_terminal 이 자식에서 읽는다). reason = 멈춤 사유(CANCEL_REASON·PAUSE_REASON).

    - 스냅숏의 비종단 잡 → Cancelled(종단 가드: 그 사이 stepper 가 끝낸 잡은 그 결과 그대로), 커밋 뒤 sweep_after_cancel
      (스냅숏 뒤 stepper 가 제출한 단계를 끝낸다).
    - 스냅숏에 잡이 없었으면 Pending CAS(cancel_if_pending -- planner 의 잡 생성과 직렬화). 지면 planner 가 그 사이 잡을
      만들었다 -- 다시 읽어 끝낸다(종료 실패는 숨기지 않고 terminate_failed 이벤트).
    - 요청 마무리는 **지금** 잡 상태로(그 사이 성공한 자식을 Cancelled 로 덮지 않는다, 거짓 취소 금지).
    - 항목 상태: 취소가 시작될 때 살아 있던 잡이 그 뒤 실패·시간 초과로 끝났으면 그것은 취소가 지운 vcjob 을 stepper 가
      실패로 본 것이다 -- 항목은 Cancelled·멈춤 사유(실패 수에 넣지 않는다, 검증 지적). 그 전에 이미 끝난 결과는
      그대로."""
    live_at_start = any(DataJobState(j["state"]) not in TERMINAL_DATA_JOB_STATES for j in snapshot_jobs)
    for job in snapshot_jobs:
        if DataJobState(job["state"]) not in TERMINAL_DATA_JOB_STATES:
            repos.data_jobs.set_job_state(job["job_id"], DataJobState.CANCELLED,
                                          reason_code=reason, actor=actor)
    for job in snapshot_jobs:
        sweep_after_cancel(repos, adapter, job)
    if not snapshot_jobs:
        if repos.requests.cancel_if_pending(request_id, reason_code=reason, actor=actor):
            return RequestState.CANCELLED.value, None
        late = repos.data_jobs.list_jobs(request_id=request_id)
        if late:
            mark_cancel_reached(repos, request_id, batch_id, component=component, reason=reason)
        for job in late:
            live_at_start = live_at_start or DataJobState(job["state"]) not in TERMINAL_DATA_JOB_STATES
            try:
                terminate_job(adapter, job)
            except ExecutionError as exc:
                _event(repos, request_id, component=component, severity="error", event_type="terminate_failed",
                       message=f"{exc.reason_code}: batch stop late child {job['job_id']}",
                       payload={"job_id": job["job_id"], "after_cancel": True})
            repos.data_jobs.set_job_state(job["job_id"], DataJobState.CANCELLED,
                                          reason_code=reason, actor=actor)
            sweep_after_cancel(repos, adapter, job)
    jobs = repos.data_jobs.list_jobs(request_id=request_id)
    if jobs and not any(j["state"] == DataJobState.CANCELLED.value for j in jobs) \
            and all(DataJobState(j["state"]) in TERMINAL_DATA_JOB_STATES for j in jobs):
        # 잡이 이미 종단이면 취소가 아니라 그 실제 결과로 요청을 화해시킨다. 만료(PreviewExpired)는 그 이름으로 남긴다(2026-12-25): 컨트롤러가
        # 만료된 잡만 커밋하고 요청을 아직 끝내지 않은 사이에 일시중단이 들어오면 orphan_recovery 로 굳어, 아래 record_item_terminal 의
        # 「중단 중 만료된 자식도 Stopped」가 걸리지 않고 실패로 세어져 재시작에서 빠졌다.
        state = DataJobState(jobs[0]["state"])
        why = "preview_expired" if state == DataJobState.PREVIEW_EXPIRED else "orphan_recovery"
    else:
        state, why = DataJobState.CANCELLED, reason
    # finalize_from_job 은 멱등(종단 요청은 건드리지 않는다 -- 잠근 행으로 다시 본다) + results 행을 남긴다.
    repos.requests.finalize_from_job(request_id, state, reason_code=why, actor=actor)
    req = repos.requests.get(request_id)
    if req is None:
        return None, None
    if live_at_start and any(j["state"] in _KILLED_BY_CANCEL for j in jobs):
        return RequestState.CANCELLED.value, reason
    return req["state"], None


def record_item_terminal(repos, batch_id, seq, request_id, req_state, *, reason_code=None) -> bool:
    """자식 요청의 종단 결과를 항목에 옮긴다 -- **Materialized 이고 아직 그 자식을 가리킬 때만**(CAS, finish_item_if_materialized) 그리고
    바꾼 쪽만 집계한다. orchestrator 의 기록·취소 라우트·컨트롤러 그물이 같은 항목을 동시에 기록해도 결과가 덮이거나 두 번 세지지
    않고, 재시작으로 새 자식에 묶인 항목을 옛 자식의 늦은 기록이 덮지 않는다(request_id 가드). 취소는 성공도 실패도 아니다(집계 없음).
    사유는 reason_code(settle_child 가 정한 것)가 없으면 요청의 실제 종단 사유 -- 사유가 없으면 NULL 이다(상태값을 사유인 양
    반복하지 않는다는 설계 결정).

    일시중단(2026-12-12): 중단이 끈 자식(Cancelled + PAUSE_REASON -- 근거는 잡 행, _stop_reason_of)은 배치의 **지금** 상태로 갈린다
    (BatchesRepository.record_paused_child -- Pausing·Paused 면 Stopped). 중단 중인 배치에서 미리보기가 만료된 자식(Rejected/
    preview_expired)도 같은 길이다: 중단이 오래 걸려 만료된 것을 실패로 세면 재시작에서 빠진다."""
    if req_state == RequestState.SUCCEEDED.value:
        with repos.db.transaction():
            moved = repos.batches.finish_item_if_materialized(batch_id, seq, "Succeeded", request_id=request_id)
            if moved:
                repos.batches.bump_counts(batch_id, succeeded=1)
        return moved
    if req_state == RequestState.CANCELLED.value:
        reason = reason_code if reason_code is not None else _stop_reason_of(repos, request_id)
        if reason == PAUSE_REASON:
            return repos.batches.record_paused_child(batch_id, seq, request_id) is not None
        return repos.batches.finish_item_if_materialized(batch_id, seq, "Cancelled", reason_code=reason,
                                                         request_id=request_id)
    reason = reason_code if reason_code is not None else repos.requests.last_reason_code(request_id)
    if reason == "preview_expired" and stop_reason(repos.batches.get(batch_id)) == PAUSE_REASON:
        return repos.batches.record_paused_child(batch_id, seq, request_id) is not None
    status = "Rejected" if req_state == RequestState.REJECTED.value else "Failed"
    with repos.db.transaction():
        moved = repos.batches.finish_item_if_materialized(batch_id, seq, status, reason_code=reason,
                                                          request_id=request_id)
        if moved:
            repos.batches.bump_counts(batch_id, failed=1)
    return moved


def stop_children(repos, adapter, batch_id, *, reason, actor, component) -> int:
    """멈춤 라우트(:cancel·:pause)의 몸통: 장벽(배치 상태 쓰기) **뒤에** 항목을 다시 읽어 자식마다 k8s 를 끝내고 기록한다. 종료가 실패한
    자식은 기록하지 않는다(파드가 돌 수 있는데 Cancelled 로 쓰면 거짓 취소 -- 상위 스펙 §5). 반환 = 그렇게 남은 수(컨트롤러 그물이
    유예 뒤 다시 시도한다)."""
    pending = 0
    for it in repos.batches.list_items(batch_id):
        rid = it.get("request_id")
        if not rid or it["status"] != "Materialized":     # 이미 기록된 항목(종단 자식)은 손대지 않는다
            continue
        repos.batches.touch_cancelling(batch_id)          # 생존 신호 -- 그물이 유예 안에서 겹치지 않게
        jobs = repos.data_jobs.list_jobs(request_id=rid)
        if jobs:
            mark_cancel_reached(repos, rid, batch_id, component=component, reason=reason)
        try:
            for job in jobs:
                terminate_job(adapter, job)
        except ExecutionError as exc:
            pending += 1
            what = "pause" if reason == PAUSE_REASON else "cancel"
            repos.observability.record_event(
                component=component, severity="error", event_type="terminate_failed",
                message=f"{exc.reason_code}: batch {what} child {rid} -- left to the controller sweep"[:500],
                payload={"batch_id": batch_id, "after_cancel": True}, request_id=rid)
            continue
        state, why = settle_child(repos, adapter, rid, jobs, actor=actor, component=component,
                                  batch_id=batch_id, reason=reason)
        if state is not None:
            record_item_terminal(repos, batch_id, it["seq"], rid, state, reason_code=why)
    return pending


def _terminate_each(adapter, refs) -> "Exception | None":
    """객체마다 격리해 지운다. 반환 = 마지막 실패(모두 됐으면 None)."""
    failed = None
    for ref in refs:
        try:
            adapter.terminate(ref)
        except Exception as exc:  # noqa: BLE001 -- 한 객체가 나머지를 막지 않는다
            failed = exc
    return failed


def reterminate_jobs(repos, adapter, job_ids, *, component, limit=None, seconds=None, now=None) -> "list[str]":
    """이미 Cancelled 로 기록한 잡의 객체를 **다시** 지운다(2026-12-12 검토 실증): Cancelled 커밋 뒤의 회수(sweep_after_cancel -- 멈추는 사이
    stepper 가 제출한 단계, ref 기록이 끊긴 객체)는 한 번뿐이라, 그 한 번이 실패하면 rm·sync 가 끝까지 돌았다. job_reclaim 이 같은 것을
    하지만(2026-12-25), 재시작은 끈 잡이 사라지기를 기다리는 중이라 여기서 바로 지우고 Pausing 도 그물의 유예 뒤 여기서 지운다. 지우는 것은 그 잡의 phase_refs 와
    라벨(전체 job_id)로 찾은 것뿐이고 없는 것을 지우는 것은 무해하다(404 는 성공). limit 을 주면 그만큼만 무작위로 -- 계속 실패하는 잡이 다른 잡을 굶기지 않게. seconds
    를 주면 준 순서대로 하다 그 시간이 지나면 새 잡을 시작하지 않는다. 잡마다, 그 안의 객체마다 격리하고(2026-12-25 -- 앞 객체의 삭제 실패가 뒤의 실행 vcjob 을 가리지
    않는다) 실패는 이벤트(쿨다운)로 남긴다. 반환 = 시간이 다 돼 손대지 못한 잡."""
    ids = list(job_ids)
    if limit is not None and len(ids) > limit:
        ids = random.sample(ids, limit)
    until = None if seconds is None else time.monotonic() + seconds
    find_unrecorded = getattr(adapter, "unrecorded_refs", None)
    for n, jid in enumerate(ids):
        if until is not None and n > 0 and time.monotonic() >= until:
            return ids[n:]
        job = repos.data_jobs.get_job(jid)
        if job is None or job["state"] != DataJobState.CANCELLED.value:
            continue
        refs = job.get("phase_refs")
        recorded = [ref for ref in refs.values() if ref] if isinstance(refs, dict) else []
        failed = _terminate_each(adapter, recorded)       # 먼저 -- 아래 조회가 안 되는 동안에도 아는 것은 지운다
        if find_unrecorded is not None:
            try:
                failed = _terminate_each(adapter, find_unrecorded(jid, recorded) or []) or failed
            except Exception as exc:  # noqa: BLE001 -- 라벨 조회 실패(모름)
                failed = exc
                if until is not None:                     # 잡마다 시한을 다 쓰면 뒤의 잡은 기록된 ref 도 못 지운다
                    find_unrecorded = None
        if failed is not None:
            _event(repos, job["request_id"], component=component, severity="error", event_type="terminate_failed",
                   message=f"{type(failed).__name__}: {failed}: stopped job {jid} may still be in the cluster",
                   payload={"job_id": jid, "after_cancel": True}, now=now)
    return []


def leftovers(repos, adapter, batch_id, *, component, now=None) -> "set[str] | None":
    """일시중단이 끈 잡 가운데 클러스터에 아직 남은 것(jobs_still_in_cluster). None = 조회 실패(모름 -- 이벤트로 남겼다). 어댑터가 조회를
    모르면(개발 스텁·옛 가짜) 남은 것이 없는 것이다."""
    fn = getattr(adapter, "jobs_still_in_cluster", None)
    job_ids = repos.batches.stopped_job_ids(batch_id) if fn is not None else []
    if not job_ids:
        return set()
    try:
        return set(fn(job_ids))
    except Exception as exc:  # noqa: BLE001 -- 모름: 라우트 응답·그물의 다른 배치를 막지 않는다
        logger.warning("pause pod check failed batch=%s: %s", batch_id, exc)
        _batch_event(repos, batch_id, component=component, event_type="batch_pause_pod_check_failed",
                     message=f"batch {batch_id}: {type(exc).__name__}: {exc}", now=now)
        return None


def clear_leftovers(repos, adapter, batch_id, *, component) -> None:
    """Pausing·Paused 를 재시작 **없이** 벗어나는 둘(취소·마지막 항목 삭제)의 마지막 확인: 끈 잡 가운데 클러스터에 남은 것을 한 번 더 지운다.
    조회 실패(모름)를 「없음」으로 읽지 않는다 -- 끈 잡을 모두 지워 본다(없는 것을 지우는 것은 무해하다). 그래도 남은 것은 job_reclaim 이
    다시 지우지만 그 창은 7일이고, 일시중단은 그보다 오래 갈 수 있다. 예전엔 빈 목록으로 접어, 삭제가 실패해 남은 rm·sync 가
    취소 뒤에도 끝까지 돌 수 있었다(2026-12-13 dms-ssc 이식 검토에서
    재현, 2026-12-25 이 라인에). 최근에 끈 것부터 시간 예산(_CLEAR_LEFTOVERS_SECONDS) 안에서 하고, 삭제가 실패했거나 손대지 못한 것은
    이벤트로만 남긴다(취소를 붙잡지 않는다). 일시중단한 적이 없는 배치는 끈 잡이 없어 클러스터에 묻지 않는다."""
    live = leftovers(repos, adapter, batch_id, component=component)
    if live is not None and not live:
        return
    untouched = reterminate_jobs(
        repos, adapter, [j for j in repos.batches.stopped_job_ids(batch_id) if live is None or j in live],
        component=component, seconds=_CLEAR_LEFTOVERS_SECONDS)
    if untouched:
        _batch_event(repos, batch_id, component=component, event_type="batch_leftovers_unchecked",
                     message=f"batch {batch_id}: ran out of time -- {len(untouched)} stopped jobs may still be in the "
                             f"cluster: {', '.join(untouched[:20])}")


def finish_pause(repos, adapter, batch_id, *, component, reterminate=False, now=None) -> "str | None":
    """Pausing → Paused(또는 멈출 것이 남지 않았으면 Completed). 바꿨으면 새 상태, 아직이면 None(Pausing 에 머문다 -- 그물이 다음 틱에 다시
    본다). DB 가 정리됐고(살아 있는 자식 요청·Materialized 항목 없음) **끈 자식의 파드·vcjob 이 모두 사라진 뒤**에만 넘긴다(모듈 docstring
    「일시중단」). reterminate(그물 -- 유예 뒤): 아직 남은 것을 다시 지운다(reterminate_jobs). 조회 실패는 모름이라 넘기지 않는다."""
    if not repos.batches.pause_settled(batch_id):
        return None
    live = leftovers(repos, adapter, batch_id, component=component, now=now)
    if live is None or live:
        if live and reterminate:
            reterminate_jobs(repos, adapter, live, component=component, limit=_RETERMINATE_PER_TICK, now=now)
        return None
    return repos.batches.finish_pause_if_settled(batch_id)


def _event(repos, request_id, *, component, severity, event_type, message, payload, now=None,
           cooldown=_EVENT_COOLDOWN_SECONDS, per_payload=False):
    """같은 (요청, 종류, 남긴 쪽 -- per_payload 면 payload 까지) 이벤트는 쿨다운 안에 한 번만 -- 영구 실패하는 자식이 5초 틱마다 events 를 채우지 않게. 이벤트 기록
    자체의 실패는 정리를 막지 않는다(record_event 가 예외를 올리지 않는다)."""
    now = now or utc_now_iso()
    if request_id is not None and repos.db.query_one(
            "SELECT 1 AS x FROM events WHERE request_id = :r AND event_type = :t AND component = :c AND at > :since"
            + (" AND payload = :p" if per_payload else "") + " LIMIT 1",
            {"r": request_id, "t": event_type, "c": component, "since": iso_plus(now, -cooldown),
             **({"p": dump_json(payload)} if per_payload else {})}):
        return
    repos.observability.record_event(component=component, severity=severity, event_type=event_type,
                                     message=message[:500], payload=payload, request_id=request_id)


def _batch_event(repos, batch_id, *, component, event_type, message, now=None):
    """요청이 없는 배치 단위 경고의 쿨다운(_event 와 같은 이유) -- payload 의 batch_id 로 같은 배치를 본다."""
    now = now or utc_now_iso()
    if repos.db.query_one(
            "SELECT 1 AS x FROM events WHERE event_type = :t AND at > :since AND payload = :p LIMIT 1",
            {"t": event_type, "since": iso_plus(now, -_EVENT_COOLDOWN_SECONDS), "p": dump_json({"batch_id": batch_id})}):
        return
    repos.observability.record_event(component=component, severity="warning", event_type=event_type,
                                     message=message[:500], payload={"batch_id": batch_id})


def sweep_cancelled(repos, adapter, *, grace_seconds: int = CANCEL_SWEEP_GRACE_SECONDS, limit: int = 50,
                    now=None, actor="batch-orchestrator") -> int:
    """컨트롤러 그물(모듈 docstring 3). 끝낸 자식 수를 돌려준다.

    1) 살아 있는 자식(유예 뒤의 Cancelling·Pausing 배치, 또는 Cancelled·Paused 배치에 남은 것): 자식마다 격리 -- k8s 종료가 실패한 자식은
       기록하지 않고(파드가 돌 수 있는데 Cancelled 로 쓰면 거짓 취소) 다음 틱이 다시 시도한다. 그 밖의 예외(변조된 행 등)도
       그 자식만 건너뛴다 -- 독 행 하나가 그물 전체를 멈추지 않게(검증 지적, 고아 스윕과 같은 규약). 고르는 순서는 무작위다
       (live_children_of_cancelled) -- 계속 실패하는 자식이 limit 칸을 늘 차지해 다른 배치의 자식이 굶지 않게.
    2) 유예 뒤의 Cancelling 배치마다 아직 Materialized 인 항목을 자식의 결과로 기록하고(라우트가 중간에 멈춘 경우 -- 검증 지적:
       항목이 영원히 Materialized 로 남았다), 남은 게 없으면 Cancelled 로 넘긴다(finish_cancel_if_settled).
    3) 일시중단(2026-12-12): 유예 뒤의 Pausing 과 Materialized 가 남은 Paused 는 2) 처럼 기록하고(요청 행이 없으면 Cancelled 가 아니라
       Queued -- 재시작하면 새로 만든다), Pausing 은 유예 없이 매 틱 finish_pause 를 부른다: 라우트가 파드가 사라지기를 기다리지 않고
       돌아오므로 보통 이 자리가 Paused 로 넘긴다. 유예가 지나도 파드·vcjob 이 남았으면 다시 지운다(reterminate_jobs)."""
    now = now or utc_now_iso()
    before = iso_plus(now, -grace_seconds)
    done = 0
    for row in repos.batches.live_children_of_cancelled(before=before, limit=limit):
        rid = row["request_id"]
        why_stop = stop_reason(row) or CANCEL_REASON
        try:
            jobs = repos.data_jobs.list_jobs(request_id=rid)
            if jobs:
                mark_cancel_reached(repos, rid, row["batch_id"], component="batch-orchestrator", reason=why_stop)
            try:
                for job in jobs:
                    terminate_job(adapter, job)
            except ExecutionError as exc:
                _event(repos, rid, component="batch-orchestrator", severity="error", event_type="terminate_failed",
                       message=f"{exc.reason_code}: {row['status']} batch {row['batch_id']} child {rid}",
                       payload={"batch_id": row["batch_id"], "after_cancel": True}, now=now)
                continue
            state, why = settle_child(repos, adapter, rid, jobs, actor=actor, component="batch-orchestrator",
                                      batch_id=row["batch_id"], reason=why_stop)
            if state is not None and row.get("seq") is not None:
                record_item_terminal(repos, row["batch_id"], row["seq"], rid, state, reason_code=why)
            repos.observability.record_event(
                component="batch-orchestrator", severity="warning", event_type="cancelled_batch_child_swept",
                message=f"{row['status'].lower()} batch {row['batch_id']}: live child {rid} ended ({state})"[:500],
                payload={"batch_id": row["batch_id"]}, request_id=rid)
            done += 1
        except Exception as exc:  # 한 자식이 그물 전체를 막지 않는다(위 docstring 1)
            _event(repos, rid, component="batch-orchestrator", severity="error", event_type="cancel_sweep_failed",
                   message=f"{type(exc).__name__}: {exc}", payload={"batch_id": row["batch_id"]}, now=now)
    for bid in repos.batches.cancelling_batch_ids(before=before):
        try:
            repos.batches.bar_queued_if_cancelling(bid)      # 경합으로 끼어든 Queued(항목 추가·재실행) -- 다시 막는다
            for item in repos.batches.unrecorded_items(bid):
                if item["state"] is None:
                    # 자식 요청 행이 없다(지워졌거나 비정상) -- 기록할 결과가 없다. 취소로 닫는다(집계 없음).
                    repos.batches.finish_item_if_materialized(bid, item["seq"], "Cancelled", reason_code=CANCEL_REASON)
                else:
                    # 그 결과 그대로 -- 취소가 지운 vcjob 을 stepper 가 실패로 본 자식은 stepper 가 이미 Cancelled 로
                    # 기록한다(stepper._finalize 의 취소 배치 규칙). 취소 전에 실제로 끝난 결과는 그대로 둔다.
                    record_item_terminal(repos, bid, item["seq"], item["request_id"], item["state"])
            if repos.batches.finish_cancel_if_settled(bid):
                # 라우트의 마지막 확인을 이어받는다(일시중단한 적이 없으면 클러스터에 묻지 않는다) -- 넘긴 순간 한 번뿐이다.
                clear_leftovers(repos, adapter, bid, component="batch-orchestrator")
        except Exception as exc:
            _event(repos, None, component="batch-orchestrator", severity="error", event_type="cancel_sweep_failed",
                   message=f"{type(exc).__name__}: batch {bid}: {exc}", payload={"batch_id": bid}, now=now)
    _sweep_paused(repos, adapter, before=before, now=now)
    return done


def _sweep_paused(repos, adapter, *, before, now) -> None:
    """sweep_cancelled 의 3). 배치마다 격리한다."""
    for row in repos.batches.pause_rows_to_settle():
        bid = row["batch_id"]
        try:
            stale = row["updated_at"] < before
            if row["status"] == "Paused" or stale:
                for item in repos.batches.unrecorded_items(bid):
                    if item["state"] is None:
                        repos.batches.requeue_paused_item(bid, item["seq"], item["request_id"])
                    else:
                        record_item_terminal(repos, bid, item["seq"], item["request_id"], item["state"])
            if row["status"] == "Pausing":
                finish_pause(repos, adapter, bid, component="batch-orchestrator", reterminate=stale, now=now)
        except Exception as exc:  # 한 배치가 다른 배치를 막지 않는다
            _batch_event(repos, bid, component="batch-orchestrator", event_type="pause_sweep_failed",
                         message=f"batch {bid}: {type(exc).__name__}: {exc}", now=now)
