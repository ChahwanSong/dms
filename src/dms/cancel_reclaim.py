"""cancel-reclaim: 취소된 잡이 클러스터에 남긴 객체를 다시 지우는 컨트롤러 그물(2026-12-25).

왜: 취소는 Cancelled 를 커밋한 **뒤** 남은 객체를 한 번 회수한다(api.cancel.sweep_after_cancel -- 단건·배치 자식, stepper._reclaim_if_terminal --
취소와 겹친 제출). 그 한 번에 삭제나 라벨 조회가 실패하면 terminate_failed 이벤트만 남고, 잡은 종단이라 다른 그물 어디에도 안 잡혀 rm·sync 가
취소된 잡 밑에서 끝까지 돌았다(2026-12-25 재현). 컨트롤러가 create 와 ref 기록 사이에서 죽으면 그 이벤트조차 없다.

그래서 이벤트나 phase_refs 가 아니라 **클러스터에 지금 있는 것**을 근거로 삼는다: 최근 취소된 잡의 객체를 라벨(dms.io/job-id = 전체 id)로 찾아,
아직 돌고 있거나 앞으로 돌 수 있는 것(VolcanoExecutionAdapter.live_refs)만 지운다. 규칙:
- 대상은 state = Cancelled 뿐이다. DB 에 없는 잡의 객체를 고아로 단정하지 않는다(덤프에서 복원한 DB 면 도는 잡이 전부 그렇다). Failed·Rejected·
  TimedOut 잡의 남은 객체는 대상이 아니다(BACKLOG).
- 끝난 객체는 두고 pod-gc 에 맡긴다 -- 취소가 닿기 전에 단계를 마친 자식(stepper._stop_for_batch)의 파드 로그는 그것이 유일한 사본이다.
- 조회 실패는 모름이다: 없는 것으로 치지 않고 다시 본다. 지운 것도 다음 틱에 정말 사라졌는지 다시 본다.
- 본 결과는 이 객체의 메모리에만 있다(pod_gc._retry_at 과 같은 관례). 재시작하면 창(WINDOW_SECONDS) 안의 취소를 처음부터 다시 볼 뿐이다. 잡의
  updated_at 이 바뀌면 다시 본다 -- 늦은 제출이 ref 를 남긴 것이다(data_jobs.record_phase_ref).
- 남은 것이 없던 잡도 취소 뒤 SETTLED_SECONDS 가 지나 한 번 더 본다: 겹친 컨트롤러의 제출이 ref 도 이벤트도 남기지 못하고 늦게 들어올 수 있다.
- 안 지워지는 객체 하나가 나머지를 막지 않는다(2026-12-25 검토 재현 -- 삭제가 늘 500 인 파드 하나 때문에 다른 잡의 rm 이 하루 종일 남았다): 지우기에
  실패했던 잡은 그 틱의 맨 뒤에서, 그들끼리는 오래 기다린 것부터 다시 하고, 삭제 실패는 그 잡의 재시도만 늦춘다.
- 컨트롤러는 단일 스레드라 여기서 오래 쥐면 stepper 가 굶는다: 틱마다 조회는 한 번(목록 둘)이고, BUDGET_SECONDS 를 넘기면 나머지 삭제는 다음 틱이다.
  답하지 않는 apiserver 앞에서는 호출 하나가 약 40초라(BACKLOG) 예산을 크게 넘긴 틱 뒤에는 쥔 시간의 REST_FACTOR 배를 쉬고, 조회가 안 되면 점점
  뜸하게 온다(_back_off). 볼 잡이 없으면 클러스터에 묻지 않는다.
"""
import json
import logging
import time
from typing import NamedTuple

from .batch_cancel import _event
from .db import iso_plus, utc_now_iso

logger = logging.getLogger(__name__)

