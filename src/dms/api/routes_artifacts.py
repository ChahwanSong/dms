import json
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from .. import job_progress
from ..artifact_base import resolve_artifact_base
from ..execution import ExecutionError
from .artifacts import (ArtifactError, MAX_BYTES, PHASES, job_owner_uid,
                        list_artifacts, open_artifact_fd, open_artifact_stream, read_artifact,
                        read_capped, strip_scheme, stream_artifact_fd, tail_lines)
from .auth import Identity, require_user
from .base_probe import BaseProbe
from .routes_jobs import _owned_job

router = APIRouter()


def _base_uri(request: Request) -> str:
    # 슬라이스 18: 설정 스냅숏이 아니라 DB 우선 해석(설계 §2.1). 읽기 라우트는 잡
    # 행이 아니라 현재 base 로 경로를 조립한다(설계 §1-5) -- base 는 잠금(§2.3)
    # 탓에 잡이 존재하는 한 바뀌지 않으므로 이 조립은 여전히 안전하다.
    return resolve_artifact_base(request.app.state.repos.control, request.app.state.settings)


def _base(request: Request) -> str:
    return strip_scheme(_base_uri(request))


def _probe(request: Request) -> "tuple[str, BaseProbe]":
    """(base 경로, 요청 프로브). 2026-11-23: 「그 잡의 아티팩트 없음(404)」과 「base 접근 불가(503
    artifact_base_unavailable)」를 base 수준 판정으로만 가른다(api/base_probe.py -- 파일 errno 로 가르면 존재 오라클).
    멈춘 마운트면 FS 를 열기 **전에** 503(hung 단락)."""
    uri = _base_uri(request)
    probe = BaseProbe(request.app.state, uri)
    if probe.hung():
        raise HTTPException(status_code=503, detail="artifact_base_unavailable")
    return probe.path, probe


def _owner_uid(job) -> int:
    """아티팩트 소유자 검사의 기준 uid(artifact_files 모듈 docstring). API 가 root
    로 돌아 mode 비트가 장벽이 아니므로, 요청자 uid 가 없는 잡(변조 행 -- 정상
    잡은 planner 가 항상 채우고 stepper 가드가 없는 잡을 종단시킨다)은 열지 않는다
    (fail-closed 404). admin 호출자도 **잡의 요청자** uid 로 비교한다 -- admin 의
    uid 가 아니다."""
    uid = job_owner_uid(job)
    if uid is None:
        raise HTTPException(status_code=404, detail="artifact_not_found")
    return uid


def _expired_at(job) -> "str | None":
    """결과 파일 자동 만료(2026-10-26, artifact_expiry) 표시. 값이 있으면 파일은 정리 루프가 지웠거나 지우는 중이다 --
    열지 않는다(떼어냄 도중의 반쯤 남은 트리를 보이지 않는다). 소유 확인(_owned_job) **뒤에만** 본다: 남의 잡에 410 을
    주면 존재 오라클이 된다."""
    value = job.get("artifacts_expired_at")
    return value if isinstance(value, str) and value else None


def _reject_expired(job) -> None:
    if _expired_at(job) is not None:
        # 410 Gone -- 404(없음·봉쇄 실패와 같은 몸통)와 다른 사실이다: 있었는데 보존 기간이 지나 지웠다.
        raise HTTPException(status_code=410, detail="artifact_expired")


@router.get("/api/user/jobs/{job_id}/artifacts")
def list_job_artifacts(job_id: str, request: Request,
                       identity: Identity = Depends(require_user)):
    job = _owned_job(request, job_id, identity)
    expired = _expired_at(job)
    if expired is not None:
        # 목록은 410 이 아니라 빈 목록 + 만료 표시다 -- 상세 화면은 이 목록 하나로 출력 칩을 그리므로, 오류로 주면
        # 「출력 파일 목록을 불러오지 못했습니다」가 뜬다. retention_days 는 **지금** 설정값(0 = 끔이면 None -- 만료 당시
        # 값은 따로 남기지 않는다).
        days = request.app.state.settings.artifact_retention_days
        return {"entries": [], "truncated": False, "expired_at": expired,
                "retention_days": days if isinstance(days, int) and days > 0 else None}
    owner_uid = _owner_uid(job)
    base, probe = _probe(request)
    try:
        # {"entries": [...], "truncated": bool} — 사용자가 phase 디렉터리 소유자라
        # 항목 수를 묶어야 한다(MAX_ENTRIES). 잘렸는지는 호출자가 알 수 있어야 한다.
        result = list_artifacts(base, job_id, owner_uid=owner_uid)
    except ArtifactError as e:
        raise HTTPException(status_code=422, detail=e.reason_code)
    if not result["entries"] and probe.down:
        # 빈 목록은 「아직 실행 전(phase 디렉터리 없음)」이 정상값이지만, base 자체가 안 보이면 거짓 「출력 없음」이다
        # (2026-11-23 사고 -- 200 빈 목록이 「실행 아티팩트 없음」으로 그려졌다). base 수준 판정이 실패일 때만 503.
        raise HTTPException(status_code=503, detail="artifact_base_unavailable")
    return result


