import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..domain import DomainValidationError
from ..execution import ExecutionError
from ..image_ref import same_repo_tag, split_image_ref
from ..job_image import resolve_job_image
from ..manifest_tags import SECURITY_COMPONENTS, manifest_security_contexts
from ..registry import fetch_repo_tags, manifest_digest_lookup
from ..repositories.builds import effective_tag
from ..repositories.releases import COMPONENTS, ROLLOUT_ORDER
from ..rollout_status import security_drift
from .auth import Identity, audit_actor, require_admin, require_session_admin
from .routes_requests import reject_when_maintenance

# 잡 이미지(슬라이스 35): 워크로드가 아니라 "다음 잡 파드가 쓸 이미지"의 DB
# 오버라이드다(control_state.job_image, resolve_job_image 가 env 를 이긴다).
# COMPONENTS 에 넣지 않는 이유: 그 표는 patch/observe/ROLLOUT_ORDER 를 구동하는
# 워크로드 좌표라, 여기 섞으면 컨트롤러가 존재하지 않는 워크로드를 patch 하려
# 든다. 릴리스 화면에서는 넷째 행으로 함께 보이고, 적용은 즉시(재시작 없음)다.
JOB_IMAGE_COMPONENT = "job-image"
_JOB_IMAGE_REPO = "dms-mpifileutils"

router = APIRouter(dependencies=[Depends(require_admin)])

# docker 태그 문자셋. 이 값은 이미지 참조 문자열에 그대로 들어가 컨트롤러가 워크로드
# spec에 박는다 -- ':'나 '/'가 섞이면 참조 자체가 뒤바뀐다. 레지스트리가 침묵할 때도
# 이 형식 검증만은 항상 강제한다(fail-open은 "존재하는가"에만 적용된다).
_TAG_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}")

# targets 가 라이브 태그의 digest 를 읽는 데 쓰는 시간 예산(전체) -- 화면의 부가 정보라 레지스트리가 느릴 때 조회마다
# 타임아웃(registry._TIMEOUT)을 물지 않는다. 넘기면 남은 행은 null(모름)이다.
_DIGEST_BUDGET_SECONDS = 2.0


class ReleaseItem(BaseModel):
    component: str
    tag: str


class ReleaseBody(BaseModel):
    items: list[ReleaseItem]


def _public(row) -> dict:
    # seq는 내부 정렬용 컬럼(누가 head인가)이라 밖으로 새면 안 된다 --
    # routes_builds._detail과 같은 관례다. 화면은 이미 서버가 강제한 순서대로 온
    # 목록을 그대로 그리므로 seq를 쓸 일이 없다.
    out = dict(row)
    out.pop("seq", None)
    # progress는 DaemonSet 회수 시계의 내부 상태다(마지막으로 관찰된 노드 수) --
    # 운영자에게 보여줄 값이 아니고 스키마 계약도 아니다.
    out.pop("progress", None)
    # 저장 값은 재배포 표지(난수)라 밖에는 재배포였나만 말한다. NULL = 보통 릴리스(옛 API 가 만든 행도).
    out["redeploy"] = bool(out.get("redeploy"))
    return out


def _observe(runner, spec) -> "dict | None":
    # 설계 §5(1f5f4e5): api Role에 읽기 전용 apps get이 있다(세 워크로드 한정) --
    # 컨트롤러와 같은 get_workload(observe)로 "현재 선언된" spec 을 읽는다.
    # 파드에서 유도하는 대안은 롤링 중 옛/새 파드가 섞여 부정확해 설계가 기각했다.
    try:
        return runner.observe(kind=spec["kind"], name=spec["workload"])
    except ExecutionError:
        # 읽기 실패로 화면 전체가 죽으면 안 된다 -- 레지스트리와 같은 강등 원칙.
        return None


def _current_image(runner, spec) -> "str | None":
    obs = _observe(runner, spec)
    if obs is None:
        return None
    return (obs.get("images") or {}).get(spec["container"])


