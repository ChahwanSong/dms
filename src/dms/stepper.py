"""job-stepper: 계획된 data_job을 비블로킹 스텝으로 전진시키는 루프 본체. 실행은 어댑터 뒤.

JobStepper 는 틱마다 새로 만들어진다(controller._stepper_step) -- 틱을 넘는 메모리 상태는 두지 않는다(지속 상태는 DB).
(2026-10-07~25 의 LDAP 보조 그룹 재확인 -- 제출 직전·큐 대기 중 LDAP 재조회, 보류·재시도 카운터 -- 은 2026-10-26 dms-k8s
LDAP 코드 삭제로 지웠다. 보조 gid 가 실린 옛 스냅숏은 identity_problem 이 fail-closed 로 끊는다.)

claim 순환(2026-12-07 -- dms-ssc 운영 사고: 배치 sync 12건이 몇 시간째 Pending·제출 0, scan Running 10건이 21시간짜리. 같은
결함이 이 라인의 docs/BACKLOG 에 2026-10-27 「claim_steppable 의 클레임 굶주림」으로 기록돼 있었다): claim_steppable 은 비종단
steppable 잡을 (updated_at, job_id) 순 _CLAIM_LIMIT(10)건 집는데, 상태 그대로인 폴링(vcjob·파드 PENDING/RUNNING)과 step_error
(B3 SubmitUndecided·poll_failed 같은 「다음 틱 재시도」 포함)는 updated_at 을 쓰지 않는다. 그래서 오래 도는 잡이 10건 이상이면
그 10건이 매 틱 앞자리를 다시 차지해 뒤의 Pending·막 확인된 Executing 이 무기한 제출되지 않고 11번째 이후 폴링 잡의 완료도
감지되지 않았다(선두 차단 -- 실행 관문 보류·요약 확정 지연의 touch_held 는 증상별 처방이라 일반 폴링을 덮지 못했다). run_once 는
**포화 틱**(집힌 행 = 상한, 수화 불가 행 포함)에만 집힌 잡 전부를 스텝 전에 한 문장으로 큐 뒤로 보낸다
(DataJobsRepository.rotate_claimed) -- steppable 잡(ConfirmPending 제외)이 N 건이면 모두 ⌈N/10⌉(+1 동률) 틱 안에 한 번
스텝된다(제출·완료 감지 공통 상한 -- 지연 0 이 아니라 스윕 상한이다; 쓰는 프로세스 사이 시계 스큐만큼 늘고, now 보다 미래인
updated_at 은 컨트롤러 시계가 그 값을 지날 때까지 순환된 행 뒤에 선다 -- rotate_claimed docstring). 비포화 틱은 모든 행이
이미 집혔으니 쓰지 않는다(updated_at 의미 종전 그대로, 폴링 자체는 여전히 updated_at 을 쓰지 않는다).
되돌리지 말 것: 폴링·step_error 를 「포화여도 updated_at 불변」으로 돌리면 사고가 재발하고, 상한을 키우는 것은 해법이 아니다
(어떤 유한 상한이든 장기 잡이 그만큼이면 같은 사고이고, 틱 시간이 상한에 선형이라 리스 30s 불변식을 깎는다 -- 답하지 않는 apiserver
앞에서는 create 하나가 최대 60초다). JSON 이 깨진 행은 claim 이 건너뛰고 보고한다(claim_row_unreadable, 감속) -- 예전엔 그런 한 행이
claim 을 예외로 죽여 stepper 전체가 멈췄다. 진단 이벤트 감속 표식은 프로세스 메모리다(_summary_deferrals 선례 -- 위의 「틱을 넘는
메모리 상태」 예외는 둘 다 진단·시계용이고 정확성은 DB 가 정한다).

미리보기 생략(2026-12-08 -- skip_preview 모듈): 생략 배치의 sync·rm 자식은 Preflight 성공 지점에서 원자 승인
(_skip_preview → DataJobsRepository.enter_execution_skipping_preview)을 받아 PreviewRunning·ConfirmPending 없이 Executing 으로
간다. 그 뒤는 확인받은 자식과 같다(GATE_START → exec_preflight → GATE_EXECUTION → 실행). 판정이 어긋나면 지금처럼 미리보기를 낸다.
"""
import hashlib
import json
import logging
import posixpath
import sys
import time

from . import k8s_access
from .artifact_base import (PROCESS_RUNNER, availability_check, identity_job_ids, resolve_artifact_base,
                            strip_scheme)
from .batch_cancel import _event, stop_reached, stop_reason
from .db import iso_epoch, iso_plus, utc_now_iso
from .domain import (DataJobState, DomainValidationError, TERMINAL_DATA_JOB_STATES, chown_problem,
                     destructive_operation, managed_abs_path, overlap_sides, path_conflict, skip_previewable)
from .execution import (SUBMIT_SETTLE_SECONDS, ExecStatus, ExecutionError, JobSpec, SubmitUndecided, submit_unsettled)
from .execution_manifests import (TOOL_FAILURE_REASONS, parse_execution_reason, parse_preflight_reason, parse_pv_owner,
                                  processes_per_node, summary_failure_reason, valid_owner, worker_pod_count)
from .identity import PRIVILEGE_NEVER, privilege_policy
from .job_reclaim import WINDOW_SECONDS as LEFTOVER_WINDOW_SECONDS, _why
from .node_cpu import DEFAULT_NODE_CPU_RESERVE_MILLICORES, node_cpu_cap, per_node_limit
from .placement import TOOL_TO_POLICY
from .repositories.node_exclusions import blocked_nodes, candidate_nodes
from .skip_preview import skip_preview_hold

logger = logging.getLogger(__name__)

_SLOW_TICK_SECONDS = 20     # 이보다 긴 틱은 stderr 에 시간 줄을 남긴다(루프 리스 30s 앞의 경고 -- 운영 측정점)
# 요약 확정 유한 지연(2026-11-23, _defer_summary): 성공 vcjob 의 summary.json 을 못 읽었는데 컨트롤러 쪽 base 가 「접근 불가」
# (base 수준 판정)면 확정을 이 상한까지 미룬다. 상한은 vcjob 이 GC 되기(ttlSecondsAfterFinished = vcjob_ttl_seconds, 기본
# 86400) 한참 **전**이어야 한다 -- GC 뒤 poll 은 FAILED(객체 없음)라 SUCCEEDED 잡이 실패로 둔갑한다. 그래서 TTL 이 있으면
# min(20분, TTL/2). JobStepper 는 매 틱 새로 만들어져 시각·경고 표식은 모듈(프로세스 메모리)에 둔다 -- 컨트롤러가 재시작하면
# 다시 센다(재시작마다 최대 상한 한 번 더 -- TTL/2 여유가 그 몫이다). 상한은 벽시계라 창 안에서 다시 읽는 횟수 = 창 / 방문
# 간격이다 -- 포화 구간(2026-12-07 claim 순환)의 방문 간격은 ⌈steppable N/10⌉×5s 라 N 이 대략 2400 을 넘으면 둘째 방문에 이미
# 만료된다(수정 전에는 그런 잡이 아예 방문되지 않았다 -- BACKLOG 「stepper claim 순환 후속」의 규모 항목).
SUMMARY_DEFER_MAX_SECONDS = 20 * 60
_summary_deferrals: dict = {}      # job_id -> 처음 미룬 monotonic
_summary_defer_warned: set = set()  # 경고 이벤트를 이미 남긴 job_id(잡마다 1회)
# claim 상한(2026-12-07 claim 순환 -- 모듈 docstring). 역사적 값이고 **올리지 않는다**: 한 틱의 스텝 수가 이 값에 선형이고
# (답하지 않는 apiserver 앞에서 create 하나가 최대 60초이고 read_pod_log 에는 시한이 없다) 틱 시간 불변식(한 틱 < 컴포넌트 리스 30s)을
# 깎는다. 공정성은 상한이 아니라 포화 틱 순환이 준다.
_CLAIM_LIMIT = 10
# 진단 이벤트 감속(claim_row_unreadable·stepper_rotation_failed): 같은 키는 10분에 한 번. 매 틱(5s) 같은 실패가 events 를
# 쌓지 않게 하되, stderr 만이면 파드 재시작에 사라지므로 이벤트로 남긴다. 표식은 프로세스 메모리(_summary_deferrals 선례 --
# JobStepper 는 틱마다 새로 만들어진다). 재시작하면 다시 한 번 남는다.
_EVENT_THROTTLE_SECONDS = 600
_throttle_marks: dict = {}         # key -> 마지막으로 기록한 monotonic


# summary 의 dict·list 중첩 상한(2026-12-10) -- 러너 summary 는 3단(summary → failure_samples → 표본)이다. 포탈 API 의
# jsonable_encoder 는 재귀라 수백 단이면 RecursionError(500)다.
_SUMMARY_MAX_DEPTH = 32