COMPONENT = "cancel-reclaim"
INTERVAL_SECONDS = 30
# 취소 라우트가 커밋 직후의 회수를 마칠 시간 -- 정상 취소를 「남은 것」으로 보고하지 않게.
GRACE_SECONDS = 30
# 이만큼 지난 뒤에 본 「없음」이 마지막이다(모듈 docstring -- 기록을 남기지 못한 늦은 제출).
SETTLED_SECONDS = 900
# 이보다 오래된 취소는 보지 않는다. 계속 지워지지 않는 것도 이때까지 다시 시도한다.
WINDOW_SECONDS = 7 * 86400
LIMIT = 300                      # 조회 한 번에 묻는 잡 수(셀렉터 길이 ~10KB)
BUDGET_SECONDS = 5
REST_FACTOR = 10
RETRY_MAX_SECONDS = 600
# 계속 안 지워지는 잡의 terminate_failed 간격 -- 재시도(10분)마다 남기면 하루 만에 요청의 다른 이벤트(포탈은 최근 100개)를 밀어낸다.
FAILURE_EVENT_SECONDS = 6 * 3600


class _Look(NamedTuple):
    updated_at: "str | None"     # 그때 읽은 잡의 updated_at
    due: "float | None"          # 다시 볼 때(monotonic), None = 끝
    retry: int = 0               # 재시도 간격(초), 0 = 남은 것이 없었다
    failed: bool = False         # 지우기에 실패했다


