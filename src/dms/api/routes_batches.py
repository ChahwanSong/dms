from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, StrictBool
from ..batch_orchestrator import auto_confirm_hold, direct_tool_counts, preview_files
from ..batch_cancel import (CANCEL_REASON, PAUSE_REASON, clear_leftovers, finish_pause, leftovers, reterminate_jobs,
                            stop_children)
from ..batch_reasons import reason_matches
from ..batch_scheduler import is_destructive, item_storage_names, storage_binding
from ..domain import (DataJobState, DomainValidationError, Operation, auto_confirmable, build_data_payload,
                      confirm_gated, skip_previewable, validate_batch, validate_batch_controls,
                      validate_batch_options, validate_owner_username)
from ..privileged import batch_requester_problem, privileged_names
from ..repositories.batches import DELETING, DRIVEN_STATES, PAUSE_STATES, PAUSING, SETTINGS_CHANGED
from ..skip_preview import binding_names, skip_preview_hold
from .auth import Identity, audit_actor, require_admin
from .routes_requests import reject_when_maintenance

router = APIRouter()

# 배치 이름 상한: 목록 열·상세 헤더에 한 줄로 얹히는 식별용 자유 텍스트라 120자면
# 충분하다(위생값 — DB 는 TEXT 라 제약이 없고, 여기가 유일한 심판이다).
_MAX_BATCH_NAME = 120


def normalized_batch_name(name: str | None) -> str | None:
    """배치 이름 정규화(생성·수정 공용): trim 후 빈 문자열은 None(이름 없음)으로
    접는다 — 빈 문자열을 저장하면 "이름 없음"이 두 가지 표현으로 갈라진다.
    상한 초과는 422 — 잘라서 저장하면 조용한 절단이다."""
    if name is None:
        return None
    name = name.strip()
    if name == "":
        return None
    if len(name) > _MAX_BATCH_NAME:
        raise HTTPException(status_code=422, detail="invalid_batch_name")
    return name


class BatchBody(BaseModel):
    operation: str
    max_concurrency: int
    options: dict = {}
    note: str | None = None
    # 배치 이름(선택): 운영자 식별용. 빈값·미지정 = 이름 없음(NULL).
    name: str | None = None
    items: list[dict]
    # 실행 제어(슬라이스 32). None = 미지정(정책 기본) — null≠0.
    priority: str | None = None
    node_count: int | None = None
    # 노드당 프로세스 수 override: node_count 와 같은 계약의 미러.
    procs_per_node: int | None = None
    # 배치 특권 실행: 단건 제출(routes_requests)의 owner_username 이식. None = 비특권.
    owner_username: str | None = None
    # 자동 확인(sync 2026-10-11, rm 2026-10-21 사용자 결정 -- 옵션, 기본 false): true 면 미리보기가 끝나는 순간
    # (PreviewReady) orchestrator 가 「배치 확인」을 대신한다. **명시 true 만** 켠다(run_as_root 와 같은 StrictBool --
    # "yes"·1 은 422), 생략·false 는 종전대로 사람이 확인한다. scan(확인 단계 없음)은 true 면 422(auto_confirm_sync_only).
    auto_confirm: StrictBool = False
    # rm 자동 확인의 「되돌릴 수 없음」 동의(2026-10-21): rm 배치에서 auto_confirm 을 켤 때만 본다 -- **명시 true 만**(StrictBool,
    # 생략·false 는 422 batch_rm_auto_confirm_ack_required). 사람의 rm 확인이 :confirm 에서 받는 동의(ConfirmBatchBody)를
    # 켜는 순간으로 당겨 받는다 -- 켜면 그 뒤 모든 회차의 삭제를 사람이 다시 보지 않기 때문이다. sync·끈 생성은 이 키를 보지
    # 않는다(실어도 무시).
    acknowledge_irreversible: StrictBool | None = None
    # 미리보기 생략(2026-12-08 dms-k8s 사용자 요청, 2026-12-09 ssc 이식 -- 옵션, 기본 false): true 면 sync·rm 자식이 사전 점검 뒤
    # 미리보기·확인 대기를 건너뛰어 실행된다(skip_preview 모듈). 자동 확인의 상위 단계라 auto_confirm 도 true 여야 한다(422
    # batch_skip_preview_requires_auto_confirm). **명시 true 만**(StrictBool).
    skip_preview: StrictBool = False
    # 파괴적 배치(rm·delete 켠 sync -- batch_scheduler.is_destructive)에서 생략을 켤 때의 「미리보기 없이 실행」 동의 -- 명시 true 만
    # (422 batch_skip_preview_ack_required). 생략을 켜지 않으면 보지 않는다.
    acknowledge_skip_preview: StrictBool | None = None


def _check_auto_confirm_enable(operation: str, acknowledge_irreversible: bool | None) -> None:
    """자동 확인을 **켜는** 요청(생성 auto_confirm true, 실행 설정 변경의 꺼짐 → 켜짐)의 연산 검사 -- 켜는 두 라우트가 이
    함수 하나를 쓴다.

    연산은 domain.auto_confirmable(sync·rm 명시 집합): scan 은 확인 단계가 없어 켜 둔 값이 아무 일도 안 하는 거짓 설정이라
    422. 코드 이름 auto_confirm_sync_only 는 rm 추가(2026-10-21) 전의 이름이다 -- 롤링 배포 중 옛 포탈 탭·스크립트가 읽는
    계약이라 바꾸지 않고 문구만 「sync·rm 만」으로 고쳤다.

    rm(2026-10-21 사용자 요청 -- 같은 날 앞서 정한 「rm 은 늘 사람 확인」을 사용자가 뒤집었다): 「되돌릴 수 없음」 동의가 본문에
    명시 true 로 있어야 켠다(422 batch_rm_auto_confirm_ack_required). 사람이 rm 배치를 확인할 때마다 받던 동의
    (confirm_batch 의 batch_rm_confirm_ack_required)를 켜는 순간에 한 번 받는 것이다 -- 서버가 보는 이유도 같다: 그 체크는
    새 포탈에만 있다. orchestrator(PreviewReady 분기·auto_confirm_hold)가 같은 술어로 DB 변조 행까지 더 거른다."""
    if not auto_confirmable(operation):
        raise HTTPException(status_code=422, detail="auto_confirm_sync_only")
    if operation == Operation.RM.value and acknowledge_irreversible is not True:
        raise HTTPException(status_code=422, detail="batch_rm_auto_confirm_ack_required")


def _auto_confirm_audit(operation: str) -> dict | None:
    """켤 때 감사 행 after 에 덧붙일 사실 -- rm 은 「되돌릴 수 없음」 동의(_check_auto_confirm_enable 이 방금 True 를
    확인했다). sync 는 덧붙일 것이 없다."""
    return {"acknowledged_irreversible": True} if operation == Operation.RM.value else None


def _check_skip_preview_enable(operation, options, *, auto_on, ack_irreversible, ack_skip_preview,
                               auto_owner_changes) -> dict:
    """미리보기 생략을 **켜는** 요청(생성 skip_preview true, 실행 설정 변경의 꺼짐 → 켜짐)의 검사 -- 켜는 두 라우트가 이 함수
    하나를 쓴다(2026-12-08 dms-k8s, 2026-12-09 이식). 특권 3중 게이트는 호출자가 먼저 통과했다. 돌려주는 dict = 감사 행 after 에
    덧붙일 받은 동의.
      - 자동 확인이 켜진 결과여야 한다(auto_on -- 생략은 자동 확인의 상위 단계): 422 batch_skip_preview_requires_auto_confirm.
      - 연산이 생략 집합(domain.skip_previewable): 422 skip_preview_sync_rm_only(생성의 scan 은 auto_confirm_sync_only 가 먼저).
      - rm 은 자동 실행의 주인이 이 사람으로 바뀌는 순간(생성·넘겨받기 -- auto_owner_changes) 「되돌릴 수 없음」 동의:
        422 batch_rm_auto_confirm_ack_required(자동 확인을 켤 때와 같은 동의 -- 넘겨받는 사람은 아직 동의한 적이 없다).
      - 파괴적 배치(rm·delete 켠 sync)는 「미리보기 없이 실행」 동의: 422 batch_skip_preview_ack_required. 동의 문구는 새 포탈에만
        있으므로 서버가 본다(rm 자동 확인 동의와 같은 이유)."""
    if auto_on is not True:
        raise HTTPException(status_code=422, detail="batch_skip_preview_requires_auto_confirm")
    if not skip_previewable(operation):
        raise HTTPException(status_code=422, detail="skip_preview_sync_rm_only")
    extra = {}
    if operation == Operation.RM.value and auto_owner_changes:
        if ack_irreversible is not True:
            raise HTTPException(status_code=422, detail="batch_rm_auto_confirm_ack_required")
        extra["acknowledged_irreversible"] = True
    if is_destructive(operation, options):
        if ack_skip_preview is not True:
            raise HTTPException(status_code=422, detail="batch_skip_preview_ack_required")
        extra["acknowledged_skip_preview"] = True
    return extra


def _skip_preview_binding(repos, items) -> dict:
    """(ssc 고유, 이식 설계 §2-7) 생략을 켜는 순간의 스토리지 경로 바인딩 = batch_scheduler.storage_binding(items -- [{"payload":
    dict}]) -- 생략 칸과 같은 쓰기에 batches.skip_preview_binding 으로 찍는다. auto_confirm_hold 가 생략 배치의 확인·건너뛰기 직전에
    지금 경로와 대조한다(공유 토큰도 종단 배치의 스토리지 경로를 바꿀 수 있다 -- 동의한 사람이 본 적 없는 절대 경로를 미리보기 없이
    root 로 쓰지 않게). 항목이 가리키는 스토리지 행이 없으면 묶을 경로가 없다 -- 422 storage_missing(스케줄 무장과 같은 이유: 같은
    이름으로 다시 만든 경로를 그대로 믿게 된다). 항목이 하나도 없으면(삭제로 비운 배치) 묶을 것이 없다 -- 422 empty_batch(빈
    바인딩은 hold 가 늘 보류로 읽으므로 켜 두는 것이 거짓 설정이다)."""
    binding = storage_binding(repos, items)
    if not binding:
        raise HTTPException(status_code=422, detail="empty_batch")
    if any(path is None for path in binding.values()):
        raise HTTPException(status_code=422, detail="storage_missing")
    return binding


def _require_batch_privilege(request: Request, identity: Identity) -> None:
    """배치 특권 3중 게이트(기능 플래그 + allowlist + 세션; admin 역할은 require_admin 이 보장). 생성과 실행 설정
    변경이 같은 게이트를 쓴다 -- 실행 설정(옵션 delete·chown, 노드 수)은 root 로 도는 재실행의 행동을 바꾸므로
    생성 게이트를 통과하지 못하는 관리자가 바꿀 수 있으면 생성 게이트를 우회하는 셈이다."""
    settings = request.app.state.settings
    authorized = (settings.allow_privileged_requesters
                  and identity.actor in privileged_names(settings, request.app.state.repos)
                  and identity.auth == "session")
    if not authorized:
        raise HTTPException(status_code=403, detail="privileged_not_authorized")