@router.get("/api/user/jobs/{job_id}/artifacts/{phase}/{name}")
def get_job_artifact(job_id: str, phase: str, name: str, request: Request,
                     tail: int | None = Query(default=None, ge=1),
                     identity: Identity = Depends(require_user)):
    job = _owned_job(request, job_id, identity)
    _reject_expired(job)
    owner_uid = _owner_uid(job)
    base, probe = _probe(request)
    try:
        return read_artifact(base, job_id, phase, name, tail=tail, owner_uid=owner_uid)
    except ArtifactError as e:
        if e.reason_code in ("artifact_not_found", "artifact_forbidden"):
            # 봉쇄 실패(탈출 시도)와 단순 미존재는 클라이언트에게 완전히 같아야 한다 —
            # 403/404가 갈리면 팟 안의 임의 절대경로 존재 여부를 캐는 오라클이 된다.
            # (artifact_forbidden은 서버 내부 구분용으로만 남긴다.) base 접근 불가(503)도 같은
            # 프로브(base 수준 -- 이 파일과 무관)라 두 갈래 모두 같은 판정을 받는다.
            if probe.down:
                raise HTTPException(status_code=503, detail="artifact_base_unavailable")
            raise HTTPException(status_code=404, detail="artifact_not_found")
        raise HTTPException(status_code=422, detail=e.reason_code)


NO_STORE = {"Cache-Control": "no-store"}


def _no_store(body: dict) -> JSONResponse:
    return JSONResponse(body, headers=NO_STORE)


@router.get("/api/user/jobs/{job_id}/progress")
def get_job_progress(job_id: str, request: Request, phase: str = Query(default="execution"),
                     identity: Identity = Depends(require_user)):
    """sync 진행률(2026-11-26 설계 §4) -- 러너가 <phase>/progress.json 에 덮어쓰는 스냅숏 하나를 걸러서 돌려준다. 포탈은 요청
    상세의 실행·미리보기 행이 「진행 중」일 때만 부른다(잡 목록·배치 화면은 부르지 않는다). 진행 값은 표시 전용이다.

    열기 사슬은 아티팩트 라우트와 같다(_owned_job → _reject_expired → _owner_uid → _probe → open_artifact_fd -- artifact_files
    모듈 docstring). 파일 없음·사슬 실패(심링크·nlink>1·남의 소유·FIFO)·상한 초과·모양 틀림은 모두 200 {available:false} 한
    몸통이다 -- 폴링 경로에서 「아직 없음」은 정상값이고, 갈래를 응답에 드러내면 존재 오라클이 된다. 그 실패 경로에서만 base 수준
    판정으로 503 artifact_base_unavailable(불변식 16 -- 파일 errno 로 가르지 않는다). 모든 응답(200·422·404·410·503)에
    Cache-Control: no-store -- 폴링 경로라 중간 캐시가 값이나 오류를 붙잡지 않게. 새 사유 코드는 없다. 신선도(age_seconds)는
    서버가 잰다(브라우저 시계 무관, 미래 mtime 은 0)."""
    try:
        job = _owned_job(request, job_id, identity)              # 남의 잡·없는 잡 = 404 job_not_found(기존)
        if phase not in job_progress.PHASES:                     # ("preview", "execution")
            raise HTTPException(status_code=422, detail="invalid_phase")
        _reject_expired(job)                                     # 410 artifact_expired (소유 확인 뒤에만)
        owner_uid = _owner_uid(job)                              # None → 404 artifact_not_found (fail-closed)
        base, probe = _probe(request)                            # 멈춘 마운트 → FS 열기 전 503(hung 단락)
        try:
            fd, st = open_artifact_fd(base, job_id, phase, job_progress.FILE_NAME, owner_uid=owner_uid)
        except ArtifactError:
            if probe.down:                                       # 실패 경로에서만 base 수준 판정(불변식 16)
                raise HTTPException(status_code=503, detail="artifact_base_unavailable")
            return _no_store({"phase": phase, "available": False})
    except HTTPException as e:
        # 사슬의 기존 헬퍼(_owned_job·_reject_expired·_owner_uid·_probe)는 headers 없이 던진다 -- 이 라우트의 모든 오류
        # 응답에도 no-store 를 붙인다(새 HTTPException 을 만들지 않는다 -- 사유 코드 그물과 무관).
        e.headers = {**(e.headers or {}), **NO_STORE}
        raise
    try:
        raw = None if st.st_size > job_progress.READ_MAX_BYTES else read_capped(fd, job_progress.READ_MAX_BYTES + 1)
    except OSError:
        raw = None
    finally:
        os.close(fd)
    snap = job_progress.sanitize(raw)                            # None = 모양이 틀림(상한 초과·비 UTF-8·JSON 깨짐·버전 다름)
    if snap is None:
        return _no_store({"phase": phase, "available": False})
    age = max(0, int(time.time() - st.st_mtime))
    return _no_store({"phase": phase, "available": True, "age_seconds": age, "progress": snap})


