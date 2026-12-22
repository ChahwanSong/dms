"""nsync Site 쌍별 추가 한도 API(2026-12-22, repositories/nsync_site_limits.py 모듈 docstring).

조회는 관리자(토큰 포함), 변경(PUT·DELETE)은 **세션 관리자만**(auth.require_session_admin -- 403 admin_session_required): 한도를 올리거나
지우는 손잡이라 모든 노드 에이전트가 가진 공유 토큰에 주지 않는다(정책 배치 지정 상한 올리기와 같은 이유). 토큰은 이미 적힌 스토리지
Site 도 바꾸지 못한다(repositories.storages.SiteChangeForbidden -- 한도를 두고 쌍만 벗어나는 길). **완전한 경계가 아니다** -- 토큰은
스토리지를 지우고 다른 Site 로 다시 등록할 수 있다(기존 능력, 감사 행에 남는다).
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictInt

from ..domain import DomainValidationError
from ..execution_manifests import MAX_PROCESSES_PER_WORKER
from ..placement import INT4_MAX
from ..repositories.storages import normalize_site
from .auth import Identity, audit_actor, require_admin, require_session_admin

router = APIRouter(dependencies=[Depends(require_admin)])


class NsyncSiteLimitBody(BaseModel):
    # Site 부재·null 도 pydantic 원시 목록이 아니라 사유 코드로 거부한다(_required -- 스토리지 등록과 같은 storage_site_required).
    source_site: str | None = None
    destination_site: str | None = None
    # 두 칸은 전체 치환 -- 부재·null = 그 칸은 한도 없음. StrictInt: true·"4"·4.0 을 정수로 강제 변환하지 않는다(true → 1 이면 그 쌍의
    # 모든 nsync 가 한 프로세스로 돈다). 상한은 정책 칸과 같은 위생 상한(routes_policies.PolicyBody).
    max_nodes: StrictInt | None = Field(default=None, ge=1, le=INT4_MAX)
    procs_per_node: StrictInt | None = Field(default=None, ge=1, le=MAX_PROCESSES_PER_WORKER)


def _required(*sites) -> None:
    if any(site is None for site in sites):
        raise HTTPException(status_code=422, detail="storage_site_required")


@router.get("/api/admin/nsync-site-limits")
def list_nsync_site_limits(request: Request):
    return request.app.state.repos.nsync_site_limits.list()


@router.put("/api/admin/nsync-site-limits")
def put_nsync_site_limit(body: NsyncSiteLimitBody, request: Request,
                         identity: Identity = Depends(require_session_admin)):
    _required(body.source_site, body.destination_site)
    try:
        return request.app.state.repos.nsync_site_limits.upsert(
            body.source_site, body.destination_site, max_nodes=body.max_nodes,
            procs_per_node=body.procs_per_node, actor=audit_actor(identity))
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)


@router.delete("/api/admin/nsync-site-limits")
def delete_nsync_site_limit(request: Request, source_site: str | None = None, destination_site: str | None = None,
                            identity: Identity = Depends(require_session_admin)):
    # Site 이름에 「/」 가 들어갈 수 있어(정규화가 허용한다) 경로가 아니라 쿼리로 받는다.
    _required(source_site, destination_site)
    try:                                    # 응답도 저장된 행의 이름으로 말한다(저장소도 같은 정규화를 거친다 -- 멱등)
        source_site, destination_site = normalize_site(source_site), normalize_site(destination_site)
    except DomainValidationError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    if not request.app.state.repos.nsync_site_limits.remove(source_site, destination_site, actor=audit_actor(identity)):
        raise HTTPException(status_code=404, detail="site_limit_not_found")
    return {"source_site": source_site, "destination_site": destination_site, "deleted": True}