class CancelReclaimer:
    def __init__(self, repos, execution_adapter, *, monotonic=time.monotonic):
        self._repos = repos
        self._exec = execution_adapter
        self._monotonic = monotonic
        self._looked = {}            # job_id -> _Look
        self._pause = 0              # 조회가 안 되어 쉬는 간격(초), 0 = 정상
        self._resume_at = 0.0        # 이때까지 묻지 않는다(monotonic)

    def run_once(self, *, now_iso: "str | None" = None) -> int:
        """반환 = 이번에 남은 객체를 모두 지운 잡 수."""
        live_refs = getattr(self._exec, "live_refs", None)
        start = self._monotonic()
        if live_refs is None or start < self._resume_at:
            return 0
        now_iso = now_iso or utc_now_iso()
        batch = self._due(now_iso, start)
        if not batch:
            return 0
        try:
            live = live_refs([row["job_id"] for row in batch])
        except Exception as exc:  # noqa: BLE001 -- 모름: 아무것도 본 것으로 치지 않는다
            self._back_off(exc, len(batch))
            return 0
        self._pause = 0
        settled, left = iso_plus(now_iso, -SETTLED_SECONDS), []
        for row in batch:
            if live.get(row["job_id"]):
                left.append((self._looked.get(row["job_id"]) or _Look(None, None), row))
            else:
                due = None if row["updated_at"] < settled else start + SETTLED_SECONDS
                self._looked[row["job_id"]] = _Look(row["updated_at"], due)
        left.sort(key=lambda x: (1, x[0].due) if x[0].failed else (0, 0))       # 안정 정렬 -- 나머지는 _due 의 순서 그대로
        until, reclaimed = self._monotonic() + BUDGET_SECONDS, 0
        for seen, row in left:
            if self._monotonic() >= until:
                break                # 손대지 못한 잡은 본 것으로 치지 않으니 다음 틱에 다시 고른다
            done, failed = self._terminate(live[row["job_id"]], until)
            retry = min(max(seen.retry * 2, INTERVAL_SECONDS), RETRY_MAX_SECONDS)
            self._looked[row["job_id"]] = _Look(row["updated_at"], start + retry, retry, failed is not None)
            self._report(row, done, failed, now_iso)
            reclaimed += failed is None
        end = self._monotonic()
        if end - start > 2 * BUDGET_SECONDS:             # 답하지 않는 호출이 있었다
            self._resume_at = end + min((end - start) * REST_FACTOR, RETRY_MAX_SECONDS)
        return reclaimed

    def _due(self, now_iso, now) -> list:
        """이번에 볼 잡(최대 LIMIT). 순서: 남은 것이 있던 잡 → 아직 안 본 잡(최근 취소부터 -- 재시작 뒤의 밀린 확인보다 방금 취소한 rm 이 먼저다)
        → 마지막 확인."""
        looked, due = {}, []
        for row in self._repos.data_jobs.cancelled_between(iso_plus(now_iso, -WINDOW_SECONDS), iso_plus(now_iso, -GRACE_SECONDS)):
            seen = self._looked.get(row["job_id"])
            if seen is None or seen.updated_at != row["updated_at"]:
                due.append((1, row))
                continue
            looked[row["job_id"]] = seen
            if seen.due is not None and seen.due <= now:
                due.append((0 if seen.retry else 2, row))
        self._looked = looked        # 지워졌거나 창을 벗어난 잡은 잊는다
        due.sort(key=lambda d: d[0])                     # 안정 정렬 -- 같은 순위는 최근 취소부터(질의 순서)
        return [row for _, row in due[:LIMIT]]

    def _terminate(self, refs, until) -> tuple:
        """객체마다 격리해 지운다 -> (지운 ref, 마지막 실패 | None). 실패하며 시간을 다 썼으면(답하지 않는 apiserver) 나머지는 다음 재시도로."""
        done, failed = [], None
        for ref in refs:
            if failed is not None and self._monotonic() >= until:
                break
            try:
                self._exec.terminate(ref)
                done.append(ref)
            except Exception as exc:  # noqa: BLE001 -- 한 객체가 나머지를 막지 않는다
                failed = exc
        return done, failed

    def _report(self, row, done, failed, now_iso) -> None:
        jid, rid = row["job_id"], row["request_id"]
        if done:
            # 쿨다운 없이: 정말 지웠을 때만 남는다. 거르면 요청의 마지막 이벤트가 「아직 남아 있다」로 끝날 수 있다.
            logger.warning("reclaimed objects of cancelled job=%s refs=%s", jid, done)
            self._repos.observability.record_event(
                component=COMPONENT, severity="warning", event_type="cancelled_job_reclaimed",
                message=f"취소된 잡의 객체가 클러스터에 남아 있어 다시 지웠습니다: {', '.join(done)}"[:500],
                payload={"job_id": jid, "reclaimed": done}, request_id=rid)
        if failed is not None:
            logger.warning("could not delete objects of cancelled job=%s: %s", jid, _why(failed))
            _event(self._repos, rid, component=COMPONENT, severity="error", event_type="terminate_failed",
                   message=f"{_why(failed)}: cancelled job {jid} is still in the cluster -- will retry until "
                           f"{iso_plus(row['updated_at'], WINDOW_SECONDS)}",
                   payload={"job_id": jid, "after_cancel": True}, now=now_iso, cooldown=FAILURE_EVENT_SECONDS)

    def _back_off(self, exc, jobs: int) -> None:
        """조회가 안 된다: 다음 시도까지 점점 길게 쉰다. 이벤트도 그 간격으로만 남는다."""
        self._pause = min(max(self._pause * 2, INTERVAL_SECONDS), RETRY_MAX_SECONDS)
        self._resume_at = self._monotonic() + self._pause
        message = f"{_why(exc)}: could not check {jobs} cancelled jobs for leftovers -- next try in {self._pause}s"
        logger.warning("%s", message)
        self._repos.observability.record_event(
            component=COMPONENT, severity="warning", event_type="cancel_reclaim_blocked", message=message[:500],
            payload={"jobs": jobs, "retry_seconds": self._pause})


def _why(exc) -> str:
    """까닭만 짧게. apiserver 의 답은 본문의 message 에 있다(ApiException 의 글은 헤더로 시작하고 reason 은 「Forbidden」뿐이라 webhook 거부와 권한
    부족이 같아 보인다). 재시도를 다 쓴 전송 오류(urllib3 MaxRetryError)의 글은 셀렉터가 통째로 든 URL 로 시작한다."""
    cause = exc.__cause__ or exc
    status, detail = getattr(cause, "status", None), getattr(cause, "reason", None)
    try:
        detail = json.loads(cause.body)["message"]
    except Exception:  # noqa: BLE001 -- 본문이 없거나 Status 객체가 아니다
        pass
    head = type(cause).__name__ + ("" if status is None else f" {status}")
    return f"{head}: {cause if detail is None else detail}"[:300]