@router.get("/api/user/jobs/{job_id}/artifacts/{phase}/{name}/download")
def download_job_artifact(job_id: str, phase: str, name: str, request: Request,
                          identity: Identity = Depends(require_user)):
    job = _owned_job(request, job_id, identity)
    _reject_expired(job)
    owner_uid = _owner_uid(job)
    base, probe = _probe(request)
    try:
        # 봉쇄 사슬은 뷰(read_artifact)와 같은 함수 하나다 — 검사를 통과한 fd 를
        # 그대로 스트림해야 TOCTOU 가 없다(경로 문자열을 두 번 해석하지 않는다).
        fd, size = open_artifact_stream(
            base, job_id, phase, name,
            max_bytes=request.app.state.settings.artifact_download_max_bytes,
            owner_uid=owner_uid)
    except ArtifactError as e:
        if e.reason_code == "artifact_too_large":
            # open_artifact_stream 이 봉쇄 통과 뒤에만 이 코드를 내므로(순서 계약),
            # 413 이 봉쇄 밖 파일의 크기를 캐는 오라클이 될 수 없다.
            raise HTTPException(status_code=413, detail="artifact_too_large")
        if e.reason_code in ("artifact_not_found", "artifact_forbidden"):
            # 뷰 라우트와 body 까지 동일해야 한다 — 라우트 간에 404 가
            # 갈리면 그 차이 자체가 존재 오라클이 된다(503 도 뷰와 같은 base 수준 프로브).
            if probe.down:
                raise HTTPException(status_code=503, detail="artifact_base_unavailable")
            raise HTTPException(status_code=404, detail="artifact_not_found")
        # invalid_phase 등 화이트리스트 거부는 공개 지식이라 오라클이 아니다(뷰와 동일).
        raise HTTPException(status_code=422, detail=e.reason_code)
    # 여기서부터 fd 소유권은 제너레이터가 진다(try/finally close). 헤더 3종이 함께
    # stored-XSS 경로를 닫는다(설계 §2.2): 사용자가 만든 내용을 브라우저가 문서로
    # 렌더하지 않도록 octet-stream + attachment + nosniff — inline 표시 절대 금지.
    # NAME_RE([A-Za-z0-9._-]+)가 따옴표·개행을 구성상 배제해 헤더 인젝션이 불가능하다.
    return StreamingResponse(
        stream_artifact_fd(fd, size),
        media_type="application/octet-stream",
        headers={"Content-Length": str(size),
                 "Content-Disposition": f'attachment; filename="{name}"',
                 "X-Content-Type-Options": "nosniff"})


def _render_log(log, tail):
    """라이브·박제 공통의 표시 상한: tail 줄 수 + MAX_BYTES 바이트 캡.
    None(로그를 얻을 수 없음)은 None 그대로 통과시킨다 -- 빈 문자열("", 정상값인
    빈 로그)과 뭉개면 "모름"이 "비어 있음"으로 둔갑한다(설계 §1-3)."""
    if log is None:
        return None
    if tail is not None:
        log = tail_lines(log, tail)
    if len(log.encode()) > MAX_BYTES:
        log = log.encode()[-MAX_BYTES:].decode("utf-8", errors="replace")
    return log