def _security_drift(component, spec, obs, manifest) -> "list | None":
    """securityContext 드리프트(2026-10-26, BACKLOG 「securityContext 드리프트는 배지가 못 본다」): 라이브 파드 템플릿의
    실효 securityContext 와 동봉 매니페스트 값의 차이. None = 모름(관측 실패·관측에 축 없음·동봉본 못 읽음·비교 대상
    밖 컴포넌트) -- 화면은 아무것도 띄우지 않는다(거짓 경보 금지). [] = 같음, 목록 = 다른 필드들.
    이미지 드리프트와 달리 포탈 롤아웃 직후에도 **생기지 않는다**(롤아웃은 이미지만 patch) -- 뜨면 그 사이트가 40/41 을
    apply 하지 않았거나 누가 손으로 바꿨다는 뜻이다(예: d128 이전 65532 로 굴러 3홉 쓰기 실패)."""
    if component not in SECURITY_COMPONENTS or obs is None:
        return None
    live = (obs.get("security_contexts") or {}).get(spec["container"])
    return security_drift(live, manifest.get(component))


def _tags_for(cache: dict, registry: str, repository: str) -> "list[str] | None":
    # 요청 하나 안에서 리포당 한 번만 레지스트리를 때린다 -- api/controller가 같은
    # dms 리포를 쓰므로 캐시가 없으면 한 화면 갱신에 같은 조회가 두 번 나간다.
    # 요청을 넘어가는 캐시는 두지 않는다(이유는 registry.py 모듈 주석).
    if repository not in cache:
        cache[repository] = fetch_repo_tags(registry, repository)
    return cache[repository]


def _digest_for(cache: dict, registry: str, repository: str, tag: str) -> "tuple[str | None, bool]":
    # 요청 하나 안에서 (리포, 태그)당 한 번만 조회한다 -- 부하 때문만이 아니다: api·controller 가 따로 물으면 그 사이 같은
    # 태그로 push 가 끼어 둘이 다른 내용으로 고정될 수 있다. 값은 registry.manifest_digest_lookup 의 (digest, 없음 확정).
    key = (repository, tag)
    if key not in cache:
        cache[key] = manifest_digest_lookup(registry, repository, tag)
    return cache[key]


def _may_be_live(live: "str | None", image: str) -> bool:
    """라이브가 이미 이 repo:tag 인가 -- 라이브를 모르면(관측 실패·태그 없는 참조) 「그럴 수 있다」로 본다. 모름을 「다름」으로
    접으면 파드가 그대로인데 Applied 로 닫히거나(digest 까지 같을 때), 태그만으로 patch 돼 고정이 풀린다."""
    return split_image_ref(live)[1] is None or same_repo_tag(live, image)


def _unverifiable(tags, tag: str) -> bool:
    """레지스트리 목록으로 존재를 확인할 수 없는가: 응답 불가(None)거나, 목록이 잘렸고
    (registry.TagList.truncated -- 페이지 상한) 그 안에 없다. 잘린 목록에 없다고 "없다"고
    단정하면 실제로 있는 태그를 잘못 막는다(설계 §7: 잘못된 차단이 잘못된 통과보다 나쁘다)."""
    return tags is None or (tag not in tags and getattr(tags, "truncated", False) is True)


# 「최근 빌드」 표시 상한(행마다) -- 빌드 기록에서 이 리포를 push 한 성공 빌드의 태그.
_BUILT_MAX = 20
_DIGITS = re.compile(r"([0-9]+)")


def _natural_key(tag: str):
    # 숫자 덩어리는 수로 비교한다(d99 < d100 < d166) -- 문자열 순서면 새 태그가 목록 중간에
    # 묻힌다(2026-10-08 리뷰 R4). int() 로 바꾸지 않는다: ASCII 숫자만 숫자로 보고(유니코드 숫자
    # 「²」는 글자), 앞 0 을 뗀 길이 → 글자 순으로 비교한다 -- 자릿수 상한(4300)·변환 오류로 화면
    # 전체가 500 이 될 수 없다. 숫자·글자 덩어리가 같은 자리에서 만나도 비교되게 (종류, 길이, 글자).
    key = []
    for p in _DIGITS.split(tag):
        if p == "":
            continue
        if p.isascii() and p.isdigit():
            n = p.lstrip("0") or "0"
            key.append((0, len(n), n))
        else:
            key.append((1, 0, p))
    return key


