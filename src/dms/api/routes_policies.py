from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from ..domain import DomainValidationError, PRIORITIES
from ..execution_manifests import MAX_PROCESSES_PER_WORKER
# 배치 지정 상한 노드 칸(override_max_nodes)의 위생 상한 = policies 정수 칸 형 INTEGER(int4)(migrations) -- 상한이 없으면 큰 값이
# 검증을 다 통과한 뒤 PostgreSQL 22003 으로 처리되지 않은 500 이 된다(테스트 DB 는 SQLite 라 못 잡는다). 값은 placement 한 곳에
# 둔다(2026-12-15 -- planner 의 batch_limit 도 같은 수를 쓴다). 프런트 fanoutLimits.NODE_LIMIT_HI 가 미러.
from ..placement import INT4_MAX
from ..repositories.control import POLICY_TOOLS, PolicyRaiseForbidden
from .auth import Identity, audit_actor, require_admin

router = APIRouter(dependencies=[Depends(require_admin)])


class PolicyBody(BaseModel):
    max_nodes: int = Field(ge=1)
    # 상한 = 워커 빌더의 위생 상한(execution_manifests.MAX_PROCESSES_PER_WORKER, 2026-10-16 리뷰) -- 저장 시점에 422 로 막는다.
    # 상한이 없으면 저장은 되고, 노드 CPU 상한을 모르는 동안 계획된 잡이 사전 점검까지 돈 뒤 빌더 ValueError →
    # submit_failed 로 불투명하게 끝났다.
    procs_per_node: int = Field(ge=1, le=MAX_PROCESSES_PER_WORKER)
    queue: str = "dms-data"
    default_priority: str = "mid"
    max_priority: str = "high"
    # None(타임아웃 없음)은 허용하되 0/음수는 막는다 — 그대로 activeDeadlineSeconds로
    # 흘러가 API 서버가 파드 생성을 거부하고 잡이 submit_failed로 죽는다.
    preview_timeout_seconds: int | None = Field(default=None, ge=1)
    execution_timeout_seconds: int = Field(ge=1)
    enabled: bool = True
    # 배치 지정 상한(2026-12-15, placement 모듈 docstring): 배치가 노드·프로세스를 지정했을 때 올라갈 수 있는 끝. None = 기본값과
    # 같음. 위생 상한은 노드 = int4(정책 칸 형 INTEGER), 프로세스 = 워커 빌더 1024(procs_per_node 칸과 같다). 「기본값 이상」은
    # 저장소가 잠근 행 위에서 본다(ControlRepository.upsert_policy -- 422 policy_override_below_default). 이 두 칸만 **키 부재 =
    # 유지**다(아래 put_policy).
    override_max_nodes: int | None = Field(default=None, ge=1, le=INT4_MAX)
    override_max_procs_per_node: int | None = Field(default=None, ge=1, le=MAX_PROCESSES_PER_WORKER)


@router.get("/api/admin/policies")
def list_policies(request: Request):
    control = request.app.state.repos.control
    out = [control.get_policy(t) for t in sorted(POLICY_TOOLS)]
    return [p for p in out if p is not None]


@router.get("/api/admin/policies/{tool}")
def get_policy(tool: str, request: Request):
    policy = request.app.state.repos.control.get_policy(tool)
    if policy is None:
        raise HTTPException(status_code=404, detail="policy_not_found")
    return policy


@router.put("/api/admin/policies/{tool}")
def put_policy(tool: str, body: PolicyBody, request: Request,
               identity: Identity = Depends(require_admin)):
    if body.default_priority not in PRIORITIES or body.max_priority not in PRIORITIES:
        raise HTTPException(status_code=422, detail="invalid_priority")
    # 배치 지정 상한 두 칸은 키 부재 = 유지, 명시 null = NULL, 값 = 값(2026-12-15) -- 보낸 키만 넘긴다(넘기지 않은 칸은
    # upsert_policy 의 기본값 _KEEP = 잠근 행의 저장값 유지). 나머지 칸의 「PUT 은 전체 치환」은 그대로 -- 이 두 칸만 예외인
    # 이유: 롤링 배포 중 두 칸을 모르는 옛 포탈 탭의 저장이 관리자가 정한 상한을 지우지 않게.
    overrides = {name: getattr(body, name)
                 for name in ("override_max_nodes", "override_max_procs_per_node")
                 if name in body.model_fields_set}
    try:
        request.app.state.repos.control.upsert_policy(
            tool, max_nodes=body.max_nodes, procs_per_node=body.procs_per_node,
            queue=body.queue, default_priority=body.default_priority,
            max_priority=body.max_priority,
            preview_timeout_seconds=body.preview_timeout_seconds,
            execution_timeout_seconds=body.execution_timeout_seconds,
            enabled=body.enabled, actor=audit_actor(identity),
            # 상한 올리기는 세션 관리자만(PolicyRaiseForbidden docstring) -- 공유 토큰(auth=token)은 낮추기·비우기·기본값 변경만.
            allow_raise=(identity.auth == "session"), **overrides)
    except PolicyRaiseForbidden:
        raise HTTPException(status_code=403, detail="admin_session_required")
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    return request.app.state.repos.control.get_policy(tool)