def _archived_entries(request, job, phase, tail):
    """diag_logs 박제 사본에서 요청 phase 의 항목을 꺼낸다. 없음/불일치는 None.
    깨진 JSON 은 폴백 포기 + 경고 이벤트 -- 깨진 사본으로 응답을 지어내지 않는다
    (설계 §4). get_job 이 SELECT * 라 diag_logs 가 job 행에 이미 실려 있다 --
    추가 쿼리가 없다.

    "깨짐"에는 모양 불일치도 포함한다(entries 가 리스트가 아님·항목이 dict 가
    아님·pod 가 문자열이 아님·log 이 문자열도 null 도 아님): 그대로 렌더하려 들면 TypeError 로 500 이
    되어 **라이브 열람까지 같이 죽는다** -- 폴백 실패가 본 기능을 무너뜨리면
    안 된다."""
    raw = job.get("diag_logs")
    if raw is None:
        return None
    try:
        doc = json.loads(raw)
        entries = doc["entries"]
        archived_phase = doc["phase"]
        if not isinstance(entries, list) or not all(
                isinstance(e, dict) and isinstance(e.get("pod"), str)
                and (e.get("log") is None or isinstance(e.get("log"), str))
                for e in entries):
            raise TypeError("diag_logs entries shape")
    except (ValueError, TypeError, KeyError):
        request.app.state.repos.observability.record_event(
            component="api", severity="warning", event_type="diag_logs_corrupt",
            message=f"job={job['job_id']}", request_id=job.get("request_id"))
        return None
    if archived_phase != phase:
        # 박제는 실패한 그 phase 하나뿐이다 -- 다른 phase 자리에 내밀면 오도한다.
        return None
    return [{"pod": e.get("pod"), "log": _render_log(e.get("log"), tail),
             "truncated": bool(e.get("truncated"))} for e in entries]


@router.get("/api/user/jobs/{job_id}/logs")
def get_job_logs(job_id: str, request: Request, phase: str = Query(default="preflight"),
                 tail: int | None = Query(default=None, ge=1),
                 identity: Identity = Depends(require_user)):
    job = _owned_job(request, job_id, identity)
    if phase not in PHASES:
        raise HTTPException(status_code=422, detail="invalid_phase")
    ref = (job["phase_refs"] or {}).get(phase)
    if not ref:
        # 제출 자체가 실패하면 ref 가 없다(파드가 안 만들어졌다). 그 경우 stepper 가
        # 원문을 diag_logs 에 합성 항목(pod="submit:<phase>")으로 박제하므로(2026-09-15
        # 프로덕션 사고: apiserver 422 사유가 어디에도 없었다) 404 전에 그쪽을 본다.
        archived = _archived_entries(request, job, phase, tail)
        if archived is not None:
            return {"phase": phase, "ref": None, "source": "archived", "entries": archived}
        raise HTTPException(status_code=404, detail="log_ref_not_found")
    try:
        entries = request.app.state.execution_adapter.read_log(ref)
    except ExecutionError as e:
        # 미지 prefix(log_not_available)와 조회 계층 실패(poll_failed) -- null
        # (파드 소실)과 409(조회 오류)를 뭉개지 않는다(설계 §4).
        raise HTTPException(status_code=409, detail=e.reason_code)
    # 3-튜플 (pod, log, waiting_reason) 계약(슬라이스 25 Task 2).
    live = [{"pod": pod, "log": _render_log(log, tail), "waiting_reason": wr}
            for pod, log, wr in entries]
    # 슬라이스 25 §2.5: 라이브 우선, 박제 폴백. 통째로 갈아 끼우는 조건은 "빈 목록 또는 전 항목
    # log=None" -- 빈 문자열은 정상값이라 폴백 조건이 아니다(truthy 검사 금지).
    # 종단 잡 로그는 불변이라 두 소스의 내용 충돌은 없다.
    missing = [e for e in live if e["log"] is None]
    if not live or missing:
        archived = _archived_entries(request, job, phase, tail)
        if archived is not None:
            if len(missing) == len(live):
                return {"phase": phase, "ref": ref, "source": "archived",
                        "entries": archived}
            # 일부만 사라졌다(2026-12-25): nsync 점검은 파드가 둘(pods/<소스>,<목적지>)이라 한쪽이 실패해 잡이 끝나면 아직
            # 돌던 다른 쪽을 job_reclaim 이 지운다. 읽히는 파드는 라이브 그대로 두고, 얻을 수 없는 항목만 **같은 이름**의
            # 박제본으로 채운다. 채운 항목은 archived 로 표시한다 -- 응답의 source 는 "live" 라 항목이 스스로 말해야 한다.
            saved = {a["pod"]: a for a in archived if a["log"] is not None}
            for e in missing:
                copy = saved.get(e["pod"])
                if copy is not None:
                    e.update(log=copy["log"], truncated=copy["truncated"], archived=True)
    return {"phase": phase, "ref": ref, "source": "live", "entries": live}