def _recent_builds(repos) -> list:
    """성공한 최근 빌드(최신 먼저). 요청 하나에 한 번만 읽는다(행마다 다시 읽지 않는다)."""
    try:
        rows = repos.builds.list(limit=200)
    except Exception:
        return []
    return [b for b in rows if b.get("state") == "Succeeded" and isinstance(b.get("finished_at"), str)]


def _order_tags(tags: list, repository: str, builds: list,
                truncated: bool = False) -> "tuple[list, dict]":
    """화면 순서: 이 리포를 push 한 최근 성공 빌드의 태그(빌드 완료 시각 최신 먼저) → 나머지는
    숫자를 고려한 내림차순. built = {태그: 빌드 완료 시각} -- 레지스트리에 실제로 있는 태그만
    (지운 태그를 「최근 빌드」로 내밀지 않는다). 단 목록이 잘렸으면(truncated) 없다는 것을 모르므로
    빌드 태그를 남긴다 -- 드롭다운이 고르기 전용이라 빠지면 방금 빌드한 태그를 고를 길이 없다(제출은
    _unverifiable 로 검증 안 됨 통과). 제출 검증은 집합 소속이라 순서와 무관하다."""
    present = set(tags)
    built: dict = {}
    for b in sorted(builds, key=lambda r: r["finished_at"], reverse=True):
        if repository not in (b.get("images") or []):
            continue
        tag = effective_tag(b)
        if (tag in present or truncated) and tag not in built:
            built[tag] = b["finished_at"]
            if len(built) >= _BUILT_MAX:
                break
    rest = sorted((t for t in tags if t not in built), key=_natural_key, reverse=True)
    return list(built) + rest, built


@router.get("/api/admin/releases")
def list_releases(request: Request, limit: int = Query(default=50, ge=1, le=200)):
    repos = request.app.state.repos
    return {"current": {c: _public(r) for c, r in repos.releases.current().items()},
            "history": [_public(r) for r in repos.releases.list(limit=limit)]}


