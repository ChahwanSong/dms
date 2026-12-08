"""배치 미리보기 생략(2026-12-08 사용자 요청 「포탈 배치작업에서 sync 나 rm 처럼 preview 및 사전작업 진행하는 작업들에서 …
"미리보기 후 자동 실행" 기능이 있는데, 미리보기도 skip 하는 기능 추가해 줘」).

의미: 옵트인한 배치(batches.skip_preview_by -- 켠 특권 세션 관리자, NULL = 꺼짐)의 sync·rm 자식만 바뀐다. 사전 점검(Preflight
-- 사용자가 말한 「사전작업」)은 그대로 하고, 그 뒤 PreviewRunning·ConfirmPending 을 건너뛰어 Executing 으로 간다. Executing 의
실행 전 재점검(exec_preflight)과 경로 겹침 관문 둘(GATE_START·GATE_EXECUTION)도 그대로다. 단건 sync·rm 은 바뀌지 않는다(사람이
미리보기를 보고 컨펌 -- 사용자 결정). 생략은 자동 확인의 **상위 단계**다: skip_preview_by 가 NULL 이 아니면 auto_confirm_by 도
같은 사람이어야 한다(불변식 -- 켜는 라우트가 두 칸을 같이 쓰고, 어긋난 행은 아래 술어가 보류한다). 생략이 무효가 되면(브레이크·
켠 사람의 자격 상실) 「미리보기 후 자동 실행」(또는 사람 확인)이라는 정의된 아래 단계로 물러선다.

이 모듈에 사는 것: 판정 술어 skip_preview_hold 하나(모든 판정이 이것을 거친다 -- 호출자가 skip_preview_by 를 truthy 로 먼저
보지 않는다, CLAUDE.md 「null ≠ 실패」), 「꺼짐」 상수, 감사 actor, 연산별 도구 표. stepper 가 batch_orchestrator 를 모듈 수준에서
import 하지 않게 따로 둔다(술어 몸통의 auto_confirm_hold 는 호출 때 가져온다 -- batch_orchestrator 도 이 모듈을 import 하므로
모듈 수준이면 순환이다).
"""
from .domain import Operation, skip_previewable

# 생략 넘김 감사 행(batch/skip_preview_run)의 actor. 계정 이름 규칙(accounts._USERNAME_RE)에 없는 ':' 라 같은 이름의 사람 계정과
# 섞이지 않는다(batch_orchestrator.AUTO_CONFIRM_ACTOR 와 같은 관례). 켠 사람은 after_state 의 skip_preview_by 에 남는다.
SKIP_PREVIEW_ACTOR = "system:skip-preview"

# 연산별로 승인할 수 있는 도구(stepper 승인 SQL 의 tool IN 목록). 도구 원천은 placement 의 리터럴이지만 create_job 이 무검증
# INSERT 라, 연산과 도구의 짝을 같이 묶는다(sync 잡이 drm 꼴로 돌지 않게 -- stepper 층1 unknown_tool 은 도구가 알려진 넷 중
# 하나인지만 본다). 키 집합 = domain.SKIP_PREVIEW_OPERATIONS(시험이 고정).
SKIP_PREVIEW_TOOLS = {Operation.SYNC.value: ("dsync", "nsync"), Operation.RM.value: ("drm",)}


def _hold(*, reason_code: str) -> str:
    """보류 사유 코드. 사유 코드 커버리지 추출기는 `reason_code=` 키워드 리터럴만 읽는다(batch_orchestrator._hold 와 같은
    관례) -- 반환 리터럴로만 쓰면 포탈 문구 목록(reasonCodes.json) 계약 밖으로 샌다."""
    return reason_code


# 생략이 꺼져 있다 -- 보류가 아니다(화면엔 「꺼짐」으로만 그린다; 상세 GET 은 skip_preview 가 참일 때만 술어를 부르므로 이 값이
# 화면에 나오지 않는다). 키워드 리터럴이라 사유 코드 목록에는 등록돼 있다.
SKIP_PREVIEW_OFF = _hold(reason_code="skip_preview_off")