@router.post("/api/admin/batches", status_code=202)
def create_batch(body: BatchBody, request: Request, identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    # 왜 **모든** 배치 생성에 특권 게이트인가: 배치 메뉴는 관리자 운영 메뉴고,
    # 사용자 결정은 "배치(scan/sync/rm)는 전부 기본 관리자 특권(root) 실행"이다.
    # 이전에는 owner_username 이 있을 때만 게이트를 열고 나머지는 조용히 비특권으로
    # 강등했는데, allowlist 밖 admin·토큰 생성 배치가 LDAP 밖 계정이면 자식이
    # ldap_identity_not_found 로 조용히 죽었다 — 강등 대신 여기서 명시 거부한다.
    # 운영자 계정은 DMS_PRIVILEGED_REQUESTERS 로 관리한다. 게이트는 3중(기능 플래그
    # + allowlist + 세션, admin 역할은 require_admin 이 이미 보장). 세션 조건이
    # 필요한 이유: 배치는 생성 시점 인증 방식을 행에 박제해 자식이 물려받으므로
    # 박제 전에 여기서 끊어야 토큰 생성 배치가 특권을 실어 나르지 못한다(단건은
    # planner 가 요청 auth_method 로 재검증, routes_requests.py:86-94 참고).
    _require_batch_privilege(request, identity)
    # owner_username 은 소유자 기록(선택, 기본: 생성자=requester_id)이다 — 특권
    # 여부는 위 게이트가 배치 전체에 판정했고, 이 값은 자식 payload 에 실려 실행
    # 신원 해석과 감사에 쓰인다(orchestrator._materialize).
    owner = body.owner_username
    name = normalized_batch_name(body.name)
    try:
        if owner is not None:
            validate_owner_username(owner)    # 단건 _validated_payload 와 같은 검증
        validate_batch(body.operation, body.max_concurrency, body.items,
                       priority=body.priority, node_count=body.node_count,
                       procs_per_node=body.procs_per_node)
        for item in body.items:                       # 각 행 검증(조기 거부)
            build_data_payload(body.operation, options=body.options, **item)
    except (DomainValidationError, TypeError) as e:
        raise HTTPException(status_code=422, detail=getattr(e, "reason_code", "invalid_batch"))
    if body.auto_confirm:
        _check_auto_confirm_enable(body.operation, body.acknowledge_irreversible)
    skip_audit = skip_binding = None
    if body.skip_preview:
        # 생성은 늘 자동 실행의 주인이 생기는 순간이다(auto_owner_changes) -- rm 의 「되돌릴 수 없음」 동의는 위 자동 확인 검사가
        # 이미 봤다(같은 키). 감사 행에는 파괴 여부와 받은 동의만 -- 받지 않은 동의를 지어 쓰지 않는다.
        acks = _check_skip_preview_enable(body.operation, body.options, auto_on=body.auto_confirm,
                                          ack_irreversible=body.acknowledge_irreversible,
                                          ack_skip_preview=body.acknowledge_skip_preview, auto_owner_changes=True)
        skip_audit = {"destructive": is_destructive(body.operation, body.options)}
        if acks.get("acknowledged_skip_preview") is True:
            skip_audit["acknowledged_skip_preview"] = True
        skip_binding = _skip_preview_binding(request.app.state.repos, [{"payload": p} for p in body.items])
    status = "Previewing" if confirm_gated(body.operation) else "Running"
    bid = request.app.state.repos.batches.create(
        operation=body.operation, requester_id=identity.actor, actor=identity.actor,
        max_concurrency=body.max_concurrency, options=body.options, note=body.note,
        name=name, items=body.items, status=status,
        priority=body.priority, node_count=body.node_count,
        procs_per_node=body.procs_per_node,
        # auth_method 박제는 특권 여부와 무관한 생성 시점 사실의 기록이다 --
        # 자식 request 가 물려받는다(orchestrator._materialize).
        owner_username=owner, auth_method=identity.auth,
        # 자동 확인은 켠 사람으로 남긴다 -- 확인 직전 그 사람의 자격을 다시 본다(batch_orchestrator.auto_confirm_hold).
        # 이 줄에 오기 전에 특권 3중 게이트(세션 포함)를 통과했다. 켰으면 같은 트랜잭션에 감사 행(auto_confirm_on, rm 은 동의).
        auto_confirm_by=identity.actor if body.auto_confirm else None,
        auto_confirm_audit=_auto_confirm_audit(body.operation) if body.auto_confirm else None,
        # 미리보기 생략은 자동 확인과 같은 사람(불변식). 생성 상태는 바꾸지 않는다(Previewing -- orchestrator 가 생략 hold 를 보고
        # 넘긴다). 켰으면 같은 트랜잭션에 감사 행(skip_preview_on)과 그 순간의 스토리지 경로(ssc).
        skip_preview_by=identity.actor if body.skip_preview else None,
        skip_preview_binding=skip_binding, skip_preview_audit=skip_audit)
    return {"batch_id": bid, "status": status}


@router.get("/api/admin/batches")
def list_batches(request: Request, identity: Identity = Depends(require_admin)):
    """배치 목록(최신 100건, BatchesRepository.list) + 행마다 schedule(배치 스케줄 요약 | null -- _with_schedules)."""
    repos = request.app.state.repos
    return _with_schedules(repos, repos.batches.list(), request.app.state.settings)


def _with_schedules(repos, rows, settings):
    """배치 행에 스케줄 요약을 싣는다(2026-11-16 배치 스케줄러): schedule = {schedule_id, kind, spec, enabled, next_run_at,
    last_run_at, last_outcome, last_reason_code, paused_reason_code, pruned_at, pruned_total, keep_rounds} | null(스케줄 없음).
    목록 한 쪽이 질의 한 번이다(summaries_for -- 행마다 묻지 않는다). 목록과 상세 머리(view=summary)만 싣는다 -- view 없음·all 은
    옛 탭·확인 창 응답이라 모양을 바꾸지 않는다. pruned_at·pruned_total = 회차 보존 정리의 마지막 시각·누적 수(NULL = 아직 정리
    없음 -- 0 과 다르다), keep_rounds = 보존 회차 수 설정(DMS_BATCH_SCHEDULE_KEEP_ROUNDS -- 배치 상세의 「최근 K회차만 보존」
    안내, 2026-11-16 회차 보존 정리)."""
    summaries = repos.batch_schedules.summaries_for([r["batch_id"] for r in rows])
    keep = getattr(settings, "batch_schedule_keep_rounds", None)
    for r in rows:
        s = summaries.get(r["batch_id"])
        r["schedule"] = None if s is None else {**s, "keep_rounds": keep}
    return rows


class BatchPatchBody(BaseModel):
    # 부분 갱신 계약: 키 부재 = 무접촉(exclude_unset 으로 판별), 명시적 null·빈
    # 문자열 = 지우기(NULL 저장으로 단순화). 두 키 밖의 입력은 pydantic 이 버린다.
    name: str | None = None
    note: str | None = None


@router.patch("/api/admin/batches/{batch_id}")
def patch_batch(batch_id: str, body: BatchPatchBody, request: Request,
                identity: Identity = Depends(require_admin)):
    """배치 메타데이터(name/note) 수정. **items·실행 제어(priority/node_count/
    procs_per_node/max_concurrency/owner)는 여기서 수정 불가** — 배치는 즉시 실행
    모델이라 생성 직후 orchestrator 가 자식 request 를 materialize 하기 시작하고,
    이미 실린 자식은 배치 행을 다시 읽지 않는다. 활성 배치의 실행 제어를 바꾸면 "일부
    자식은 옛값, 일부는 새값"의 거짓 화면이 된다 — 실행 제어(owner 제외)는 **종단
    배치에서만** 별도 라우트(patch_batch_execution)로 바꾼다. 감사 기록은 기존 배치 mutation 라우트(:confirm/:cancel/:rescan)
    관례를 미러: 별도 audit 행 없음(감사는 저장소가 남기는 도메인 — storages/
    policies 처럼 repo 가 남기는 자원만 audit_entries 에 실린다)."""
    reject_when_maintenance(request)
    repo = request.app.state.repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    _reject_frozen(b, cancelling=False)
    fields = {}
    sent = body.model_dump(exclude_unset=True)
    if "name" in sent:
        fields["name"] = normalized_batch_name(sent["name"])     # 생성과 같은 검증
    if "note" in sent:
        # note 도 name 과 같은 지우기 계약(trim 후 빈값 → NULL) — "이름 없음"이
        # NULL/"" 두 표현으로 갈라지는 것을 막는 동일 규칙.
        note = (sent["note"] or "").strip()
        fields["note"] = note if note != "" else None
    if repo.update_meta(batch_id, **fields) == 0:
        # 0행 = 그 사이 배치가 지워졌거나(404) 묘비가 섰다(Deleting -- 저장소 조건, 409).
        if repo.get(batch_id) is None:
            raise HTTPException(status_code=404, detail="batch_not_found")
        raise HTTPException(status_code=409, detail="batch_deleting")
    return repo.get(batch_id)


class BatchExecutionBody(BaseModel):
    # 부분 갱신: 키 부재 = 무접촉(exclude_unset). priority/node_count/procs_per_node 의 null = 정책 기본으로 되돌리기
    # (생성과 같은 null≠0 계약). max_concurrency·options 는 null 이 뜻을 갖지 않는다 -- 각각 422.
    # options 는 **통째 교체**다(키 단위 병합이 아니다): 병합이면 옵션을 끄는(키를 빼는) 표현이 없다.
    max_concurrency: int | None = None
    priority: str | None = None
    node_count: int | None = None
    procs_per_node: int | None = None
    options: dict | None = None
    # 자동 확인 켜기·끄기(sync 2026-10-11, rm 2026-10-21). null 은 뜻이 없어 422(options 와 같다). 이미 켜져 있으면 변경
    # 없음(켠 사람이 이 요청의 관리자로 바뀌지 않고 처음 켠 사람이 남는다).
    auto_confirm: StrictBool | None = None
    # rm 배치의 꺼짐 → 켜짐에만 필요한 「되돌릴 수 없음」 동의(BatchBody 와 같은 계약 -- 명시 true 만). 끄기·이미 켜짐·sync 는
    # 보지 않는다.
    acknowledge_irreversible: StrictBool | None = None
    # 미리보기 생략 켜기·끄기(2026-12-09 dms-k8s 이식). null 은 뜻이 없어 422. 이미 유효하게 켜져 있으면 변경 없음(_skip_preview_change).
    skip_preview: StrictBool | None = None
    # 파괴적 배치의 생략 꺼짐 → 켜짐, 또는 생략 배치를 파괴적으로 바꾸는 옵션 변경에 필요한 「미리보기 없이 실행」 동의(명시 true 만).
    acknowledge_skip_preview: StrictBool | None = None


@router.patch("/api/admin/batches/{batch_id}/execution")
def patch_batch_execution(batch_id: str, body: BatchExecutionBody, request: Request,
                          identity: Identity = Depends(require_admin)):
    """종단(Completed/Cancelled) 배치의 실행 설정(동시 실행 상한·우선순위·노드 수·노드당 프로세스 수·연산 옵션)
    변경 -- 사용자 요청(2026-10-02): 배치를 취소한 뒤 재실행할 때 실행 환경을 바꿀 수 있어야 한다.

    왜 종단만인가: 종단 배치 ⇒ 전 항목 종단 ⇒ 살아 있는 자식이 없다(:rescan 과 같은 정합 논리). orchestrator 는
    자식을 만들 때(_materialize) 배치 행을 읽으므로 바뀐 값은 **다음 재실행**(전체·실패분·선택 재실행, 항목 추가)의
    자식부터 그대로 적용되고, 이미 끝난 항목의 기록(자식 요청 payload)은 옛값 그대로 남는다(기록 위조 아님).
    활성·PreviewReady(자식 ConfirmPending 이 옛 옵션으로 미리보기를 끝냈다)는 409 batch_settings_locked -- 취소 후
    바꾸는 것이 동선이다. 바꿀 수 없는 것: 실행 신원(owner_username)·연산·항목(항목은 항목 편집 라우트 몫).
    자동 확인(auto_confirm -- sync 2026-10-11, rm 2026-10-21)도 여기서 켜고 끈다 -- 켜기는 이 특권 게이트를 통과한 관리자만
    (켠 사람으로 남는다, rm 은 「되돌릴 수 없음」 동의까지 -- 감사 행 after 에 남는다), 진행 중에 끄기만은
    :auto-confirm-off(어느 상태에서나). 미리보기 생략(skip_preview, 2026-12-09 dms-k8s 이식)도 여기서 켜고 끈다(_skip_preview_change
    -- 켤 때 자동 실행의 주인도 이 사람으로, ssc 는 그 순간의 스토리지 경로도 찍는다), 진행 중 끄기는 :skip-preview-off. 쓰기는
    읽은 자동 실행·생략 소유와 옵션을 다시 대조한다(expect -- 그사이 바뀌었으면 409 batch_settings_changed).

    특권: 생성과 같은 3중 게이트(_require_batch_privilege). 검증: 생성과 같은 규칙(validate_batch_controls +
    validate_batch_options -- rm 은 recursive 동의까지) -- 옛 규칙의 옵션(이름 chown 등)이 남은 배치도 여기서 고치면
    다시 돌릴 수 있다. 바뀐 키가 없으면 쓰지 않는다(updated_at 만 튀는 것도 거짓 변경 기록). 바뀌면 audit_log 에
    before/after(repo)."""
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    if b["status"] not in _TERMINAL_BATCH:
        raise HTTPException(status_code=409, detail="batch_settings_locked")
    sent = body.model_dump(exclude_unset=True)
    if "options" in sent and sent["options"] is None:
        raise HTTPException(status_code=422, detail="invalid_option")
    turning_on = False
    if "auto_confirm" in sent:
        if sent["auto_confirm"] is None:
            raise HTTPException(status_code=422, detail="invalid_option")
        # 검사는 실제로 켤 때(꺼짐 → 켜짐)만 한다: 이미 켜진 배치에 true 를 다시 실은 요청은 아무것도 켜지 않는다(아래
        # changed 에도 들어가지 않는다) -- rm 은 켤 때 이미 동의를 받았다.
        turning_on = sent["auto_confirm"] is True and b["auto_confirm"] is not True
        if turning_on:
            _check_auto_confirm_enable(b["operation"], body.acknowledge_irreversible)
    if "skip_preview" in sent and sent["skip_preview"] is None:
        raise HTTPException(status_code=422, detail="invalid_option")
    merged = {k: (sent[k] if k in sent else b[k]) for k in _EXECUTION_SETTINGS}
    try:
        # 보내지 않은 키도 DB 값으로 다시 검증한다(DB 가 신뢰 경계) -- 결과로 남을 설정 전체가 지금 규칙에 맞아야 한다.
        validate_batch_controls(merged["max_concurrency"], priority=merged["priority"],
                                node_count=merged["node_count"],
                                procs_per_node=merged["procs_per_node"])
        validate_batch_options(b["operation"], merged["options"])     # rm 은 recursive 동의까지(422 rm_recursive_required)
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    changed = {k: merged[k] for k in sent if k in _EXECUTION_SETTINGS and merged[k] != b[k]}
    if "auto_confirm" in sent and sent["auto_confirm"] != b["auto_confirm"]:
        # 켜면 켠 사람(특권 게이트를 통과한 이 세션 관리자 -- 확인 직전 이 사람의 자격을 다시 본다), 끄면 NULL.
        changed["auto_confirm_by"] = identity.actor if sent["auto_confirm"] else None
    audit_extra = dict(_auto_confirm_audit(b["operation"]) or {}) if turning_on else {}
    audit_extra.update(_skip_preview_change(request.app.state.repos, b, sent, body, merged_options=merged["options"],
                                            actor=identity.actor, changed=changed))
    if not changed:
        return repo.get(batch_id)
    # expect: 위 판정(켜기 검사·동의·파괴적 전환)이 기댄 칸을 쓰기 트랜잭션에서 다시 대조한다 -- 겹친 브레이크·다른 PATCH 가
    # 그사이 바꿨으면 아무것도 쓰지 않는다(409 batch_settings_changed, repo docstring).
    result = repo.update_execution_settings(
        batch_id, changed, before={k: b.get(k) for k in changed}, actor=identity.actor,
        audit_extra=audit_extra or None,
        expect={k: b.get(k) for k in ("auto_confirm_by", "skip_preview_by", "options")})
    if result == SETTINGS_CHANGED:
        raise HTTPException(status_code=409, detail="batch_settings_changed")
    if result is not True:
        # 위에서 종단을 봤는데 가드가 0 행 = 그 사이 재실행이 시작됐다(또는 동시 삭제의 극소 창).
        raise HTTPException(status_code=409, detail="batch_settings_locked")
    return repo.get(batch_id)


def _skip_preview_change(repos, b, sent, body, *, merged_options, actor, changed) -> dict:
    """실행 설정 변경의 미리보기 생략 몫(2026-12-08 dms-k8s, 55f72f3e 리뷰 후속, 2026-12-09 이식) -- changed 를 고치고 감사 행 after
    에 덧붙일 받은 동의를 돌려준다.

    「켜진 생략」 = **지금 유효한** 생략(skip_preview_by == auto_confirm_by). skip_preview_by 만 남은 낡은 행(롤링 배포 중 옛 파드의
    자동 확인 끄기·겹친 PATCH·변조)을 켜짐으로 보면, 같은 사람이 자동 실행만 다시 켜는 요청이 생략 동의·감사 없이 rm·delete sync 의
    생략을 되살린다 -- 그래서 낡은 칸은 꺼짐으로 다루고, 본문이 생략을 켜지 않으면 그 칸을 지운다(감사 before·after 에 남는다).
      - 생략 true 인데 결과 자동 실행이 꺼짐: 422 batch_skip_preview_requires_auto_confirm(모순).
      - 꺼짐(낡은 칸 포함) → 켜짐: _check_skip_preview_enable(동의) + 두 칸 모두 이 사람(넘겨받기면 rm 은 「되돌릴 수 없음」 동의도).
      - 켜짐 → 꺼짐(skip_preview false 또는 자동 실행 끄기): 생략 칸 NULL(자동 실행 끄기는 위에서 이미 넣었다).
      - 켜진 채 옵션이 비파괴 → 파괴적(sync delete): 「미리보기 없이」 동의를 다시 받는다(그때 동의한 것은 비파괴 배치였다).
    (ssc 고유) 생략 칸을 쓰는 모든 갈래가 경로 바인딩도 같이 쓴다 -- 켜면 그 순간의 경로(_skip_preview_binding), 지우면 NULL
    (이미 NULL 이면 changed 에 넣지 않는다 -- 거짓 변경 기록 없음). 이미 켜진 생략에 true 를 다시 보내면 다시 묶지 않는다(다시
    묶으려면 끄고 켠다)."""
    auto_result = sent["auto_confirm"] if "auto_confirm" in sent else b["auto_confirm"]
    skip_by = b.get("skip_preview_by")
    skip_now = skip_by is not None and b.get("auto_confirm_by") == skip_by
    stale = skip_by is not None and not skip_now
    want = sent.get("skip_preview")
    if want is True and auto_result is not True:
        raise HTTPException(status_code=422, detail="batch_skip_preview_requires_auto_confirm")
    op = b["operation"]

    def clear():
        changed["skip_preview_by"] = None
        if b.get("skip_preview_binding") is not None:
            changed["skip_preview_binding"] = None
        return {}

    if stale and want is not True:
        return clear()
    if want is True and not skip_now:
        owner_changes = b.get("auto_confirm_by") != actor
        extra = _check_skip_preview_enable(op, merged_options, auto_on=auto_result,
                                           ack_irreversible=body.acknowledge_irreversible,
                                           ack_skip_preview=body.acknowledge_skip_preview,
                                           auto_owner_changes=owner_changes)
        binding = _skip_preview_binding(repos, repos.batches.list_items(b["batch_id"]))
        changed["skip_preview_by"] = actor
        changed["skip_preview_binding"] = binding
        if owner_changes:
            changed["auto_confirm_by"] = actor
        return extra
    if skip_now and (want is False or auto_result is not True):
        return clear()
    if skip_now and not is_destructive(op, b["options"]) and is_destructive(op, merged_options):
        if body.acknowledge_skip_preview is not True:
            raise HTTPException(status_code=422, detail="batch_skip_preview_ack_required")
        return {"acknowledged_skip_preview": True}
    return {}


@router.delete("/api/admin/batches/{batch_id}")
def delete_batch(batch_id: str, request: Request,
                 identity: Identity = Depends(require_admin)):
    """배치 삭제 — **종단(Completed/Cancelled) 배치만**. 활성 배치는 409: 실행면
    정리 없는 삭제는 살아있는 자식(요청·잡)을 고아로 만들고 orchestrator 가
    사라진 배치의 자식을 계속 굴리게 된다 — "취소 먼저"가 동선이다(cancel 이
    실행면을 먼저 종료하고 종단화한다). 자식 요청·잡·results 는 보존(감사
    이력 — repo.delete 주석) — 이 라우트는 **배치 기록만** 지운다. 남은 자식은
    작업 목록의 배치 기록 없는 묶음(배치 칸 「기록 없음 xxxxxxxxxxxx」)으로 배치 단위 삭제할 수 있다(POST
    /api/admin/requests:delete 의 batches, 세션 관리자 — request_purges.delete_batch).
    유지보수 거부는 patch(메타 수정)와 같은 배치
    mutation 관례를 미러한다(cancel 만 예외 — 취소는 언제나 가능해야 한다)."""
    reject_when_maintenance(request)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    if b["status"] not in _TERMINAL_BATCH:
        raise HTTPException(status_code=409, detail="batch_not_deletable")
    # 지우기는 잠근 행의 종단 CAS(repo.delete require_terminal): 위 읽기와 지우기 사이에 스케줄 회차·다른 관리자의 :rescan
    # 이 끼면 방금 되살아난 배치를 지우게 된다(2026-11-16 -- 스케줄러가 사람 없이 그 창을 연다). 진 쪽은 아무것도 쓰지 않는다.
    if not repo.delete(batch_id, require_terminal=True, actor=audit_actor(identity)):
        fresh = repo.get(batch_id)
        if fresh is None:
            raise HTTPException(status_code=404, detail="batch_not_found")   # 그 사이 다른 관리자가 지웠다
        if fresh["status"] == DELETING:
            raise HTTPException(status_code=409, detail="batch_deleting")    # 읽은 뒤 묘비가 섰다(2026-11-19)
        raise HTTPException(status_code=409, detail="batch_not_deletable")
    return {"deleted": batch_id}


# 상세 조회 방식(2026-11-16 -- 큰 배치에서 폴링마다 전 항목 상세 조인·수 MB 응답을 내던 것을 쪼갰다). 밖의 값은 pydantic
# pattern 422(http_422 일반 문구 -- 새 사유 코드 없음). reasons 와 view=items 의 reason 거르기·filters 메아리(2026-12-09)는 dms-k8s
# 3f039ceb 이식이다 -- 패턴 한 줄만으론 reasons 가 패턴만 통과한다: batch_reasons 모듈·BatchesRepository.reason_overview·
# list_item_heads 의 reason_code·item_seq_page 의 reason(검색어 없는 갈래)과 한 묶음이다.
_DETAIL_VIEW = "^(summary|items|payloads|reasons|all)$"
# view=items 한 쪽 크기: 기본은 화면의 쪽 크기, 1–500 으로 접는다(거부하지 않는다 -- 상한은 상세 조인 한 번의 크기다).
_ITEM_PAGE_DEFAULT = 100
_ITEM_PAGE_MAX = 500
# 진행 중 배너의 「이미 실행 중인 항목」을 셀 배치 상태(미리보기 단계로 돌아온 확인 게이트 배치만 그 문구가 있다).
_PREVIEW_STATES = ("Previewing", "PreviewReady")
# view=items 의 검색 대상 payload 키(경로만 -- 스토리지 이름은 배치에 한 종류라 거를 뜻이 없다).
_ITEM_SEARCH_KEYS = ("target", "source", "destination")
# 자동 확인 보류를 계산하는 상태: 미리보기 단계 + 일시중단(2026-12-12). 중단된 배치에서는 「지금 재시작하면」의 답이다 -- 재시작 확인 창이
# 사람의 확인을 기다리는지 곧바로 실행되는지를 이 값으로 말한다. null 이면 화면은 「유효」로 읽으므로 비워 두면 거짓이 된다.
_AUTO_HOLD_STATES = _PREVIEW_STATES + PAUSE_STATES


def _auto_confirm_hold_for(request, b):
    """자동 확인이 켜진 진행 중 sync·rm 배치가 지금 확인하면 보류될 사유(없으면 null) -- orchestrator 와 같은 술어라 화면이
    「곧 자동 실행」과 「보류 — 직접 확인 필요」를 실제 동작대로 말한다. 꺼졌거나 끝난 배치는 null(판정할 확인이 없다)."""
    return (auto_confirm_hold(request.app.state.repos, request.app.state.settings, b)
            if b["auto_confirm"] and b["status"] in _AUTO_HOLD_STATES else None)


# 미리보기 생략 판정이 화면에 뜻을 갖는 상태(2026-12-09 dms-k8s 이식): 넘김(Previewing)·확인 대기(PreviewReady -- 생략이 보류돼
# 미리보기로 물러선 회차)·Running(새 Queued 항목의 넘김·자식 승인). 종단·취소 중은 판정할 다음 자식이 없다.
# 일시중단(2026-12-12)은 _AUTO_HOLD_STATES 와 같은 이유로 계산한다(지금 재시작하면 어떻게 되나).
_SKIP_HOLD_STATES = ("Previewing", "PreviewReady", "Running") + PAUSE_STATES


def _skip_preview_hold_for(request, b):
    """생략 칸이 있는 진행 중 배치가 지금 미리보기를 건너뛰면 보류될 사유(없으면 null) -- orchestrator·stepper 와 같은 술어
    (skip_preview.skip_preview_hold)라 화면이 「미리보기 없이 실행」과 「보류 — 미리보기를 거침」을 실제 동작대로 말한다. 칸이 없거나
    끝난 배치는 null(skip_preview_off 는 화면에 나오지 않는다)."""
    return (skip_preview_hold(request.app.state.repos, request.app.state.settings, b)
            if b["skip_preview"] and b["status"] in _SKIP_HOLD_STATES else None)


def _requester_problem_for(request, b):
    """(ssc) 배치 **요청자**가 지금 root 자격을 잃은 이유(privileged.batch_requester_problem 의 값 -- null = 자격 있음), 끝난 배치는
    null. 누른 사람이 아니라 요청자의 신원으로 자식을 계획하므로(PRIVILEGE_IF_ELIGIBLE -- 자격을 잃었으면 거부가 아니라 LDAP 신원으로
    강등), 화면이 「root 로 실행」이라고 말해도 되는지는 이 값이 정한다. 미리보기 생략·자동 확인과 무관하게 싣는다 -- 생략 보류 사유
    (skip_preview_requester_not_privileged)는 생략을 켠 배치에만 나와, 자동 실행만 켠 배치와 scan 은 강등을 알 길이 없었다(2026-12-13
    이식 검토 -- 일시중단은 며칠 묵혀 두므로 그 사이의 강등이 드물지 않다). 판정일 뿐 아무것도 막지 않는다."""
    return (batch_requester_problem(request.app.state.settings, request.app.state.repos, b)
            if b["status"] in _SKIP_HOLD_STATES else None)


def _item_matches(head, q, status, reason=None) -> bool:
    """view=items 거르기(검색어 갈래): status 는 항목 상태 정확 일치(모르는 값은 아무것도 걸리지 않는다 -- 빈 결과), q 는 경로
    (target·source·destination) 부분 문자열 -- 대소문자를 접지 않는다(사용량 분석 검색과 같다). reason(2026-12-09 사유 요약 막대의
    거르기)은 항목 reason_code 정확 일치이고 「-」(batch_reasons.REASON_NONE)는 사유 기록 없음(batch_reasons.reason_matches -- 검색어
    없는 SQL 갈래 item_seq_page 와 같은 규칙). 셋은 AND 이고 None·빈 문자열이면 그 조건으로 거르지 않는다. 깨진 payload(None)는
    어떤 검색어에도 걸리지 않는다."""
    if status is not None and status != "" and head["status"] != status:
        return False
    if reason is not None and reason != "" and not reason_matches(head["reason_code"], reason):
        return False
    if q is None or q == "":
        return True
    p = head["payload"] or {}
    return any(isinstance(p.get(k), str) and q in p[k] for k in _ITEM_SEARCH_KEYS)


@router.get("/api/admin/batches/{batch_id}")
def get_batch(batch_id: str, request: Request,
              view: "str | None" = Query(None, pattern=_DETAIL_VIEW),
              offset: int = Query(0, ge=0),
              limit: "int | None" = Query(None),
              q: "str | None" = Query(None, max_length=512),
              status: "str | None" = Query(None),
              reason: "str | None" = Query(None, max_length=512),
              identity: Identity = Depends(require_admin)):
    """배치 상세. view 로 무게를 고른다(2026-11-16):
      없음·all  배치 행 + items(전 항목 상세 조인) + auto_confirm_hold -- 지금 그대로. view 없음을 바꾸지 않는 이유: 롤링 중
                옛 포탈 탭이 항목 없는 응답을 받으면 확인 창이 「0 / 전체 0」으로 열리고 그 확인을 서버가 받는다(회차·동의가
                맞으니) -- root 삭제의 맹목 승인이다. all 은 새 포탈의 확인 창 전용 1회 조회(같은 코드 경로).
                배치 행을 **먼저** 읽고 항목을 읽는다: 확인 창이 고정하는 회차(preview_round)가 보여 준 항목보다 오래되지 않게
                -- 회차 뒤에 항목이 바뀌면(추가·재실행 → Previewing 복귀, 다음 PreviewReady 에서 회차 +1) :confirm 의 상태·
                회차 CAS 가 거부한다. 반대 순서면 옛 항목에 새 회차가 붙어 본 적 없는 항목이 확인에 묻힌다.
      summary   배치 행 + auto_confirm_hold + item_overview(item_total·status_counts·first_payload·스토리지 세 키) +
                executing_count + direct_tools + schedule(스케줄 요약 | null -- _with_schedules) -- items 없음(2.5초 폴링의
                머리). executing_count 는 확인 게이트 배치가 미리보기 단계(Previewing·PreviewReady)일 때만 세고 그 밖은
                null(배너가 없다 -- null 은 「말할 것 없음」, 0 은 정상값). direct_tools 는 options.direct 가 명시 true 일
                때만 {tools_known, nsync, undecided}, 아니면 null(포탈 directNote 의 첫 판정과 같다).
      items     {total, offset, limit, items, filters:{q, status, reason}}: 가벼운 읽기(list_item_heads)로 거르고(q·status·reason
                -- _item_matches, 셋은 AND) 센 뒤 -- q 가 없으면 payload 를 읽지 않고 SQL 로 센다(item_seq_page, 같은 결과 --
                reason 도 이 갈래에 건다) -- [offset, offset+limit) 를 잘라 **그 쪽의 seq 만** 상세 조인(list_items_detail(seqs)
                -- 행 모양은 전체 조회와 같다). reason(2026-12-09) = 항목 reason_code 정확 일치이고 「-」는 사유 기록 없음
                (batch_reasons.REASON_NONE -- 사유 요약 막대의 클릭), 512자 상한(넘으면 422). limit 은 1–500 으로 접는다(없으면 100),
                offset ≥ 0(음수 422). filters 는 받은 값의 메아리다(2026-12-09 dms-k8s 이식 -- 새 포탈이 reason 키 없는 응답을 「사유
                거르기를 모르는 옛 파드」로 알아채는 표지, batchView.pageOf). 쪽 행의 payload 는 지금처럼 읽는다 -- 깨진 JSON 항목이
                든 쪽만 view 없음과 같이 실패하고(행 payload 를 지어내지 않는다), 요약·다른 쪽·검색은 산다.
      reasons   (2026-12-09 dms-k8s 이식 -- 사유 요약 카드) {item_total, status_counts(summary 와 같은 뜻), groups:[{status,
                reason_code, count, seqs}](실패·거부·취소 순 → 수 내림차순, 상태당 50 그룹 -- 넘친 것은 groups_omitted{상태:
                {groups, count}}), group_cap, failed_detail{jobs_total, jobs_scanned, jobs_read, aborted, abort_ops, errnos, ops,
                tools, capped, cap, legacy_total, legacy_scanned}} -- BatchesRepository.reason_overview + batch_reasons. 집계만
                싣는다(경로 없음). 깨진 summary·근거는 모름으로 접어 500 이 되지 않는다. 실패 근거는 항목이 Failed 로 끝날 때 남긴
                근거(상한 없음)이고, 근거가 없는 옛 항목만 최신 cap 개의 result_summary 를 읽는다(capped·legacy_* 는 그 옛 항목 몫 --
                batch_reasons 「항목 근거」). 묘비(Deleting) 배치도 그대로 집계한다(읽기). ssc 의 요청 종단 사유(LDAP 신원 거부 등)와
                reject_queued_item 의 DomainValidationError 코드가 코드 그대로 그룹이 된다 -- 화면 문구는 포탈 REASON_MESSAGES.
      payloads  {items: [{seq, payload, status}]} 전 항목(상세 조인 없음) -- CSV 내보내기·rm 겹침 미리 검사가 열 때 1회.
                행 payload 라 list_items 그대로 읽는다(깨진 JSON 이면 view 없음과 같이 실패 -- CSV 왕복에 None 을 섞지 않는다).
    auto_confirm_hold·skip_preview_hold(없음·all·summary)는 일시중단된 배치(Pausing·Paused, 2026-12-12)에서도 싣는다 -- 지금 재시작하면
    어떻게 되는가다(재시작 확인 창의 재료).
    requester_problem(2026-12-13, 없음·all·summary): 배치 요청자가 지금 root 자격이 없으면 그 이유, 아니면 null -- _requester_problem_for.
    pause(2026-12-12, view 공통): Pausing·Paused 면 {by, at}(누가 언제 멈췄나 -- 감사 행을 못 찾으면 null), 그 밖 null.
    모두 읽기라 require_admin 이다(공유 토큰 GET 도 받는다 -- 변경 라우트가 아니다). 항목 행에는 실패 근거 원문(failure_evidence)을
    싣지 않는다(저장소 _strip_internal -- 검증·집계를 거친 reasons 로만 화면에 간다)."""
    repo = request.app.state.repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    # 백그라운드 배치 단위 삭제 진행(2026-11-19): Deleting 이면 {requested_by, requested_at, expected_request_count,
    # deleted_request_count, last_error, blocked_request_id, updated_at}, 아니면 null -- 상세의 진행 카드 재료.
    b["deleting"] = (request.app.state.repos.request_purges.batch_deletions_for([batch_id]).get(batch_id)
                     if b["status"] == DELETING else None)
    # 일시중단(2026-12-12): Pausing·Paused 면 {by, at}(누가 언제 -- 마지막 batch/pause 감사 행), 아니면 null.
    b["pause"] = repo.last_pause(batch_id) if b["status"] in PAUSE_STATES else None
    if view == "items":
        size = _ITEM_PAGE_DEFAULT if limit is None else max(1, min(_ITEM_PAGE_MAX, limit))
        if q is None or q == "":
            # 검색어가 없으면(기본 화면·2.5초 폴링) 거르기에 payload 가 필요 없다 -- SQL 로 세고 그 쪽 seq 만(전 항목 payload 를
            # 폴링마다 읽어 파싱하지 않는다, 2026-11-16 리뷰). 결과는 아래 경로와 같다(_item_matches 의 status·reason 규칙 그대로 --
            # reason 을 이 갈래에서 빼면 사유 막대를 누른 기본 화면이 거르지 않은 목록을 보인다).
            total, page = repo.item_seq_page(batch_id, status=status if status not in (None, "") else None,
                                             reason=reason if reason not in (None, "") else None,
                                             offset=offset, limit=size)
        else:
            hits = [h for h in repo.list_item_heads(batch_id) if _item_matches(h, q, status, reason)]
            total, page = len(hits), [h["seq"] for h in hits[offset:offset + size]]
        # filters.reason 은 새 포탈이 「이 파드가 사유 거르기를 안다」를 알아채는 표지이기도 하다(batchView.pageOf).
        return {"total": total, "offset": offset, "limit": size,
                "items": repo.list_items_detail(batch_id, seqs=page),
                "filters": {"q": q, "status": status, "reason": reason}}
    if view == "reasons":
        return repo.reason_overview(batch_id)
    if view == "payloads":
        return {"items": [{"seq": it["seq"], "payload": it["payload"], "status": it["status"]}
                          for it in repo.list_items(batch_id)]}
    if view == "summary":
        b["auto_confirm_hold"] = _auto_confirm_hold_for(request, b)
        b["skip_preview_hold"] = _skip_preview_hold_for(request, b)
        b["requester_problem"] = _requester_problem_for(request, b)
        b.update(repo.item_overview(batch_id))
        b["executing_count"] = (repo.count_executing_items(batch_id)
                                if confirm_gated(b["operation"]) and b["status"] in _PREVIEW_STATES else None)
        options = b["options"]
        b["direct_tools"] = (direct_tool_counts(repo.list_item_tools(batch_id))
                             if isinstance(options, dict) and options.get("direct") is True else None)
        return _with_schedules(request.app.state.repos, [b], request.app.state.settings)[0]
    # 화면용 상세 조인(request_state/files_count/completed_at) — 실행 루프가 쓰는
    # list_items 와 분리돼 있다(repo docstring 참고).
    b["items"] = repo.list_items_detail(batch_id)
    b["auto_confirm_hold"] = _auto_confirm_hold_for(request, b)
    b["skip_preview_hold"] = _skip_preview_hold_for(request, b)
    b["requester_problem"] = _requester_problem_for(request, b)
    return b


@router.post("/api/admin/batches/{batch_id}:auto-confirm-off")
def disable_batch_auto_confirm(batch_id: str, request: Request,
                               identity: Identity = Depends(require_admin)):
    """자동 확인 끄기(sync 2026-10-11, rm 2026-10-21) -- 어느 상태에서나. 미리보기 중에 "결과를 보고 직접 확인하겠다" 는 브레이크라
    진행 중에 쓸 수 있어야 한다(켜기는 생성·실행 설정 변경 -- 특권 게이트·종단 한정). 실행을 줄이기만 하는 라우트라
    require_admin 그대로다(항목 삭제·취소와 같은 블록 주석의 규칙). 유지보수 중에도 받는다 -- 취소처럼 멈추는 쪽의
    동작이다. 이미 꺼져 있으면 아무것도 쓰지 않고 지금 배치를 돌려준다(멱등). 이미 확인된 회차(Running)는 되돌리지
    않는다 -- 다음 확인(항목 추가·재실행 뒤)부터 사람이 한다. 삭제 중(묘비) 배치는 409 batch_deleting -- 다시 확인할 일이 없고
    (되살릴 수 없다), 쓰면 사라질 배치에 감사 행만 남는다(_reject_frozen docstring 목록과 맞춘다). 미리보기 생략(2026-12-09
    dms-k8s 이식)도 함께 끈다(생략은 자동 확인의 상위 단계 -- 결과는 「직접 확인」, ssc 는 경로 바인딩도). 라우트가 읽은 뒤 묘비가
    서는 경합은 저장소 원자 가드가 sentinel DELETING 으로 접는다(같은 409). 취소 중(Cancelling)은 브레이크라 받는다."""
    repo = request.app.state.repos.batches
    _reject_frozen(_get_batch_or_404(request, batch_id), cancelling=False)
    if repo.disable_auto_confirm(batch_id, actor=identity.actor) == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    return b


@router.post("/api/admin/batches/{batch_id}:skip-preview-off")
def disable_batch_skip_preview(batch_id: str, request: Request,
                               identity: Identity = Depends(require_admin)):
    """미리보기 생략 끄기(2026-12-08 dms-k8s, 2026-12-09 이식) -- 어느 상태에서나. 결과는 「미리보기 후 자동 실행」이다(자동 확인은
    그대로 -- 모두 끄려면 :auto-confirm-off). 실행을 줄이기만 하므로 require_admin(공유 토큰도 끌 수 있다 -- 감사 actor 는
    audit_actor 로 출처를 남긴다), 유지보수 중에도 받는다. 이미 꺼져 있으면 쓰지 않고 지금 배치(멱등). 자동 확인 칸 없이 생략 칸만
    남은 행(변조·옛 행 -- 보류 skip_preview_without_auto_confirm)도 이 라우트가 지운다. ssc 는 경로 바인딩도 같은 UPDATE 에서
    지운다. 감사 batch/skip_preview_off. 묘비(Deleting)만 409 batch_deleting(라우트가 읽은 뒤 서면 저장소 원자 가드가 같은 사유)."""
    repo = request.app.state.repos.batches
    _reject_frozen(_get_batch_or_404(request, batch_id), cancelling=False)
    if repo.disable_skip_preview(batch_id, actor=audit_actor(identity)) == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    return b


# --- 항목 편집(수정·삭제·추가) ---------------------------------------------
# 허용 조건(fail-closed): 종단 배치(Completed/Cancelled)는 전 항목 — 전 item 종단
# ⇒ 살아있는 자식 없음(rescan 과 같은 정합 논리)이라 "편집 후 재실행" 흐름이
# 안전하다. 비종단 배치는 **자식이 없는 항목만** — Queued 와, 일시중단된(Paused) 배치의
# Stopped(2026-12-12 — 고치면 Queued 가 된다). Materialized/종단 항목을 바꾸면 이미
# 실행됐(거나 실행 중인) 기록의 위조다. 판정은 읽고-쓰기가 아니라 repo 의 SQL 원자 가드
# (status IN batches._IDLE_ITEMS)다 — orchestrator materialize(5s 틱)와의 경합에서 영향 행 0 이면
# 409. 끄는 중(Pausing)이면 추가·수정·삭제 모두 409 batch_pausing.
#
# 특권 게이트(2026-10-07 적대적 조사, 예전 "편집엔 불요" 결정을 뒤집는다): 자식은 배치 행의 requester_id·
# auth_method(세션)를 물려받아 planner 에서 root 자격을 얻는다(orchestrator._materialize). 그래서 **새 경로를
# 실행시키는** 라우트(항목 추가·수정·교체, 선택·실패분·전체 재실행, 확인)는 생성과 같은 3중 게이트를 다시
# 통과해야 한다 -- 그렇지 않으면 공유 토큰(role admin, 모든 노드 에이전트가 보유)이나 allowlist 밖 관리자가
# 기존 특권 배치에 경로를 넣고 확인해 root 실행(delete 옵션이면 root 미러 삭제)을 일으킬 수 있었다. 실행을 줄이기만
# 하는 라우트(항목 삭제·배치 취소·배치 삭제·메타 수정)는 require_admin 그대로다.
#
# sync·rm 재확인(같은 조사, rm 은 2026-10-21 부터 같은 둑 -- domain.confirm_gated): sync 는 "미리보기를 운영자가 보고
# 확인해야 실행" 이 계약인데, 이미 Running(또는 PreviewReady)인 배치에 Queued 가 새로 생기면 그 항목은 미리보기 뒤
# orchestrator 가 사람 확인 없이 자동 컨펌했다.
# 그래서 확인 게이트 배치에 Queued 를 새로 만드는 변경은 배치를 Previewing 으로 되돌린다(_reopen_after_new_queued) --
# 새 항목이 미리보기를 끝내면 orchestrator 가 PreviewReady 로 돌려놓고, 운영자가 다시 확인해야 실행된다. 둑은 세
# 겹이다: ① 라우트의 Previewing 복귀(새 Queued 커밋 **뒤** CAS), ② orchestrator 의 PreviewReady 전이는 Queued 가
# 없을 때만(mark_preview_ready), Running 확인 게이트 배치에 Queued 가 보이면 materialize 대신 Previewing 복귀, ③ 확인
# 자체도 Queued 가 있으면 0 행(BatchesRepository.confirm).
# 예외(2026-12-08 dms-k8s 미리보기 생략, 2026-12-09 ssc 이식): 생략이 유효한 Running 배치는 Running 을 유지하고, 항목 쓰기와 같은
# 트랜잭션에 감사 batch/skip_preview_items_queued(actor = 그 사람)를 남긴다 -- 새 자식은 stepper 의 원자 승인을 받아 실행되고, 승인이
# 어긋나면 미리보기로 물러선다(_reopen_after_new_queued docstring).

_TERMINAL_BATCH = ("Completed", "Cancelled")
# patch_batch_execution 이 바꿀 수 있는 키 = repositories.batches._SETTINGS_COLUMNS 의 거울(repo 가 밖의 키를 거부).
# 예외 둘: 본문 auto_confirm(bool)은 열 auto_confirm_by(켠 사람 | NULL)로, skip_preview(bool, 2026-12-09)는 skip_preview_by(+ ssc 의
# skip_preview_binding)로 바꿔 넘긴다 -- 그래서 여기 없다.
_EXECUTION_SETTINGS = ("max_concurrency", "priority", "node_count", "procs_per_node", "options")
# repositories.batches._ACTIVE 의 거울: orchestrator 가 실제로 굴리는 상태
# (list_active). PreviewReady 는 여기 없다 — 확인 대기는 루프 밖이다.
_ACTIVE_BATCH = ("Previewing", "Running")


def _get_batch_or_404(request, batch_id):
    b = request.app.state.repos.batches.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    return b


def _reject_frozen(b, *, cancelling: bool = True) -> None:
    """얼어 있는 배치를 바꾸는 요청을 받지 않는다.
    - 취소 중(Cancelling, 2026-10-16): 항목을 다시 Queued 로 만드는 변경(추가·항목 재실행·실패분 재실행)만 -- orchestrator 가
      굴리지 않는 상태라 그 항목은 영영 돌지 않고, 배치도 Cancelled 로 넘어가지 못한다(남은 Queued). 취소가 끝난(Cancelled) 뒤에는
      종전대로 재활성화가 된다. 그 사이 경합으로 끼어든 Queued 는 컨트롤러 그물이 다시 막는다. cancelling=False 면 보지 않는다.
    - 삭제 중(Deleting, 2026-11-19 -- 백그라운드 배치 단위 삭제의 묘비): 모든 변경(항목 추가·수정·삭제·교체·재실행·메타·실행
      설정·자동 확인·미리보기 생략(브레이크 둘 포함)·rescan·기록 삭제)이 409 batch_deleting -- 되돌릴 수 없는 삭제가 진행
      중이다(끝나면 배치가 사라진다). 라우트가 읽은 뒤 묘비가 서는 경합은 저장소 원자 가드(sentinel DELETING·0행)가 같은 사유로
      접는다."""
    if b["status"] == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")
    if cancelling and b["status"] == "Cancelling":
        raise HTTPException(status_code=409, detail="batch_cancelling")


def _reject_pausing(b, *, rerun: bool = False) -> None:
    """일시중단(2026-12-12) 중의 항목 변경. 끄는 중(Pausing)이면 추가·수정·삭제도 받지 않는다(409 batch_pausing -- 보통 몇 초다, 저장소의
    PAUSING sentinel 과 같은 사유). 꺼진(Paused) 배치는 추가·수정·삭제를 받는다 -- 재시작할 때 함께 돈다. 실패분·선택 재실행(rerun=True)은
    Paused 에서도 받지 않는다(409 batch_paused): 「재실행」을 눌렀는데 아무것도 돌지 않는 배치가 된다 -- 먼저 재시작한다."""
    if b["status"] == PAUSING:
        raise HTTPException(status_code=409, detail="batch_pausing")
    if rerun and b["status"] == "Paused":
        raise HTTPException(status_code=409, detail="batch_paused")


def _reject_frozen_while_resetting(done) -> None:
    """재실행의 저장소 sentinel(원자 가드 -- 읽은 뒤 묘비가 섰거나 일시중단이 시작됐다) → 위 두 함수와 같은 409."""
    if done == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")
    if done in PAUSE_STATES:
        raise HTTPException(status_code=409, detail="batch_pausing" if done == PAUSING else "batch_paused")


def _reopen_after_new_queued(request, batch, *, reactivate: bool = True) -> str:
    """Queued 항목을 새로 만든 변경(추가·수정·재실행)이 **커밋된 뒤** 배치 상태를 맞추고, 지금 상태를 돌려준다.

    미리보기 생략 배치(2026-12-08 dms-k8s, 2026-12-09 ssc 이식 -- skip_preview 모듈)는 예외 하나: 지금 배치 행으로 판정한 생략이
    유효하면(skip_preview_hold None -- ssc 는 경로 바인딩·배치 요청자 자격까지) **Running 을 유지한다**(PreviewReady·종단만 Previewing
    으로 -- orchestrator 가 넘긴다). 기존처럼 Previewing 으로 되돌리면 orchestrator 가 다시 넘길 때까지(≤ 한 틱) Preflight 를 마친
    자식이 「배치 Running 아님」으로 미리보기로 물러서고, 그 자식이 도장 없는 ConfirmPending 이 되면 넘김이 막혀 그 회차의 남은 항목
    전부가 미리보기 경로로 내려앉는다(항목 하나 추가가 진행 중 회차 전체의 생략을 무른다). 「누가 무엇을 넣었나」는 항목 쓰기와 같은
    트랜잭션의 감사 batch/skip_preview_items_queued 가 남긴다(라우트가 queued_audit_actor 를 넘긴다 --
    BatchesRepository._audit_skip_preview_queued). 생략이 보류·꺼짐이면 아래 기존 규칙 그대로다.

    scan: 확인 단계가 없다 -- 종단이면 Running(재활성화), 활성이면 무접촉(도는 루프가 Queued 를 집는다).
    sync·rm(확인 게이트 -- domain.confirm_gated): Previewing 으로(종단·PreviewReady·Running 모두) -- 새 항목은
    미리보기를 거쳐 PreviewReady 에서 운영자가 다시 확인해야 실행된다. Running 에서 되돌리면 생기는 일(UI 안내문도 같은 말을 한다): 이미 Executing 인 자식은
    그대로 끝까지 돈다(슬롯은 차지하지만 확인 대기 전이를 막지 않는다 -- batch_orchestrator._drive). 확인을 받고 슬롯을
    기다리던 ConfirmPending 자식은 다시 확인할 때까지 시작되지 않는다(Previewing 은 아무것도 컨펌하지 않는다 -- 운영자는
    배치 전체를 다시 본다). 새 항목의 미리보기가 끝나면 곧바로 확인 대기(PreviewReady, 확인 회차 +1)가 되고, 다시
    확인하면 기다리던 자식이 슬롯대로 이어서 실행된다. 그 사이에도 미리보기 만료 시계(preview_ttl_seconds)는 가서,
    기다리던 자식이 만료되면 stepper 가 Rejected(preview_expired, 실패 집계)로 끝낸다(다시 돌리려면 :rerun-failed).

    전이는 CAS(set_status_if)다 -- 앞에서 읽은 batch 이후 다른 쓰기가 끼었을 수 있다:
    - 읽을 때 종단이었으면 그 종단 상태에서만 되살린다(취소·완료된 배치에 추가 = 의도한 재활성화. 활성 배치에만
      걸리는 취소와는 경합하지 않는다). reactivate=False(종단 배치의 항목 수정 -- 재실행이 아니다)면 손대지 않는다.
    - 일시중단된 배치(Paused, 2026-12-12)는 되살리지 않는다 -- 새 Queued 는 사람이 재시작할 때 함께 돈다. 읽은 뒤 다른 상태가 됐으면
      아래 「읽을 때 활성」과 같다.
    - 읽을 때 활성(또는 PreviewReady)이었으면 Completed 도 되살린다 -- 새 항목 커밋 전 스냅샷으로 orchestrator 가
      완료시켰으면 새 항목이 종단 배치에 갇힌다. Cancelled 는 되살리지 않는다(그 사이 취소는 운영자 의도).
    - sync·rm 은 Running·PreviewReady 를 늘 포함한다: 그 사이 확인(PreviewReady→Running)이나 orchestrator 의
      PreviewReady 전이가 끼어도 새 항목은 다시 확인받는다(생략이 유효한 배치의 Running 은 위 예외)."""
    repos = request.app.state.repos
    repo = repos.batches
    observed = batch["status"]
    if observed == "Paused":
        # 커밋 뒤에 다시 읽는다: 그 사이 남은 마지막 항목이 지워져 Completed 가 됐거나(새 항목이 갇힌다) 재시작됐을 수 있다.
        now_p = repo.get(batch["batch_id"])
        if now_p is None or now_p["status"] == "Paused":
            return observed
    if observed in _TERMINAL_BATCH:
        if not reactivate:
            return observed
        revive = (observed,)
    else:
        revive = ("Completed",)
    if not confirm_gated(batch["operation"]):
        repo.set_status_if(batch["batch_id"], "Running", from_states=revive)
    else:
        # 판정은 커밋 뒤 다시 읽은 행으로 한다(앞에서 읽은 batch 이후 브레이크·자격 변경이 끼었을 수 있다).
        now_b = repo.get(batch["batch_id"])
        if now_b is not None and skip_preview_hold(repos, request.app.state.settings, now_b) is None:
            repo.set_status_if(batch["batch_id"], "Previewing", from_states=("PreviewReady",) + revive)
        else:
            repo.set_status_if(batch["batch_id"], "Previewing", from_states=("Running", "PreviewReady") + revive)
    fresh = repo.get(batch["batch_id"])
    return observed if fresh is None else fresh["status"]


def _item_validator(new_item, *, replace_seq=None):
    """항목 payload 검증 콜백(생성 create 와 같은 두 겹): ① build_data_payload 로 연산별 스키마·경로 검증, ② 배치 전체
    규칙(단일 스토리지 동질성·rm 대상 겹침). 전체 규칙은 편집 후의 **전체 목록**을 validate_batch 에 그대로 넣어 판정한다 —
    규칙을 여기서 다시 쓰면 validate_batch 와 어긋나는 두 벌이 된다.

    콜백인 이유(2026-10-21 리뷰): 판정이 저장소 쓰기와 **같은 트랜잭션**, 배치 잠금 뒤의 읽기로 돌아야 한다
    (BatchesRepository._lock_items_then_batch) -- 라우트가 트랜잭션 밖 스냅샷으로 판정하면 동시 추가·수정 둘이 서로의 항목을
    못 본 채 통과해 a 와 a/b 가 한 rm 배치에 같이 들어갔다. 던지는 것은 DomainValidationError 하나다(인자 모양 TypeError 도
    invalid_batch 로 접는다) -- 라우트가 그것만 422 로 바꾸고, 저장소 코드의 다른 예외를 422 로 삼키지 않는다."""
    def check(batch, items):
        prospective = [it["payload"] for it in items if it["seq"] != replace_seq]
        prospective.append(new_item)
        _check_skip_preview_storages(batch, prospective)
        try:
            build_data_payload(batch["operation"], options=batch["options"], **new_item)
            validate_batch(batch["operation"], batch["max_concurrency"], prospective)
        except TypeError as e:
            raise DomainValidationError("invalid_batch", str(e)) from e
    return check


def _items_validator(new_items):
    """항목 전체 교체(replace_batch_items)의 검증 콜백 -- 생성과 같은 두 겹을 잠근 배치 행(연산·옵션·동시 실행 상한)으로."""
    def check(batch, _current):
        _check_skip_preview_storages(batch, new_items)
        try:
            validate_batch(batch["operation"], batch["max_concurrency"], new_items)
            for item in new_items:
                build_data_payload(batch["operation"], options=batch["options"], **item)
        except TypeError as e:
            raise DomainValidationError("invalid_batch", str(e)) from e
    return check


def _check_skip_preview_storages(batch, payloads) -> None:
    """(ssc 고유, 이식 설계 §2-7) 미리보기 생략 칸이 있는 배치의 항목 편집(추가·수정·교체) 뒤 목록이 가리키는 스토리지가 켤 때 묶은
    이름(skip_preview_binding) 안에 있어야 한다 -- 아니면 DomainValidationError("batch_skip_preview_storage_mismatch") → 422. 잠근
    배치 행(검증 콜백의 batch)으로 같은 트랜잭션에서 본다. 그래서 auto_confirm_hold 는 이름을 다시 세지 않고 묶은 경로만 대조한다
    (API 경로로는 「생략 켜짐 ⇒ 모든 항목 스토리지 ∈ 바인딩」). 깨진 바인딩은 빈 집합이라 어떤 항목도 받지 않는다(fail-closed).
    같은 이름의 교체는 통과한다 -- 그 스토리지의 경로가 바뀌었다면 hold 가 잡는다(교체가 다시 묶지 않는다). 동질성 검사
    (validate_batch)보다 먼저 본다: 바인딩 밖 항목을 섞는 편집이 「스토리지 섞임」이 아니라 이 사유로 거부돼야 화면이 「생략을 끄고
    다시 켜라」를 말할 수 있다. 생략 칸이 없는 배치는 이 규칙 밖."""
    if batch.get("skip_preview_by") is None:
        return
    names = item_storage_names([{"payload": p} for p in payloads])
    if not set(names) <= binding_names(batch):
        raise DomainValidationError("batch_skip_preview_storage_mismatch")


def _reject_stale_options(batch) -> None:
    """배치 옵션을 지금 규칙으로 재검증한다 -- 다시 돌리는 동작(확인·항목 재실행·실패 재실행·재스캔) 전에.
    규칙이 바뀐 뒤 남은 옛 배치(2026-10-01 chown 이름 거부가 첫 사례)를 422 로 바로 알린다. 그냥 두면 항목이
    Queued 로 돌아간 뒤 orchestrator 가 자식 생성 시점에 하나씩 Rejected 로 떨어뜨린다(배치 오케스트레이터
    _materialize) -- 결과는 같지만 사용자는 "돌렸는데 전부 거부"를 나중에야 본다. 항목 추가·수정·교체는 이미
    _item_validator·_items_validator(build_data_payload)가 배치 옵션까지 재검증한다. rm 은 recursive 동의까지 본다(validate_batch_options --
    옵션은 build_data_payload 의 항목별 검사 밖이라 여기서 안 보면 확인·재실행 뒤 항목마다 Rejected 로 늦게 드러난다)."""
    try:
        validate_batch_options(batch["operation"], batch["options"])
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)