@router.get("/api/admin/releases/targets")
def release_targets(request: Request):
    settings = request.app.state.settings
    runner = request.app.state.rollout_runner
    registry_ok = True
    tags_cache: dict = {}
    targets = []
    builds = _recent_builds(request.app.state.repos)
    # 동봉 매니페스트는 요청마다 읽는다(수 KB, fail-soft -- routes_metrics.metrics_infra 와 같은 판단).
    manifest_sc = manifest_security_contexts()
    for component in ROLLOUT_ORDER:
        spec = COMPONENTS[component]
        obs = _observe(runner, spec)
        tags = _tags_for(tags_cache, settings.build_registry, spec["repository"])
        if tags is None:
            # 화면은 살리되 "태그 목록이 비어 보이는 것"이 레지스트리 장애 때문임을
            # 운영자가 알 수 있어야 한다 -- 빈 목록만 주면 선택지가 없는 것과 구분이 안 된다.
            registry_ok = False
        ordered, built = _order_tags(tags or [], spec["repository"], builds,
                                     truncated=getattr(tags, "truncated", False) is True)
        targets.append({
            "component": component, "kind": spec["kind"],
            "workload": spec["workload"], "container": spec["container"],
            "repository": spec["repository"],
            # 라이브 글자 그대로(포탈 릴리스 뒤에는 `:<tag>@sha256:…`) -- 태그는 화면이 떼어 읽는다(lib/imageRef.ts).
            "current_image": (obs.get("images") or {}).get(spec["container"]) if obs else None,
            "tags": ordered, "built": built,
            "tags_truncated": getattr(tags, "truncated", False) is True,
            "security_drift": _security_drift(component, spec, obs, manifest_sc),
        })
    # 넷째 행: 잡 이미지(슬라이스 35). current 는 유효값(DB→env) -- 화면의 "현재"가
    # 실제 다음 잡이 쓸 이미지와 갈리면 재배포 판정(_may_be_live)이 거짓말을 한다.
    ji_tags = _tags_for(tags_cache, settings.build_registry, _JOB_IMAGE_REPO)
    if ji_tags is None:
        registry_ok = False
    ji_ordered, ji_built = _order_tags(ji_tags or [], _JOB_IMAGE_REPO, builds,
                                       truncated=getattr(ji_tags, "truncated", False) is True)
    targets.append({
        "component": JOB_IMAGE_COMPONENT, "kind": "ConfigOverride",
        "workload": "control_state", "container": "-",
        "repository": _JOB_IMAGE_REPO,
        # 빈 문자열(env 미설정·DB 미설정)은 None 으로 접는다 -- metrics 의
        # job_image.live 와 같은 규칙("비교 불가"와 "빈 값"을 섞지 않는다).
        "current_image": resolve_job_image(request.app.state.repos.control,
                                           settings) or None,
        "tags": ji_ordered, "built": ji_built,
        "tags_truncated": getattr(ji_tags, "truncated", False) is True,
        "security_drift": None,          # 워크로드가 아니다(DB 오버라이드) -- 비교할 securityContext 가 없다
    })
    # 라이브가 고정된 digest 와, 레지스트리에서 지금 그 태그가 가리키는 digest(같은 태그로 다시 빌드했으면 다르다). 행을
    # 다 만든 뒤 따로 도는 이유: 예산이 digest 조회만 재야 한다(앞의 k8s 관찰·태그 목록이 느린 것과 섞이지 않게).
    digests: dict = {}
    deadline = time.monotonic() + _DIGEST_BUDGET_SECONDS
    for t in targets:
        repo, tag, t["live_digest"] = split_image_ref(t["current_image"])
        t["tag_digest"] = None
        # 태그 목록조차 못 읽은 리포는 더 묻지 않고, 다른 레지스트리의 라이브는 이 레지스트리의 같은 이름 태그와 무관하다.
        if (tag is None or tags_cache[t["repository"]] is None
                or repo != f"{settings.build_registry}/{t['repository']}"
                or time.monotonic() >= deadline):
            continue
        t["tag_digest"] = _digest_for(digests, settings.build_registry, t["repository"], tag)[0]
    return {"targets": targets, "registry_ok": registry_ok}


def _digest_from_history(repos, image, *, repository, tag) -> "str | None":
    """레지스트리에 물을 수 없을 때의 digest: 이 이미지(<reg>/<repo>:<tag>)를 마지막으로 적용한 릴리스가 고정한 값. 그 릴리스가
    끝난 뒤 포탈에서 같은 태그를 다시 빌드해 성공했으면 옛 빌드라 쓰지 않는다. 롤아웃 도중 끝난 재빌드·실패로 남은 빌드(일부만 push)·
    build-and-push.sh 빌드는 알아보지 못한다 -- 그때 뜨는 것은 마지막으로 실제 돌던 빌드이고, 이력 행의 digest 가 어느 것인지 말한다."""
    last = repos.releases.last_applied(image)
    if last is None:
        return None
    for b in repos.builds.list(limit=200):
        if (b["state"] == "Succeeded" and effective_tag(b) == tag and repository in b["images"]
                and (b.get("finished_at") is None or b["finished_at"] >= last["applied_at"])):
            return None
    return last["digest"]