def skip_preview_hold(repos, settings, batch) -> "str | None":
    """이 배치의 sync·rm 자식이 **지금** 미리보기를 건너뛰어도 되나 -- None 이면 된다, 아니면 사유(SKIP_PREVIEW_OFF = 꺼짐,
    그 밖 = 보류: 미리보기 경로로 물러선다). 쓰는 곳: orchestrator 의 Previewing→Running 넘김·Running 분기,
    routes_batches._reopen_after_new_queued, stepper 의 승인 전 판정, 상세 GET 의 skip_preview_hold(화면 안내). 규칙을 따로
    들면 한쪽만 바뀌는 순간 화면과 동작이 어긋난다.

    DB 가 신뢰 경계라 켜 둔 값을 그대로 믿지 않는다:
      1) skip_preview_by 가 NULL 이면 꺼짐(SKIP_PREVIEW_OFF).
      2) 연산이 생략 집합(domain.skip_previewable) 밖이면 skip_preview_sync_rm_only -- scan·미지 연산(DB 변조).
      3) auto_confirm_by 가 skip_preview_by 와 다르면 skip_preview_without_auto_confirm -- 불변식 위반(DB 변조·옛 행). 생략은
         자동 확인을 포함한다: 물러설 아래 단계(자동 확인)가 같은 사람의 동의여야 한다. :skip-preview-off 가 남은 칸을 지운다.
      4) 나머지는 auto_confirm_hold 그대로(상위 집합) -- 연산 집합·켠 사람의 지금 자격(privileged_admin_problem: 사이트 특권
         스위치·특권 목록/부여·활성 관리자)·옵션의 지금 규칙(validate_batch_options). 보류되면 미리보기로 물러서고, 그 회차의
         PreviewReady 에서 auto_confirm_hold 가 같은 사람을 다시 보고 보류하므로 결국 사람이 확인한다.
    사이트 스위치(allow_privileged_requesters)는 SQL 밖의 설정이라 이 Python 술어가 본다 -- 저장소의 원자 CAS(동의 절)는 계정·
    부여만 본다. Python 쪽이 SQL 쪽보다 엄격하거나 같다(root_granted_names 가 예약 이름을 빼는 것까지 이쪽에 있다)."""
    by = batch.get("skip_preview_by")
    if by is None:
        return SKIP_PREVIEW_OFF
    if not skip_previewable(batch.get("operation")):
        return _hold(reason_code="skip_preview_sync_rm_only")
    if batch.get("auto_confirm_by") != by:
        return _hold(reason_code="skip_preview_without_auto_confirm")
    from .batch_orchestrator import auto_confirm_hold      # 모듈 수준이면 순환 import(모듈 docstring)
    return auto_confirm_hold(repos, settings, batch)


def skip_preview_grant(*, batch_id, by, at, round_seq, env_listed) -> dict:
    """생략 승인 기록(data_jobs.skip_preview_grant) -- 저장소의 원자 승인(DataJobsRepository.enter_execution_skipping_preview)이
    같은 트랜잭션에서 찍는다. 확인 도장(confirmed_fingerprint -- 「사람이 본 미리보기 지문」)과 다른 칸이다: 이 기록은 「누가 미리
    동의했고 그 동의가 이 순간 유효했다」이다(by = 배치의 skip_preview_by = auto_confirm_by, round_seq = 그 순간 배치의
    MAX(batch_rounds.round_seq) -- 생성 회차 0, env_listed = by 가 env 특권 목록이었나(아니면 SQL 이 root 부여를 봤다)).
    state_transitions 의 Preflight → Executing 행과 짝을 이룬다. 회차 보존 정리는 자식을 행째 지우므로 이 칸도 같이 사라진다 --
    그 회차의 「누가 시작했나」는 배치 쪽 감사(batch/skip_preview_run·batch/skip_preview_items_queued)에 남는다."""
    return {"batch_id": batch_id, "by": by, "at": at, "round_seq": round_seq, "env_listed": env_listed is True}
