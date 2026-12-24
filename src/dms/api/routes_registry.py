"""레지스트리 이미지 관리(슬라이스 34): 3종 빌드 리포의 태그 열람·삭제.

삭제는 **사용 중 태그를 보호**한다 -- 지금 배포돼 도는 이미지(또는 매니페스트가
가리키는 이미지)의 태그를 지우면 노드가 IfNotPresent 로 이미 캐시를 들고 있어도,
파드 재스케줄·다른 노드 배치에서 pull 이 실패해 배포가 깨진다. 보호 판정은
대시보드 드리프트와 같은 재료(live = rollout observe, manifest = 동봉 매니페스트)를
써서 화면 간 두 번째 진실이 생기지 않게 한다. 포탈 릴리스는 이미지를 digest 로 고정하므로
(2026-12-12) 태그뿐 아니라 고정된 digest 도, 라이브뿐 아니라 진행 중 릴리스의 목표도 보호한다.

블롭 회수(garbage-collect)는 이 라우트의 일이 아니다 -- 여기서는 태그(매니페스트)를
지운다. 시간 기반 자동 GC 는 구현하지 않는다(사용자 결정)."""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import registry as registry_mod
from ..image_ref import split_image_ref
from ..job_image import resolve_job_image
from ..manifest_tags import manifest_images, manifest_job_image, site_image
from ..repositories.builds import BUILD_IMAGES
from ..repositories.releases import COMPONENTS
from .auth import Identity, audit_actor, require_admin, require_session_admin
from .routes_releases import _natural_key

logger = logging.getLogger(__name__)
router = APIRouter(dependencies=[Depends(require_admin)])

# 관리 대상 리포 = 빌드 대상 3종. 순서는 의존 순서를 그대로 따른다(화면 표시 순서).
_REPOS = BUILD_IMAGES


def _in_use_refs(request) -> "tuple[dict[str, list], dict[str, str]]":
    """(리포별 '지우면 안 되는' 이미지의 (태그, digest) 목록, 목록이 빠졌을 수 있는 리포 -> 이유). live(실제 도는 이미지) + manifest(동봉본이
    가리키는 이미지) 양쪽을 모은다 -- 어느 쪽이든 그 태그가 사라지면 재적용/재스케줄
    이 깨진다. 재료 하나를 읽지 못하면(apiserver·DB 순간 장애) 그 리포를 둘째 값에 넣는다 -- 모름은 「안 쓰는 중」이 아니다: 삭제는 거절하고
    (2026-12-25, 예전엔 보호만 빠진 채 지웠다) 읽기 전용 목록은 종전처럼 아는 만큼 보인다. 워크로드가 **없는** 것(observe None)은 아는 것이다."""
    state = request.app.state
    registry = state.settings.build_registry
    refs, unknown = {r: [] for r in _REPOS}, {}

    def protect(repo, image):
        name, tag, digest = split_image_ref(image)
        if name is not None and tag is None and digest is None:
            tag = "latest"                                  # 태그를 생략한 참조(손 apply)를 k8s 는 latest 로 읽는다
        if tag is not None or digest is not None:
            refs[repo].append((tag, digest))

    # 진행 중(Pending·Applying) 릴리스의 목표 이미지(2026-12-12) -- 아직 라이브에 안 보이는데 지우면 롤아웃 도중 pull 이
    # 실패한다. 라이브보다 **먼저** 읽는다: 뒤에 읽으면 그 사이 끝난 릴리스가 양쪽 어디에도 안 잡힌다.
    try:
        rolling = state.repos.releases.active()
    except Exception as exc:  # noqa: BLE001 -- 무엇이 나가는 중인지 모른다
        rolling = []
        unknown.update({r: f"active releases: {type(exc).__name__}: {exc}" for r in _REPOS})
    for row in rolling:
        spec = COMPONENTS.get(row["component"])
        if spec is not None:
            protect(spec["repository"], row["image"])
    for component, spec in COMPONENTS.items():
        repo = spec["repository"]
        try:
            obs = state.rollout_runner.observe(kind=spec["kind"], name=spec["workload"])
            live = (obs.get("images") or {}).get(spec["container"]) if obs is not None else None
            if obs is not None and live is None:            # 워크로드는 있는데 우리 컨테이너의 이미지를 못 읽었다
                unknown.setdefault(repo, f"{spec['kind']}/{spec['workload']}: no image for container {spec['container']}")
        except Exception as exc:  # noqa: BLE001 -- 라이브가 무엇을 쓰는지 모른다
            live = None
            unknown.setdefault(repo, f"{spec['kind']}/{spec['workload']}: {type(exc).__name__}: {exc}")
        protect(repo, live)
        # 동봉값은 이 사이트 레지스트리의 것만(다른 사이트 태그가 "사용 중"으로 새지 않게).
        protect(repo, site_image(manifest_images().get(component), registry))
    # 잡 이미지(dms-mpifileutils)는 워크로드가 아니라 config 값이다 -- 매니페스트가
    # 가리키는 태그를 보호한다(api 가 이 이미지로 잡을 띄운다).
    # 실효 잡 이미지(DB control_state.job_image 가 env 를 이긴다 — 포탈 릴리스 뒤의 진실)도 보호한다(2026-11-03 T4 실측): 동봉 매니페스트만
    # 보면, 레지스트리 전환 뒤처럼 동봉값이 다른 주소일 때 지금 잡이 쓰는 태그가 「안 쓰는 태그」로 보여 지울 수 있었다.
    try:
        effective_job = resolve_job_image(state.repos.control, state.settings)
    except Exception as exc:  # noqa: BLE001 -- 다음 잡이 무엇을 쓸지 모른다
        effective_job = None
        unknown.setdefault("dms-mpifileutils", f"job image: {type(exc).__name__}: {exc}")
    for image in (manifest_job_image(), effective_job):
        protect("dms-mpifileutils", site_image(image, registry))
    return refs, unknown