@router.put("/api/admin/batches/{batch_id}/items/{seq}")
def update_batch_item(batch_id: str, seq: int, body: dict, request: Request,
                      identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    _reject_pausing(b)
    if repo.get_item(batch_id, seq) is None:
        raise HTTPException(status_code=404, detail="batch_item_not_found")
    only_queued = b["status"] not in _TERMINAL_BATCH
    try:
        # 검증은 저장소 트랜잭션 안, 배치 잠금 뒤의 목록으로(_item_validator docstring).
        updated = repo.update_item_payload(batch_id, seq, body, only_queued=only_queued,
                                           validate=_item_validator(body, replace_seq=seq),
                                           queued_audit_actor=audit_actor(identity))
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    if updated == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")       # 읽은 뒤 묘비가 섰다(원자 가드)
    if updated == PAUSING:
        raise HTTPException(status_code=409, detail="batch_pausing")        # 읽은 뒤 일시중단이 시작됐다(원자 가드)
    if not updated:
        # 존재는 위에서 확인했으니 영향 행 0 = Queued 가드 패배(materialize 경합
        # 포함) — 종단 배치 경로(가드 없음)에선 동시 삭제의 극소 창뿐이다.
        raise HTTPException(status_code=409, detail="batch_item_not_editable")
    # 활성·확인 대기 sync·rm 배치에서 바꾼 Queued 항목은 새 경로다 -- 미리보기를 다시 확인받는다(블록 주석).
    # 종단 배치의 수정은 재실행이 아니므로(재실행 라우트 몫) 상태를 건드리지 않는다(reactivate=False).
    _reopen_after_new_queued(request, b, reactivate=False)
    return repo.get_item(batch_id, seq)


@router.delete("/api/admin/batches/{batch_id}/items/{seq}")
def delete_batch_item(batch_id: str, seq: int, request: Request,
                      identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    _reject_pausing(b)
    if repo.get_item(batch_id, seq) is None:
        raise HTTPException(status_code=404, detail="batch_item_not_found")
    only_queued = b["status"] not in _TERMINAL_BATCH
    # 카운터(item/succeeded/failed)는 repo 가 삭제와 같은 트랜잭션에서 절대값
    # 재계산한다(감산 분기 복제 대신 행이 진실 — repo._recount 주석).
    done = repo.delete_item(batch_id, seq, only_queued=only_queued)
    if done == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")       # 읽은 뒤 묘비가 섰다(원자 가드)
    if done == PAUSING:
        raise HTTPException(status_code=409, detail="batch_pausing")        # 읽은 뒤 일시중단이 시작됐다(원자 가드)
    if not done:
        raise HTTPException(status_code=409, detail="batch_item_not_editable")
    if only_queued and (repo.get(batch_id) or {}).get("status") == "Completed":
        # 마지막 남은 항목을 지워 일시중단이 끝났다(Paused → Completed) -- 이 뒤로는 재시작도 취소도 그물도 끈 잡을 다시 보지 않는다(cancel_batch
        # 와 같은 한 번 더 보기 -- clear_leftovers).
        clear_leftovers(request.app.state.repos, request.app.state.execution_adapter, batch_id, component="api")
    return {"deleted": seq}


class ReplaceItemsBody(BaseModel):
    items: list[dict]


@router.put("/api/admin/batches/{batch_id}/items")
def replace_batch_items(batch_id: str, body: ReplaceItemsBody, request: Request,
                        identity: Identity = Depends(require_admin)):
    """항목 전체 교체(CSV 재업로드 동선) — **종단(Completed/Cancelled) 배치만**.
    활성 배치는 409(batch_items_not_replaceable): 전량 DELETE+INSERT 는
    Materialized/실행 중 항목의 기록까지 지우는 위조가 되고, 단건 편집의 Queued
    원자 가드로는 "전체" 교체의 원자성을 지킬 수 없다(일부 행만 가드를 통과하면
    부분 교체) — fail-closed 거부가 정직하다. 교체 후에도 배치는 **종단 유지** —
    교체가 곧 실행은 아니다. 재실행은 기존 :rescan(전체 재실행) 몫: reset_all_items
    는 종단 항목만 만지므로 신규 Queued 전량엔 무접촉으로 상태만 올리고,
    orchestrator 가 Queued 를 집는다. 검증은 생성(create_batch)과 같은 두 겹 —
    validate_batch(empty_batch·단일 스토리지 동질성 재사용) + item 별
    build_data_payload(옵션은 배치 행의 것 — DB 신뢰 경계라 저장값도 재검증 대상).
    라우트 충돌 없음(실측): …/items 와 …/items/{seq} 는 세그먼트 수가 달라
    starlette 매칭에서 겹치지 않는다(test_replace_items_route_does_not_shadow_…)."""
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    if b["status"] not in _TERMINAL_BATCH:
        raise HTTPException(status_code=409, detail="batch_items_not_replaceable")
    # 위의 읽기와 쓰기 사이에 배치가 지워졌거나(None) 다시 돌기 시작했으면(False) repo 가 아무것도 쓰지 않았다 --
    # 거짓 200 으로 배치 없는 고아 항목·활성 배치의 전량 교체를 숨기지 않는다(repo docstring, 2026-10-10). 검증은 쓰기와
    # 같은 트랜잭션에서 잠근 배치 행으로 한다(2026-10-21 -- _items_validator).
    try:
        done = repo.replace_items(batch_id, body.items, validate=_items_validator(body.items))
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    if done == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")       # 읽은 뒤 묘비가 섰다(원자 가드)
    if done is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    if done is False:
        raise HTTPException(status_code=409, detail="batch_items_not_replaceable")
    return {"replaced": len(body.items)}


@router.post("/api/admin/batches/{batch_id}/items", status_code=202)
def add_batch_item(batch_id: str, body: dict, request: Request,
                   identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b)
    _reject_pausing(b)
    try:
        # 검증은 저장소 트랜잭션 안, 배치 잠금 뒤의 목록으로(_item_validator docstring).
        seq = repo.add_item(batch_id, body, validate=_item_validator(body), queued_audit_actor=audit_actor(identity))
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    if seq == DELETING:
        raise HTTPException(status_code=409, detail="batch_deleting")       # 읽은 뒤 묘비가 섰다(원자 가드)
    if seq == PAUSING:
        raise HTTPException(status_code=409, detail="batch_pausing")        # 읽은 뒤 일시중단이 시작됐다(원자 가드)
    if seq is None:
        # 위에서 읽은 뒤 INSERT 전에 배치가 지워졌다(배치 단위 삭제·배치 기록 삭제) -- repo 가 아무것도 쓰지 않았다.
        raise HTTPException(status_code=404, detail="batch_not_found")
    # 종단 배치에 추가 = 재활성화. 기존 종단 항목은 무접촉이라 orchestrator 는 신규 Queued 항목만 materialize
    # 한다(_drive 는 종단 항목을 건너뛴다 — 재실행이 아니라 증분 실행). scan 활성 배치는 상태 그대로(도는 루프가
    # 집는다). sync·rm 은 Running·PreviewReady 여도 Previewing 으로 -- 새 경로의 미리보기를 다시 확인받는다(미리보기 생략이
    # 유효한 Running 배치는 예외 -- _reopen_after_new_queued docstring).
    return {"seq": seq, "status": _reopen_after_new_queued(request, b)}


class RerunItemsBody(BaseModel):
    seqs: list[int]


# 항목 재실행 가능 집합 = batch_orchestrator._ITEM_TERMINAL(종단 item). 비종단
# (Queued/Materialized)을 되돌리면 살아있는 자식과 이중 실행이 된다.
_TERMINAL_ITEM = ("Succeeded", "Failed", "Rejected", "Cancelled")
# skipped 사유(응답 **본문**의 데이터라 HTTPException detail 이 아니다 — 부분
# 성공은 오류가 아니다). 화면이 reasonText 로 옮기므로 reasonCodes.json /
# REASON_MESSAGES 양측 등록 대상이다(AST 추출기는 detail=/reason_code= 키워드만
# 읽어 이 자리를 못 본다 — 등록은 수기).
_SKIP_NOT_FOUND = "batch_item_not_found"
_SKIP_NOT_RERUNNABLE = "batch_item_not_rerunnable"


@router.post("/api/admin/batches/{batch_id}/items:rerun")
def rerun_batch_items(batch_id: str, body: RerunItemsBody, request: Request,
                      identity: Identity = Depends(require_admin)):
    """항목 **선택** 재실행 — 고른 seq 만 Queued 로 되돌린다(:rerun-failed 는 실패
    전부, :rescan 은 전체라 "이 몇 개만"을 표현할 수단이 없었다).

    **부분 성공 모델**(전체 409 가 아니라): 진행 중(Queued/Materialized) 항목이나
    없는 seq 가 섞이면 그 항목만 skipped 로 돌려주고 나머지는 되돌린다. 여러 개를
    고르는 동선에서 하나 때문에 전부 막히면 사용자는 무엇이 문제인지도 모른 채
    다시 고르게 되는데, 되돌릴 수 있는 것과 없는 것의 판정은 서버만 안다(화면은
    낡은 폴링 스냅샷을 본다) — 그래서 "가능한 것은 하고, 못 한 것은 **말한다**".
    없는 seq 를 조용히 넘기지 않는 것도 같은 이유다(조용한 성공 금지).
    종단 판정은 읽고-쓰기가 아니라 repo 의 SQL 원자 가드(WHERE status IN 종단)다 —
    orchestrator(5s 틱)와의 경합에서 진 항목도 skipped 로 떨어진다.

    배치 상태(_reopen_after_new_queued): scan 은 활성이 아니면 Running(활성이면 무접촉 — 도는 루프가 집는다).
    sync·rm 은 언제나 Previewing -- PreviewReady 는 list_active 밖이라 그대로 두면 되돌린 항목이 확인 전까지 방치되고,
    Running 이면 되돌린 항목이 미리보기 뒤 사람 확인 없이 자동 컨펌됐다(2026-10-07). Previewing 으로 되돌리면 새
    항목이 preview 를 다시 타고, 실행 중 자식이 끝나고 전원 previewed 가 되면 orchestrator 가 PreviewReady 로 복귀시킨다.
    되돌린 것이 0 이면 상태도 안 건드린다: 돌 것이 없는데 Running 이면 거짓이다."""
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b)
    _reject_pausing(b, rerun=True)
    _reject_stale_options(b)
    # 빈 선택은 422 — empty_batch("배치에 항목이 없습니다")를 재사용하지 않는 이유:
    # 배치엔 항목이 있고 비어 있는 건 **선택**이라, 그 문구는 화면에서 거짓이 된다.
    if len(body.seqs) == 0:
        raise HTTPException(status_code=422, detail="empty_selection")
    status_by_seq = {it["seq"]: it["status"] for it in repo.list_items(batch_id)}
    # 중복 seq 는 접는다(순서 유지) — DB 가 신뢰 경계라 목록이 집합이라고 믿지
    # 않는다. 접지 않으면 두 번째 UPDATE 가 (이미 Queued 라) 가드에 걸려 "재실행
    # 불가"로 보고돼, 사용자가 있지도 않은 문제를 본다.
    seqs = list(dict.fromkeys(body.seqs))
    skipped, candidates = [], []
    for seq in seqs:
        st = status_by_seq.get(seq)
        if st is None:
            skipped.append({"seq": seq, "reason": _SKIP_NOT_FOUND})
        elif st not in _TERMINAL_ITEM:
            skipped.append({"seq": seq, "reason": _SKIP_NOT_RERUNNABLE})
        else:
            candidates.append(seq)
    requeued = repo.reset_items_to_queued(batch_id, candidates, queued_audit_actor=audit_actor(identity))
    _reject_frozen_while_resetting(requeued)
    # 위 스냅샷에선 종단이었는데 UPDATE 가 못 잡은 항목 = 그 사이 상태가 바뀐
    # 경합 패배(또는 동시 삭제) — 성공으로 셀 수 없으니 같은 사유로 보고한다.
    lost = set(candidates) - set(requeued)
    if lost:
        skipped = sorted(skipped + [{"seq": s, "reason": _SKIP_NOT_RERUNNABLE}
                                    for s in lost], key=lambda d: d["seq"])
    status = b["status"]
    if len(requeued) > 0:
        status = _reopen_after_new_queued(request, b)
    return {"requeued": len(requeued), "skipped": skipped, "status": status}


class ConfirmBatchBody(BaseModel):
    # 운영자가 확인 대화상자를 연 확인 회차(GET 배치 응답의 preview_round). 생략·null 은 422 -- 무엇을 봤는지
    # 말하지 않는 확인(옛 포탈 탭·스크립트)은 받지 않는다(fail-closed).
    preview_round: int | None = None
    # rm 배치의 「되돌릴 수 없음」 동의(2026-10-21 리뷰). **명시 true 만** 통과(StrictBool -- "yes"·1 은 422, 생략·false 는
    # rm 에서 422 batch_rm_confirm_ack_required). 왜 서버가 보나: 그 체크는 새 포탈에만 있다 -- 롤링 배포 중 열려 있던 옛 포탈
    # 탭은 rm 배치에도 sync 문구(「복사 대상」·소유권)의 대화상자를 그리고 {preview_round} 만 보내, 삭제임을 보지 않은 클릭이
    # root drm 을 시작했다. sync 는 이 키를 보지 않는다(실어도 무시).
    acknowledge_irreversible: StrictBool | None = None


@router.post("/api/admin/batches/{batch_id}:confirm")
def confirm_batch(batch_id: str, request: Request, body: ConfirmBatchBody | None = None,
                  identity: Identity = Depends(require_admin)):
    """확인 게이트 배치(sync·rm -- domain.confirm_gated) 확인: PreviewReady → Running. 그 뒤 orchestrator 가
    ConfirmPending 자식을 슬롯만큼씩 자동 컨펌한다(자식마다의 컨펌은 없다 -- 운영자의 이 1회 확인이 미리보기를 마친 자식
    전부를 대표한다).

    확인 회차(본문 preview_round): 운영자가 대화상자를 연 회차. 다르면 409 batch_preview_changed -- 확인 대기 →
    다시 미리보기 → 확인 대기(ABA) 사이에 생긴 항목을 운영자가 본 적 없이 확인하지 않는다(2026-10-07 리뷰).
    특권: 생성과 같은 3중 게이트(블록 주석 -- 확인이 곧 root 실행 시작이다). 전이는 저장소의 원자 갱신
    (WHERE status='PreviewReady' AND Queued 항목 없음)이라, 읽은 뒤 그 사이 항목 추가 등으로 Previewing 으로
    되돌아갔거나 미리보기 안 된 항목이 있으면 0 행 = 409 -- 운영자가 본 화면과 다른 배치를 확인하지 않는다. 확인은 감사 행으로 남는다(누가·언제·무엇을 확인했나 --
    자식 전이 actor 는 batch-orchestrator 뿐이라 이것이 없으면 확인자가 어디에도 없다).
    자동 확인이 켜진 배치(2026-10-11)는 orchestrator 가 같은 repo.confirm 을 같은 회차로 부른다(감사 actor
    system:auto-confirm) -- 둘이 겹치면 회차 CAS 로 먼저 한 쪽만 통과하고 다른 쪽은 0 행(409 batch_not_confirmable)."""
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    if body is None or body.preview_round is None:
        raise HTTPException(status_code=422, detail="preview_round_required")
    if b["status"] != "PreviewReady":
        raise HTTPException(status_code=409, detail="batch_not_confirmable")
    if b["preview_round"] != body.preview_round:
        raise HTTPException(status_code=409, detail="batch_preview_changed")
    # rm 은 「되돌릴 수 없음」 동의가 본문에 있어야 한다(ConfirmBatchBody 주석 -- 옛 포탈 탭의 sync 문구 확인 차단). 연산
    # 비교는 rm 하나로 좁힌다: sync 확인 계약(옛 탭·스크립트의 {preview_round})은 그대로다.
    if b["operation"] == Operation.RM.value and body.acknowledge_irreversible is not True:
        raise HTTPException(status_code=422, detail="batch_rm_confirm_ack_required")
    _reject_stale_options(b)
    items = repo.list_items_detail(batch_id)
    summary = {
        "previewed": sum(1 for it in items if it.get("job_state") == DataJobState.CONFIRM_PENDING.value),
        "items": len(items),
        "options": b["options"],
        # 확인한 미리보기의 대상 수 합계(rm = 지울 항목, sync = nsync 변경 예정·dsync 소스 전체 -- 뜻이 달라 도구별 합
        # files_by_tool 도, d192) -- 「누가 몇 개 삭제를 확인했나」를 감사 행에.
        # 자동 확인(orchestrator)도 같은 함수로 같은 키를 남긴다(batch_orchestrator.preview_files).
        **preview_files(items),
    }
    if b["operation"] == Operation.RM.value:
        summary["acknowledged_irreversible"] = True          # 감사 행에 동의 사실도(rm 만 -- 위에서 True 를 확인했다)
    if not repo.confirm(batch_id, actor=identity.actor, summary=summary, expected_round=body.preview_round):
        # 0 행 = 그 사이 상태가 바뀌었거나(항목 추가·재실행으로 Previewing 복귀, 취소) 회차가 바뀌었거나 Queued 항목이
        # 있다. Queued 로 확인 대기에 갇히지 않게 Previewing 으로 되돌린다(미리보기 뒤 다시 확인 대기가 된다).
        repo.reopen_if_queued(batch_id)
        fresh = repo.get(batch_id)
        if fresh is not None and fresh["status"] == "PreviewReady" and fresh["preview_round"] != body.preview_round:
            raise HTTPException(status_code=409, detail="batch_preview_changed")
        raise HTTPException(status_code=409, detail="batch_not_confirmable")
    return {"status": "Running"}


@router.post("/api/admin/batches/{batch_id}:rerun-failed")
def rerun_failed(batch_id: str, request: Request, identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    _reject_frozen(b)
    _reject_pausing(b, rerun=True)
    _reject_stale_options(b)
    n = repo.reset_failed_items(batch_id, queued_audit_actor=audit_actor(identity))
    _reject_frozen_while_resetting(n)
    if n == 0:
        raise HTTPException(status_code=409, detail="no_failed_items")
    # 상태 분기는 items:rerun 과 같다(_reopen_after_new_queued): scan 은 활성이 아니면 Running, sync·rm 은 언제나
    # Previewing. 2026-10-02 에 "종단이면 sync→Previewing" 을 고쳤고(예전엔 무조건 Running 이라 실패분이 확인 없이
    # 자동 컨펌됐다), 2026-10-07 에 Running 중 재실행도 같은 이유로 Previewing 으로 되돌린다.
    return {"status": _reopen_after_new_queued(request, b), "requeued": n}


@router.post("/api/admin/batches/{batch_id}:rescan")
def rescan_batch(batch_id: str, request: Request, identity: Identity = Depends(require_admin)):
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    repo = request.app.state.repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    _reject_frozen(b, cancelling=False)
    # 종단 배치(Completed/Cancelled) 한정: 종단 배치 ⇒ 전 item 종단 ⇒ 살아있는
    # 자식이 없다 — cancel 선례의 "실행면 먼저 종료" 단계가 공집합으로 성립한다
    # (거짓 취소 방지 정합). 비종단에서 허용하면 활성 자식과 리셋 item 이 충돌
    # (resource_conflict·이중 실행)하므로 fail-closed 거부. PreviewReady 는 자식
    # ConfirmPending(활성)이라 제외 — 취소 후 rescan 이 정상 동선이다.
    if b["status"] not in ("Completed", "Cancelled"):
        raise HTTPException(status_code=409, detail="batch_not_rescannable")
    _reject_stale_options(b)
    # 성공 item 포함 전체 리셋: 용도가 성장 모니터링(같은 대상 재스캔)이라
    # "실패만"이 아니라 전부를 다시 돌린다(:rerun-failed 와의 차이).
    # 리셋·카운터·상태 전이는 저장소 한 트랜잭션의 종단 CAS 다(rescan_if_terminal -- 배치 스케줄러 회차와 같은 몸통
    # _rescan_locked, 2026-11-16). 위 읽기 뒤 그 사이 다른 재실행·스케줄 회차가 먼저 되살렸으면 None = 409 -- 예전엔 읽기와
    # 무조건 set_status 사이의 창에서 이미 확인돼 Running 인 배치를 Previewing 으로 되돌렸다.
    # 회차 경계(batch_rounds -- 회차 보존 정리가 센다)에 누른 사람을 남긴다(via rescan). 사람 :rescan 도 한 회차다 -- 스케줄이
    # 있는 배치면 컨트롤러 batch-round-prune 루프가 30초 안에 보존 회차 밖의 가장 오래된 회차를 정리할 수 있다.
    done = repo.rescan_if_terminal(batch_id, actor=audit_actor(identity))
    if done is None:
        fresh = repo.get(batch_id)
        if fresh is None:
            raise HTTPException(status_code=404, detail="batch_not_found")
        _reject_frozen(fresh, cancelling=False)             # 읽은 뒤 묘비가 섰다 -- batch_deleting 이 더 정확하다
        raise HTTPException(status_code=409, detail="batch_not_rescannable")
    return {"status": done["status"], "requeued": done["requeued"]}


_CANCELABLE = DRIVEN_STATES + PAUSE_STATES


@router.post("/api/admin/batches/{batch_id}:cancel")
def cancel_batch(batch_id: str, request: Request, identity: Identity = Depends(require_admin)):
    """배치 취소(2026-10-16 사용자 보고: 「배치작업 Cancel 했는데 몇분 후에 ... 아직 돌아가고 있는 launcher/worker pod 들이
    보여」 -- batch_cancel 모듈 docstring). 순서가 계약이다:
      0) 한 트랜잭션으로 Queued 항목 장벽 + 배치 Cancelling(begin_cancel) -- 새 자식이 생기지 않고, orchestrator 는 굴리지
         않으며, 종단 전용 경로(기록 삭제·재실행 등)는 받지 않는다. 예전엔 k8s 삭제를 다 한 뒤에야 썼고, 그 사이 빈 슬롯에
         새 자식이 생겨 취소 뒤에도 끝까지 돌았다.
      1) 장벽 **뒤에** 항목을 다시 읽어 자식마다 k8s 를 끝낸다. 종료가 실패한 자식은 기록하지 않는다(파드가 돌 수 있는데
         Cancelled 로 쓰면 거짓 취소 -- 상위 스펙 §5) -- 배치는 Cancelling 에 머물고 컨트롤러 그물(sweep_cancelled)이 유예 뒤
         다시 시도한다. 예전처럼 장벽을 되돌리지 않는다: 이미 지운 자식은 되돌릴 수 없고, 되돌리면 「아무것도 안 바뀜」이라는
         500 이 거짓이 됐다(검증 지적).
      2) 끝낸 자식마다 기록(settle_child)하고 항목은 자식의 결과로 CAS 기록(record_item_terminal -- 취소 전에 성공한 형제는
         Succeeded, 취소가 죽인 자식은 Cancelled). 남은 게 없으면 Cancelled 로(finish_cancel_if_settled).
    일시중단된 배치(Pausing·Paused, 2026-12-12)도 받는다: 멈춘(Stopped) 항목과 대기 항목이 0) 에서 한꺼번에 Cancelled 가 되고, 아직 끄는
    중이던 자식은 1)·2) 가 마저 끝낸다.
    응답 status: Cancelled(다 끝남) | Cancelling(종료 실패 자식이 남아 그물이 마저 끝낸다 -- pending 수)."""
    repos = request.app.state.repos
    repo = repos.batches
    b = repo.get(batch_id)
    if b is None:
        raise HTTPException(status_code=404, detail="batch_not_found")
    if b["status"] not in _CANCELABLE:
        raise HTTPException(status_code=409, detail="batch_not_cancelable")
    adapter = request.app.state.execution_adapter
    if not repo.begin_cancel(batch_id, from_states=_CANCELABLE):
        raise HTTPException(status_code=409, detail="batch_not_cancelable")    # 그 사이 종단(완료·다른 취소)
    pending = stop_children(repos, adapter, batch_id, reason=CANCEL_REASON, actor=identity.actor, component="api")
    # 일시중단이 끈 자식의 파드·vcjob 이 아직 남았을 수 있다(2026-12-12) -- 취소 뒤엔 그물이 이 잡들을 다시 보지 않으므로 한 번 더 지운다.
    # 일시중단한 적이 없는 배치는 끈 잡이 없어 클러스터에 묻지 않는다.
    clear_leftovers(repos, adapter, batch_id, component="api")
    repo.bar_queued_if_cancelling(batch_id)               # 장벽 뒤 경합으로 끼어든 Queued·Stopped -- 그물의 유예를 기다리지 않는다
    if repo.finish_cancel_if_settled(batch_id):
        return {"status": "Cancelled"}
    # CAS 를 졌으면 다시 읽는다 -- 그 사이 그물이 마저 끝냈으면(오래 걸린 취소) 실제 상태를 말한다.
    now_b = repo.get(batch_id)
    if now_b is not None and now_b["status"] == "Cancelled":
        return {"status": "Cancelled"}
    return {"status": "Cancelling", "pending": pending}


@router.post("/api/admin/batches/{batch_id}:pause")
def pause_batch(batch_id: str, request: Request, identity: Identity = Depends(require_admin)):
    """일시중단(2026-12-12 사용자 요청: 「기존 진행되고 있던 것들은 끄고 (표시는 stopped) 재시작 버튼 눌리면 stopped 잡들은 처음부터 다시
    시작」 -- batch_cancel 모듈 docstring 「일시중단」). 순서는 :cancel 과 같다: 배치를 Pausing 으로 쓴 뒤(begin_pause -- 이제 새 자식이 생기지
    않는다) 자식마다 k8s 를 끝내고 기록한다(stop_children). 진행 중이던 항목은 Stopped, 대기 항목은 Queued 그대로, 끝난 항목은 결과
    그대로다. 미리보기를 마치고 확인을 기다리던 자식도 끈다 -- 재시작까지 며칠이 걸리면 미리보기가 만료돼 실패로 세어진다.

    실행을 줄이기만 하므로 :cancel 과 같은 규칙이다: require_admin, 유지보수 중에도 받는다. 스케줄은 그대로 두고 회차만 건너뛴다
    (batch_schedule_batch_paused). 응답 status: Paused | Pausing(파드·vcjob 이 아직 사라지지 않았거나 종료가 실패했다 -- 컨트롤러 그물이
    유예 뒤 다시 지우며 마저 끝낸다) | Completed(모든 항목이 이미 끝나 멈출 것이 없었다). stopped = 지금 Stopped 인 항목 수, pending = 종료가
    실패해 아직 기록하지 않은 자식 수(0 이어도 Pausing 일 수 있다)."""
    repos = request.app.state.repos
    repo = repos.batches
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b, cancelling=False)
    if b["status"] not in DRIVEN_STATES or not repo.begin_pause(batch_id, actor=audit_actor(identity)):
        raise HTTPException(status_code=409, detail="batch_not_pausable")
    adapter = request.app.state.execution_adapter
    pending = stop_children(repos, adapter, batch_id, reason=PAUSE_REASON, actor=identity.actor, component="api")
    status = finish_pause(repos, adapter, batch_id, component="api")
    if status is None:                                    # 아직 끄는 중이거나 그 사이 그물·취소가 먼저 넘겼다
        status = _get_batch_or_404(request, batch_id)["status"]
    return {"status": status, "stopped": repo.item_overview(batch_id)["status_counts"]["Stopped"], "pending": pending}


@router.post("/api/admin/batches/{batch_id}:resume")
def resume_batch(batch_id: str, request: Request, identity: Identity = Depends(require_admin)):
    """재시작(2026-12-12): 일시중단된(Paused) 배치의 Stopped 항목을 모두 대기열로 되돌려 처음부터 다시 돌리고 남은 항목을 이어서 돈다
    (resume_if_paused -- sync·rm 은 미리보기부터, 자동 확인·미리보기 생략은 재시작 순간이 아니라 실행 순간에 다시 판정한다). root 실행을
    다시 일으키므로 :rescan 과 같은 게이트다: 유지보수 거부 + 특권 세션 + 옵션 재검증. 끄는 중(Pausing)이면 409 batch_pausing.

    Paused 라도 클러스터를 한 번 더 본다(batch_cancel.leftovers): 끈 작업이 뒤늦게 나타나 남아 있으면 지우고 409 batch_pausing 이다 -- 새 자식이
    같은 목적지를 함께 쓰지 않게. 조회하지 못해도 같다(모름)."""
    reject_when_maintenance(request)
    _require_batch_privilege(request, identity)
    b = _get_batch_or_404(request, batch_id)
    _reject_frozen(b)
    _reject_pausing(b)
    if b["status"] != "Paused":
        raise HTTPException(status_code=409, detail="batch_not_resumable")
    _reject_stale_options(b)
    repos, adapter = request.app.state.repos, request.app.state.execution_adapter
    live = leftovers(repos, adapter, batch_id, component="api")
    if live is None or live:
        reterminate_jobs(repos, adapter, live or (), component="api")
        raise HTTPException(status_code=409, detail="batch_pausing")
    done = repos.batches.resume_if_paused(batch_id, actor=audit_actor(identity))
    if done == PAUSING:
        raise HTTPException(status_code=409, detail="batch_pausing")
    if done is None:                                      # 읽은 뒤 다른 재시작·취소가 먼저 했다
        raise HTTPException(status_code=409, detail="batch_not_resumable")
    return done