def _summary_too_deep(summary) -> bool:
    """dict·list 중첩이 _SUMMARY_MAX_DEPTH 를 넘는가 -- 스택으로 센다(검사 자체가 재귀 한도에 걸리지 않게)."""
    stack = [(summary, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            children = node.values()
        elif isinstance(node, (list, tuple)):
            children = node
        else:
            continue
        if depth > _SUMMARY_MAX_DEPTH:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def _summary_store_problem(summary) -> "str | None":
    """summary 를 DB 에 쓰고 포탈이 보여 줄 수 있는가(2026-12-10) -- 못 하면 문제 이름(예외 클래스 이름·"TooDeep"), 되면
    None. 쓰는 쪽(data_jobs set_artifact·set_preview, requests.finalize_from_job)은 모두 db.dump_json(ensure_ascii=False)
    글자를 DB 드라이버에 넘긴다. 파일 바이트는 엄격 UTF-8 이어도(artifact_files.read_contained_text) JSON 의 `\\ud800` 같은
    짝 없는 서로게이트 이스케이프는 json.loads 가 그대로 str 에 담고, 드라이버의 UTF-8 인코딩에서 UnicodeEncodeError 가
    난다 -- 종단 전이 **전**이라 잡이 run_once 의 step_error 루프에 매 스윕 낀다. NaN·Infinity(json.loads 가 받는 `NaN`·
    `1e999`)와 깊은 중첩은 DB 엔 들어가지만 포탈 API(Starlette JSONResponse 의 allow_nan=False·재귀 jsonable_encoder)가
    응답을 못 만들어 그 요청의 잡 목록·배치 항목 화면이 500 이다(검토 실측) -- 같이 거른다. 러너는 도구 출력을 errors=
    "replace" 로 읽고 수를 유한 int64 로 묶어 이런 값을 만들지 않는다(변조·러너 회귀 방어). 정수 크기(BIGINT 컬럼)는 여기서
    보지 않는다 -- 그건 data_jobs._as_count 의 상한이 거른다(JSON 사본은 쓸 수 있고 보여 줄 수 있다)."""
    if summary is None:
        return None
    if _summary_too_deep(summary):
        return "TooDeep"
    try:
        json.dumps(summary, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")   # db.dump_json + allow_nan=False
    except (UnicodeEncodeError, ValueError, TypeError, RecursionError) as exc:
        return type(exc).__name__
    return None


def _summary_fingerprint(summary):
    if not summary:
        return None
    payload = json.dumps(summary, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


# 슬라이스 25 §2.2: 진단 로그 박제 상한. 파드당 꼬리 16KB x 항목 4 = 총 64KB --
# builds.LOG_TEXT_MAX(64KB)와 같은 총량 규약이다(계약 테스트가 곱을 고정한다).
# 상한 없는 박제는 다행 조회에서 이미 격리했더라도(리포지토리 몫) DB 자체를
# 부풀린다 -- 꼬리를 남기는 이유는 트레이스백·실패 사유가 끝에 몰리기 때문.
DIAG_TAIL_BYTES = 16 * 1024
DIAG_MAX_ENTRIES = 4


def _diag_entry(pod, log):
    """박제 항목 하나. log=None(얻을 수 없었다)은 None 그대로 저장한다 --
    "박제 시점에 이미 없었다"는 사실 자체가 진단이다. 빈 문자열은 정상값이라
    truthy 검사를 쓰지 않는다(설계 §4). 꼬리 자르기는 바이트 기준이다."""
    if log is None:
        return {"pod": pod, "log": None, "truncated": False}
    raw = log.encode()
    if len(raw) <= DIAG_TAIL_BYTES:
        return {"pod": pod, "log": log, "truncated": False}
    tail = raw[-DIAG_TAIL_BYTES:]
    # 경계에서 코드포인트 가운데가 잘렸으면 조각을 **버리고** 물러난다. 그냥
    # errors="replace" 로 넘기면 1~3바이트 조각이 U+FFFD(3바이트)로 부풀어
    # 결과가 도리어 DIAG_TAIL_BYTES 를 넘는다 -- 상한이 상한이 아니게 된다.
    # 게다가 원본에 없던 깨진 글자를 진단 로그에 심는 셈이라(한국어 실패 사유가
    # 흔하다) 버리는 쪽이 정직하다. log 는 str 이라 raw 는 항상 정상 UTF-8 이고,
    # 선두 연속 바이트를 걷어낸 접미사는 그대로 디코드된다 -- replace 는 방어용.
    cut = 0
    while cut < len(tail) and 0x80 <= tail[cut] < 0xC0:
        cut += 1
    return {"pod": pod,
            "log": tail[cut:].decode("utf-8", errors="replace"),
            "truncated": True}


class StorageMissingAtStep(Exception):
    """_abs 가 storage 행/managed_root 를 찾지 못했다 -- 요청 시점엔 있었는데
    스텝 시점에 없다는 뜻이다(행 삭제 또는 직접 DB 조작; 라우트 update 는 가드가
    막는다 -- 슬라이스 24 §2.4). 예전 폴백(상대경로 반환, 로그 0건)은 dsync 를
    launcher cwd 기준 컨테이너 오버레이에 쓰고 SUCCEEDED 로 끝내는 조용한 데이터
    증발이었고 drm 이면 cwd 기준 상대 삭제였다 -- 예외로 끊고 종단시킨다."""

    def __init__(self, storage_name):
        self.storage_name = storage_name
        super().__init__(f"storage {storage_name!r} missing at step time")


# 회수하지 못한 객체의 안내(다시 지우는 것은 job_reclaim -- 잡이 성공 아닌 종단으로 끝난 뒤 7일까지)
_UNTRACKED = "추적 밖에서 돌 수 있음(잡이 끝나면 컨트롤러가 다시 지운다)"
# Volcano 가 이만큼 지나도 vcjob 에 상태를 쓰지 않으면 요청에 알린다 -- 잡은 기다리기만 하고 대시보드의 Volcano 대기에도 안 나온다(PodGroup 이 없다).
NO_STATUS_WARN_SECONDS = 300
NO_STATUS_EVENT_SECONDS = 6 * 3600     # 그 경고의 간격 -- 자주 남기면 요청의 다른 이벤트(포탈은 최근 100개)를 밀어낸다


class IdentityMissingAtStep(Exception):
    """worker_pool.identity 가 없거나 모양이 틀렸다(2026-09-09, 제어면 root 전환의
    검토에서 나온 "null ≠ 0" 규칙의 uid 판). execution_manifests 는 uid/gid 부재를
    0 으로, username 부재를 "root" 로 기본값 처리하므로(_worker_env/_launcher_env/
    build_preflight_pod) 변조된 행(candidates 는 있고 identity 는 없음)은 preflight
    를 uid 0 으로, mpirun 을 runuser root 로 돌린다. 정상 producer(planner)는
    항상 채우므로 도달 경로는 DB 직접 쓰기뿐이지만 unknown_tool/_abs 와 같은 위협
    클래스(DB 가 신뢰 경계)라 같은 층에서 종단시킨다. **uid 0 자체는 거부하지
    않는다** -- 특권 요청자(identity.py, privileged=True)는 정당한 0 이다.
    2026-10-26(dms-k8s 는 k8s 신원 모드 전용 -- 모든 잡이 root): **privileged 가 아닌 신원**(LDAP 시절의 옛 행·변조 행 --
    정상 producer 가 없다)과 보조 gid 목록이 실린 스냅숏(그룹 물질화를 지웠으니 조용히 버리고 돌리면 스냅숏과 다른
    권한이다)도 같은 사유로 끊는다(fail-closed, identity_problem). 권한 판정이 k8s 맵핑뿐인 라인에서 비 root 실행 경로를
    열어 두지 않는다."""

    def __init__(self, problem):
        self.problem = problem
        super().__init__(f"identity {problem} at step time")


class PrivilegeNotRequestedAtStep(Exception):
    """root(privileged) 신원을 실은 잡인데 요청에 그 근거(run_as_root 명시·배치 자식)가
    없다(2026-09-30). 신원은 planner 가 한 번 정해 worker_pool 에 얼리므로, 규칙이
    바뀌기 전에 계획된 잡(예: ConfirmPending 으로 최대 preview TTL 동안 대기 중인
    "관리자가 실행 신원=일반 사용자로 낸 sync")은 배포 뒤에도 uid 0 으로 exec_preflight
    ·dsync 를 돈다 -- 사고 경로 그대로다. 변조 행(worker_pool 에 privileged 를 써 넣음)
    도 같은 클래스다. 매 제출 직전(_build_spec)에 요청 행을 다시 읽어
    identity.privilege_policy 로 재확인하고, 근거가 없으면 제출 전에 종단시킨다."""

    def __init__(self, request_id):
        self.request_id = request_id
        super().__init__(f"privileged identity without run_as_root/batch (request {request_id})")


# 목적지 PV 루트 소유자 마커를 못 읽을 때(로그 조회 실패) 다시 읽는 방문 수(_record_pv_owner) -- 넘기면 pv_owner_unknown.
# 한 방문 = 그 잡이 한 번 스텝되는 것(비포화면 매 틱, 포화 구간이면 ⌈steppable N/10⌉ 틱 -- 2026-12-07 claim 순환).
PV_OWNER_READ_ATTEMPTS = 20

# 사전 점검(preflight)·실행 전 재점검(exec_preflight) 파드의 시한(activeDeadlineSeconds, 초) -- 정책값이 아니다(2026-11-04 라이브
# 기능 점검 결함 #5). 예전엔(slice7 §1.4) 정책 preview_timeout_seconds 를 이 파드들에도 걸어, 미리보기 타임아웃을 짧게 잡으면
# 미리보기 vcjob 이 서기도 전에 점검 파드가 죽어 Rejected preflight_failed 로 끝났다(PO-03·03b: 1초·3초 -- 화면 라벨 「미리보기
# 타임아웃」과 결과가 다르고 preview_timed_out 경로엔 아예 닿지 못했다). 점검 스크립트는 경로 몇 개의 test·realpath·stat 뿐이라
# 몇 초면 끝난다 -- 10분은 차가운 노드의 잡 이미지 pull(kubelet 의 시한은 파드 시작부터라 pull 도 센다)과 느린 스토리지를 넉넉히
# 덮고, 그보다 길면 멈춘 마운트·노드 이상일 가능성이 크다(정책의 12h 를 기다릴 이유가 없다). 넘기면 TimedOut
# (preflight_timed_out·execution_recheck_timed_out -- _poll_preflight·_poll_or_submit_execution). 설정 키로 빼지 않는다: 점검의
# 양은 정책·사이트와 무관하다(purge_runner.PURGE_POD_DEADLINE_SECONDS 선례). 스케줄 전에는 발화하지 않는다(kubelet 이 파드를
# 받은 뒤부터 센다 -- execution_manifests._container 주석).
PREFLIGHT_DEADLINE_SECONDS = 600


class ChownMismatchAtStep(Exception):
    """잡 행의 chown·chmod 가 요청 행(제출·planner·컨펌이 판정한 값)과 다르다(2026-10-26 리뷰) -- create_job 은
    무검증 INSERT 라 잡 행만 변조하면 chown_not_allowed·PV 소유자 규칙을 함께 건너뛴다. _build_spec 이 끊는다(fail-closed)."""

    def __init__(self, key):
        self.key = key
        super().__init__(key)


class ChownNameAtStep(Exception):
    """제출 직전 chown 재검사(2026-10-01, domain.chown_problem 주석). 이름 chown 은 제출 검증이 막지만, 규칙
    전에 만들어진 대기 잡·DB 직접 쓰기는 그대로 dsync/nsync --chown 으로 간다 -- root 실행이면 실행 신원
    이름이 uid 0 으로 풀려 목적지가 조용히 root 소유가 된다. 모든 제출 경로가 지나는 _build_spec 에서
    끊어 종단시킨다(identity_missing_at_step 과 같은 fail-closed)."""

    def __init__(self, problem):
        self.problem = problem
        super().__init__(problem)


class NodeBlockedAtStep(Exception):
    """제출 직전 노드 재검사(2026-10-02, repositories/node_exclusions.py). 후보 노드는 계획 시점에 worker_pool 에
    굳는다 -- 그 뒤 관리자가 노드를 배치에서 빼거나 k8s 에서 cordon/taint 하면, 막힌 노드로 다음 단계를 제출하는
    대신 여기서 끊어 종단시킨다(남은 노드로 다시 계획하지 않는다: 노드 수·프로세스 수·신원이 함께 굳어 있다).
    k8s 쪽은 그대로 두면 gang 이 안 서서 Pending 에 영원히 멈춘다."""

    def __init__(self, blocked: dict):
        self.blocked = blocked
        super().__init__(", ".join(f"{n}={r}" for n, r in sorted(blocked.items())))


class NodeCpuInsufficientAtStep(Exception):
    """계획 뒤 배정 노드가 워커 1개(1코어) + launcher 몫도 담지 못한다(2026-10-16, node_cpu 모듈 docstring) -- 그대로
    제출하면 gang 이 서지 않아 vcjob 이 Pending 에 영원히 멈춘다(데이터 잡엔 Pending 상한이 없다). 남은 노드로 다시 계획하지
    않는다(node_excluded_at_step 과 같은 이유 -- 노드 수·프로세스 수·신원이 worker_pool 에 함께 굳어 있다). caps 는
    {노드: 상한 | None} -- 이벤트에 싣는다. 제출된 vcjob 의 PENDING 재검사(JobStepper._raise_if_cpu_short)도 같은 예외로
    종단한다 -- 그때 phase·submitted(제출된 노드당 프로세스)를 함께 싣는다(제출 직전 판정은 None)."""

    def __init__(self, caps: dict, *, phase: "str | None" = None, submitted: "int | None" = None):
        self.caps = caps
        self.phase = phase
        self.submitted = submitted
        super().__init__(", ".join(f"{n}={c}" for n, c in sorted(caps.items())))


def identity_problem(ident) -> "str | None":
    """실행 신원의 모양 검사 -- 단일 장소. 정상 = planner 가 ResolvedIdentity 를 asdict 한 것:
    uid/gid 는 int(bool 제외), username 은 비어 있지 않은 str, privileged 는
    uid == 0 과 일치. 2026-10-26(dms-k8s 는 k8s 신원 모드 전용 -- 모든 잡이 root): privileged 가 아닌 신원은
    non_privileged_identity(정상 producer 가 없다 -- LDAP 시절의 옛 행·변조 행. 예전 D5 의 「비특권 gid 0」 백스톱을
    포함한다), 보조 gid 목록(supplementary_gids)이 비어 있지 않으면 supplementary_gids_unsupported(그룹 물질화를 지웠다 --
    조용히 버리고 돌리면 스냅숏과 다른 권한이다). 키 부재·None·[] 는 정상(배포 전에 계획된 root 행의 모양) -- 옛 행의
    다른 supplementary_* 키는 읽지 않는다. 문제가 있으면 짧은 설명(이벤트 메시지), 없으면 None."""
    if not isinstance(ident, dict):
        return "identity_missing"
    for key in ("uid", "gid"):
        value = ident.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{key}_missing"
        if value < 0:
            return f"{key}_negative"     # k8s 가 거부하기 전에, 정확한 사유로
    username = ident.get("username")
    if not isinstance(username, str) or not username:
        return "username_missing"
    if bool(ident.get("privileged")) != (ident["uid"] == 0):
        return "privileged_flag_mismatch"
    if ident.get("privileged") is not True:
        return "non_privileged_identity"
    supp = ident.get("supplementary_gids")
    if supp is not None and supp != []:
        return "supplementary_gids_unsupported"
    return None


# 실행 관문의 경로 겹침 보류(2026-10-27, JobStepper._overlap_hold). 판정의 「겹침」은 planner 와 같은 domain.path_conflict 다 --
# 여기서 정하는 것은 **누가 기다리는가**(교착 없는 순서)뿐이다. 상대 잡의 단계(overlap_level):
#   2 = 실행 vcjob 을 냈다(지금 돈다 -- 멈출 수 없다), 1 = exec_preflight 를 냈다(sync·rm 의 첫 관문을 지남),
#   0 = 첫 관문 앞(확인 뒤 Executing 인데 아직 아무것도 안 냄 / scan 의 Preflight -- 통과하면 곧 실행), None = 실행 측과 무관.
# 관문(gate): 0 = 첫 관문(sync·rm 의 exec_preflight 제출 전, scan 의 실행 제출 전), 1 = 둘째 관문(sync·rm 의 실행 제출 전).
# 기다림의 방향이 늘 「더 진행한 쪽」 또는 「같은 단계에서 commit_order 가 앞선 쪽」이라 기다림 그래프에 고리가 없다:
#   - 단계 2 는 누구도 기다리지 않는다(이미 돈다) -- 모두가 기다린다.
#   - 단계 1(둘째 관문의 잡)은 단계 2 와 **앞선** 단계 1 만 기다린다(단계 0 은 기다리지 않는다).
#   - 단계 0(첫 관문의 잡)은 단계 2·단계 1 전부와 **앞선** 단계 0 을 기다린다.
# 한 틱 안에서 잡은 차례로 처리되므로 같은 틱에 첫 관문을 지난 잡(exec_preflight ref 를 남김)은 뒤 잡에게 단계 1 로 보인다.
GATE_START = 0
GATE_EXECUTION = 1
# 끝난 것으로 적힌 작업의 실행이 클러스터에 남아 있으면 새 실행을 기다리게 하는 시한(2026-12-25, JobStepper._leftover_hold). 남은 것은 job_reclaim 이
# 30초마다 다시 지우므로 보통 1분 안에 사라진다. 이보다 오래면 노드가 죽었거나 마운트가 멈췄거나 삭제가 거절되는 것이라 저절로 풀리지 않는다 -- 새
# 작업을 시작하지 않고 끝낸다(끝없이 붙잡으면 배치 슬롯과 스케줄 회차가 함께 막힌다). 벽시계가 아니라 **남아 있음을 확인한 시간**을 잰다: apiserver 가
# 답하지 않거나 컨트롤러가 서 있던 동안은 아무도 지우지 못했으므로, 확인 사이의 빈틈은 LEFTOVER_GAP_SECONDS 까지만 센다.
LEFTOVER_HOLD_SECONDS = 30 * 60
LEFTOVER_GAP_SECONDS = 120


def overlap_level(row) -> "int | None":
    """실행 관문 후보 행(RequestsRepository.overlap_gate_jobs)의 단계 -- 위 주석. phase_refs 가 깨졌으면(dict 아님) 2 로 본다
    (돌고 있을 수 있다 -- fail-closed)."""
    refs = row.get("phase_refs")
    if refs is not None and not isinstance(refs, dict):
        return 2
    refs = refs or {}
    state = row.get("state")
    if "execution" in refs or state == DataJobState.RUNNING.value:
        return 2
    if row.get("operation") == "scan":
        return 0 if state == DataJobState.PREFLIGHT.value else None
    if "exec_preflight" in refs:
        return 1
    return 0 if state == DataJobState.EXECUTING.value else None


def overlap_blocks(gate, level, other_earlier: bool) -> bool:
    """관문 gate 의 잡이 단계 level 인 겹치는 상대 때문에 이번 틱에 기다려야 하는가(위 주석의 표)."""
    if level is None:
        return False
    if level == 2:
        return True
    if level == 1:
        return gate == GATE_START or other_earlier
    return gate == GATE_START and other_earlier


def _job_sides(row) -> tuple:
    """잡 행(실행이 쓰는 경로)의 겹침 판정 쪽들 -- planner 는 요청 payload, 여기는 잡 행이다(create_job 무검증 INSERT -- 실행은
    잡 행을 읽는다)."""
    return overlap_sides(row.get("operation"), storage=row.get("storage_name"), target=row.get("target"),
                         source_storage=row.get("source_storage"), source=row.get("source"),
                         destination_storage=row.get("destination_storage"), destination=row.get("destination"))


def _job_destructive(row) -> bool:
    """잡의 파괴성 -- 연산(rm·미지)이거나 실행 파일이 drm 이면(연산과 도구가 어긋난 변조 행도 drm 꼴로 지운다)."""
    return destructive_operation(row.get("operation")) or row.get("tool") == "drm"


def _leftover_conflict(job, row) -> bool:
    """끝난 것으로 적힌 작업 row 의 실행이 아직 돈다면 job 이 함께 돌면 안 되는가: 살아 있는 작업의 규칙(path_conflict -- 한쪽이 rm) 그대로 +
    목적지가 겹치는 두 sync. 살아 있는 두 sync 는 resource_key 가 막지만 끝난 잡에는 그 잠금이 없어, 같은 목적지에 둘이 함께 쓴다."""
    if path_conflict(_job_destructive(job), _job_sides(job), _job_destructive(row), _job_sides(row)) is not None:
        return True
    ends = [[side for side in _job_sides(r) if side[0] == "destination"] for r in (job, row)]
    return path_conflict(True, ends[0], True, ends[1]) is not None


def _leftover_marker(worker_pool, now=None) -> tuple:
    """_leftover_hold 의 표식과 마지막으로 본 뒤 흐른 초. 없거나 모양이 틀리면(변조) (None, 0)."""
    held = worker_pool.get("leftover_hold")
    try:
        if not all(isinstance(held[k], str) for k in ("request_id", "job_id", "operation")) or type(held["waited"]) is not int:
            return None, 0
        return held, max(0, int(iso_epoch(now or utc_now_iso()) - iso_epoch(held["seen"])))
    except (KeyError, TypeError, ValueError):
        return None, 0


def _order_key(commit_order, request_id) -> tuple:
    """보류 순서의 동률 깨기 키. commit_order 가 없으면(요청 행 없음 -- 정상 흐름엔 없다) 가장 앞선 것으로 본다(fail-closed:
    그 잡을 기다린다). commit_order 는 UNIQUE 라 request_id 는 방어용 둘째 키다."""
    if isinstance(commit_order, bool) or not isinstance(commit_order, int):
        return (0, -1, str(request_id))
    return (1, commit_order, str(request_id))


class _JobMoved(Exception):
    """집힌 뒤 잡이 끝났거나 지워져 실행을 내지 않았다(_submit_phase)."""


class JobStepper:
    def __init__(self, repos, execution_adapter, *, settings, monotonic=None):
        self._repos = repos
        self._exec = execution_adapter
        self._settings = settings
        self._monotonic = monotonic or time.monotonic  # 느린 틱 측정 시계(테스트 주입용)
        # _leftovers 의 이번 틱(이 객체는 틱마다 새로 만들어진다): 집힌 잡들, {물어본 잡: (남은 객체 | None, 뒤늦게 뜰 수 있나)}, 조회 실패의 까닭
        self._claimed, self._leftover_seen, self._leftover_error = (), {}, None

    def run_once(self) -> dict:
        control = self._repos.control.control_state()
        if control and control["drain"]:
            return {}
        t0 = self._monotonic()
        results = {}
        unreadable: list = []
        claimed = self._repos.data_jobs.claim_steppable(limit=_CLAIM_LIMIT, unreadable=unreadable)
        self._claimed = claimed
        n_rows = len(claimed) + len(unreadable)
        # 포화 틱 claim 순환(2026-12-07, 모듈 docstring): 집힌 행이 상한과 같으면 그 뒤에 아직 안 집힌 잡이 있을 수 있다 --
        # 집힌 잡 전부를 **스텝 전에** 한 문장으로 큐 뒤로 보낸다(스텝의 결과·예외·멈춤 전에 이미 끝나 있게). 비포화 틱은
        # (그 순간 잠기지 않은) steppable 행이 전부 집혔으니 순서가 기아를 만들 수 없다 -- 아무것도 쓰지 않는다. 수화 불가
        # 행도 자리를 차지했으니 포화 판정과 순환에 넣는다(넣지 않으면 그 행이 앞자리를 영구 점유한다).
        saturated = n_rows >= _CLAIM_LIMIT
        if saturated:
            self._rotate([j["job_id"] for j in claimed] + [u["job_id"] for u in unreadable], n_rows)
        for row in unreadable:
            self._note_unreadable(row)
        for job in claimed:
            jid = job["job_id"]
            try:
                results[jid] = self._step_one(job)
            except Exception as exc:
                print(f"stepper error on {jid}: {type(exc).__name__}: {exc}",
                      file=sys.stderr)
                results[jid] = f"error:{type(exc).__name__}"
                # 전이를 남기지 못한 실패 -- stderr로만 새면 파드 재시작에 사라진다. claim 스냅숏 뒤 행이 사라진
                # 잡(요청 삭제 -- 종단 전이의 KeyError 등)은 request_id=NULL 로 남긴다: 지워진 id 로 쓰면 어디서도
                # 안 보이는 고아 이벤트다(id 는 payload 에 둔다). 이 진단 기록의 실패도 틱을 끊지 않는다(2026-12-07 리뷰 --
                # _note_unreadable·_rotate 와 같은 원칙): 밖으로 던지면 그 틱의 나머지 집힌 잡이 스텝되지 않고, 포화 틱이면
                # 그 잡들은 이미 순환으로 큐 뒤에 가 있어 한 스윕(⌈steppable N/10⌉ 틱)을 통째로 잃는다.
                try:
                    gone = self._job_gone(jid)
                    self._repos.observability.record_event(
                        component="stepper", severity="error", event_type="step_error",
                        message=f"{type(exc).__name__}: {exc}"[:500],
                        payload=({"job_id": jid, "request_id": job.get("request_id"), "job_deleted": True}
                                 if gone else None),
                        request_id=None if gone else job.get("request_id"))
                except Exception as diag_exc:  # noqa: BLE001 -- 진단 기록이 그 틱의 나머지 스텝을 막으면 안 된다
                    logger.warning("step_error event not recorded job=%s: %s", jid, diag_exc)
        elapsed = self._monotonic() - t0
        if elapsed > _SLOW_TICK_SECONDS:
            # 틱 시간(< 루프 리스 30s)의 운영 측정점. claimed·saturated 는 claim 순환의 측정점이다(포화가 이어지면 스윕 =
            # ⌈steppable N/10⌉ 틱 -- ConfirmPending 은 claim 대상이 아니라 세지 않는다).
            print(f"stepper: tick {elapsed:.1f}s claimed={n_rows} saturated={'yes' if saturated else 'no'}",
                  file=sys.stderr)
        return results

    # ---- claim 순환·수화 불가 행(2026-12-07) ----

    def _throttled(self, key) -> bool:
        """진단 이벤트 감속: 같은 key 를 _EVENT_THROTTLE_SECONDS 안에 다시 기록하지 않는다. True = 지금 기록해도 된다(표식을
        찍는다). 시계가 뒤로 간 표식(다른 시계로 찍힘 -- 주입 시계)은 지난 것으로 본다."""
        now = self._monotonic()
        if len(_throttle_marks) > 1000:
            # 사라진 잡의 표식이 쌓이지 않게 -- 감속 창 2배 지난 것을 걷는다(_summary_deferrals 선례).
            for stale in [k for k, t in _throttle_marks.items() if now - t > 2 * _EVENT_THROTTLE_SECONDS]:
                _throttle_marks.pop(stale, None)
        last = _throttle_marks.get(key)
        if last is not None and 0 <= now - last < _EVENT_THROTTLE_SECONDS:
            return False
        _throttle_marks[key] = now
        return True

    def _rotate(self, job_ids, n_rows) -> None:
        """포화 틱 순환(DataJobsRepository.rotate_claimed). 실패해도 스텝은 계속한다 -- 그 틱의 공정성만 늦을 뿐 정확성과
        무관하고, 다음 포화 틱에 같은 잡이 다시 앞에 와서 순환된다. 다만 실패가 이어지면 기아가 조용히 돌아오므로 stderr 와
        감속 이벤트(stepper_rotation_failed)로 드러낸다. 진단 기록 자체의 실패도 스텝을 막지 않는다(_note_adopted 선례)."""
        ids = [j for j in job_ids if j is not None]
        try:
            self._repos.data_jobs.rotate_claimed(ids)
        except Exception as exc:  # noqa: BLE001 -- 순환 실패가 스텝(제출·완료 감지)을 막지 않게
            print(f"stepper: claim rotation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            if self._throttled(("rotation_failed",)):
                try:
                    self._repos.observability.record_event(
                        component="stepper", severity="error", event_type="stepper_rotation_failed",
                        message=f"{type(exc).__name__}: {exc}"[:500], payload={"claimed": n_rows})
                except Exception as diag_exc:  # noqa: BLE001 -- 진단 기록이 그 틱의 모든 스텝을 막으면 안 된다
                    logger.warning("stepper_rotation_failed event not recorded: %s", diag_exc)

    def _note_unreadable(self, row) -> None:
        """claim 이 건너뛴 수화 불가 행(JSON 컬럼 깨짐 -- DataJobsRepository.claim_steppable)을 보고한다. 스텝·전이하지
        않는다: phase_refs·worker_pool 을 못 읽으면 k8s 정리도 신원 판정도 할 수 없어 종단 처리는 운영자 몫이다 -- 잡 행의 깨진
        JSON 칸을 SQL 로 유효한 JSON 으로 고친다(deploy/README.md §12f). 고치기 전에는 취소·삭제로 치울 수 없다: 취소 라우트는
        list_jobs 의 같은 수화를 거쳐 500 이 나고, 요청 삭제는 비종단 잡이라 거부된다(request_not_deletable·request_job_active --
        시험 test_unreadable_row_repaired_by_sql_resumes_and_becomes_cancellable). 실행 관문은 그 행을 「돌고 있을 수 있음」
        (overlap_level 2)으로 보고 겹치는 잡을 계속 보류시킨다(fail-closed). 같은 행은 감속 창마다 한 번. 진단 기록 실패는 스텝을 막지 않는다."""
        jid = row.get("job_id")
        if not self._throttled(("claim_row_unreadable", jid)):
            return
        print(f"stepper: unreadable job row skipped job={jid} error={row.get('error')}", file=sys.stderr)
        try:
            self._repos.observability.record_event(
                component="stepper", severity="error", event_type="claim_row_unreadable",
                message=f"job={jid} {row.get('error')}"[:500],
                payload={"job_id": jid, "error": row.get("error")},
                request_id=row.get("request_id"))
        except Exception as diag_exc:  # noqa: BLE001 -- 진단 기록이 그 틱의 모든 스텝을 막으면 안 된다
            logger.warning("claim_row_unreadable event not recorded job=%s: %s", jid, diag_exc)

    def _managed_root(self, storage_name):
        storage = self._repos.storages.get(storage_name)
        root = (storage or {}).get("managed_root")
        if root is None or root == "":
            # 컬럼이 NOT NULL(migrations.py:209)이라 여기 도달은 사실상 "행
            # 삭제"와 직접 DB 조작뿐이다(설계 §1-8). 폴백 금지 -- fail-closed.
            raise StorageMissingAtStep(storage_name)
        return root

    def _pv_containment(self, job, sides) -> dict:
        """PV 주소 쪽의 글자 경계(2026-10-26 보안 리뷰 — execution_manifests._PV_WITHIN_FN): {쪽: {"root": PV 루트 절대경로}}.

        요청 payload 의 pv 블록(source_pv·destination_pv·pv)이 있는 쪽만 — 블록의 root 는 managed_root 기준 상대경로라 그 쪽
        스토리지의 managed_root(경로를 조합한 바로 그 값)와 같은 규칙으로 잇는다. 블록이 있는데 root 가 문자열이 아니거나 '..' 로
        managed_root 밖이 되면 빈 루트로 실어 봉쇄가 막게 한다(DB 신뢰 경계 — fail-closed). PV 가 아닌 잡은 {}. 심링크 검사의
        기준점은 여기가 아니라 paths 의 managed_root 값(sync source_root·destination_root, 대상 하나 연산 managed_root)이다 —
        2026-10-28 경로 봉쇄 통일로 PV 든 직접 경로든 같은 규칙(execution_manifests._PATH_CONTAINED_FN)을 그 기준으로 보고, PV 쪽은
        이 경계만 더한다(PV 루트를 기준점으로 쓰면 managed_root 와 PV 루트 사이의 링크를 놓친다 — 2026-10-26 2차 리뷰; 그래서
        예전 "anchor" 키는 managed_root 사본이었고 지웠다). planner·컨펌의 재확인(k8s_access.recheck_request)이 「경로 ⊆ PV 루트」를
        글자로 보고, 봉쇄가 실행 직전 파일시스템에서 「그 사이에 심링크가 없다」를 본다 — 모든 잡이 root 인 k8s 모드에서
        namespace 단위 권한의 마지막 관문이다."""
        req = self._repos.requests.get(job["request_id"]) or {}
        payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
        contain = {}
        for side, (key, managed_root) in sides.items():
            blk = payload.get(key)
            if blk is None:
                continue
            rel = blk.get("root") if isinstance(blk, dict) else None
            root = ""
            if isinstance(rel, str) and rel != "":
                cand = posixpath.normpath(managed_abs_path(managed_root, rel))
                base = posixpath.normpath(managed_root)
                if cand == base or cand.startswith(base.rstrip("/") + "/"):
                    root = cand
            contain[side] = {"root": root}
        return contain

    def _abs(self, storage_name, rel):
        root = self._managed_root(storage_name)
        # f-string 결합이 아니라 join(설계 §2.2): 검증 이전에 DB 에 남아 있을 수
        # 있는 root "/" 행에서 f"{root}/{rel}" 은 "//rel" 을 만들고 POSIX 는
        # "//" 를 구현 정의로 취급한다(문자열 비교 계열 -- 감사 로그·아티팩트
        # 표시 -- 와도 어긋난다). normpath 후처리는 "//x" 를 보존해서(실측)
        # 대안이 못 된다. 정상 root 에선 출력이 동일하다(test_stepper_enrich 앵커).
        # lstrip("/") 이 붙는 이유: join 은 둘째 인자가 절대경로면 root 를 **버린다**
        # (join("/cephfs/dms", "/etc") == "/etc"). 요청 경로는 validate_relative_path
        # (domain.py:79)가 절대경로를 막지만 create_job 은 무검증 INSERT 라 DB 가
        # 신뢰 경계다(§1-1) -- 변조된 절대 target 이 그대로 실리면 drm 이
        # managed_root 밖을 지운다. 기존 f-string 은 "/cephfs/dms//etc" 로 안에
        # 가뒀었고, 그 봉쇄를 join 치환의 부수효과로 잃을 수는 없다.
        # 조합 규칙은 domain.managed_abs_path 한 곳(2026-10-12 -- sync 겹침 판정이 같은 실제 경로를 본다).
        return managed_abs_path(root, rel)

    def _artifact_base(self):
        # 슬라이스 18: DB 가 env 를 이긴다(설계 §2.1). JobStepper 는 매 틱
        # 재생성되고 정책도 매 틱 DB 재조회라 이 조회가 새 비용을 만들지 않는다.
        # 스냅숏을 들고 있으면 base 변경이 컨트롤러 재시작 전까지 반영되지
        # 않는다(설계 §1-7).
        return resolve_artifact_base(self._repos.control, self._settings)

    def _build_spec(self, job, phase, dryrun):
        # 비-dict worker_pool(변조 행)도 identity_missing 경로로 -- AttributeError 로
        # 새면 run_once 의 step_error 루프(매 틱 재시도)에 영구히 낀다.
        wp = job["worker_pool"] if isinstance(job["worker_pool"], dict) else {}
        # 신원 가드(IdentityMissingAtStep docstring): 어댑터가 uid/gid 를 0 으로
        # 기본값 처리하기 **전에** 끊는다. 모든 제출 경로(preflight/preview/
        # exec_preflight/execution)가 이 함수를 지나므로 여기가 단일 관문이다.
        problem = identity_problem(wp.get("identity"))
        if problem is not None:
            raise IdentityMissingAtStep(problem)
        # root 근거 재확인(PrivilegeNotRequestedAtStep docstring). identity_problem 을
        # 통과했으면 identity 는 dict 이고 privileged == (uid == 0) 이다. 비특권 잡은
        # 요청 행을 읽지 않는다(추가 조회는 root 잡에만).
        if wp["identity"].get("privileged"):
            req = self._repos.requests.get(job["request_id"])
            if privilege_policy(req) == PRIVILEGE_NEVER:
                raise PrivilegeNotRequestedAtStep(job["request_id"])
        # 노드 배치 제외·k8s 스케줄 불가(NodeBlockedAtStep docstring) -- 모든 제출 경로가 여기를 지난다. 제출 뒤
        # 아직 스케줄 전(PENDING)인 단계는 폴링이 다시 본다(_raise_if_blocked).
        self._raise_if_blocked(job)
        # 노드 CPU 상한 재클램프(_clamp_to_node_cpu docstring) -- 줄이기만, 1코어도 못 담으면 fail-closed.
        wp = self._clamp_to_node_cpu(job, wp, phase)
        wp = self._stamp_worker_cpu_requested(job, wp, phase)
        options = job["options"] if isinstance(job["options"], dict) else {}
        if job["tool"] in ("dsync", "nsync") and "chown" in options:
            problem = chown_problem(options["chown"])
            if problem is not None:
                raise ChownNameAtStep(problem)
        if job["tool"] in ("dsync", "nsync"):
            req = self._repos.requests.get(job["request_id"]) or {}
            payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
            req_opts = payload.get("options") if isinstance(payload.get("options"), dict) else {}
            for key in ("chown", "chmod"):
                if options.get(key) != req_opts.get(key):
                    raise ChownMismatchAtStep(key)
        op = job["operation"]
        if op == "sync":
            # managed_root 도 싣는다(2026-10-28 경로 봉쇄 통일 -- execution_manifests._PATH_CONTAINED_FN·런처/rank 재확인의 기준,
            # PV·직접 경로 공통; 없으면 빌더가 거부한다). rm 과 같이 한 번 읽은 같은 값으로 경로를 조합한다(두 번 읽으면 그 사이
            # 스토리지 수정이 기준과 경로를 갈라 놓는다).
            src_root = self._managed_root(job["source_storage"])
            dst_root = self._managed_root(job["destination_storage"])
            paths = {"source": managed_abs_path(src_root, job["source"]),
                     "source_storage": job["source_storage"], "source_root": src_root,
                     "destination": managed_abs_path(dst_root, job["destination"]),
                     "destination_storage": job["destination_storage"], "destination_root": dst_root}
            contain = self._pv_containment(job, {"source": ("source_pv", src_root),
                                                 "destination": ("destination_pv", dst_root)})
            if contain:
                paths["contain"] = contain
        else:
            # managed_root 도 싣는다(2026-10-21 rm 대상 봉쇄 -- execution_manifests._RM_CONTAINMENT_CHECK·러너 재확인의 기준; PV scan
            # 봉쇄도 같은 기준).
            # 한 번 읽은 같은 값으로 target 을 조합한다: 두 번 읽으면 그 사이 스토리지 수정이 기준과 대상을 갈라 놓는다.
            root = self._managed_root(job["storage_name"])
            paths = {"target": managed_abs_path(root, job["target"]),
                     "storage": job["storage_name"], "managed_root": root}
            contain = self._pv_containment(job, {"target": ("pv", root)})
            if contain:
                paths["contain"] = contain
        # 결과 소유자(execution_manifests._auto_chown, 2026-10-26): 규칙(요청 destination_pv 블록의 owner_rule)이 "storage"
        # (기본)면 제출이 기록한 목적지 스토리지 기본 소유자(블록 owner -- planner·컨펌이 현재 값과 대조했다), 그 밖(운영자 옵션
        # "pv_root"·규칙 이전 옛 행)이면 preflight 에서 잰 PV 루트 소유자(_record_pv_owner -- worker_pool.dest_pv_owner). 형식이
        # 틀린 값은 None 으로 실어 빌더가 막게 한다(fail-closed). 규칙은 _pv_owner_required 와 같은 함수(_owner_rule)로 읽는다.
        # 직접 경로 목적지(PV 목적지 블록이 없을 때만, 2026-10-26 사용자 결정 (4)): 요청 payload.dest_owner 의 rule 이 "storage" 면
        # 제출·배치 생성이 얼린 목적지 스토리지 기본 소유자(planner·컨펌이 지금 값과 대조했다)로 --chown(result_owner_direct --
        # execution_manifests.direct_dest_owner_applies, 측정 없음). "none"·키 없음(옛 행)은 종전(root 면 소스 소유 보존).
        result_owner, owner_rule, owner_direct = wp.get("dest_pv_owner"), None, False
        if op == "sync":
            dest_pv = self._dest_pv(job)
            owner_rule, recorded = self._owner_rule(dest_pv)
            if owner_rule == "storage":
                result_owner = recorded
            elif dest_pv is None:
                direct = self._dest_owner(job)
                if direct.get("rule") == "storage":
                    result_owner, owner_rule, owner_direct = direct.get("owner"), "storage", True
        # job["tool"]은 실행 파일 이름(dscan/dsync/nsync/drm)이지 정책 키(scan/dsync/
        # nsync/rm)가 아니다 -- planner.py가 policy를 조회할 때 쓰는 것과 동일한
        # TOOL_TO_POLICY 매핑을 거쳐야 scan/rm 잡의 정책을 정확히 찾는다.
        # 미지 tool 은 _step_one 층1 가드(슬라이스 24)가 이미 종단시켰으므로 여기서
        # 직접 인덱싱해도 KeyError 불능이다. policy None 은 이제 "정책 행이 지워진"
        # 운영 조작뿐이라 크래시 대신 타임아웃 없음으로 관용한다(기존 동작 유지).
        # 사전 점검·실행 전 재점검 파드는 정책과 무관한 고정 시한이다(PREFLIGHT_DEADLINE_SECONDS, 2026-11-04) -- 정책의 두 값은
        # 미리보기·실행 vcjob 에만 걸린다.
        policy = self._repos.control.get_policy(TOOL_TO_POLICY[job["tool"]])
        if phase in ("preflight", "exec_preflight"):
            timeout = PREFLIGHT_DEADLINE_SECONDS
        elif policy is None:
            timeout = None
        elif phase == "execution":
            timeout = policy["execution_timeout_seconds"]
        else:
            timeout = policy["preview_timeout_seconds"]
        return JobSpec(
            job_id=job["job_id"], phase=phase, operation=op, tool=job["tool"],
            # 사본 -- 빌더는 **스냅숏**만 본다.
            dryrun=dryrun, identity=dict(wp["identity"]), paths=paths,
            options=job["options"] or {}, candidates=wp.get("candidates", {}),
            process_count=wp.get("process_count", 1), queue=wp.get("queue", "dms-data"),
            priority_class=wp.get("priority_class", "dms-mid"),
            artifact_base=self._artifact_base(), timeout_seconds=timeout,
            ttl_seconds=self._settings.vcjob_ttl_seconds,
            result_owner=result_owner if valid_owner(result_owner) else None, result_owner_rule=owner_rule,
            result_owner_direct=owner_direct)

    def _node_cpu_caps(self, names) -> dict:
        """배정 노드 -> {노드: 상한 | None}(node_cpu.node_cpu_cap). 노드 상태는 마지막 보고 기준(신선도 무관 -- blocked_nodes
        관례). 에이전트는 Node 읽기가 실패해도 마지막으로 읽은 allocatable 을 싣는다(agent.runner.carry_node_cpu) -- 한 번의
        조회 실패가 「모름」 창을 열지 않는다."""
        reserve = getattr(self._settings, "node_cpu_reserve_millicores", DEFAULT_NODE_CPU_RESERVE_MILLICORES)
        latest = {n["node_name"]: n.get("report") for n in self._repos.agents.latest_reports(sorted(set(names)))}
        return {n: node_cpu_cap(latest.get(n), reserve) for n in dict.fromkeys(names)}

    def _stamp_worker_cpu_requested(self, job, wp, phase):
        """미리보기·실행 vcjob 을 **이 코드가** 제출한다는 표식(worker_pool.worker_cpu_requested = True)을 남긴다 -- PENDING
        재검사(_raise_if_cpu_short)의 근거다. 워커 CPU 요청 이전 코드가 제출한 vcjob 은 BestEffort 라 상한과 무관하게 앉는다:
        배포 순간 큐에서 기다리던 그런 vcjob 을 「상한보다 크다」로 끊으면 멀쩡한 잡을 죽인다(일괄 거부 "강화" 금지 --
        CLAUDE.md 보조 gid 와 같은 이유). procs_per_node 키가 있는 잡(새 planner 가 계획·재클램프가 줄임)은 그 키가 곧
        근거라 쓰지 않는다 -- 추가 쓰기는 이 기능 전에 계획된 잡의 미리보기·실행 제출에서 한 번뿐이다. 기록 실패(그 사이
        취소·종단 -- 조건부 UPDATE no-op)는 무해하다: 그 잡은 더 폴링되지 않는다."""
        if phase not in ("preview", "execution") or "procs_per_node" in wp or wp.get("worker_cpu_requested") is True:
            return wp
        new_wp = {**wp, "worker_cpu_requested": True}
        self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"])
        job["worker_pool"] = new_wp
        return new_wp

    def _note_no_status(self, job, phase, ref) -> None:
        """Volcano 가 vcjob 을 오래 받지 않으면(상태 없음 -- poll 은 대기로 읽는다) 요청에 경고를 남긴다(NO_STATUS_WARN_SECONDS). 실패로 끝내지는
        않는다: vcjob 이 남아 있으면 Volcano 가 돌아왔을 때 끝난 잡 밑에서 돈다."""
        since = getattr(self._exec, "no_status_since", None)    # 스텁·테스트 어댑터엔 없을 수 있다
        created = since(ref) if since is not None else ""
        if created and created < iso_plus(utc_now_iso(), -NO_STATUS_WARN_SECONDS):
            _event(self._repos, job.get("request_id"), component="stepper", severity="warning", event_type="vcjob_not_picked_up",
                   # 지난 일로 적는다 -- 이 문장은 작업이 돌고 끝난 뒤에도 그 단계 행에 남는다.
                   message=f"Volcano 가 이 작업을 {NO_STATUS_WARN_SECONDS // 60}분 넘게 받지 않아 기다렸습니다({ref} 에 상태가 없음 -- "
                           "volcano-controllers 확인)",
                   # job_id·phase = 포탈이 그 단계 행에 붙인다(_note_adopted 와 같은 규약). 미리보기의 경고가 실행의 경고를 막지 않게 ref 마다.
                   payload={"job_id": job["job_id"], "phase": phase, "ref": ref}, cooldown=NO_STATUS_EVENT_SECONDS, per_payload=True)

    def _raise_if_cpu_short(self, job, phase):
        """제출됐지만 아직 스케줄 전(PENDING)인 미리보기·실행 vcjob 의 노드 CPU 재검사(2026-10-16 리뷰). 제출 직전 재클램프
        (_clamp_to_node_cpu)는 그 순간 상한을 모르면(옛 에이전트의 롤아웃 창·Node 읽기 실패) 그대로 내보낸다(fail-open) --
        그 뒤 상한이 알려졌는데 제출된 노드당 프로세스(= 워커 CPU 요청 코어)보다 작으면 gang 이 영원히 서지 않고 Inqueue
        예약을 쥔 채 뒤 잡의 enqueue 까지 막는다(데이터 잡엔 Pending 상한이 없다, activeDeadlineSeconds 는 바인딩 뒤부터).
        도구가 아직 시작 전이라 끊어도 잃을 작업이 없다 -- NodeCpuInsufficientAtStep 으로 종단한다(_fail_closed 가 vcjob 을
        best-effort 회수, PreviewRunning → Rejected·Running/Executing → Failed). 줄여서 다시 제출하지 않는다: 미리보기
        지문·컨펌·스케줄 대기 앵커가 제출 한 번에 묶여 있다.
        - 표식이 없는 잡(_stamp_worker_cpu_requested docstring -- 워커 CPU 요청 이전 코드가 낸 BestEffort vcjob)은 보지 않는다.
        - 모르면(None) 그대로 기다린다(fail-open). worker_pool 이 깨진 행은 빌더 경로에 맡긴다(_clamp_to_node_cpu 와 같음).
        - 판정은 지금 상한 기준이다 -- 운영자가 예비(DMS_NODE_CPU_RESERVE_MILLICORES)를 올려 상한이 내려가도 같은 규칙으로
          끊는다(planner 가 지금 계획하지 않을 크기다).
        - preflight·exec_preflight 맨 Pod 는 BestEffort 라 상한과 무관하다 -- 다음 제출의 재클램프가 줄인다."""
        wp = job["worker_pool"] if isinstance(job["worker_pool"], dict) else {}
        if "procs_per_node" not in wp and wp.get("worker_cpu_requested") is not True:
            return
        cand = wp.get("candidates")
        names = candidate_nodes(cand)
        if not names:
            return
        try:
            submitted = processes_per_node(wp.get("process_count"), cand)
        except (ValueError, TypeError, AttributeError):
            return
        caps = self._node_cpu_caps(names)
        limit = per_node_limit(names, caps)
        if limit is not None and limit < submitted:
            raise NodeCpuInsufficientAtStep(caps, phase=phase, submitted=submitted)

    def _clamp_to_node_cpu(self, job, wp, phase):
        """이미 계획된 잡의 노드당 프로세스를 배정 노드의 **최신** CPU 상한으로 다시 줄인다(2026-10-16). 이 기능 전에 계획된
        잡(배포 순간 Pending·ConfirmPending·Executing 등)은 worker_pool 에 정책값 그대로 굳어 있어, 워커가 그만큼 CPU 를
        요청하면 노드에 안 들어가 영원히 Pending 이다 -- 그래서 모든 제출 경로(preflight·preview·exec_preflight·execution)가
        지나는 여기서 본다. 에이전트 보고가 계획 뒤 바뀐 창(allocatable 변화·옛 에이전트의 첫 새 보고)도 같은 장치가 덮는다.
        - **줄이기만** 한다(늘리지 않는다 -- 계획 결과가 상한이다: 정책 기본값·배치 지정 상한·Site 쌍 한도(2026-12-22)·CPU 상한
          모름 접기를 거친 값, placement.resolve_fanout docstring, 2026-12-15). 줄였으면 worker_pool(process_count·procs_per_node·
          procs_per_node_requested·node_cpu_caps·cpu_cap_known)을 다시 쓰고 이벤트를 남긴다 -- 다음 단계는 줄어든 값을 그대로
          읽어 다시 줄일 것이 없다(멱등). 나머지 키(fanout_limits -- 정책 단계의 기록)는 {**wp} 로 그대로 둔다.
        - 상한 < 1 이면 NodeCpuInsufficientAtStep(fail-closed). 일괄 거부로 "강화"하지 마라 -- 배포 순간 진행 중 잡이 전부
          끊긴다(보조 gid 키 부재 = [] 와 같은 이유, CLAUDE.md).
        - 모르면(보고에 allocatable 없음) 그대로 둔다(fail-open). process_count·candidates 가 깨진 행(변조)도 그대로 둔다 --
          빌더(execution_manifests.processes_per_node)가 ValueError 로 submit_failed 로 접는 기존 경로다.
        노드 상태는 마지막 보고 기준(신선도 무관 -- blocked_nodes 관례)."""
        cand = wp.get("candidates")
        names = candidate_nodes(cand)
        if not names:
            return wp
        try:
            current = processes_per_node(wp.get("process_count"), cand)
        except (ValueError, TypeError, AttributeError):
            return wp
        caps = self._node_cpu_caps(names)
        limit = per_node_limit(names, caps)
        if limit is None or limit >= current:
            return wp
        if limit < 1:
            raise NodeCpuInsufficientAtStep(caps)
        requested = wp.get("procs_per_node_requested")
        if not isinstance(requested, int) or isinstance(requested, bool) or requested < current:
            requested = current        # 이 기능 전에 계획된 잡(키 없음)·변조 값 -- 줄이기 직전 값이 「요청」이다
        new_wp = {**wp, "process_count": worker_pod_count(cand) * limit, "procs_per_node": limit,
                  "procs_per_node_requested": requested, "node_cpu_caps": caps,
                  "cpu_cap_known": all(c is not None for c in caps.values())}
        # 기록 실패(그 사이 취소·종단 -- 조건부 UPDATE no-op)여도 이번 제출은 줄인 값으로 간다: 제출 뒤 종단 회수는 기존
        # 경로(_record_ref·_reclaim_if_terminal)가 하고, 다음 단계는 여기서 같은 상한으로 다시 줄인다.
        self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"])
        job["worker_pool"] = new_wp
        self._repos.observability.record_event(
            component="stepper", severity="info", event_type="procs_clamped_to_node_cpu",
            message=f"노드당 프로세스 {current} → {limit} (노드 CPU 상한, {phase} 제출 직전)",
            payload={"job_id": job["job_id"], "phase": phase, "requested": requested, "from": current,
                     "applied": limit, "node_cpu_caps": caps},
            request_id=job.get("request_id"))
        return new_wp

    def _finalize(self, job, job_state, *, reason_code=None, summary=None, diag=None, polled=False, attempted=()) -> bool:
        """잡과 요청을 끝낸다. 반환 False = 다른 stepper 가 이미 옮긴 잡이라 끝내지 않았다(아래 스냅숏 CAS)."""
        # 슬라이스 25 §2.2: diag=(phase, ref) 가 오면 종단 전이 **전에** 박제한다.
        # 순서가 계약이다 -- 박제 후 크래시하면 잡이 비종단으로 남아 다음 틱이
        # finalize 를 재시도하고(archive 는 IS NULL 이 중복을 막는다), 역순이면
        # 종단 잡은 다시 스텝되지 않아 박제 기회가 영영 사라진다.
        if diag is not None:
            self._archive_diag(job, *diag)
        # 배치 멈춤(취소·일시중단)이 지운 vcjob·파드를 실패로 본 것이면 Cancelled 로 기록한다(2026-10-16 검증 지적: 취소가 죽인 자식이
        # Failed·Rejected 로 실패 수에 들어가 「실패분 재실행」 대상이 됐다). **증거**가 있을 때만: 배치가 멈추는 상태이고
        # 멈춤이 이 자식의 객체를 지우러 왔다(batch_cancel.stop_reached -- 라우트·그물이 지우기 **전에** 남긴다). 취소가 아직 닿지 않은
        # 자식의 진짜 실패는 그대로 실패다(거짓 취소 금지). Rejected 는 폴링 결과(사전 점검·실행 전 재점검 파드가 사라짐)만 --
        # 제출 시 검증·fail-closed 거부는 취소와 무관하다. 진단 박제는 위에서 그대로 했다.
        if ((job_state in (DataJobState.FAILED, DataJobState.TIMED_OUT)
             or (job_state == DataJobState.REJECTED and polled))
                and (stopped := self._batch_stop_reason(job)) is not None and stop_reached(self._repos, job["request_id"])):
            job_state, reason_code = DataJobState.CANCELLED, stopped
        # 스냅숏 CAS(2026-12-25, _advance 의 짝): 리스가 풀린 두 컨트롤러가 겹치면 낡은 스냅숏의 판정(그 사이 cordon 된 노드의 fail-closed 등)이
        # 다른 쪽이 이미 실행을 낸 잡을 실패로 적는다 -- 예전엔 표기만 틀렸지만 이제 job_reclaim 이 그 멀쩡한 rm·sync 를 지운다. 다른 stepper 가 옮긴
        # 잡이면 끝내지 않는다(다음 틱이 새 스냅숏으로 판정한다). 이미 종단이면 요청만 맞춘다 -- 내 낡은 판정이 아니라 적힌 결과로(취소 라우트가 잡을
        # 적고 요청을 적기 전에 끼면, 사용자가 취소한 요청이 「실패」가 됐다). 관측한 성공은 낡은 판정이 아니니 그대로 둔다(거짓 취소 금지 -- 끝난 rm 이
        # 일시중단에 걸린 항목으로 적히면 재시작이 다시 돌린다).
        if not self._repos.data_jobs.set_job_state(job["job_id"], job_state, reason_code=reason_code, actor="stepper",
                                                   expected_state=job["state"], expected_phases=job.get("phase_refs") or ()):
            current = self._repos.data_jobs.get_job(job["job_id"])
            if current is not None and DataJobState(current["state"]) not in TERMINAL_DATA_JOB_STATES:
                logger.warning("stepper overlap job=%s: %s(%s) not applied, now %s", job["job_id"], job_state.value,
                               reason_code, current["state"])
                return False
            if current is not None and job_state != DataJobState.SUCCEEDED and current["state"] != job_state.value:
                job_state, reason_code, summary = DataJobState(current["state"]), current["reason_code"], None
        self._repos.requests.finalize_from_job(
            job["request_id"], job_state, reason_code=reason_code, summary=summary,
            actor="stepper")
        # 성공 아닌 종단은 ref 기록 없이 남은 이 잡의 객체(B3 창)를 라벨로 찾아 회수한다 -- **여기 한 곳**에서(2026-11-03 리뷰
        # 2회차 [1]). 앞 틱이 다음 단계를 만들고 ref 기록이 끊겼는데 이번 틱이 그것을 채택하기 전에 잡을 끝내는 경로는 fail-closed·
        # 배치 취소 정지만이 아니다 -- 앞 단계 파드가 사라져 폴링이 FAILED 로 읽거나(preflight_failed·execution_recheck_failed),
        # 소유자 측정이 거부해도(pv_owner_unknown·changed) 잡은 종단이고 실행 vcjob 은 ref 없이 돈다(pod_gc 는 phase_refs 만 본다).
        # 잡과 요청을 적은 **뒤에** 한다(2026-12-25 검토 재현). 앞에 두면(예전) 겹친 stepper 가 막 만든 vcjob 을 지운 다음에야 위 CAS 가 거절하고, 둘
        # 사이에 두면 k8s 를 기다리는 동안 죽거나 취소가 와서 요청·배치 항목의 사유가 orphan_recovery 로 바뀐다. 적은 뒤엔 다른 쪽의 늦은
        # 제출도 스스로 물러나고(_reclaim_if_terminal), 여기서 죽으면 job_reclaim 이 지운다. 성공은 마지막
        # 단계(실행)까지 ref 가 기록된 뒤에만 오므로 조회하지 않는다. attempted = 호출자가 이미 지우려 한 ref(_fail_submit 의 strays --
        # 같은 객체를 두 번 보고하지 않게).
        if job_state != DataJobState.SUCCEEDED:
            self._reclaim_unrecorded(job, skip=attempted)
        return True

    def _stop_for_batch(self, job) -> bool:
        """멈추는(취소 중·취소됨·일시중단) 배치의 자식은 다음 단계(사전 점검·미리보기·실행 전 재점검·실행)를 제출하지 않고 Cancelled 로 끝낸다
        (2026-10-16 검증 지적: 종료가 실패해 Cancelling 에 머문 배치의 자식이 사전 점검을 마치자 실행 vcjob 을 제출했다 --
        사용자 보고 증상 「Cancel 했는데 launcher/worker pod 가 돈다」의 재현). 지금 단계는 끝났으므로 기록된 ref 중 지울 객체는
        없다 -- 앞 틱이 다음 단계를 만들고 ref 기록이 끊긴 객체(B3 창)는 _finalize 가 라벨로 찾아 회수한다(2026-11-03)."""
        reason = self._batch_stop_reason(job)
        if reason is None:
            return False
        self._finalize(job, DataJobState.CANCELLED, reason_code=reason)
        return True

    def _batch_stop_reason(self, job) -> "str | None":
        """이 잡의 배치가 멈추는 상태면 그 사유(취소·일시중단 -- batch_cancel.stop_reason), 아니면 None."""
        req = self._repos.requests.get(job["request_id"])
        bid = req.get("batch_id") if req is not None else None
        return stop_reason(self._repos.batches.get(bid)) if bid else None

    def _record_submit_failure(self, job, phase, exc, *, reclaimed=(), reclaim_failed=()):
        """제출 실패 원문 보존(2026-09-15 프로덕션 사고: apiserver 422 의 causes --
        볼륨 이름 RFC 1123 위반 -- 가 어디에도 남지 않아 컨트롤러 파드 안에서 제출
        경로를 재현해야 원인을 알 수 있었다). 어댑터가 blanket except 로 접은
        str(exc)[:200] 이 exc.detail 이다. (1) 관측 이벤트(submit_failed)로 운영
        콘솔에, (2) diag_logs 에 합성 항목(pod="submit:<phase>")으로 박제해 요청
        상세의 진단 로그 자리에 보이게 한다 -- 파드가 만들어지지 않았으니 박제할
        파드 로그는 없고 이 원문이 유일한 진단이다. 기록 실패는 finalize 를 막지
        않는다(_archive_diag 와 같은 원칙).

        reclaimed·reclaim_failed(2026-11-03 B3 리뷰, _fail_submit): 제출은 실패했는데 클러스터에 남았던 이 잡의 객체(exc.strays)를
        회수한 결과. 회수에 실패한 것이 있으면 severity 를 error 로 올리고 문구에 「추적 밖에서 돌 수 있음」을 적는다 -- 화면은
        「시작하지 못했다」인데 rm·sync 객체가 돌고 있을 수 있다(조용히 두지 않는다)."""
        note = ""
        if reclaimed:
            note += f" -- 남은 객체 회수: {', '.join(reclaimed)}"
        if reclaim_failed:
            note += f" -- 회수 실패, {_UNTRACKED}: {', '.join(reclaim_failed)}"
        payload = {"phase": phase, "reason_code": exc.reason_code}
        if reclaimed:
            payload["reclaimed"] = list(reclaimed)
        if reclaim_failed:
            payload["reclaim_failed"] = list(reclaim_failed)
        try:
            self._repos.observability.record_event(
                component="stepper", severity="error" if reclaim_failed else "warning", event_type="submit_failed",
                message=f"{phase}: {exc.detail}{note}"[:500],
                payload=payload,
                request_id=job.get("request_id"))
            self._repos.data_jobs.archive_diag_logs(
                job["job_id"], phase=phase,
                entries=[{"pod": f"submit:{phase}",
                          "log": f"{exc.reason_code}: {exc.detail}{note}", "truncated": False}])
        except Exception as inner:  # noqa: BLE001 -- 진단 기록이 종단을 막으면 잡이 낀다
            logger.warning("submit failure record failed job=%s: %s", job["job_id"], inner)

    def _archive_diag(self, job, phase, ref):
        """실패 종단 시점 파드 로그 박제(설계 §2.2). 어댑터가 launcher 를 앞에
        놓으므로 [:DIAG_MAX_ENTRIES] 상한이 잘라도 launcher 가 산다. 박제 실패는
        finalize 를 막지 않는다 -- 한 잡의 로그 때문에 종단 전이가 막히면 잡이
        낀다 -- 대신 이벤트로 표면화한다(조용한 실패 금지, 설계 §4).

        반환값은 read_log 원본(못 읽었으면 None)이다 -- preflight 경로가 같은
        조회 결과에서 사유 마커까지 뽑는다(_preflight_reason). 두 번 읽으면
        박제된 로그와 사유가 어긋날 수 있고(그 사이 파드 GC) k8s 조회도 공짜가
        아니다. raw 를 먼저 잡아두는 이유: 박제(archive_diag_logs)만 실패해도
        사유 승격은 살아야 한다."""
        raw = None
        try:
            raw = self._exec.read_log(ref)
            entries = [_diag_entry(pod, log)
                       for pod, log, _wr in raw[:DIAG_MAX_ENTRIES]]
            self._repos.data_jobs.archive_diag_logs(job["job_id"], phase=phase,
                                                    entries=entries)
        except Exception as exc:
            self._repos.observability.record_event(
                component="stepper", severity="warning",
                event_type="diag_archive_failed",
                message=f"{type(exc).__name__}: {exc}"[:500],
                payload={"phase": phase, "ref": ref},
                request_id=job.get("request_id"))
        return raw

    def _preflight_reason(self, job, phase, ref, *, reason_code):
        """preflight 실패의 사유 결정 + 진단 로그 박제(한 번의 read_log 로 둘 다).

        인자 이름이 fallback 이 아니라 reason_code 인 이유: 사유 코드 커버리지
        그물(tests/test_reason_codes_coverage.py)은 `reason_code=` 키워드 리터럴만
        AST 로 추출한다 -- 이름을 바꾸면 폴백 두 코드가 그물 밖으로 빠진다.

        스크립트가 찍은 DMS_PREFLIGHT_REASON= 마커를 잡 사유로 승격한다. 승격
        경로가 없던 동안 모든 preflight 실패는 fallback 하나로 뭉개졌다 --
        "목적지 부모가 없다"와 "소스를 읽을 수 없다"가 화면에서 구분되지 않아
        운영자가 파드 로그를 직접 열어야 했고, 파드는 GC 로 시한부다.

        마커가 없거나 화이트리스트(execution_manifests.PREFLIGHT_REASONS) 밖이면
        넘어온 reason_code 로 접는다 -- 파드 로그는 신뢰 입력이 아니라(설계 §4)
        임의 문자열을 사유에 박으면 프론트 매핑이 없어 원문 코드가 그대로
        노출된다. 박제 순서는 그대로 유지된다: 여기서 박제한 뒤 _finalize 가
        전이하므로 "박제 -> set_job_state" 계약이 깨지지 않는다."""
        raw = self._archive_diag(job, phase, ref)
        promoted = parse_preflight_reason(raw)
        return reason_code if promoted is None else promoted

    def _run_failure_reason(self, job, phase, ref, *, reason_code, summary=None):
        """미리보기·실행(launcher 가 mpirun 을 돌리는 단계) 실패의 사유 결정 + 진단 로그 박제(read_log 한 번).
        _preflight_reason 과 같은 구조: 러너가 찍은 DMS_EXEC_REASON= 마커(화이트리스트
        execution_manifests.EXECUTION_REASONS)를 잡 사유로 승격하고, 없으면 넘어온 reason_code 로 접는다.
        2026-10-02: 워커 준비 실패(workers_unreachable)가 첫 마커 -- 예전엔 사유 없는 execution_failed 였다.

        summary(2026-12-09 배치 사유 분석 F2 -- _surface_failed_artifact 가 읽은 summary.json, None = 모름): 마커가 없으면 summary 의
        도구 사유(execution_manifests.summary_failure_reason -- 단계·화이트리스트 대조)를 쓴다. 단 read_log 에 실패한 워커 파드가 있으면
        쓰지 않는다 -- 워커가 죽어 도구가 끝난 실행은 summary 사유(도구 출력 판정)가 진짜 원인이 아닐 수 있다(execution_failed 가
        정직하다). 마커가 늘 이긴다(같은 러너가 같은 값을 쓰므로 어긋나면 이벤트로 남긴다). 시간초과(TimedOut) 분기는 이 함수를 부르지
        않는다 -- 시한으로 죽은 실행에 도구 사유를 붙이지 않는다. 실패 워커 그물은 read_log 가 돌려주는 파드만 본다(실 어댑터 = launcher +
        phase Failed 인 워커 -- 지워진·선점된 워커는 안 보인다; 그래서 summary 쪽도 도구가 스스로 끝낸 종료 코드만 받는다 --
        summary_failure_reason). read_log 가 실패하면(read_failed) 워커를 볼 수 없어 failed_workers 는 null(모름)이고 폴백은 쓴다.
        취소가 닿은 배치 자식은 폴백을 보지 않는다(_finalize 가 Cancelled 로 바꾼다 -- 취소가 지운 vcjob 의 「launcher 없음」이 F2 진단
        이벤트에 잡음으로 남지 않게, 2026-12-09 리뷰)."""
        raw = self._archive_diag(job, phase, ref)
        # operation: 배포를 건너 옛 잡 이미지로 돈 sync 의 봉쇄 마커(target 코드)를 쪽별 코드로 다시 가른다(parse_execution_reason).
        promoted = parse_execution_reason(raw, operation=job.get("operation"))
        fallback = summary_failure_reason(summary, phase=phase)
        if promoted is not None:
            if fallback is not None and promoted in TOOL_FAILURE_REASONS and fallback != promoted:
                self._repos.observability.record_event(
                    component="stepper", severity="warning", event_type="exec_reason_mismatch",
                    payload={"phase": phase, "ref": ref, "marker": promoted, "summary": fallback},
                    request_id=job.get("request_id"))
            return promoted
        if fallback is None:
            return reason_code
        if self._batch_stop_reason(job) is not None and stop_reached(self._repos, job["request_id"]):
            return reason_code
        entries = list(raw or ())
        failed_workers = [e[0] for e in entries if "-launcher-" not in str(e[0])]
        launcher = [e for e in entries if "-launcher-" in str(e[0])]
        log_state = ("read_failed" if raw is None else "no_launcher" if not launcher
                     else "launcher_log_missing" if launcher[0][1] is None else "no_marker")
        used = not failed_workers
        self._repos.observability.record_event(
            component="stepper", severity="warning", event_type="exec_reason_from_summary",
            payload={"phase": phase, "ref": ref, "reason": fallback, "used": used, "log_state": log_state,
                     "failed_workers": None if raw is None else len(failed_workers)},
            request_id=job.get("request_id"))
        return fallback if used else reason_code

    def _surface_failed_artifact(self, job, ref, *, promote_counts):
        """실패 잡의 summary 표면화(설계 §2.4). 러너는 도구 비0 종료에도
        summary.json 을 쓰고 exit 하므로(§1-7) returncode 가 카드에 뜬다.
        read_summary 예외는 None(모름)으로 접는다 -- 실패 잡의 보강은 best-effort
        고, 여기서 던지면 종단 전이 자체가 막혀 run_once 의 step_error 루프(매 틱
        재시도)에 낀다. None 이면 기록하지 않는다 -- artifact_uri 를 지어내면
        포탈이 존재하지 않는 디렉터리를 가리킨다. 비교가 `is not None` 인 것은
        이 슬라이스의 규칙 그대로다: 빈 summary({})는 "러너가 쓰긴 썼다"는
        정상값이라 모름과 뭉개지 않는다.

        promote_counts(2026-10-27 d192): metrics 의 sync·rm 합계는 이제 종단 상태를 가리지 않는다(실패·중단된 실행의
        부분 처리도 실제로 한 일 -- summary v2 의 files 는 nsync Completed·dsync 복사 성공·drm 실제 삭제 수다; 성공이 아닌
        행은 result_summary 가 v2 일 때만 센다 -- metrics._SUMMARY_V2_LIKE). 그래서 **실행** 실패는 계속 files_count/
        bytes_count 로 승격하고(True), **미리보기** 실패·시간초과는 False 로 summary 만 남긴다 -- 미리보기 files 는 할
        예정인 수라 승격하면 지표에 안 한 일이 섞인다(data_jobs.set_artifact)."""
        try:
            summary = self._read_summary(job, ref)
        except Exception:
            summary = None
        if summary is not None:
            self._repos.data_jobs.set_artifact(
                job["job_id"],
                artifact_uri=f"{self._artifact_base()}/{job['job_id']}",
                result_summary=summary, promote_counts=promote_counts)
        # 읽은 summary 를 돌려준다(2026-12-09 -- _run_failure_reason 의 사유 폴백이 read_summary 를 두 번 하지 않게).
        return summary

    def _read_summary(self, job, ref):
        """어댑터의 summary 읽기 + DB 에 쓸 수 있는지 검사(2026-12-10 -- 성공·미리보기 성공·실패 보강 세 자리가 모두 이것을 부른다).
        어댑터 예외는 그대로 올라간다(호출자마다 지금의 처리 -- 실패 보강은 None 으로 접는다). 쓸 수 없는 summary
        (_summary_store_problem)는 None(모름)으로 접고 summary_unstorable 경고를 남긴다: 그대로 넘기면 set_artifact·set_preview·
        finalize_from_job 이 종단 전이 **전**에 던져 잡이 step_error 루프에 낀다. None 의 뜻은 자리마다 지금의 「summary 없음」
        이다 -- 실행 성공 = summary_unavailable(base 가 안 보이면 _defer_summary 의 유한 지연), 미리보기 성공 = empty_preview 거부,
        실패 = summary 를 쓰지 않고 넘어온 사유."""
        summary = self._exec.read_summary(ref)
        problem = _summary_store_problem(summary)
        if problem is None:
            return summary
        self._repos.observability.record_event(
            component="stepper", severity="warning", event_type="summary_unstorable",
            payload={"ref": ref, "error": problem}, request_id=job.get("request_id"))
        return None

    def _job_gone(self, job_id) -> bool:
        """잡 행이 없는가(요청 삭제). 조회 실패는 False(모름 -- 지금처럼 request_id 를 단 채 남긴다)."""
        try:
            return self._repos.data_jobs.get_job(job_id) is None
        except Exception:  # noqa: BLE001 -- 진단 보강용 조회가 step_error 기록을 막으면 안 된다
            return False

    def _record_ref(self, job, phase, ref) -> "str | None":
        """제출 직후 ref 를 행에 남긴다(2026-10-08, 요청 삭제 선행 보강). 반환 None = 계속 진행, 문자열 = 호출자가 그대로 돌려줄
        결과다: "gone" = 잡 행이 없다(claim 스냅숏 뒤 관리자가 요청을 지웠다 -- 방금 만든 Pod/vcjob 은 여기서 이미 회수했다.
        진행하면 요청 없는 실제 rm/sync 가 고아로 돈다), 그 밖 = 다른 stepper 가 이 단계를 먼저 기록했다(_yield_to_other_stepper).

        DB 예외(끊김·장애조치)는 **잡지 않고** 그대로 던진다 -- 원래 그랬고 B3 수정(2026-11-03)은 그 위에 선다: 잡은 이전 상태로
        남고(run_once 의 step_error), 다음 틱의 같은 제출이 같은 이름에서 409 를 받아 그 객체를 채택해
        (execution_volcano._create_or_adopt) 같은 ref 를 다시 여기로 가져온다. 여기서 실패를 종단으로 접으면 객체는 돌고 잡만
        FAILED 인 B3 가 되살아난다.

        빈 자리 CAS(2026-11-03 리뷰 -- data_jobs.record_phase_ref): 스냅숏에 이 단계 ref 가 없으면 「DB 에도 없을 때만」 쓴다.
        리스가 풀린 두 컨트롤러(30초 넘는 틱)가 겹치면 낡은 스냅숏의 이 제출은 409 채택으로 같은 객체를 잡는데, 그대로 진행하면
        상태 전이를 한 번 더 남기거나(자기 전이 중복) 앞서 간 잡을 뒤로 끌어당긴다(_advance 의 CAS 와 짝). 스냅숏에 이미 있으면
        (ref 는 남았는데 상태 전이가 끊긴 앞 틱의 재시도) 같은 값을 다시 쓴다.

        채택이 있었고 **빠진 ref 를 이번에 채웠을 때만** 이벤트를 남긴다(_note_adopted) -- 다른 stepper 가 이미 기록한 ref 를
        채택했거나 ref 는 있던 재시도면 「기록하지 못한 객체」가 아니다."""
        take = getattr(self._exec, "take_adopted", None)   # 스텁·테스트 어댑터엔 없을 수 있다 -- 채택 없음
        adopted = list(take(ref) or []) if take is not None else []
        had = phase in (job.get("phase_refs") or {})
        outcome = self._repos.data_jobs.record_phase_ref(job["job_id"], phase, ref, expect_absent=not had)
        if outcome == "gone":
            self._reclaim_deleted(job, ref)
            return "gone"
        if outcome == "taken":
            return self._yield_to_other_stepper(job, phase, ref, adopted)
        if adopted and not had:
            self._note_adopted(job, phase, ref, adopted)
        return None

    def _yield_to_other_stepper(self, job, phase, ref, adopted) -> str:
        """claim 스냅숏엔 없던 이 단계 ref 를 다른 stepper 가 그 사이 기록했다(record_phase_ref "taken") -- 이 제출은 아무것도
        더 하지 않고 지금 상태를 돌려준다(전이·이벤트·앵커는 기록한 쪽의 몫). 이름이 결정적이라 ref 는 같아야 하고, 그러면 이
        제출이 잡은 객체가 곧 그쪽이 추적하는 객체다. 다르면(같은 잡 행에서 후보가 갈렸다 -- 정상 흐름엔 없다) 이번에 **새로
        만든** 것만 있는 ref 는 아무도 추적하지 않으니 회수한다(채택이 섞였으면 남의 것을 지울 수 있어 로그만)."""
        current = self._repos.data_jobs.get_job(job["job_id"])
        if current is None:
            self._reclaim_deleted(job, ref)
            return "gone"
        existing = (current.get("phase_refs") or {}).get(phase)
        if existing != ref:
            logger.warning("stepper overlap job=%s phase=%s: recorded %s, this submit %s", job["job_id"], phase,
                           existing, ref)
            if not adopted:
                self._terminate_strays(job, [ref])
        return current["state"]

    def _advance(self, job, to_state) -> str:
        """제출 뒤의 비종단 전진 전이를 스냅숏 상태 CAS 로(data_jobs.set_job_state expected_state, 2026-11-03 B3 리뷰). 다른
        stepper 가 그 사이 잡을 옮겼으면 아무것도 하지 않고 지금 상태를 돌려준다 -- 낡은 스냅숏이 Running 을 Preflight 로,
        컨펌된 Executing 을 ConfirmPending 으로 되돌리지 않게. 종단 가드에 걸린 경우(그 사이 취소)도 지금 상태다."""
        if self._repos.data_jobs.set_job_state(job["job_id"], to_state, actor="stepper",
                                               expected_state=job["state"]):
            return to_state.value
        current = self._repos.data_jobs.get_job(job["job_id"])
        return current["state"] if current is not None else "gone"

    def _phase_taken(self, job, phase) -> "str | None":
        """스냅숏엔 없던 이 단계 ref 가 지금 DB 에 있으면 그 잡의 지금 상태(= 다른 stepper 가 이 단계를 이미 냈다), 아니면 None."""
        if phase in (job.get("phase_refs") or {}):
            return None
        current = self._repos.data_jobs.get_job(job["job_id"])
        if current is None or phase not in (current.get("phase_refs") or {}):
            return None
        return current["state"]

    def _fail_submit(self, job, phase, exc, state, reason_prefix) -> str:
        """제출 실패의 종단(네 제출 지점 공용, 2026-11-03 B3 리뷰). 순서가 계약이다:
        (1) 다른 stepper 가 claim 스냅숏 뒤 이 단계를 내고 기록했으면(_phase_taken) 이 실패는 낡은 스냅숏의 것이다 -- 종단도
            회수도 하지 않고 지금 상태를 돌려준다. 지문은 그 사이 바뀐 행 값(재클램프 등)에서 갈릴 수 있어, 이 확인 없이 (2)로
            가면 남이 돌리는 객체를 지우고 잡을 죽인다.
        (2) 어댑터가 알려 온 이 잡의 남은 객체(exc.strays -- 라벨 셋은 같고 지문만 다른 기존 객체, 복합 preflight 의 앞쪽에서
            이번 제출이 만들거나 채택한 파드)를 terminate 한다. ref 가 기록되지 않아 pod_gc 가 못 치운다(phase_refs 만 본다 -- 여기서
            실패하면 job_reclaim 이 라벨로 찾아 다시 지운다) -- 잡은 「시작하지 못함」인데 객체만 돌면 rm 이 화면 밖에서 지운다.
        (3) 종전대로 원문 박제(_record_submit_failure -- 회수 결과도 같은 기록에) + 종단."""
        taken = self._phase_taken(job, phase)
        if taken is not None:
            return taken
        reclaimed, failed = self._terminate_strays(job, list(getattr(exc, "strays", None) or []))
        self._record_submit_failure(job, phase, exc, reclaimed=reclaimed, reclaim_failed=failed)
        self._finalize(job, state, reason_code=f"{reason_prefix}:{exc.reason_code}", attempted=reclaimed + failed)
        return state.value

    def _submit_phase(self, job, phase, *, dryrun):
        """단계 제출(네 제출 지점 공용). 어댑터의 SubmitUndecided(결과 모름 -- 잡은 이전 상태, 다음 틱 재시도)는 그대로 올리되,
        다음 틱에 새로 내려면 먼저 치워야 하는 이 잡의 객체(exc.strays -- 이미 끝난 실행 전 재점검 파드, 2026-11-03 리뷰 2회차
        [3])는 여기서 지운다. _fail_submit 과 같은 순서: 다른 stepper 가 이 단계를 이미 기록했으면(_phase_taken -- 그 파드는 그쪽이
        추적하는 결과다) 지우지 않는다. 회수는 unrecorded_reclaimed 이벤트로 남긴다(파드가 사라진 이유).

        데이터를 바꾸는 실행은 보내기 전에 적는다(begin_exec_submit): 답 없이 끊긴 create 는 잡이 끝난 뒤에 뜰 수 있고, 그때는 아무 데도 흔적이
        없다. 집힌 뒤 끝난 잡이면 보내지 않는다(_JobMoved)."""
        spec, sent = self._build_spec(job, phase, dryrun=dryrun), None
        if phase == "execution":
            sent = self._repos.data_jobs.begin_exec_submit(job["job_id"], expected_state=job["state"])
            if sent is None:
                raise _JobMoved
        try:
            return self._exec.submit(spec)
        except SubmitUndecided as exc:
            strays = list(getattr(exc, "strays", None) or [])
            if strays and self._phase_taken(job, phase) is None:
                reclaimed, failed = self._terminate_strays(job, strays)
                self._report_reclaimed(job, reclaimed, failed, phase=phase, cause=str(exc))
            raise
        finally:
            if sent is not None and not getattr(self._exec, "unanswered", False):
                self._repos.data_jobs.settle_exec_submit(job["job_id"], sent)

    def _terminate_strays(self, job, refs) -> tuple:
        """ref 기록 없이 남은 이 잡의 객체를 best-effort 로 지운다 -> (지운 것, 못 지운 것). 지운 것도 로그로 남긴다 -- 파드가
        사라진 이유를 운영자가 찾을 수 있게(호출자가 이벤트에도 싣는다)."""
        reclaimed, failed = [], []
        for ref in refs:
            try:
                self._exec.terminate(ref)
            except ExecutionError as exc:
                logger.warning("untracked object reclaim failed job=%s ref=%s: %s", job["job_id"], ref, exc)
                failed.append(ref)
            else:
                logger.info("reclaimed untracked object job=%s ref=%s", job["job_id"], ref)
                reclaimed.append(ref)
        return reclaimed, failed

    def _reclaim_unrecorded(self, job, *, skip=()) -> None:
        """종단을 적은 직후(_finalize -- 성공 아닌 종단 전부), 이 잡의 객체 중 phase_refs 에 없는 것(앞 틱이 만들고 ref 기록이 끊긴 객체 --
        B3 창)을 회수한다(2026-11-03 리뷰). 그런 객체는 다음 틱의 같은 제출이 채택해 잇지만, 다음 틱이 그 제출에 닿기 **전에** 잡을
        끝내면(fail-closed -- 그 사이 노드 cordon·스토리지 결측·CPU 부족·신원 가드, 배치 취소 정지, 앞 단계 파드 소실로 폴링이
        FAILED, 소유자 측정 거부) 아무도 추적하지 않는다(이 회수가 실패하면 job_reclaim 이 종단 뒤에 다시 지운다). 찾기는 어댑터의 라벨 조회(unrecorded_refs -- 전체 job_id 라벨이라 남의
        것은 안 걸린다). 비교 기준은 지금 DB 의 phase_refs(스냅숏 뒤 기록된 것까지). skip = 호출자가 이미 지우려 한 ref. 조회 실패는
        terminate_failed 이벤트로 남기고 종단을 막지 않는다(_fail_closed 의 terminate 실패와 같은 원칙)."""
        fn = getattr(self._exec, "unrecorded_refs", None)
        if fn is None:
            return
        jid = job["job_id"]
        try:
            current = self._repos.data_jobs.get_job(jid)
            recorded = [r for r in ((current if current is not None else job).get("phase_refs") or {}).values() if r]
            refs = [r for r in (fn(jid, recorded) or []) if r not in skip]
        except Exception as exc:  # noqa: BLE001 -- 보강 회수가 종단을 막으면 잡이 낀다
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="terminate_failed",
                message=f"unrecorded sweep: {type(exc).__name__}: {exc}"[:500],
                payload={"job_id": jid}, request_id=job.get("request_id"))
            return
        if not refs:
            return
        reclaimed, failed = self._terminate_strays(job, refs)
        self._report_reclaimed(job, reclaimed, failed)

    def _report_reclaimed(self, job, reclaimed, failed, *, phase=None, cause=None) -> None:
        """ref 기록 없이 남은 이 잡의 객체를 지운 결과(unrecorded_reclaimed). 못 지운 것이 있으면 error 로 「추적 밖에서 돌 수 있음」
        -- 조용히 두지 않는다. cause = 왜 지웠는지(_submit_phase 의 미결 사유), phase = 그 제출 단계."""
        payload = {"job_id": job["job_id"], "reclaimed": reclaimed, "reclaim_failed": failed}
        if phase is not None:
            payload["phase"] = phase
        self._repos.observability.record_event(
            component="stepper", severity="error" if failed else "warning", event_type="unrecorded_reclaimed",
            message=(f"ref 기록 없이 남은 이 잡의 객체 회수: {', '.join(reclaimed) or '-'}"
                     + (f" -- 회수 실패, {_UNTRACKED}: {', '.join(failed)}" if failed else "")
                     + (f" -- {cause}" if cause else ""))[:500],
            payload=payload, request_id=job.get("request_id"))

    def _note_adopted(self, job, phase, ref, names):
        """앞 틱이 만들고 ref 를 남기지 못한 객체를 채택했다는 기록(2026-11-03 B3). payload 에 job_id·phase 가 있어 포탈이 그 단계
        행의 주석으로 보여준다(stageModel.annotationsFor). 잡은 정상 진행이라 severity 는 info -- 끊김 자체(DB·컨트롤러)는 그
        쪽 경보의 몫이다. 기록 실패는 진행을 막지 않는다(_record_submit_failure 와 같은 원칙)."""
        try:
            self._repos.observability.record_event(
                component="stepper", severity="info", event_type="submit_adopted",
                message=f"이전 제출이 만들고 기록하지 못한 객체를 이어 받아 계속 진행 -- {', '.join(names)}"[:500],
                payload={"job_id": job["job_id"], "phase": phase, "ref": ref, "adopted": list(names)},
                request_id=job.get("request_id"))
        except Exception as exc:  # noqa: BLE001 -- 진단 기록이 전이를 막으면 잡이 낀다
            logger.warning("submit_adopted record failed job=%s: %s", job["job_id"], exc)

    def _reclaim_deleted(self, job, ref):
        """행이 사라진 잡에 방금 제출한 ref 를 회수한다. 이벤트는 request_id=NULL 로 남긴다 -- 지워진 id 로 쓰면
        어디서도 안 보이는 고아가 된다(job·request id 는 payload 에). terminate 실패도 같은 이벤트에 싣고 severity 를
        error 로 올린다: 요청 없는 잡이 클러스터에서 돌고 있을 수 있다(조용히 두지 않는다)."""
        error = None
        try:
            self._exec.terminate(ref)
        except ExecutionError as exc:
            error = exc.reason_code
        self._repos.observability.record_event(
            component="stepper", severity="warning" if error is None else "error",
            event_type="submitted_for_deleted_job",
            message=(f"job {job['job_id']} deleted after claim -- reclaimed {ref}" if error is None
                     else f"job {job['job_id']} deleted after claim -- terminate {ref} failed: {error}")[:500],
            payload={"job_id": job["job_id"], "request_id": job.get("request_id"), "ref": ref,
                     "terminate_error": error},
            request_id=None)

    def _reclaim_if_terminal(self, job, ref):
        """제출 직후 잡이 이미 종단이면(= claim과 제출 사이에 취소가 들어왔다) 방금 만든
        Pod/vcjob을 즉시 회수하고 현재 상태를 돌려준다. None이면 계속 진행해도 된다.

        claim_steppable의 스냅샷에는 잠금이 없다 — 커넥션이 autocommit이라
        FOR UPDATE SKIP LOCKED가 곧바로 풀린다. 그 창에서 취소된 잡도 _step_one이
        그대로 제출해 버리고, 뒤따르는 set_job_state는 종단 가드가 삼키므로 클러스터에만
        고아가 남는다. cancel_job은 종단 잡에 409, terminate_job은 종단 잡에 no-op이라
        여기서 한 번 더 읽는다(이 삭제가 실패하면 job_reclaim 이 다시 지운다).

        행이 아예 없으면(ref 기록(record_phase_ref) 뒤에 요청이 지워졌다 -- 삭제 게이트의 조용한 창이 방금 updated_at 이 찍힌
        잡을 거르므로 좁은 창이다) 스냅숏 상태로 폴백하지 않고 같은 회수 후 "gone" 이다(예전 폴백은 스냅숏의 비종단을
        읽어 계속 진행했다)."""
        current = self._repos.data_jobs.get_job(job["job_id"])
        if current is None:
            self._reclaim_deleted(job, ref)
            return "gone"
        state = current["state"]
        if DataJobState(state) not in TERMINAL_DATA_JOB_STATES:
            return None
        try:
            self._exec.terminate(ref)
        except ExecutionError as exc:
            # best-effort -- 잡은 이미 종단이라 더 기록할 상태가 없다. 그래도 고아
            # 리소스가 남았을 수 있으니 진단 채널에는 남긴다.
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="terminate_failed",
                message=exc.reason_code, payload={"ref": ref},
                request_id=job.get("request_id"))
        return state

    # FAILED 로 갈리는 상태: 실행 자원이 이미 붙었다(execution vcjob 제출 이후).
    # 그 전 단계는 REJECTED -- preflight_submit_failed→REJECTED /
    # execution_submit_failed→FAILED 의 기존 대칭을 그대로 따른다(설계 §2.1).
    _EXEC_STATES = (DataJobState.EXECUTING.value, DataJobState.RUNNING.value)

    def _fail_closed(self, job, *, reason_code):
        """신뢰 경계가 깨진 잡(미지 tool·스텝 시점 스토리지 결측)의 종단 처리.

        종단을 적은 뒤(다른 stepper 가 이미 옮긴 잡이면 적히지 않고, 그러면 지우지도 않는다 -- _finalize) 살아 있을 수 있는
        phase_refs 는 _reclaim_if_terminal 관례대로 best-effort terminate 하고, 실패는 terminate_failed 이벤트로 남긴다 --
        고아 리소스를 조용히 두지 않는다(설계 §4)(그 뒤는 job_reclaim). 이미 끝난 파드의 terminate 는 무해하다. 앞 틱이 만들고 ref 기록이 끊긴 객체(B3 창 --
        이번 틱이 그것을 채택하기 전, 제출 전에 여기로 왔다)는 phase_refs 에 없으므로 _finalize 가 라벨로 찾아 함께 회수한다
        (_reclaim_unrecorded, 2026-11-03 리뷰)."""
        target = (DataJobState.FAILED if job["state"] in self._EXEC_STATES
                  else DataJobState.REJECTED)
        if not self._finalize(job, target, reason_code=reason_code):
            return
        for ref in (job["phase_refs"] or {}).values():
            try:
                self._exec.terminate(ref)
            except ExecutionError as exc:
                self._repos.observability.record_event(
                    component="stepper", severity="warning",
                    event_type="terminate_failed", message=exc.reason_code,
                    payload={"ref": ref}, request_id=job.get("request_id"))
        return target.value

    def _step_one(self, job) -> str:
        # 슬라이스 24 §2.1 층1: tool 의 유일한 정상 원천은 placement 의 리터럴
        # 4종이고 create_job 은 무검증 INSERT 다(§1-1) -- DB 가 신뢰 경계다.
        # 미지 tool 이 층2 이전의 fall-through 를 타면 drm 꼴 argv(파괴적)로
        # 실행되므로 제출 전에 종단시킨다. 이 가드로 _build_spec 의 "미지 tool ->
        # 타임아웃 없음" 관용 분기는 도달 불능이 되어 제거했다 -- 그 주석이
        # 걱정한 "매 틱 예외로 영구히 낀 잡"은 종단이라 애초에 생기지 않는다.
        if job["tool"] not in TOOL_TO_POLICY:
            return self._fail_closed(job, reason_code="unknown_tool")
        try:
            return self._dispatch(job)
        except StorageMissingAtStep as exc:
            # 종단 전이의 reason_code 만으론 "어느 스토리지가 없었는지"가 남지
            # 않는다 -- 이벤트로 보강한다(설계 §2.4). run_once 의 step_error
            # (매 틱 재시도 루프)와 달리 여기는 종단이라 한 번만 남는다.
            self._repos.observability.record_event(
                component="stepper", severity="error",
                event_type="storage_missing_at_step",
                message=f"storage={exc.storage_name} job={job['job_id']}",
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="storage_missing_at_step")
        except IdentityMissingAtStep as exc:
            # 같은 신뢰 경계 위반(변조 행)의 신원 판 -- 어댑터의 0/root 기본값이
            # 도달 불능이 되도록 제출 전에 종단시킨다.
            self._repos.observability.record_event(
                component="stepper", severity="error",
                event_type="identity_missing_at_step",
                message=f"{exc.problem} job={job['job_id']}",
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="identity_missing_at_step")
        except ChownMismatchAtStep as exc:
            # 잡 행의 chown·chmod 만 바뀐 행(DB 직접 변조) -- 요청 행이 판정받은 값과 다르면 실행하지 않는다.
            self._repos.observability.record_event(
                component="stepper", severity="error", event_type="chown_mismatch_at_step",
                message=f"{exc.key} job={job['job_id']}", request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="chown_not_allowed")
        except ChownNameAtStep as exc:
            # 규칙(숫자 uid:gid 만) 전에 만들어진 잡 -- root 로 이름이 uid 0 으로 풀리기 전에 끊는다.
            self._repos.observability.record_event(
                component="stepper", severity="error", event_type="chown_name_at_step",
                message=f"{exc.problem} job={job['job_id']}",
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="chown_name_not_supported")
        except NodeBlockedAtStep as exc:
            # 계획 뒤 막힌 노드(관리자 배치 제외·cordon) -- 어느 노드가 왜 막혔는지는 이벤트로 남긴다(종단 사유
            # 코드만으론 노드가 안 보인다). 배치 항목도 이 종단을 그대로 받는다(사용자 결정 2026-10-02: 종료).
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="node_excluded_at_step",
                message=f"{exc} job={job['job_id']}", payload={"blocked": exc.blocked},
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="node_excluded_at_step")
        except NodeCpuInsufficientAtStep as exc:
            # 배정 노드가 워커 1개도 못 담거나(제출 직전, 상한 < 1), 제출된 vcjob 이 PENDING 인데 상한이 노드당 프로세스보다
            # 작다(_raise_if_cpu_short) -- 어느 노드의 상한이 얼마였는지는 이벤트로 남긴다.
            payload = {"job_id": job["job_id"], "node_cpu_caps": exc.caps}
            if exc.phase is not None:
                payload.update(phase=exc.phase, submitted_procs_per_node=exc.submitted)
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="node_cpu_insufficient_at_step",
                message=f"{exc} job={job['job_id']}", payload=payload,
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="node_cpu_insufficient_at_step")
        except PrivilegeNotRequestedAtStep:
            # 규칙 변경 전에 얼린 root 신원·변조 행 -- root 로 한 번이라도 제출되기 전에
            # 끊는다(재계획은 하지 않는다: 요청자가 의도를 다시 정해 새로 내야 한다).
            self._repos.observability.record_event(
                component="stepper", severity="error",
                event_type="privilege_not_requested",
                message=f"privileged identity without run_as_root/batch job={job['job_id']}",
                request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="privilege_not_requested")

    def _dispatch(self, job) -> str:
        state = job["state"]
        if state == DataJobState.PENDING.value:
            return self._submit_preflight(job)
        if state == DataJobState.PREFLIGHT.value:
            return self._poll_preflight(job)
        if state == DataJobState.RUNNING.value:
            return self._poll_execution(job)
        if state == DataJobState.PREVIEW_RUNNING.value:
            return self._poll_preview(job)
        if state == DataJobState.EXECUTING.value:
            return self._poll_or_submit_execution(job)
        return state

    def _submit_preflight(self, job):
        if self._stop_for_batch(job):
            return "Cancelled"
        try:
            ref = self._submit_phase(job, "preflight", dryrun=False)
        except ExecutionError as exc:
            return self._fail_submit(job, "preflight", exc, DataJobState.REJECTED, "preflight_submit_failed")
        stop = self._record_ref(job, "preflight", ref)
        if stop is not None:
            return stop
        reclaimed = self._reclaim_if_terminal(job, ref)
        if reclaimed is not None:
            return reclaimed
        return self._advance(job, DataJobState.PREFLIGHT)

    def _gate(self, job, gate, phase) -> "str | None":
        """실행 관문: phase 를 내도 되면 None, 아니면 이번 틱의 결과. 지나면 기다린 시간을 적는다(data_jobs.leave_gate)."""
        if self._overlap_hold(job, gate, phase):
            return "held"
        stop = self._leftover_hold(job, phase)
        if stop is None:
            self._repos.data_jobs.leave_gate(job)
        return stop

    def _overlap_hold(self, job, gate, phase) -> bool:
        """실행 관문(2026-10-27, BACKLOG 「rm 경로의 다른 요청·배치와의 겹침 판정」의 둘째 층): 실행 측 단계(phase =
        exec_preflight·execution)를 내기 직전, 경로가 겹치는(domain.path_conflict -- 한쪽이 rm) 다른 잡이 실행 중이거나 앞서
        있으면 이번 틱엔 내지 않는다(True). 실패시키지 않는다 -- 상대가 끝나면 다음 틱에 이어진다. 위험한 순간은 확인 뒤 실행
        직전이라 planner 1회 판정(1b path_conflict)만으로는 부족하다: 이 기능 전에 계획된 행, DB 직접 쓰기, planner 경합이
        여기서 걸린다. 누가 기다리는지는 모듈의 overlap_level·overlap_blocks(교착 없는 순서).

        보류하면 worker_pool.overlap_hold 에 상대(요청 id·단계)를 남겨 상대가 바뀔 때만 이벤트(path_overlap_hold, 상대 요청 id)를
        한 번 쓰고, 풀리면 표식을 지우고 path_overlap_released 를 쓴다. 보류하는 틱마다 updated_at 을 지금으로 민다
        (data_jobs.touch_held docstring -- 보류 잡이 클레임 앞자리를 차지해 상대가 폴링되지 못하는 교착 방지; 2026-12-07 부터
        포화 틱에서는 run_once 순환이 이미 뒤로 보냈고, 이 touch 는 비포화 틱의 처리 순서이자 결정 지점 표기다). worker_pool 이
        dict 가 아닌 행(변조)은 보지 않는다 -- 곧 _build_spec 이 identity_missing_at_step 으로 끊는다(보류가 그 거부를 미루지
        않게)."""
        wp = job["worker_pool"]
        if not isinstance(wp, dict):
            return False
        mine = _job_sides(job)
        if not mine:
            return False
        destructive = _job_destructive(job)
        rows = self._repos.requests.overlap_gate_jobs()
        own = next((r for r in rows if r["job_id"] == job["job_id"]), None)
        if own is not None:
            my_key = _order_key(own["commit_order"], job["request_id"])
        else:
            req = self._repos.requests.get(job["request_id"])
            if req is None:
                return False         # 요청이 지워졌다 -- 제출 경로가 멈춘다(실행은 begin_exec_submit, 재점검은 _record_ref 의 "gone")
            my_key = _order_key(req["commit_order"], job["request_id"])
        blocker = None
        for row in sorted(rows, key=lambda r: _order_key(r["commit_order"], r["request_id"])):
            if row["request_id"] == job["request_id"]:
                continue
            hit = path_conflict(destructive, mine, _job_destructive(row), _job_sides(row))
            if hit is None:
                continue
            earlier = _order_key(row["commit_order"], row["request_id"]) < my_key
            if overlap_blocks(gate, overlap_level(row), earlier):
                blocker = (row, hit)
                break
        held = wp.get("overlap_hold")
        if blocker is None:
            if held is not None:
                new_wp = {k: v for k, v in wp.items() if k != "overlap_hold"}
                if self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"]):
                    job["worker_pool"] = new_wp
                self._repos.observability.record_event(
                    component="stepper", severity="info", event_type="path_overlap_released",
                    message=f"경로가 겹치던 작업이 끝나 이어서 진행합니다({phase} 제출)",
                    payload={"job_id": job["job_id"], "phase": phase,
                             "conflict_request_id": held.get("request_id") if isinstance(held, dict) else None},
                    request_id=job.get("request_id"))
            return False
        row, (mine_side, theirs_side) = blocker
        marker = {"request_id": row["request_id"], "phase": phase}
        if held != marker:
            new_wp = {**wp, "overlap_hold": marker}
            if self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"]):
                job["worker_pool"] = new_wp
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="path_overlap_hold",
                message=(f"실행 보류 — 다른 작업(요청 {str(row['request_id'])[:8]})과 경로가 겹칩니다. 그 작업이 끝나면 "
                         f"자동으로 이어집니다({phase} 제출 전, {mine_side[1]}:{mine_side[2] or '/'} ↔ "
                         f"{row['operation']} {theirs_side[0]})"),
                payload={"job_id": job["job_id"], "phase": phase, "conflict_request_id": row["request_id"],
                         "conflict_job_id": row["job_id"], "conflict_operation": row["operation"],
                         "conflict_side": theirs_side[0], "conflict_level": overlap_level(row),
                         "side": mine_side[0], "storage": mine_side[1], "path": mine_side[2]},
                request_id=job.get("request_id"))
        # 비포화 틱의 순서 장치이자 결정 지점 표기 -- 포화 틱에서는 run_once 순환이 이미 뒤로 보냈다(같은 초 재기록, 무해).
        self._repos.data_jobs.touch_held(job["job_id"], expected_state=job["state"], at_gate=True)
        return True

    def _leftover_rows(self, job) -> dict:
        """job 과 함께 돌면 안 되는, 끝난 것으로 적힌 작업들 {job_id: 행}(먼저 끝난 것부터)."""
        since = iso_plus(utc_now_iso(), -LEFTOVER_WINDOW_SECONDS)
        return {r["job_id"]: r for r in self._repos.data_jobs.ended_overlapping(_job_sides(job), since=since)
                if _leftover_conflict(job, r)}

    def _leftovers(self, rows) -> "dict | None":
        """rows 가운데 실행이 클러스터에 남아 있는 것 {job_id: 그 객체} -- 지금은 없지만 뒤늦게 뜰 수 있는 것(submit_unsettled)은 None 을 값으로 든다.
        None = 모름(조회 실패 -- 이 틱엔 다시 묻지 않는다: 호출 하나가 약 40초일 수 있다).

        조회는 이번 틱에 집힌 잡들이 나눠 쓴다: 묻는 잡이, 관문에 올 수 있는 잡 전부의 상대를 함께 묻는다(기다리던 잡은 그 상대만, 그것이 사라졌으면
        다른 후보까지 -- 그래서 한 틱에 많아야 두 번, 그 사이에 끝난 상대가 있으면 그 몫만 더). 잡마다 따로 물으면 느린 apiserver 앞에서 한 틱이
        컴포넌트 리스(30초)를 넘기고, 그렇다고 시간으로 끊으면 뒤의 잡이 굶는다. 끝난 잡은 실행을 내지 못하니(begin_exec_submit) 「없음」은 틱 안에서
        다시 써도 된다. 뒤늦게 뜰 수 있는가는 **물을 때** 정해 함께 둔다(행 → 시각 → 클러스터 순으로 읽는다): 나중에 정하면 느린 틱이 창 안에서 본 「없음」을
        창 밖에서 쓰고, 그 사이 답을 받아 표시를 지운 다른 컨트롤러의 vcjob 을 놓친다."""
        ask = {j: r for j, r in rows.items() if j not in self._leftover_seen}
        if ask and self._leftover_error is None:
            for other in self._claimed:
                refs = other["phase_refs"] or {}
                if not isinstance(refs, dict) or not isinstance(other["worker_pool"], dict) or "execution" in refs:
                    continue                     # 깨진 행은 제 차례에 스스로 드러난다
                if other["state"] == DataJobState.EXECUTING.value or other["state"] == DataJobState.PREFLIGHT.value and other["operation"] == "scan":
                    held, _ = _leftover_marker(other["worker_pool"])
                    gone = held is None or self._leftover_seen.get(held["job_id"], (held,))[0] is None
                    theirs = self._leftover_rows(other) if gone else {held["job_id"]: held}
                    ask.update({j: r for j, r in theirs.items() if j not in self._leftover_seen})
            asked = utc_now_iso()
            try:
                found = self._exec.unfinished_executions({j: r["operation"] for j, r in ask.items()})
                self._leftover_seen.update({j: (found.get(j), submit_unsettled(r.get("exec_unsettled_at"), asked)) for j, r in ask.items()})
            except Exception as exc:  # noqa: BLE001 -- 모름 = 기다린다
                self._leftover_error = _why(exc)
                logger.warning("leftover lookup failed: %s", self._leftover_error)
        if any(j not in self._leftover_seen for j in rows):
            return None
        seen = {j: self._leftover_seen[j] for j in rows}
        return {j: obj for j, (obj, late) in seen.items() if obj is not None or late}

    def _leftover_hold(self, job, phase) -> "str | None":
        """실행 관문의 둘째 물음(2026-12-25, _overlap_hold 다음): 이미 **끝난 것으로 적힌** 작업(취소·실패 등)의 실행이 클러스터에 아직 남아 있고
        함께 돌면 안 되면(_leftover_conflict) 이번 틱엔 phase 를 내지 않는다. 종단은 삭제를 기다리지 않으므로(삭제 실패·종료 유예·죽은 노드) 취소한
        배치를 바로 다시 돌리면 옛 sync 와 새 sync 가 한 목적지에 함께 썼다. 옛 작업의 기록이 지워졌어도 같다(ended_overlapping). 남은 것을 지우는
        것은 job_reclaim, 지운 요청이면 request_purger 다 -- 여기는 기다리기만 하고, 그 정리를 줄의 맨 앞으로 옮긴다(expedite).
        점검·미리보기는 쓰지 않으므로 막지 않는다. None = 막지 않는다, 그 밖 = 이번 틱의 결과.

        - 남아 있음, 또는 답 없이 끊긴 create 가 뒤늦게 반영될 수 있음(submit_unsettled -- 많아야 SUBMIT_SETTLE_SECONDS): 기다린다.
          표식(worker_pool.leftover_hold -- 상대, 마지막으로 본 시각 seen, 확인한 시간의 합 waited)을 남기고 상대가 바뀔 때만 이벤트를 쓴다.
          표식의 잡은 후보에서 빠져도(7일 창이 지났거나 요청이 지워졌다) 클러스터에서 사라질 때까지 본다. waited 가 LEFTOVER_HOLD_SECONDS 에
          닿으면 시작하지 않고 끝낸다(previous_work_still_running) -- 어떤 경우에도 옛 작업과 함께 시작하지 않는다.
        - 모름(조회 실패): 기다리되 끝내지 않는다."""
        if not isinstance(job["worker_pool"], dict):
            return None                          # 변조 행 -- 곧 _build_spec 이 끊는다(_overlap_hold 와 같다)
        now = utc_now_iso()
        held, gap = _leftover_marker(job["worker_pool"], now)
        rows = {} if held is None else {held["job_id"]: held}
        left = self._leftovers(rows)
        same = bool(left)
        if left == {}:                           # 기다리던 것이 없다(또는 사라졌다) -- 다른 것이 있나
            rows = self._leftover_rows(job)
            left = self._leftovers(rows)
        if left is None:
            _event(self._repos, job.get("request_id"), component="stepper", severity="warning", event_type="previous_work_unknown",
                   message=(f"실행 보류 — 앞서 끝난 작업이 클러스터에 남아 있는지 확인하지 못했습니다. 확인되면 자동으로 이어집니다"
                            f"({phase} 제출 전): {self._leftover_error}"),
                   payload={"job_id": job["job_id"], "phase": phase}, now=now)
            self._repos.data_jobs.touch_held(job["job_id"], expected_state=job["state"], at_gate=True)
            return "held"
        if not left:
            if held is not None:
                self._set_leftover_marker(job, None)
                self._repos.observability.record_event(
                    component="stepper", severity="info", event_type="previous_work_released",
                    message=f"앞서 끝난 작업(요청 {held['request_id'][:8]})의 실행이 클러스터에 없어 이어서 진행합니다({phase} 제출)",
                    payload={"job_id": job["job_id"], "phase": phase, "previous_request_id": held["request_id"],
                             "previous_job_id": held["job_id"]}, request_id=job.get("request_id"))
            return None
        prev = next(j for j in rows if j in left)
        rid, what = str(rows[prev]["request_id"]), left[prev]
        waited = held["waited"] + min(gap, LEFTOVER_GAP_SECONDS) if same else 0
        payload = {"job_id": job["job_id"], "phase": phase, "previous_request_id": rid, "previous_job_id": prev, "object": what}
        if waited >= LEFTOVER_HOLD_SECONDS:
            purge = self._repos.request_purges.get(rid)
            why = "그 요청에 terminate_failed 이벤트가 있으면"
            if purge is not None and purge["kind"] is None:      # 지운 요청 -- 그 화면이 없으니 정리 루프의 사유를 여기 적는다
                payload["purge_error"] = purge["last_error"]
                why = f"지운 요청이라 정리 루프가 지우는 중입니다(지연 사유 {purge['last_error'] or '없음'}). 사유가 purge_k8s_failed 이면"
            self._repos.observability.record_event(
                component="stepper", severity="error", event_type="previous_work_still_running",
                message=(f"앞선 작업(요청 {rid[:8]})의 실행이 {LEFTOVER_HOLD_SECONDS // 60}분이 지나도 클러스터에서 사라지지 않아 시작하지 않고 "
                         f"끝냅니다: {what}. {why} 삭제가 거절되는 것이니 그 까닭을 먼저 풀고, 파드가 "
                         f"Terminating 에 갇혀 있으면 그 노드의 마운트를 복구하거나 노드를 재부팅한 뒤 다시 신청하세요. 파드 강제 삭제는 노드가 "
                         f"꺼진 것을 확인한 뒤에만 합니다 — 켜져 있으면 지운 뒤에도 계속 쓸 수 있습니다"),
                payload=payload, request_id=job.get("request_id"))
            return self._fail_closed(job, reason_code="previous_work_still_running") or "overlap"
        self._repos.request_purges.expedite(rid)
        # 상대의 기록이 지워져도 같은 판정을 하게 제출 시각도 싣는다. late = 아직 뜨지 않았다(뜨면 이벤트를 다시 쓴다).
        self._set_leftover_marker(job, {"request_id": rid, "job_id": prev, "operation": rows[prev]["operation"], "seen": now, "waited": waited,
                                        "exec_unsettled_at": rows[prev].get("exec_unsettled_at"), "late": what is None})
        if not same or held.get("late") and what is not None:
            purge = self._repos.request_purges.get(rid)          # 표식에는 지웠는지가 없고, 기다리는 동안 지워지기도 한다
            deleted = "지운 " if purge is not None and purge["kind"] is None else ""
            state = (f"그 실행의 제출이 응답 없이 끊겨 지금은 클러스터에 없어도 뒤늦게 나타날 수 있습니다. {SUBMIT_SETTLE_SECONDS // 60}분 안에 "
                     f"나타나지 않으면 자동으로 이어집니다({phase} 제출 전)" if what is None else
                     f"그 실행이 클러스터에 아직 남아 있습니다: {what}. 사라지면 자동으로 이어집니다({phase} 제출 전). "
                     f"{LEFTOVER_HOLD_SECONDS // 60}분 안에 사라지지 않으면 시작하지 않고 끝냅니다")
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="previous_work_hold",
                message=f"실행 보류 — 경로가 겹치는 앞선 작업({deleted}요청 {rid[:8]})은 끝났지만 {state}",
                payload=payload, request_id=job.get("request_id"))
        self._repos.data_jobs.touch_held(job["job_id"], expected_state=job["state"], at_gate=True)
        return "held"

    def _set_leftover_marker(self, job, marker) -> None:
        wp = {k: v for k, v in job["worker_pool"].items() if k != "leftover_hold"}
        if marker is not None:
            wp["leftover_hold"] = marker
        if self._repos.data_jobs.set_worker_pool(job["job_id"], wp, expected_state=job["state"]):
            job["worker_pool"] = wp

    def _raise_if_blocked(self, job):
        """제출됐지만 아직 스케줄되지 않은(PENDING) 단계의 노드 재검사(2026-10-02 적대적 리뷰). 제출 직전 검사만으로는
        Volcano 큐·gang 대기 중에 막힌 노드를 못 본다 -- cordon 이면 gang 이 안 서서 영원히 멈추고, 배치 제외만이면
        큐가 풀리는 순간 그 노드에 앉는다. 도구가 아직 시작 전이라 종단해도 잃을 작업이 없다(RUNNING 은 건드리지
        않는다 -- 노드에서 이미 도는 잡은 그대로)."""
        wp = job["worker_pool"] if isinstance(job["worker_pool"], dict) else {}
        blocked = blocked_nodes(self._repos, wp.get("candidates"))
        if blocked:
            raise NodeBlockedAtStep(blocked)

    def _dest_pv(self, job):
        """sync 잡 요청 payload 의 destination_pv 블록 값 그대로(없으면 None -- 모양은 호출자가 본다)."""
        req = self._repos.requests.get(job["request_id"]) or {}
        payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
        return payload.get("destination_pv")

    def _dest_owner(self, job) -> dict:
        """sync 잡 요청 payload 의 직접 경로 목적지 결과 소유 블록(dest_owner -- k8s_access.direct_dest_owner 가 얼린 값). dict 가
        아니면(옛 행·변조) {} -- 규칙 없음으로 읽는다(모양이 틀린 블록은 planner·컨펌이 pv_owner_not_applicable 로 이미 끊었다)."""
        req = self._repos.requests.get(job["request_id"]) or {}
        payload = req.get("payload") if isinstance(req.get("payload"), dict) else {}
        block = payload.get("dest_owner")
        return block if isinstance(block, dict) else {}

    @staticmethod
    def _owner_rule(block) -> tuple:
        """destination_pv 블록 → (결과 소유 규칙, 기록된 소유자). 규칙 = 블록의 owner_rule("storage" | "pv_root" -- 제출이 PV
        목적지 sync 마다 싣는다, routes_requests.submit). 블록이 dict 가 아니거나 규칙이 문자열이 아니면(규칙 이전 옛 행·변조)
        None -- 측정 갈래다(옛 행은 종전 동작을 유지한다; 모양이 틀린 규칙은 planner·컨펌이 pv_owner_not_applicable 로 이미
        끊었다). 기록된 소유자 = 블록 owner(규칙 "storage" 일 때 목적지 스토리지 기본 소유자). _build_spec·_pv_owner_required
        가 이 함수 하나로 읽는다 -- 둘이 갈라지면 재지 않은 잡이 마커를 기다리거나 잰 값을 버린다."""
        if not isinstance(block, dict):
            return None, None
        rule = block.get("owner_rule")
        return (rule if isinstance(rule, str) else None), block.get("owner")

    def _pv_owner_required(self, job) -> bool:
        """결과 소유를 **잰** 목적지 PV 루트 소유자로 맞추는 잡인가 -- execution_manifests.pv_owner_measured 와 같은 판정을 잡
        행·요청 payload 로 한다(sync ∧ root ∧ 명시 chown 없음 ∧ 요청에 destination_pv 블록 -- _pv_containment 가 contain 의
        destination 을 싣는 조건과 같다 -- ∧ 규칙이 "storage" 아님). 기본 규칙 "storage" 는 값이 요청에 기록돼 있어 재지 않는다
        (preflight 에 마커가 없으니 여기서 기다리면 pv_owner_unknown 으로 끝난다 -- 두 술어는 짝이다). 그 밖의 잡은 요청 행을
        읽지 않는다."""
        if job["operation"] != "sync" or job["tool"] not in ("dsync", "nsync"):
            return False
        wp = job["worker_pool"] if isinstance(job["worker_pool"], dict) else {}
        ident = wp.get("identity") if isinstance(wp.get("identity"), dict) else {}
        if not ident.get("privileged"):
            return False
        if "chown" in (job["options"] if isinstance(job["options"], dict) else {}):
            return False
        block = self._dest_pv(job)
        return block is not None and self._owner_rule(block)[0] != "storage"

    def _record_pv_owner(self, job, phase, ref):
        """결과 소유를 PV 루트 소유자로 고른 PV 목적지 root sync(운영자 옵션 "pv_root"·규칙 이전 옛 행 -- _pv_owner_required)의
        결과 소유자를 preflight 파드 로그에서 읽어 잡에 남긴다(worker_pool.dest_pv_owner -- 미리보기·실행의 --chown, _build_spec
        → JobSpec.result_owner). 기본 규칙 "storage"(목적지 스토리지 기본 소유자)는 재지 않는다. None = 계속, 문자열 = 종단(그
        상태 이름).

        - 마커가 없거나 틀리면 pv_owner_unknown 으로 거부한다 -- 「모름」을 소스 소유 보존으로 접지 않는다(배포 순간
          Preflight 이던 옛 파드도 여기서 끝난다 -- 다시 제출하면 된다).
        - exec_preflight 는 다시 잰다: 미리보기 때와 다르면 pv_owner_changed 로 거부한다(확인 창에 보인 소유자와 실행이 갈라지지
          않게 -- pv_moved 와 같은 원칙). 저장값이 없으면(배포 전에 미리보기까지 간 잡) 그 값을 채택한다 -- 진행 중인 잡을
          끊지 않는다.
        - 남는 창은 exec_preflight 와 실행 사이(Volcano 대기)뿐이다."""
        if not self._pv_owner_required(job):
            return None
        try:
            raw = self._exec.read_log(ref)
        except Exception as exc:     # 로그를 못 읽음 -- 아래에서 재시도
            logger.warning("pv owner log read failed job=%s: %s", job["job_id"], exc)
            raw = None
        owner = parse_pv_owner(raw)
        wp = job["worker_pool"] if isinstance(job["worker_pool"], dict) else {}
        stored = wp.get("dest_pv_owner")
        if owner is None and (raw is None or any(entry[1] is None for entry in raw)):
            # 로그를 못 읽었다(apiserver 순간 오류·노드 NotReady -- read_log 는 파드별 실패를 log None 으로 접는다) -- 성공한
            # preflight 파드는 잡이 종단될 때까지 남으므로 다음 틱에 다시 읽는다. 상한을 넘기면 모름으로 거부한다.
            misses = wp.get("dest_pv_owner_read_misses")
            misses = (misses if isinstance(misses, int) and not isinstance(misses, bool) else 0) + 1
            if misses < PV_OWNER_READ_ATTEMPTS:
                new_wp = {**wp, "dest_pv_owner_read_misses": misses}
                if not self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"]):
                    return "gone"
                job["worker_pool"] = new_wp
                return job["state"]
        if owner is None:
            self._archive_diag(job, phase, ref)
            self._finalize(job, DataJobState.REJECTED, reason_code="pv_owner_unknown", polled=True)
            return "Rejected"
        if phase == "exec_preflight" and valid_owner(stored) and stored != owner:
            self._repos.observability.record_event(
                component="stepper", severity="warning", event_type="pv_owner_changed",
                message=f"목적지 PV 루트 소유자가 미리보기 뒤 바뀜 {stored} -> {owner}",
                payload={"job_id": job["job_id"], "before": stored, "after": owner},
                request_id=job.get("request_id"))
            self._finalize(job, DataJobState.REJECTED, reason_code="pv_owner_changed", polled=True)
            return "Rejected"
        if stored != owner:
            new_wp = {**wp, "dest_pv_owner": owner}
            if not self._repos.data_jobs.set_worker_pool(job["job_id"], new_wp, expected_state=job["state"]):
                return "gone"
            job["worker_pool"] = new_wp
            self._repos.observability.record_event(
                component="stepper", severity="info", event_type="pv_owner_measured",
                message=f"결과 소유자 = 목적지 PV 루트 소유자 {owner}",
                payload={"job_id": job["job_id"], "phase": phase, "owner": owner},
                request_id=job.get("request_id"))
        return None

    def _poll_preflight(self, job):
        jid = job["job_id"]
        ref = (job["phase_refs"] or {}).get("preflight")
        status = self._exec.poll(ref)
        if status == ExecStatus.PENDING:
            self._raise_if_blocked(job)
        if status in (ExecStatus.PENDING, ExecStatus.RUNNING):
            return "Preflight"
        if status == ExecStatus.SUCCEEDED:
            if self._stop_for_batch(job):
                return "Cancelled"
            # scan: 바로 execution. (sync/rm preview는 Task 7)
            if job["operation"] == "scan":
                # 실행 관문(_overlap_hold) -- 겹치는 rm 이 돌거나 앞서 있으면 Preflight 에 머문다(preflight 파드는 성공 상태로
                # 남아 다음 틱도 SUCCEEDED 로 읽힌다).
                if (stop := self._gate(job, GATE_START, "execution")) is not None:
                    return stop
                return self._submit_execution(job, DataJobState.RUNNING)
            stop = self._record_pv_owner(job, "preflight", ref)
            if stop is not None:
                return stop
            # 미리보기 생략 배치의 자식이면 원자 승인으로 Executing 에 바로 간다(_skip_preview -- None = 생략 안 함, 미리보기로).
            granted = self._skip_preview(job)
            if granted is not None:
                return granted
            return self._submit_preview(job)
        if status == ExecStatus.TIMED_OUT:
            # 점검 파드가 고정 시한(PREFLIGHT_DEADLINE_SECONDS)을 넘겼다(2026-11-04 결함 #5) -- 점검이 끝나지 않았으니 마커 사유도
            # 없다. preflight_failed(「로그에서 사유를 보라」)로 접지 않고 시간 초과로 끝낸다. 박제는 미리보기 시간 초과와 같이 diag=.
            self._finalize(job, DataJobState.TIMED_OUT, reason_code="preflight_timed_out",
                           diag=("preflight", ref))
            return DataJobState.TIMED_OUT.value
        # diag= 를 넘기지 않는 이유: _preflight_reason 이 이미 박제했다(전이 전).
        reason = self._preflight_reason(job, "preflight", ref,
                                        reason_code="preflight_failed")
        self._finalize(job, DataJobState.REJECTED, reason_code=reason, polled=True)
        return "Rejected"

    def _skip_preview(self, job) -> "str | None":
        """미리보기 생략(2026-12-08 -- skip_preview 모듈)의 결정점: sync·rm 잡의 Preflight 가 성공한 바로 그 지점. 반환 None =
        생략하지 않는다(호출자가 지금처럼 미리보기를 낸다), 문자열 = 그 상태로 끝났거나 진행했다. 결정점이 orchestrator 가 아니라
        여기인 이유: Preflight 성공과 미리보기 제출이 같은 스텝이라 orchestrator 가 끼어들 틈이 없다. Preflight(사전 점검 -- 사용자가
        말한 「사전작업」)는 유지되고, 다음 틱의 Executing 분기가 지금처럼 GATE_START → exec_preflight(재점검) → GATE_EXECUTION →
        실행을 낸다(경로 겹침 순서·overlap_level 표 그대로 -- 확인을 마친 자식과 같은 자리).

        판정은 payload 플래그가 아니라 배치 행으로만 한다(단건에는 절대 적용하지 않는다 -- batch_id 가 없으면 None):
          1) 잡 연산이 생략 집합(domain.skip_previewable)이 아니면 None.
          2) 요청의 batch_id → 배치 행. skip_preview_hold 가 None 이 아니거나(꺼짐·보류) 배치가 Running 이 아니면 None.
          3) 배치 자식의 컨펌 관문 재확인 k8s_access.recheck_request(_confirm_child 와 같은 함수) -- 실패하면 컨펌해도 막혔을 원인이라
             거부로 끝낸다(Rejected(그 사유) + 요청 화해, 이벤트 batch_child_recheck_rejected).
          4) 저장소 원자 승인(DataJobsRepository.enter_execution_skipping_preview -- batches FOR SHARE 아래 한 문장 CAS: 잡 Preflight·
             요청의 유일한 잡·연산과 도구 짝·Materialized 연결·배치 Running·두 칸 같은 사람·계정 자격). 통과하면 "Executing".
          5) 0 행이면 먼저 취소를 다시 본다(_stop_for_batch -- 취소가 승인 트랜잭션과 겹쳐 커밋됐으면 FOR SHARE 가 그 커밋을
             기다린 뒤 0 행이다; 여기서 Cancelled 로 끝내지 않으면 취소 200 직후 미리보기 vcjob 이 생긴다). 아니면 잡을 다시 읽어 아직
             Preflight 면 정보 이벤트 batch_child_skip_preview_fallback 을 남기고 None(미리보기로 -- 물러서는 방향이 늘 안전 쪽이다;
             생략은 「더 빠른 길」이고 막히면 원래 길이 있다), 다른 상태면(겹친 stepper) 그 상태."""
        if not skip_previewable(job.get("operation")):
            return None
        req = self._repos.requests.get(job["request_id"])
        bid = req.get("batch_id") if req is not None else None
        if not isinstance(bid, str) or bid == "":
            return None
        batch = self._repos.batches.get(bid)
        if batch is None or skip_preview_hold(self._repos, self._settings, batch) is not None:
            return None
        if batch["status"] != "Running":
            return None
        try:
            k8s_access.recheck_request(self._repos, req, settings=self._settings)
        except DomainValidationError as exc:
            if self._finalize(job, DataJobState.REJECTED, reason_code=exc.reason_code):
                self._repos.observability.record_event(
                    component="stepper", severity="warning", event_type="batch_child_recheck_rejected",
                    message=f"skip-preview approval: {exc.reason_code} -- {exc}"[:500], request_id=job.get("request_id"))
            return DataJobState.REJECTED.value
        by = batch["skip_preview_by"]
        env_listed = by in frozenset(self._settings.privileged_requesters)
        if self._repos.data_jobs.enter_execution_skipping_preview(
                job["job_id"], request_id=job["request_id"], batch_id=bid, operation=job["operation"], by=by,
                env_listed=env_listed):
            return DataJobState.EXECUTING.value
        if self._stop_for_batch(job):
            return DataJobState.CANCELLED.value
        current = self._repos.data_jobs.get_job(job["job_id"])
        if current is None:
            return "gone"
        if current["state"] != DataJobState.PREFLIGHT.value:
            return current["state"]
        self._repos.observability.record_event(
            component="stepper", severity="info", event_type="batch_child_skip_preview_fallback",
            message=(f"batch {bid}: skip-preview approval did not hold for job {job['job_id']} "
                     f"(consent, state or job rows changed) -- going through the preview")[:500],
            request_id=job.get("request_id"))
        return None

    def _submit_execution(self, job, running_state):
        jid = job["job_id"]
        try:
            ref = self._submit_phase(job, "execution", dryrun=False)
        except _JobMoved:
            current = self._repos.data_jobs.get_job(jid)
            return "gone" if current is None else current["state"]
        except ExecutionError as exc:
            return self._fail_submit(job, "execution", exc, DataJobState.FAILED, "execution_submit_failed")
        stop = self._record_ref(job, "execution", ref)
        if stop is not None:
            return stop
        # 슬라이스 20(설계 §2.2, 플랜 D1): 스케줄 대기의 앵커 = "execution vcjob
        # 제출 직후". 전이 행(Preflight→Running/Executing→Executing)의 at 을 나중에
        # 해석하는 대신 여기서 컬럼에 직접 남긴다 -- 세 모듈 교차 불변식(자기 전이
        # 유일성)에 측정이 얹히지 않고, write-once 는 SQL 술어가 강제한다.
        # preview(_submit_preview)/preflight 제출은 앵커를 남기지 않는다.
        self._repos.data_jobs.mark_exec_submitted(jid)
        reclaimed = self._reclaim_if_terminal(job, ref)
        if reclaimed is not None:
            return reclaimed
        return self._advance(job, running_state)

    def _poll_execution(self, job):
        ref = (job["phase_refs"] or {}).get("execution")
        status = self._exec.poll(ref)
        if status == ExecStatus.RUNNING:
            # 슬라이스 20(설계 §2.3, 플랜 D2): execution vcjob 의 첫 RUNNING 관측
            # -- 스케줄 대기를 write-once 기록한다. execution ref 를 폴링하는
            # 함수는 여기뿐이라(preview 는 _poll_preview, preflight 는
            # _poll_preflight) preview 대기가 섞일 경로가 없다. 이미 기록된 잡은
            # 스냅샷 선독으로 no-op. 기록 실패는 run_once 의 잡 단위 try/except 로
            # 격리되고 다음 틱의 RUNNING 관측이 재시도한다(설계 §4). Completing
            # 등도 RUNNING 으로 접히므로(_VCJOB_PHASE) 이 값은 근사다(설계 §2.2).
            self._repos.data_jobs.record_sched_wait(job)
        if status == ExecStatus.PENDING:
            self._raise_if_blocked(job)
            self._raise_if_cpu_short(job, "execution")   # 제출 뒤 알려진 노드 CPU 상한(_raise_if_cpu_short docstring)
            self._note_no_status(job, "execution", ref)
        if status in (ExecStatus.PENDING, ExecStatus.RUNNING):
            return job["state"]
        if status == ExecStatus.SUCCEEDED:
            summary = self._read_summary(job, ref)
            if summary is None and self._defer_summary(job, ref):
                # 이번 틱은 확정하지 않는다(다음 틱이 다시 읽는다 -- _defer_summary). 큐 뒤로 민다(실행 관문 보류와 같은 touch_held):
                # claim_steppable 이 updated_at 순 10건이라, 미루는 잡이 앞자리를 차지하면 새 제출·다른 완료 잡이 상한(20분)
                # 동안 굶는다(2026-11-23 리뷰). 지연 시계는 프로세스 메모리라 뒤로 가도 그대로 흐른다. 2026-12-07 부터 포화
                # 틱에서는 run_once 순환이 이미 뒤로 보냈다 -- 이 touch 는 비포화 틱의 순서 장치이자 결정 지점 표기로 남는다.
                self._repos.data_jobs.touch_held(job["job_id"], expected_state=job["state"])
                return job["state"]
            _summary_deferrals.pop(job["job_id"], None)
            _summary_defer_warned.discard(job["job_id"])
            if summary is None:
                # 정상 잡은 job-runner가 summary.json을 항상 쓴다. None은 컨트롤러가
                # artifact_base 파일시스템을 못 읽는 배포 오구성을 뜻한다 — vcjob phase가
                # 권위이므로 SUCCEEDED는 유지하되, null을 조용히 묻지 않고 가시화한다.
                summary = {"summary_unavailable": True}
                self._repos.observability.record_event(
                    component="stepper", severity="warning",
                    event_type="summary_unreadable", payload={"ref": ref},
                    request_id=job.get("request_id"))
            # 성공 경로도 URI를 남긴다 — preview를 거치지 않는 scan 잡은 여기서만
            # 기록되고, 없으면 포탈이 아티팩트를 가리킬 수 없다.
            self._repos.data_jobs.set_artifact(
                job["job_id"],
                artifact_uri=f"{self._artifact_base()}/{job['job_id']}",
                result_summary=summary)
            self._finalize(job, DataJobState.SUCCEEDED, summary=summary)
            return "Succeeded"
        failed_summary = self._surface_failed_artifact(job, ref, promote_counts=True)   # 실행 실패의 부분 처리는 실제로 한 일
        if status == ExecStatus.TIMED_OUT:
            self._finalize(job, DataJobState.TIMED_OUT, reason_code="execution_failed",
                           diag=("execution", ref))
            return DataJobState.TIMED_OUT.value
        # 박제는 _run_failure_reason 이 했다(전이 전) -- diag= 를 다시 넘기지 않는다.
        reason = self._run_failure_reason(job, "execution", ref, reason_code="execution_failed", summary=failed_summary)
        self._finalize(job, DataJobState.FAILED, reason_code=reason)
        return DataJobState.FAILED.value

    def summary_defer_cap(self) -> int:
        ttl = getattr(self._settings, "vcjob_ttl_seconds", 0) or 0
        return min(SUMMARY_DEFER_MAX_SECONDS, ttl // 2) if ttl > 0 else SUMMARY_DEFER_MAX_SECONDS

    def _defer_summary(self, job, ref) -> bool:
        """성공 vcjob 의 summary 를 못 읽었을 때 확정을 미룰지(2026-11-23). summary_unavailable 은 **영구 기록**이라 컨트롤러
        쪽의 일시 장애(마운트 흔들림·미마운트 노드에서 재시작)가 그때 끝난 모든 잡의 요약을 영구 「없음」으로 굳힌다.
        컨트롤러 프로세스에서 base 수준 가용성(availability_check -- 디렉터리 열기·첫 dirent·최근 잡 디렉터리, runner 10초
        타임아웃)이 실패일 때만 미룬다 -- base 가 보이는데 이 잡의 파일만 없으면 지금처럼 확정한다. 상한
        (summary_defer_cap)을 넘으면 지금처럼 확정한다. 경고 이벤트는 잡마다 1회(summary_deferred_base_unavailable).
        미루는 동안 잡은 실행 상태로 남는다 -- 폴링 중인 실행 잡과 같은 모양이라(claim·pod_gc·배치 집계) 새 상태가 없다."""
        jid = job["job_id"]
        now = self._monotonic()
        cap = self.summary_defer_cap()
        if len(_summary_deferrals) > 1000:
            # 지연 중 취소·삭제된 잡의 표식이 쌓이지 않게(그런 잡은 이 분기에 다시 오지 않는다) -- 상한 2배 지난 것을 걷는다.
            for stale in [j for j, t in _summary_deferrals.items() if now - t > 2 * cap]:
                _summary_deferrals.pop(stale, None)
                _summary_defer_warned.discard(stale)
        first = _summary_deferrals.get(jid)
        if first is not None and now - first >= cap:
            return False
        uri = self._artifact_base()
        path = strip_scheme(uri)
        try:
            job_ids = identity_job_ids(self._repos, self._settings, uri)
        except Exception:       # noqa: BLE001 -- 잡 판정만 생략(디렉터리 열기는 그대로)
            job_ids = []
        result = PROCESS_RUNNER.run(("stepper", path), lambda: availability_check(path, job_ids))
        reason = None if result.get("ok") is True else result.get("reason")
        if reason is None:
            return False
        if first is None:
            _summary_deferrals[jid] = now
        if jid not in _summary_defer_warned:
            _summary_defer_warned.add(jid)
            self._repos.observability.record_event(
                component="stepper", severity="warning",
                event_type="summary_deferred_base_unavailable",
                payload={"ref": ref, "reason": reason, "defer_max_seconds": cap},
                request_id=job.get("request_id"))
        return True

    def _submit_preview(self, job):
        try:
            ref = self._submit_phase(job, "preview", dryrun=True)
        except ExecutionError as exc:
            return self._fail_submit(job, "preview", exc, DataJobState.FAILED, "preview_submit_failed")
        stop = self._record_ref(job, "preview", ref)
        if stop is not None:
            return stop
        reclaimed = self._reclaim_if_terminal(job, ref)
        if reclaimed is not None:
            return reclaimed
        return self._advance(job, DataJobState.PREVIEW_RUNNING)

    def _poll_preview(self, job):
        jid = job["job_id"]
        ref = (job["phase_refs"] or {}).get("preview")
        status = self._exec.poll(ref)
        if status == ExecStatus.PENDING:
            self._raise_if_blocked(job)
            self._raise_if_cpu_short(job, "preview")    # _poll_execution 과 같은 노드 CPU 재검사
            self._note_no_status(job, "preview", ref)
        if status in (ExecStatus.PENDING, ExecStatus.RUNNING):
            return "PreviewRunning"
        if status == ExecStatus.SUCCEEDED:
            summary = self._read_summary(job, ref)
            fingerprint = _summary_fingerprint(summary)
            if fingerprint is None:
                self._finalize(job, DataJobState.REJECTED, reason_code="empty_preview")
                return "Rejected"
            expires = iso_plus(utc_now_iso(), self._settings.preview_ttl_seconds)
            artifact = f"{self._artifact_base()}/{jid}"
            # 요약 사본도 함께 남긴다(2026-09-17) -- 컨펌 창이 "무엇을 컨펌하는지"
            # (dry-run 개수·크기)를 보여준다. 지문은 바로 이 객체의 해시다.
            self._repos.data_jobs.set_preview(jid, fingerprint=fingerprint,
                                              expires_at=expires, artifact_uri=artifact,
                                              summary=summary)
            # 스냅숏 상태 CAS(_advance) -- 낡은 스냅숏의 이 전이가 그 사이 컨펌된 잡(Executing)을 다시 ConfirmPending 으로
            # 되돌려 돌고 있는 rm 에 컨펌을 또 요구하던 겹침(2026-11-03 B3 리뷰)을 막는다.
            return self._advance(job, DataJobState.CONFIRM_PENDING)
        # 미리보기 summary 는 표시만 -- files/bytes 는 할 예정인 수라 지표 컬럼으로 승격하지 않는다(_surface_failed_artifact).
        if status == ExecStatus.TIMED_OUT:
            self._surface_failed_artifact(job, ref, promote_counts=False)
            self._finalize(job, DataJobState.TIMED_OUT, reason_code="preview_timed_out",
                           diag=("preview", ref))
            return "TimedOut"
        failed_summary = self._surface_failed_artifact(job, ref, promote_counts=False)
        # 박제는 _run_failure_reason 이 했다(전이 전) -- diag= 를 다시 넘기지 않는다(_preflight_reason 과 같은 규칙).
        reason = self._run_failure_reason(job, "preview", ref, reason_code="preview_failed", summary=failed_summary)
        self._finalize(job, DataJobState.FAILED, reason_code=reason)
        return "Failed"

    def _poll_or_submit_execution(self, job):
        jid = job["job_id"]
        refs = job["phase_refs"] or {}
        if "execution" in refs:
            return self._poll_execution(job)
        # confirm 후 execution 전 preflight 재검증 (Phase 3b 파킹 백로그).
        # phase="exec_preflight"(초기 preflight의 "preflight"와 구분) — build_preflight_pod의
        # 파드 이름이 phase를 포함하므로, 초기 preflight 파드가 아직 남아 있어도 이름이
        # 충돌하지 않는다(안 그러면 create가 AlreadyExists→submit_failed로 실패).
        if "exec_preflight" not in refs:
            if self._stop_for_batch(job):
                return "Cancelled"
            # 첫 실행 관문(_overlap_hold) -- 겹치는 작업이 돌거나 앞서 있으면 아무것도 내지 않고 Executing 에 머문다.
            if (stop := self._gate(job, GATE_START, "exec_preflight")) is not None:
                return stop
            try:
                ref = self._submit_phase(job, "exec_preflight", dryrun=False)
            except ExecutionError as exc:
                return self._fail_submit(job, "exec_preflight", exc, DataJobState.FAILED,
                                         "execution_recheck_submit_failed")
            stop = self._record_ref(job, "exec_preflight", ref)
            if stop is not None:
                return stop
            reclaimed = self._reclaim_if_terminal(job, ref)
            if reclaimed is not None:
                return reclaimed
            return "Executing"
        status = self._exec.poll(refs["exec_preflight"])
        if status == ExecStatus.PENDING:
            self._raise_if_blocked(job)
        if status in (ExecStatus.PENDING, ExecStatus.RUNNING):
            return "Executing"
        if status == ExecStatus.SUCCEEDED:
            if self._stop_for_batch(job):
                return "Cancelled"
            # 둘째 실행 관문 -- 함께 exec_preflight 를 지난 두 잡(이 기능 전에 계획된 행·경합)은 commit_order 가 앞선 쪽만 간다.
            # 여기서 오래 기다린 잡의 exec_preflight 재검증은 보류 전 시점의 것이다(정상 흐름에선 첫 관문이 이 상황을 만들지
            # 않는다 -- 남는 한계). 소유자 측정(_record_pv_owner -- 파드 로그 읽기)보다 먼저 본다: 보류 중 매 틱 로그를 다시
            # 읽지 않게.
            if (stop := self._gate(job, GATE_EXECUTION, "execution")) is not None:
                return stop
            stop = self._record_pv_owner(job, "exec_preflight", refs["exec_preflight"])
            if stop is not None:
                return stop
            return self._submit_execution(job, DataJobState.EXECUTING)
        if status == ExecStatus.TIMED_OUT:
            # 재점검 파드의 고정 시한 초과(_poll_preflight 의 짝 -- 사유만 실행 전 재점검 쪽).
            self._finalize(job, DataJobState.TIMED_OUT, reason_code="execution_recheck_timed_out",
                           diag=("exec_preflight", refs["exec_preflight"]))
            return DataJobState.TIMED_OUT.value
        # 재검증도 같은 preflight 스크립트다 -- 미리보기와 confirm 사이에 목적지가
        # 파일로 바뀌는 TOCTOU 가 여기서 잡히므로 사유를 뭉개지 않는다.
        reason = self._preflight_reason(job, "exec_preflight", refs["exec_preflight"],
                                        reason_code="execution_recheck_failed")
        self._finalize(job, DataJobState.REJECTED, reason_code=reason, polled=True)
        return "Rejected"