@router.post("/api/admin/releases", status_code=202)
def submit_releases(body: ReleaseBody, request: Request,
                    identity: Identity = Depends(require_session_admin)):
    reject_when_maintenance(request)
    repos = request.app.state.repos
    settings = request.app.state.settings
    runner = request.app.state.rollout_runner
    if not body.items:
        raise HTTPException(status_code=422, detail="unknown_component")
    seen = set()
    for item in body.items:
        # 중복 component도 여기로 -- 한 배치에 같은 워크로드 패치 2건은 뒤가 앞을
        # 조용히 덮어 순서 의미가 깨진다.
        if ((item.component not in COMPONENTS
             and item.component != JOB_IMAGE_COMPONENT)
                or item.component in seen):
            raise HTTPException(status_code=422, detail="unknown_component")
        seen.add(item.component)
    # 빠른 거절(fail-fast) -- 진짜 가드는 create_batch의 트랜잭션 안에 있다.
    # 잡 이미지 단독 제출에도 이 가드를 유지한다: 진행 중 롤아웃과 기술적 충돌은
    # 없지만, "릴리스 화면의 적용은 한 번에 하나"라는 운영 규칙을 단순하게 지킨다.
    if repos.releases.active():
        raise HTTPException(status_code=409, detail="rollout_in_progress")
    building = repos.builds.active()
    tags_cache: dict = {}
    digests: dict = {}
    unverified: list[str] = []
    unpinned: list[str] = []
    # 건너뛴 이유(이벤트 문구) -- 레지스트리 무응답과 잘린 목록(페이지 상한)은 운영자가 할 일이 다르다.
    skipped_because: set = set()
    # 잡 이미지 항목(슬라이스 35)은 검증은 같고 적용만 갈라진다 -- 워크로드 경로(create_batch→컨트롤러
    # patch)에 태우면 ROLLOUT_ORDER 정렬에서 죽는다.
    records = []
    job_image_records = []
    for item in body.items:
        is_job_image = item.component == JOB_IMAGE_COMPONENT
        spec = None if is_job_image else COMPONENTS[item.component]
        repository = _JOB_IMAGE_REPO if is_job_image else spec["repository"]
        tag = (item.tag or "").strip()
        if not _TAG_RE.fullmatch(tag):
            raise HTTPException(status_code=422, detail="unknown_tag")
        # 빌드는 이미지를 하나씩 push 한다(build_manifests) -- 같은 태그를 다시 빌드하는 도중에 릴리스하면 어떤 리포는 새
        # 내용, 어떤 리포는 옛 내용으로 고정돼 섞인다. 새 태그라면 아직 없는 리포가 unknown_tag 로 막아 주지만, 이미 있던
        # 태그에는 그 보호가 없다(2026-12-12).
        if (building is not None and effective_tag(building) == tag
                and repository in building["images"]):
            raise HTTPException(status_code=409, detail="release_tag_building")
        tags = _tags_for(tags_cache, settings.build_registry, repository)
        unverifiable = _unverifiable(tags, tag)
        if not unverifiable and tag not in tags:
            raise HTTPException(status_code=422, detail="unknown_tag")
        # 모든 릴리스를 digest 로 고정한다(2026-12-12). 매니페스트가 전부 IfNotPresent 라 태그만 쓰면 같은 태그의 옛 이미지를
        # 캐시한 노드는 옛 내용으로 뜨는데 이미지 글자는 목표와 같아 Applied 로 닫힌다. 「전에 쓴 태그만」 고정하는 것으로는
        # 모자란다 -- 설치기·오버레이·다른 컴포넌트의 릴리스로 캐시된 태그는 이 이력에 없다.
        digest, absent = _digest_for(digests, settings.build_registry, repository, tag)
        if absent:
            raise HTTPException(status_code=422, detail="unknown_tag")
        image = f"{settings.build_registry}/{repository}:{tag}"
        if is_job_image:
            # 유효값(DB→env) 기준 -- 화면의 "현재"와 같은 값이라 사용자가 보는 것과 판정이 갈리지 않는다.
            # 빈 값은 모름이 아니라 「설정 안 됨」이다.
            live = resolve_job_image(repos.control, settings)
            redeploy = bool(live) and _may_be_live(live, image)
        else:
            redeploy = _may_be_live(_current_image(runner, spec), image)
        if digest is None:
            # 같은(또는 같을 수 있는) 태그인데 지금 내용을 모르면 거절한다 -- 태그만으로 patch 하면 고정이 풀리고 노드마다
            # 캐시된 옛 내용이 섞인다.
            if redeploy:
                raise HTTPException(status_code=409, detail="release_digest_unavailable")
            # 레지스트리가 통째로 답하지 않으면(장애 중의 되돌림) 전에 그 태그로 적용한 digest 로 고정한다 -- digest 로 받은 이미지는
            # 노드 캐시에 태그 이름이 없어, 태그만 쓰면 캐시가 있어도 pull 하다 멈춘다.
            if tags is None:
                digest = _digest_from_history(repos, image, repository=repository, tag=tag)
            # 그것도 없으면 확실히 다른 태그라 태그만으로 통과시키고 잘못된 태그는 patch 후 ImagePullBackOff로 드러나게 한다
            # (잘못된 차단보다 낫다, 설계 §7). 침묵하지는 않는다(슬라이스 28): 응답의 unpinned 와 이벤트가 말한다.
            if digest is None:
                unpinned.append(item.component)
            # 태그 목록으로도 확인 못 했으면 존재 자체가 미확인이다(digest 를 레지스트리에서 읽었다면 있는 태그다).
            if unverifiable:
                unverified.append(item.component)
                skipped_because.add("registry silent" if tags is None else "tag list truncated")
        if digest is not None:
            image = f"{image}@{digest}"
        (job_image_records if is_job_image else records).append(
            {"component": item.component, "image": image, "tag": tag,
             "digest": digest, "redeploy": redeploy})
    rows = []
    if records:
        try:
            # 감사 로그는 create_batch가 트랜잭션 안에서 직접 쓴다(mutation_class="release")
            # -- 여기서 또 쓰면 같은 제출이 감사 로그에 두 번 나타난다.
            rows = repos.releases.create_batch(items=records, actor=audit_actor(identity))
        except DomainValidationError as e:
            # 사전 체크와 이 사이의 경합 창 -- 트랜잭션 안 가드가 잡는다.
            raise HTTPException(status_code=409, detail=e.reason_code)
    # 잡 이미지는 워크로드 배치가 **성립한 뒤** 적용한다 -- 배치가 409 로 거절되면
    # 아무것도 변하지 않아야 한다("반은 적용된 제출"을 만들지 않는다). DB UPDATE 라
    # 여기서 실패할 실질 경로가 없고, 적용 즉시 다음 잡부터 새 이미지다.
    for rec in job_image_records:
        repos.control.set_job_image(rec["image"], actor=audit_actor(identity))
        rows.append(repos.releases.record_applied(**rec, actor=audit_actor(identity)))
    if unverified:
        # create_batch 성공 **뒤에만** 기록한다 -- 거절된 제출(422/409)은 커밋된
        # 것이 없으므로 "건너뛰고 통과시켰다"는 사실이 성립하지 않는다. 이벤트는
        # 포탈에 안 뜨는 영속 흔적(관리자 이벤트 화면 없음 -- db_reconnected 와
        # 같은 계층)이고, 즉시 가시 채널은 아래 tag_verified 플래그 + 포탈 배너다.
        unverified_reason = " + ".join(sorted(skipped_because))
        repos.observability.record_event(
            component="api", severity="warning",
            event_type="release_tag_unverified",
            message=f"{unverified_reason}; unverified={','.join(unverified)}",
            payload={"components": unverified, "reason": unverified_reason})
    if unpinned:
        # 「태그가 있는지 모름」과 다른 사실이다 -- 태그는 확인됐어도 digest 를 못 읽으면 노드가 캐시한 같은 태그의 옛
        # 이미지로 뜰 수 있다.
        repos.observability.record_event(
            component="api", severity="warning", event_type="release_unpinned",
            message=f"digest unavailable; unpinned={','.join(unpinned)}",
            payload={"components": unpinned,
                     "tags": {r["component"]: r["tag"] for r in records + job_image_records
                              if r["digest"] is None}})
    return {"items": [_public(r) for r in rows], "tag_verified": not unverified,
            "unpinned": unpinned}