def _in_use_tags(request) -> "dict[str, set]":
    return {repo: {tag for tag, _ in refs if tag is not None}
            for repo, refs in _in_use_refs(request)[0].items()}


@router.get("/api/admin/registry/images")
def list_registry_images(request: Request):
    registry = request.app.state.settings.build_registry
    in_use = _in_use_tags(request)
    out = []
    for repo in _REPOS:
        tags = registry_mod.fetch_repo_tags(registry, repo)
        # None(레지스트리 무응답) 은 [] 와 구분해 화면이 "조회 실패"를 말할 수 있게
        # reachable 플래그로 넘긴다(null≠0 -- 태그 0개와 무응답은 다르다).
        reachable = tags is not None
        # 화면 순서 = 숫자를 고려한 내림차순(2026-11-11, 릴리스 드롭다운과 같은 규칙 routes_releases._natural_key).
        # fetch_repo_tags 는 사전식이라 그대로 내보내면 d9→d10·d99→d100 경계에서 d1, d10, d11 … d2 가 돼 최신 태그가
        # 목록 중간에 묻혔다(같은 문제를 릴리스 쪽만 2026-10-08 R4 에서 고쳤다).
        rows = [{"tag": t, "in_use": t in in_use.get(repo, set())}
                for t in sorted(tags or [], key=_natural_key, reverse=True)]
        out.append({"repository": repo, "reachable": reachable, "tags": rows})
    return {"registry": registry, "repositories": out}


@router.delete("/api/admin/registry/images/{repository}/{tag}")
def delete_registry_image(repository: str, tag: str, request: Request,
                          identity: Identity = Depends(require_session_admin)):
    if repository not in _REPOS:
        raise HTTPException(status_code=422, detail="unknown_registry_repo")
    registry = request.app.state.settings.build_registry
    # 사용 중 태그 보호를 먼저 본다 -- 레지스트리를 건드리기 전에 거절한다.
    all_refs, unknown = _in_use_refs(request)
    refs = all_refs[repository]
    in_use = {t for t, _ in refs if t is not None}
    if tag in in_use:
        raise HTTPException(status_code=409, detail="registry_tag_in_use")
    if repository in unknown:
        logger.warning("registry delete refused repo=%s tag=%s: usage unknown (%s)", repository, tag, unknown[repository])
        raise HTTPException(status_code=503, detail="registry_usage_unknown")
    digest, absent = registry_mod.manifest_digest_lookup(registry, repository, tag)
    if digest is None:
        # 레지스트리가 「없음」이라 답했을 때만 404(이미 없음 -- 같은 digest 의 별칭과 함께 지워졌을 수 있다). 무응답·5xx·
        # 인증 실패는 지웠는지 모르는 것이라 502 다(2026-11-11): 예전엔 둘 다 404 라 화면이 아무것도 못 지운 삭제를 「이미
        # 없음」으로 성공 쪽에 셌다.
        if absent:
            raise HTTPException(status_code=404, detail="registry_tag_not_found")
        raise HTTPException(status_code=502, detail="registry_error")
    # 고정된 digest 자체를 지우는 것도 막는다(2026-12-12) -- 같은 태그로 다시 빌드하면 라이브는 옛 digest 에 고정된 채 그
    # 태그만 새 digest 로 옮겨 가므로, 아래의 사용 중 태그 대조로는 옛 digest 를 가리키는 다른 태그를 못 알아본다.
    if any(d == digest for _, d in refs):
        raise HTTPException(status_code=409, detail="registry_digest_in_use")
    # 레지스트리 삭제는 digest 단위라 그 digest 를 가리키는 태그가 **모두** 사라진다(2026-11-03 T4 실측 — 안 쓰는 별칭을 지우자 같은
    # digest 의 다른 태그도 없어졌다). 사용 중 태그가 같은 digest 면 거절한다. 그 태그를 조회하지 못했으면 공유하는지 모르는 것이라
    # 역시 거절한다(502, 2026-12-25 — 「공유 안 함」으로 접으면 고정되지 않은 라이브 이미지가 지워진다). 레지스트리가 「없음」이라
    # 답한 것만 건너뛴다(동봉 매니페스트의 태그는 이 레지스트리에 없을 수 있다).
    for other in sorted(in_use):
        shared, other_absent = registry_mod.manifest_digest_lookup(registry, repository, other)
        if shared == digest:
            raise HTTPException(status_code=409, detail="registry_digest_in_use")
        if shared is None and not other_absent:
            raise HTTPException(status_code=502, detail="registry_error")
    result = registry_mod.delete_manifest(registry, repository, digest)
    if result == "ok":
        # 감사 -- 어떤 이미지를 누가 지웠는지 남긴다(레지스트리는 이력을 안 남긴다).
        # record_event 는 예외를 올리지 않는 진단 채널이라 삭제 성공을 되돌리지 않는다.
        request.app.state.repos.observability.record_event(
            component="registry", severity="info", event_type="registry_image_deleted",
            message=f"{repository}:{tag}",
            payload={"repository": repository, "tag": tag, "digest": digest,
                     "actor": audit_actor(identity)})
        return {"deleted": f"{repository}:{tag}", "digest": digest}
    if result == "disabled":
        raise HTTPException(status_code=409, detail="registry_delete_disabled")
    if result == "not_found":
        raise HTTPException(status_code=404, detail="registry_tag_not_found")
    raise HTTPException(status_code=502, detail="registry_error")
