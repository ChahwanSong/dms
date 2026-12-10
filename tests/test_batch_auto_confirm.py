"""배치 자동 확인(2026-10-11 사용자 결정 -- "단일 sync 는 승인 필요, 배치 sync 는 자동 승인을 옵션으로(기본 false)",
자격 = 특권 세션 관리자만; rm 은 2026-10-21 사용자 요청 「Rm 배치작업에서 sync와 마찬가지로 … 자동 확인 하는 옵션」).

1) 켜기: 생성(특권 3중 게이트) 또는 종단 배치의 실행 설정 변경에서만 -- 명시 true 만(StrictBool), sync·rm 만
   (domain.auto_confirmable). rm 은 「되돌릴 수 없음」 동의(acknowledge_irreversible: true)까지 -- 없으면 422
   batch_rm_auto_confirm_ack_required. 켠 사람이 auto_confirm_by 로 남고 감사 행(생성: auto_confirm_on, 실행 설정:
   execution_settings)에 rm 동의가 남는다. 끄기: :auto-confirm-off(어느 상태에서나, require_admin -- 실행을 줄이기만 한다).
2) 동작: PreviewReady 에서 orchestrator 가 사람의 「배치 확인」과 **같은 저장소 함수**(회차·Queued CAS + 도장 + 감사)를
   부른다. 도장·Running 분기 규칙은 그대로라 확인은 여전히 그 회차의 미리보기 전부를 대표한다.
3) 보류: 확인 직전 켠 사람이 특권 목록 밖·비관리자·비활성이거나 옵션이 지금 규칙에 어긋나면 확인 대기에 남는다(사람이
   누른다) -- 경고 이벤트는 회차마다 한 번, 상세 GET 이 같은 술어로 사유를 싣는다.
4) 단건 sync 는 그대로 사람이 컨펌한다(이 경로 밖).
"""
import json

import pytest
from fastapi.testclient import TestClient

from dms.batch_orchestrator import AUTO_CONFIRM_ACTOR, BatchOrchestrator, auto_confirm_hold
from dms.config import Settings
from dms.domain import DataJobState, RequestState, auto_confirmable
from dms.repositories import Repositories

TOKEN = {"Authorization": "Bearer tok-shared"}
SYNC_ITEM = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}
SCAN_ITEM = {"storage": "s1", "target": "a"}
RM_ITEM = {"storage": "s1", "target": "old"}
RM_OPTIONS = {"recursive": True}


class _S:
    preview_ttl_seconds = 900
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})


def _app(db, **overrides):
    from dms.api.app import create_app
    base = {"DMS_DATABASE_URL": "unused", "DMS_SHARED_TOKEN": "tok-shared",
            "DMS_ADMIN_TOKEN": "tok-admin", "DMS_SESSION_SECRET": "sess",
            "DMS_ALLOW_PRIVILEGED_REQUESTERS": "true", "DMS_PRIVILEGED_REQUESTERS": "ops", **overrides}
    return create_app(Settings.from_env(base), db)


def _login(client, username, role="admin"):
    # from_env 앱은 라이브 자세(비밀번호 봉인 필수) -- 로그인은 봉인해 보낸다.
    from dms.api.password_transport import seal_with_info
    if client.app.state.repos.accounts.get(username) is None:
        client.app.state.repos.accounts.create(username, "p", role, actor="t")
    info = client.get("/api/auth/transport-key").json()
    r = client.post("/api/auth/login", json={
        "username": username,
        "password_enc": seal_with_info(info, "p", purpose="login", username=username)})
    assert r.status_code == 200, r.text


def _ops(repos, role="admin"):
    if repos.accounts.get("ops") is None:
        repos.accounts.create("ops", "p", role, actor="t")


def _batch(repos, *, status="PreviewReady", auto_by="ops", n=1, op="sync", options=None):
    item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, SCAN_ITEM)
    items = [{**item, ("destination" if op == "sync" else "target"): f"d{i}"} for i in range(n)]
    if options is None:
        options = RM_OPTIONS if op == "rm" else {}
    return repos.batches.create(operation=op, requester_id="ops", actor="ops", max_concurrency=2,
                                options=options, items=items, note=None, status=status,
                                auth_method="session", auto_confirm_by=auto_by)


def _confirmpending_child(repos, bid, seq=0, fp="sha256:fp", expires="2099-01-01T00:00:00Z"):
    """배치 항목 seq 를 materialize 하고 자식 잡을 ConfirmPending 으로 만든다(미리보기 완료 시뮬)."""
    rid = repos.requests.create(operation="sync", requester_id="ops", actor="ops", resource_key=f"k-{bid}-{seq}",
                                payload=dict(SYNC_ITEM), priority="mid", batch_id=bid, auth_method="session")
    repos.batches.set_item_materialized(bid, seq, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination="b", options={},
                                     tool="dsync", worker_pool={}, precondition={}, actor="planner")
    repos.data_jobs.set_preview(jid, fingerprint=fp, expires_at=expires, artifact_uri="x",
                                summary={"files": 42, "bytes": None, "returncode": 0})
    repos.data_jobs.set_job_state(jid, DataJobState.CONFIRM_PENDING, actor="stepper")
    return rid, jid


def _rm_confirmpending_child(repos, bid, seq=0, fp="sha256:rm", files=6, expires="2099-01-01T00:00:00Z"):
    """rm 배치 항목 seq 의 자식을 drm --dryrun 미리보기 완료(ConfirmPending)로 만든다(files = 지울 항목 수)."""
    target = repos.batches.get_item(bid, seq)["payload"]["target"]
    rid = repos.requests.create(operation="rm", requester_id="ops", actor="ops", resource_key=f"k-{bid}-{seq}",
                                payload={"storage": "s1", "target": target, "options": dict(RM_OPTIONS)},
                                priority="mid", batch_id=bid, auth_method="session")
    repos.batches.set_item_materialized(bid, seq, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="rm", priority="mid", storage_name="s1", target=target,
                                     options=dict(RM_OPTIONS), tool="drm", worker_pool={}, precondition={},
                                     actor="planner")
    repos.data_jobs.set_preview(jid, fingerprint=fp, expires_at=expires, artifact_uri="x",
                                summary={"files": files, "bytes": None, "returncode": 0})
    repos.data_jobs.set_job_state(jid, DataJobState.CONFIRM_PENDING, actor="stepper")
    return rid, jid


def _events(db, event_type):
    return db.query("SELECT severity, message FROM events WHERE event_type = :t", {"t": event_type})


def _audit(db, operation):
    return db.query("SELECT target_key, actor, before_state, after_state FROM audit_log "
                    "WHERE mutation_class = 'batch' AND operation = :o", {"o": operation})


# --- 1) 켜기·끄기 API ----------------------------------------------------------------------------------------------

def test_create_records_who_turned_auto_confirm_on_and_default_is_off(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    base = {"operation": "sync", "max_concurrency": 1, "items": [SYNC_ITEM]}
    on = client.post("/api/admin/batches", json={**base, "auto_confirm": True})
    off = client.post("/api/admin/batches", json=base)
    assert on.status_code == 202 and off.status_code == 202, (on.text, off.text)
    b_on = client.get(f"/api/admin/batches/{on.json()['batch_id']}").json()
    b_off = client.get(f"/api/admin/batches/{off.json()['batch_id']}").json()
    assert (b_on["auto_confirm"], b_on["auto_confirm_by"]) == (True, "ops")
    assert (b_off["auto_confirm"], b_off["auto_confirm_by"]) == (False, None)     # 생략 = 꺼짐(기본)
    assert b_off["auto_confirm_hold"] is None


def test_create_accepts_only_an_explicit_boolean_and_only_for_sync(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    base = {"operation": "sync", "max_concurrency": 1, "items": [SYNC_ITEM]}
    for bad in ("yes", 1, "true", None):
        r = client.post("/api/admin/batches", json={**base, "auto_confirm": bad})
        assert r.status_code == 422, (bad, r.text)
    r = client.post("/api/admin/batches", json={"operation": "scan", "max_concurrency": 1, "items": [SCAN_ITEM],
                                                 "auto_confirm": True})
    assert r.status_code == 422 and r.json()["detail"] == "auto_confirm_sync_only"
    # scan 에 false 는 무해(종전 본문 그대로 받는다)
    r = client.post("/api/admin/batches", json={"operation": "scan", "max_concurrency": 1, "items": [SCAN_ITEM],
                                                 "auto_confirm": False})
    assert r.status_code == 202, r.text
    assert db.query("SELECT COUNT(*) AS n FROM batches WHERE auto_confirm_by IS NOT NULL")[0]["n"] == 0


def test_token_and_admin_outside_allowlist_cannot_create_an_auto_confirm_batch(db):
    client = TestClient(_app(db))
    body = {"operation": "sync", "max_concurrency": 1, "items": [SYNC_ITEM], "auto_confirm": True}
    r = client.post("/api/admin/batches", json=body, headers=TOKEN)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    _login(client, "other")                                            # 관리자지만 특권 목록 밖
    r = client.post("/api/admin/batches", json=body)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0


def test_execution_settings_turn_auto_confirm_on_and_off_on_a_terminal_batch(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos, status="Completed", auto_by=None)
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": True})
    assert r.status_code == 200 and r.json()["auto_confirm"] is True and r.json()["auto_confirm_by"] == "ops"
    rows = _audit(db, "execution_settings")
    assert len(rows) == 1 and json.loads(rows[0]["after_state"]) == {"auto_confirm_by": "ops"}
    assert json.loads(rows[0]["before_state"]) == {"auto_confirm_by": None}
    # 이미 켜져 있으면 변경 없음(감사 행도 없다)
    assert client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": True}).status_code == 200
    assert len(_audit(db, "execution_settings")) == 1
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": False})
    assert r.status_code == 200 and r.json()["auto_confirm"] is False and r.json()["auto_confirm_by"] is None
    assert len(_audit(db, "execution_settings")) == 2
    # null 은 뜻이 없다(options 와 같다), 비 bool 은 모양 오류
    assert client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": None}).json()["detail"] == "invalid_option"
    assert client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": "yes"}).status_code == 422


def test_execution_settings_auto_confirm_keeps_the_existing_gates(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _ops(repos)
    done = _batch(repos, status="Completed", auto_by=None)
    scan = _batch(repos, status="Completed", auto_by=None, op="scan")
    live = _batch(repos, status="Previewing", auto_by=None)
    r = client.patch(f"/api/admin/batches/{done}/execution", json={"auto_confirm": True}, headers=TOKEN)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    _login(client, "ops")
    assert client.patch(f"/api/admin/batches/{scan}/execution",
                        json={"auto_confirm": True}).json()["detail"] == "auto_confirm_sync_only"
    # 진행 중 배치는 켤 수 없다(종단 한정 -- 미리보기를 이미 시작한 회차에 사후 동의를 얹지 않는다)
    assert client.patch(f"/api/admin/batches/{live}/execution",
                        json={"auto_confirm": True}).json()["detail"] == "batch_settings_locked"
    assert all(repos.batches.get(b)["auto_confirm_by"] is None for b in (done, scan, live))


def test_auto_confirm_off_works_in_any_state_is_idempotent_and_audited(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _ops(repos)
    for status in ("Previewing", "PreviewReady", "Running", "Completed"):
        bid = _batch(repos, status=status)
        # 실행을 줄이기만 하는 라우트 -- 공유 토큰도 끌 수 있다(require_admin, 취소와 같은 규칙)
        r = client.post(f"/api/admin/batches/{bid}:auto-confirm-off", headers=TOKEN)
        assert r.status_code == 200 and r.json()["auto_confirm"] is False, (status, r.text)
        assert repos.batches.get(bid)["status"] == status                  # 상태는 그대로
    rows = _audit(db, "auto_confirm_off")
    assert len(rows) == 4 and all(json.loads(r["before_state"]) == {"auto_confirm_by": "ops"} for r in rows)
    assert {r["actor"] for r in rows} == {"shared-token"}
    r = client.post(f"/api/admin/batches/{bid}:auto-confirm-off", headers=TOKEN)   # 이미 꺼짐 -- 쓰지 않는다
    assert r.status_code == 200 and len(_audit(db, "auto_confirm_off")) == 4
    assert client.post("/api/admin/batches/nope:auto-confirm-off", headers=TOKEN).status_code == 404


# --- 2) orchestrator 자동 확인 ---------------------------------------------------------------------------------------

def test_previewready_auto_batch_is_confirmed_by_the_same_gate_and_stamped(db):
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, n=2)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    repos.batches.set_item_status(bid, 1, "Rejected")
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] == "sha256:fp"          # 사람 확인과 같은 도장
    rows = _audit(db, "confirm")
    assert len(rows) == 1 and rows[0]["actor"] == AUTO_CONFIRM_ACTOR and rows[0]["target_key"] == bid
    after = json.loads(rows[0]["after_state"])
    assert after["auto_confirm_by"] == "ops" and after["previewed"] == 1 and after["items"] == 2
    assert after["stamped"] == 1 and after["preview_round"] == 0
    assert [e["severity"] for e in _events(db, "batch_auto_confirmed")] == ["info"]
    orch.run_once()                                                     # 다음 틱: 도장 찍힌 자식을 실행
    assert repos.data_jobs.get_job(jid)["state"] == DataJobState.EXECUTING.value


def test_auto_confirm_audit_has_the_same_preview_file_keys_as_a_human_confirm(db):
    # 2026-10-21 리뷰: 자동 확인은 자기 요약을 따로 만들어 files_total·files_unknown 이 빠졌다 -- 「같은 confirm, 같은 기록」.
    # 사람의 확인과 같은 함수(batch_orchestrator.preview_files)·같은 입력이다. null≠0: 모르는 항목은 합에 넣지 않고 센다.
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, n=3)
    _rid, j0 = _confirmpending_child(repos, bid, 0)                      # files 42
    _rid, j1 = _confirmpending_child(repos, bid, 1)
    _rid, j2 = _confirmpending_child(repos, bid, 2)
    db.execute("UPDATE data_jobs SET preview_summary = :s WHERE job_id = :j",
               {"s": json.dumps({"files": 0, "bytes": None, "returncode": 0}), "j": j1})       # 0 은 아는 값
    db.execute("UPDATE data_jobs SET preview_summary = :s WHERE job_id = :j",
               {"s": json.dumps({"files": None, "bytes": None, "returncode": 0}), "j": j2})    # 모름
    db.execute("UPDATE data_jobs SET preview_summary = :s, tool = 'nsync' WHERE job_id = :j",
               {"s": json.dumps({"files": 42, "bytes": None, "returncode": 0, "tool": "nsync"}), "j": j0})
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    after = json.loads(_audit(db, "confirm")[0]["after_state"])
    assert (after["files_total"], after["files_unknown"]) == (42, 1)
    # d192 도구별 합도 사람의 확인과 같은 키(같은 preview_files). 도구는 잡 행(job_tool 조인)이 권위다 -- summary 에 tool 이
    # 없는 j1(잡 행 dsync)의 0 은 아는 값이라 dsync 키에 들어가고, 모르는 j2 는 어느 도구 합에도 없다.
    assert after["files_by_tool"] == {"nsync": 42, "dsync": 0}

    bid = _batch(repos)                                                  # 하나도 모르면 None(0 이 아니다)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    db.execute("UPDATE data_jobs SET preview_summary = NULL WHERE job_id = :j", {"j": jid})
    BatchOrchestrator(repos, settings=_S()).run_once()
    rows = [json.loads(r["after_state"]) for r in _audit(db, "confirm") if r["target_key"] == bid]
    assert len(rows) == 1 and rows[0]["files_total"] is None and rows[0]["files_unknown"] == 1


def test_a_preview_count_beyond_bigint_is_unknown_and_does_not_wedge_the_orchestrator(db):
    # 2026-12-10(dms-k8s 579f0d55 이식): preview_files 에 상한이 없어, 4300 자리(json.loads·int 문자열 변환 상한) files 둘의 합
    # (4301 자리)이 confirm 감사 행의 dump_json 에서 ValueError -- run_once 가 배치별로 감싸지 않아 매 틱 던지고, 뒤의 멀쩡한 배치까지
    # 확인되지 않았다(미리보기 만료까지). 지금은 data_jobs._as_count 의 BIGINT 상한으로 모름이다(null≠0). ssc 의 경로 바인딩·요청자
    # 자격 단계는 미리보기 생략 배치에만 걸려 이 자동 확인 배치는 k8s 와 같은 길이다.
    repos = Repositories(db)
    _ops(repos)
    bad = _batch(repos, n=3)
    huge = int("9" * 4300)                                               # 10**4299 둘의 합은 아직 4300 자리라 재현이 안 된다
    for seq, files in ((0, huge), (1, huge), (2, 2 ** 63)):              # 2**63 = BIGINT 상한 + 1 도 모름
        _rid, jid = _confirmpending_child(repos, bad, seq)
        db.execute("UPDATE data_jobs SET preview_summary = :s WHERE job_id = :j",
                   {"s": json.dumps({"files": files, "bytes": None, "returncode": 0}), "j": jid})
    good = _batch(repos)                                                 # 뒤(created_at)의 멀쩡한 배치
    _confirmpending_child(repos, good, 0)
    # created_at 은 초 단위이고 list_awaiting_confirm 은 created_at 순뿐이라 같은 초면 순서가 정해지지 않는다 -- good 을 반드시 뒤에
    db.execute("UPDATE batches SET created_at = '2099-01-01T00:00:00Z' WHERE batch_id = :b", {"b": good})
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bad)["status"] == "Running" and repos.batches.get(good)["status"] == "Running"
    after = next(json.loads(r["after_state"]) for r in _audit(db, "confirm") if r["target_key"] == bad)
    assert (after["files_total"], after["files_unknown"], after["files_by_tool"]) == (None, 3, {})

    from dms.batch_orchestrator import preview_files                     # 경계: 상한 그 값은 아는 값
    edge = [{"job_state": "ConfirmPending", "preview_summary": {"files": 2 ** 63 - 1}}]
    assert preview_files(edge)["files_total"] == 2 ** 63 - 1


def test_full_cycle_previewing_to_execution_without_a_human(db):
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, status="Previewing")
    _rid, jid = _confirmpending_child(repos, bid, 0)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    b = repos.batches.get(bid)
    assert (b["status"], b["preview_round"]) == ("PreviewReady", 1)     # 확인 대기 전이는 그대로(회차 +1)
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert json.loads(_audit(db, "confirm")[0]["after_state"])["preview_round"] == 1
    orch.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == DataJobState.EXECUTING.value


def test_batch_without_auto_confirm_still_waits_for_a_human(db):
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, auto_by=None)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once(); orch.run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None
    assert repos.data_jobs.get_job(jid)["state"] == DataJobState.CONFIRM_PENDING.value
    assert _audit(db, "confirm") == []


def test_auto_confirm_does_not_confirm_over_a_queued_item(db):
    # 확인 CAS 의 Queued 둑은 자동 확인에도 그대로다 -- 확인 대기인데 Queued 가 보이면(라우트 복귀를 놓친 경합)
    # 확인하지 않고 Previewing 으로 돌린다(사람 확인 라우트의 reopen_if_queued 와 같은 자가 치유).
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, n=2)
    _rid, jid = _confirmpending_child(repos, bid, 0)                    # 항목 1 은 Queued 그대로
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "Previewing"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None
    assert _audit(db, "confirm") == []


def test_auto_confirm_uses_the_current_round_and_loses_to_a_human_cleanly(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos)
    _confirmpending_child(repos, bid, 0)
    BatchOrchestrator(repos, settings=_S()).run_once()                  # 자동 확인이 먼저
    r = client.post(f"/api/admin/batches/{bid}:confirm", json={"preview_round": 0})
    assert r.status_code == 409 and r.json()["detail"] == "batch_not_confirmable"
    assert len(_audit(db, "confirm")) == 1                              # 확인은 한 번만 기록된다


def test_human_confirm_first_leaves_nothing_for_auto_confirm(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos)
    _confirmpending_child(repos, bid, 0)
    assert client.post(f"/api/admin/batches/{bid}:confirm", json={"preview_round": 0}).status_code == 200
    BatchOrchestrator(repos, settings=_S()).run_once()
    rows = _audit(db, "confirm")
    assert len(rows) == 1 and rows[0]["actor"] == "ops"


def test_re_review_after_adding_an_item_is_auto_confirmed_again(db):
    # 켠 사람의 동의는 배치의 설정이다 -- 항목 추가(특권 게이트)로 Previewing 에 돌아간 배치도 새 회차가 확인 대기가
    # 되면 자동 확인된다. 새 미리보기는 새 도장을 받아야 실행된다(Running 분기 규칙 그대로).
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos)
    _confirmpending_child(repos, bid, 0)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    r = client.post(f"/api/admin/batches/{bid}/items", json=dict(SYNC_ITEM, destination="new"))
    assert r.status_code == 202, r.text
    assert repos.batches.get(bid)["status"] == "Previewing"
    seq = max(i["seq"] for i in repos.batches.list_items(bid))
    _rid2, jid2 = _confirmpending_child(repos, bid, seq, fp="sha256:fp2")
    orch.run_once()                                                     # Previewing → PreviewReady(회차 +1)
    orch.run_once()                                                     # 자동 확인
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.data_jobs.get_job(jid2)["confirmed_fingerprint"] == "sha256:fp2"
    assert [json.loads(r["after_state"])["preview_round"] for r in _audit(db, "confirm")] == [0, 1]


# --- 3) 보류 ------------------------------------------------------------------------------------------------------

def _held_case(db, *, settings=_S(), role="admin", disabled=False, account=True, options=None):
    repos = Repositories(db)
    if account:
        _ops(repos, role=role)
        if disabled:
            db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops'")
    bid = _batch(repos, options=options)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    # 컨트롤러처럼 틱마다 새 인스턴스(controller.py 의 Loop 람다) -- 인스턴스 속성 중복 방지는 매 틱 비었다(리뷰).
    for _ in range(3):
        BatchOrchestrator(repos, settings=settings).run_once()          # 세 틱 -- 경고는 회차마다 한 번
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None
    assert _audit(db, "confirm") == []
    held = _events(db, "batch_auto_confirm_held")
    assert len(held) == 1 and held[0]["severity"] == "warning"
    return auto_confirm_hold(repos, settings, repos.batches.get(bid)), held[0]["message"]


def test_held_when_the_enabler_left_the_privileged_list(db):
    class Off(_S):
        privileged_requesters = frozenset({"someone-else"})
    reason, message = _held_case(db, settings=Off())
    assert reason == "auto_confirm_not_privileged" and "auto_confirm_not_privileged" in message


def test_held_when_privileged_execution_is_turned_off(db):
    # 사이트 전체 특권 실행이 꺼졌으면 켠 사람 탓이 아니다 -- 별도 사유(문구가 다르다).
    class Off(_S):
        allow_privileged_requesters = False
    assert _held_case(db, settings=Off())[0] == "auto_confirm_privileged_disabled"


def test_turning_auto_off_mid_tick_stops_the_confirm(db, monkeypatch):
    # 리뷰 재현(2026-10-11): 틱이 배치를 읽은 뒤(항목을 훑는 동안) 운영자가 「자동 실행 끄기」를 눌러 200 을 받았는데,
    # 루프가 옛 읽기로 확인해 root 로 돌았다. 확인 UPDATE 가 켠 사람을 같은 문장에서 다시 본다 -- 0 행, 확인 대기 그대로.
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    real = repos.batches.list_items

    def list_items_then_off(batch_id):
        rows = real(batch_id)
        repos.batches.disable_auto_confirm(batch_id, actor="ops")
        return rows
    monkeypatch.setattr(repos.batches, "list_items", list_items_then_off)
    BatchOrchestrator(repos, settings=_S()).run_once()
    b = repos.batches.get(bid)
    assert (b["status"], b["auto_confirm"]) == ("PreviewReady", False)
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None
    assert _audit(db, "confirm") == []


def test_demotion_mid_tick_stops_the_confirm(db, monkeypatch):
    # 술어(auto_confirm_hold)를 통과한 뒤 켠 사람이 강등돼도 같은 UPDATE 문장의 계정 조건이 막는다.
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    import dms.batch_orchestrator as orch_mod
    real_hold = orch_mod.auto_confirm_hold

    def hold_then_demote(*a, **kw):
        out = real_hold(*a, **kw)
        db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
        return out
    monkeypatch.setattr(orch_mod, "auto_confirm_hold", hold_then_demote)
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None


@pytest.mark.parametrize("op", ["sync", "rm"])
def test_root_grant_revoked_mid_tick_stops_the_confirm(db, monkeypatch, op):
    # env 목록 밖, 계정 화면 부여로 자격을 얻은 사람이 켠 배치: 술어(auto_confirm_hold) 통과 뒤 부여가 회수되면 같은 UPDATE
    # 문장의 자격 조건이 막는다(2026-10-21 리뷰 재현 -- 예전 절은 역할·활성만 봐 회수가 그 틱의 확인을 못 막았다).
    class NoEnv(_S):
        privileged_requesters = frozenset()
    repos = Repositories(db)
    _ops(repos)
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops'")
    bid = _batch(repos, op=op)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    import dms.batch_orchestrator as orch_mod
    real_hold = orch_mod.auto_confirm_hold

    def hold_then_revoke(*a, **kw):
        out = real_hold(*a, **kw)
        db.execute("UPDATE accounts SET root_granted = NULL WHERE username = 'ops'")
        return out
    monkeypatch.setattr(orch_mod, "auto_confirm_hold", hold_then_revoke)
    BatchOrchestrator(repos, settings=NoEnv()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None


@pytest.mark.parametrize("op", ["sync", "rm"])
def test_root_granted_enabler_outside_env_still_auto_confirms(db, op):
    # 대조: 부여가 서 있으면(env 목록 밖) 자동 확인은 그대로 된다 -- 자격 절이 정당한 경로를 막지 않는다.
    class NoEnv(_S):
        privileged_requesters = frozenset()
    repos = Repositories(db)
    _ops(repos)
    db.execute("UPDATE accounts SET root_granted = 1 WHERE username = 'ops'")
    bid = _batch(repos, op=op)
    _rid, jid = _confirmpending_child(repos, bid, 0)
    BatchOrchestrator(repos, settings=NoEnv()).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] == "sha256:fp"


def test_held_when_the_enabler_is_demoted_disabled_or_missing(db, tmp_path):
    assert _held_case(db, role="user")[0] == "auto_confirm_not_admin"


def test_held_when_the_enabler_is_disabled(db):
    assert _held_case(db, disabled=True)[0] == "auto_confirm_not_admin"


def test_held_when_the_enabler_account_is_gone(db):
    assert _held_case(db, account=False)[0] == "auto_confirm_not_admin"


def test_held_when_options_no_longer_validate(db):
    # 규칙이 바뀐 옛 배치(이름 chown -- 2026-10-01) -- 사람의 확인 라우트도 422 로 거부하는 옵션이다.
    assert _held_case(db, options={"chown": "alice:staff"})[0] == "chown_name_not_supported"


def test_held_auto_batch_can_still_be_confirmed_by_a_human(db):
    class Off(_S):
        privileged_requesters = frozenset({"someone-else"})
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos)
    _confirmpending_child(repos, bid, 0)
    BatchOrchestrator(repos, settings=Off()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert client.post(f"/api/admin/batches/{bid}:confirm", json={"preview_round": 0}).status_code == 200


def test_event_messages_name_the_round_and_the_preview_pass_apart(db):
    # dms-k8s d54 실증 nit ①(2026-12-08 dddb2903, 2026-12-09 ssc 이식): 같은 배치의 이벤트 문구에서 「round N」이 생략 보류
    # (batch_skip_preview_held)는 회차(batch_rounds.round_seq), 자동 확인 보류·자동 확인은 미리보기 차수(batches.preview_round)라 한
    # 실행에 「round 1」과 「round 2」가 같이 찍혔다. 「round N」은 늘 회차, 미리보기 차수는 「preview pass N」으로 가른다.
    class Off(_S):
        privileged_requesters = frozenset({"someone-else"})
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos)
    _confirmpending_child(repos, bid, 0)
    db.execute("UPDATE batches SET preview_round = 2 WHERE batch_id = :b", {"b": bid})
    db.execute("INSERT INTO batch_rounds (batch_id, round_seq, started_at, floor_order, via, actor, requeued) "
               "VALUES (:b, 1, 't', NULL, 'rescan', 'ops', 1)", {"b": bid})
    BatchOrchestrator(repos, settings=Off()).run_once()
    held = _events(db, "batch_auto_confirm_held")
    assert len(held) == 1
    assert held[0]["message"].startswith(f"batch {bid} round 1 (preview pass 2): auto-confirm held "), held
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    done = _events(db, "batch_auto_confirmed")
    assert len(done) == 1
    assert done[0]["message"].startswith(f"batch {bid} round 1 (preview pass 2): auto-confirmed 1/1 "), done
    # 회차 경계가 없는(생성 회차 0) 배치는 round 0 -- 미리보기 차수와 따로 센다
    bid0 = _batch(repos)
    _confirmpending_child(repos, bid0, 0)
    db.execute("UPDATE batches SET preview_round = 1 WHERE batch_id = :b", {"b": bid0})
    BatchOrchestrator(repos, settings=_S()).run_once()
    assert any(e["message"].startswith(f"batch {bid0} round 0 (preview pass 1): auto-confirmed ")
               for e in _events(db, "batch_auto_confirmed"))


def test_batch_detail_reports_the_hold_with_the_same_predicate(db):
    client = TestClient(_app(db, DMS_PRIVILEGED_REQUESTERS="someone-else"))
    repos = client.app.state.repos
    _ops(repos)
    held = _batch(repos)
    fine_app = TestClient(_app(db))
    assert client.get(f"/api/admin/batches/{held}", headers=TOKEN).json()["auto_confirm_hold"] \
        == "auto_confirm_not_privileged"
    assert fine_app.get(f"/api/admin/batches/{held}", headers=TOKEN).json()["auto_confirm_hold"] is None
    # 끝난 배치·꺼진 배치는 판정할 확인이 없다(null)
    done = _batch(repos, status="Completed")
    off = _batch(repos, auto_by=None)
    assert client.get(f"/api/admin/batches/{done}", headers=TOKEN).json()["auto_confirm_hold"] is None
    assert client.get(f"/api/admin/batches/{off}", headers=TOKEN).json()["auto_confirm_hold"] is None


def test_auto_confirmable_is_an_explicit_set():
    # 켜는 라우트·PreviewReady 분기·auto_confirm_hold 가 같은 술어를 쓴다. 명시 집합이라 미지 연산(DB 변조)은 자동 확인하지
    # 않는다 -- 확인 게이트(confirm_gated, 미지 연산도 게이트 쪽)와 같은 fail-closed 결론: 모르는 것은 사람이 누른다.
    assert auto_confirmable("sync") and auto_confirmable("rm")
    for op in ("scan", "mv", "", None, "SYNC", "rm "):
        assert not auto_confirmable(op), op


def test_rm_create_needs_an_explicit_irreversible_ack_to_turn_auto_confirm_on(db):
    # 2026-10-21 사용자 요청: rm 배치도 자동 확인을 켤 수 있다 -- 같은 특권 3중 게이트 + 「되돌릴 수 없음」 동의(명시 true 만).
    client = TestClient(_app(db))
    _login(client, "ops")
    rm = {"operation": "rm", "max_concurrency": 1, "options": dict(RM_OPTIONS), "items": [RM_ITEM]}
    for ack in ({}, {"acknowledge_irreversible": False}, {"acknowledge_irreversible": None}):
        r = client.post("/api/admin/batches", json={**rm, "auto_confirm": True, **ack})
        assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required", (ack, r.text)
    for bad in ("yes", 1, "true"):                                      # 모양 오류(StrictBool) -- 동의로 읽지 않는다
        r = client.post("/api/admin/batches", json={**rm, "auto_confirm": True, "acknowledge_irreversible": bad})
        assert r.status_code == 422, (bad, r.text)
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0
    r = client.post("/api/admin/batches", json={**rm, "auto_confirm": True, "acknowledge_irreversible": True})
    assert r.status_code == 202 and r.json()["status"] == "Previewing", r.text
    b = client.get(f"/api/admin/batches/{r.json()['batch_id']}").json()
    assert (b["auto_confirm"], b["auto_confirm_by"], b["auto_confirm_hold"]) == (True, "ops", None)
    rows = _audit(db, "auto_confirm_on")
    assert len(rows) == 1 and rows[0]["actor"] == "ops" and rows[0]["target_key"] == b["batch_id"]
    assert json.loads(rows[0]["after_state"]) == {"auto_confirm_by": "ops", "operation": "rm",
                                                  "acknowledged_irreversible": True}
    # 끈 rm 생성은 동의를 보지 않는다(종전 본문 그대로), 감사 행도 없다
    r = client.post("/api/admin/batches", json={**rm, "auto_confirm": False})
    assert r.status_code == 202 and len(_audit(db, "auto_confirm_on")) == 1


def test_sync_create_with_auto_confirm_is_audited_without_an_ack(db):
    # 생성에서 켠 자동 확인도 감사 행으로 남는다(2026-10-21) -- sync 는 동의 키가 없다(동의를 받지 않는다).
    client = TestClient(_app(db))
    _login(client, "ops")
    r = client.post("/api/admin/batches", json={"operation": "sync", "max_concurrency": 1, "items": [SYNC_ITEM],
                                                 "auto_confirm": True})
    assert r.status_code == 202, r.text
    rows = _audit(db, "auto_confirm_on")
    assert len(rows) == 1 and json.loads(rows[0]["after_state"]) == {"auto_confirm_by": "ops", "operation": "sync"}


def test_rm_execution_settings_turn_auto_confirm_on_only_with_the_ack(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos, op="rm", status="Completed", auto_by=None)
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required"
    r = client.patch(f"/api/admin/batches/{bid}/execution",
                     json={"auto_confirm": True, "acknowledge_irreversible": False})
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required"
    assert repos.batches.get(bid)["auto_confirm_by"] is None and _audit(db, "execution_settings") == []
    r = client.patch(f"/api/admin/batches/{bid}/execution",
                     json={"auto_confirm": True, "acknowledge_irreversible": True})
    assert r.status_code == 200 and (r.json()["auto_confirm"], r.json()["auto_confirm_by"]) == (True, "ops")
    rows = _audit(db, "execution_settings")
    assert len(rows) == 1
    assert json.loads(rows[0]["after_state"]) == {"auto_confirm_by": "ops", "acknowledged_irreversible": True}
    assert json.loads(rows[0]["before_state"]) == {"auto_confirm_by": None}
    # 이미 켜진 배치에 true 를 다시 실은 저장(다른 설정과 함께)은 아무것도 켜지 않는다 -- 동의를 다시 묻지 않는다.
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": True, "max_concurrency": 3})
    assert r.status_code == 200 and r.json()["max_concurrency"] == 3 and r.json()["auto_confirm_by"] == "ops"
    assert json.loads(_audit(db, "execution_settings")[1]["after_state"]) == {"max_concurrency": 3}
    # 끄기는 동의가 필요 없다(실행을 줄이기만 한다)
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": False})
    assert r.status_code == 200 and r.json()["auto_confirm"] is False
    # 다시 켜는 것은 다시 동의가 필요하다(지난 동의는 그 켜짐에 묶였다)
    r = client.patch(f"/api/admin/batches/{bid}/execution", json={"auto_confirm": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required"


def test_rm_auto_confirm_keeps_the_privilege_gate_and_the_off_switch(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _ops(repos)
    rm = {"operation": "rm", "max_concurrency": 1, "options": dict(RM_OPTIONS), "items": [RM_ITEM],
          "auto_confirm": True, "acknowledge_irreversible": True}
    r = client.post("/api/admin/batches", json=rm, headers=TOKEN)        # 공유 토큰은 켤 수 없다(세션 조건)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    _login(client, "other")                                               # 관리자지만 특권 목록 밖
    r = client.post("/api/admin/batches", json=rm)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0
    bid = _batch(repos, op="rm", status="Previewing")
    r = client.post(f"/api/admin/batches/{bid}:auto-confirm-off", headers=TOKEN)   # 끄기는 누구든(require_admin)
    assert r.status_code == 200 and r.json()["auto_confirm"] is False
    assert json.loads(_audit(db, "auto_confirm_off")[0]["before_state"]) == {"auto_confirm_by": "ops"}


def test_previewready_rm_auto_batch_is_confirmed_by_the_same_gate_and_stamped(db):
    # rm 자동 확인은 사람의 rm 확인과 같은 저장소 함수(회차·Queued CAS + 도장 + 감사) -- 감사 actor system:auto-confirm,
    # 확인한 지울 항목 수(files_total)까지 같은 키. 동의는 루프가 본 적이 없어 싣지 않는다(켤 때의 감사 행에 있다).
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="rm", n=2)
    _rid, j0 = _rm_confirmpending_child(repos, bid, 0, files=5)
    _rid, j1 = _rm_confirmpending_child(repos, bid, 1, fp="sha256:rm1", files=2)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.data_jobs.get_job(j0)["confirmed_fingerprint"] == "sha256:rm"
    assert repos.data_jobs.get_job(j1)["confirmed_fingerprint"] == "sha256:rm1"
    rows = _audit(db, "confirm")
    assert len(rows) == 1 and rows[0]["actor"] == AUTO_CONFIRM_ACTOR and rows[0]["target_key"] == bid
    after = json.loads(rows[0]["after_state"])
    assert (after["files_total"], after["files_unknown"], after["stamped"]) == (7, 0, 2)
    assert after["auto_confirm_by"] == "ops" and after["options"] == RM_OPTIONS
    assert "acknowledged_irreversible" not in after
    assert [e["severity"] for e in _events(db, "batch_auto_confirmed")] == ["info"]
    orch.run_once()                                                     # 다음 틱: 확인 게이트 Running 분기가 실행
    assert {repos.data_jobs.get_job(j)["state"] for j in (j0, j1)} == {DataJobState.EXECUTING.value}


def test_rm_full_cycle_previewing_to_execution_without_a_human(db):
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="rm", status="Previewing")
    _rid, jid = _rm_confirmpending_child(repos, bid, 0)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    b = repos.batches.get(bid)
    assert (b["status"], b["preview_round"]) == ("PreviewReady", 1)
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    orch.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == DataJobState.EXECUTING.value


def test_rm_batch_without_auto_confirm_still_waits_for_a_human(db):
    # 끈 rm 배치(기본) -- auto_confirm_by 가 없는 행은 몇 틱이 지나도 확인 대기 그대로(도장·감사·실행 없음).
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="rm", auto_by=None)
    _rid, jid = _rm_confirmpending_child(repos, bid, 0)
    for _ in range(3):
        BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == DataJobState.CONFIRM_PENDING.value and job["confirmed_fingerprint"] is None
    assert _audit(db, "confirm") == []


def test_rm_auto_confirm_is_held_like_sync_and_a_human_can_still_confirm(db):
    # 보류 의미는 sync 와 같다: 켠 사람이 특권 목록 밖이면 확인 대기에 남고, 사람은 여전히 rm 확인(동의 포함)으로 실행한다.
    class Off(_S):
        privileged_requesters = frozenset({"someone-else"})
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos, op="rm")
    _rid, jid = _rm_confirmpending_child(repos, bid, 0)
    for _ in range(2):
        BatchOrchestrator(repos, settings=Off()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert repos.data_jobs.get_job(jid)["confirmed_fingerprint"] is None
    assert auto_confirm_hold(repos, Off(), repos.batches.get(bid)) == "auto_confirm_not_privileged"
    assert len(_events(db, "batch_auto_confirm_held")) == 1
    r = client.post(f"/api/admin/batches/{bid}:confirm", json={"preview_round": 0})      # 사람도 동의 없이는 안 된다
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_confirm_ack_required"
    r = client.post(f"/api/admin/batches/{bid}:confirm", json={"preview_round": 0, "acknowledge_irreversible": True})
    assert r.status_code == 200, r.text
    assert _audit(db, "confirm")[0]["actor"] == "ops"


def test_rm_auto_confirm_is_held_when_the_recursive_consent_is_gone(db):
    # 옵션 재검증은 사람의 확인(_reject_stale_options)과 같은 함수(validate_batch_options) -- rm 의 recursive 동의까지 본다.
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="rm", options={})
    _rm_confirmpending_child(repos, bid, 0)
    for _ in range(2):
        BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady" and _audit(db, "confirm") == []
    assert auto_confirm_hold(repos, _S(), repos.batches.get(bid)) == "rm_recursive_required"
    assert len(_events(db, "batch_auto_confirm_held")) == 1


def test_rm_re_review_after_adding_an_item_is_auto_confirmed_again(db):
    # sync 와 같은 재검토: 항목 추가(특권 게이트)로 Previewing 에 돌아간 rm 자동 배치는 새 회차가 확인 대기가 되면 다시 자동
    # 확인되고, 새 미리보기는 새 도장을 받아야 실행된다.
    client = TestClient(_app(db))
    _login(client, "ops")
    repos = client.app.state.repos
    bid = _batch(repos, op="rm")
    _rm_confirmpending_child(repos, bid, 0)
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    r = client.post(f"/api/admin/batches/{bid}/items", json={"storage": "s1", "target": "other"})
    assert r.status_code == 202 and r.json()["status"] == "Previewing", r.text
    seq = max(i["seq"] for i in repos.batches.list_items(bid))
    _rid2, jid2 = _rm_confirmpending_child(repos, bid, seq, fp="sha256:rm2")
    orch.run_once()                                                     # Previewing → PreviewReady(회차 +1)
    orch.run_once()                                                     # 자동 확인
    assert repos.batches.get(bid)["status"] == "Running"
    assert repos.data_jobs.get_job(jid2)["confirmed_fingerprint"] == "sha256:rm2"
    assert [json.loads(r["after_state"])["preview_round"] for r in _audit(db, "confirm")] == [0, 1]


def test_rm_auto_confirm_never_runs_an_expired_preview(db):
    # 자동 확인은 도장만 찍는다 -- 만료된 미리보기는 Running 분기가 컨펌하지 않는다(사람 확인과 같은 규칙, stepper 가 거부).
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="rm")
    _rid, jid = _rm_confirmpending_child(repos, bid, 0, expires="2000-01-01T00:00:00Z")
    orch = BatchOrchestrator(repos, settings=_S())
    orch.run_once()
    assert repos.batches.get(bid)["status"] == "Running"
    orch.run_once()
    assert repos.data_jobs.get_job(jid)["state"] == DataJobState.CONFIRM_PENDING.value


def test_a_forged_unknown_operation_row_with_auto_confirm_is_never_confirmed(db):
    # DB 가 신뢰 경계 -- 미지 연산 행에 auto_confirm_by 를 써 넣어도 PreviewReady 분기·auto_confirm_hold 둘 다 거른다.
    repos = Repositories(db)
    _ops(repos)
    bid = repos.batches.create(operation="mv", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               items=[RM_ITEM], note=None, status="PreviewReady", auth_method="session",
                               auto_confirm_by="ops")
    _rm_confirmpending_child(repos, bid, 0)
    assert auto_confirm_hold(repos, _S(), repos.batches.get(bid)) == "auto_confirm_sync_only"
    for _ in range(3):
        BatchOrchestrator(repos, settings=_S()).run_once()
    assert repos.batches.get(bid)["status"] == "PreviewReady"
    assert _audit(db, "confirm") == [] and _events(db, "batch_auto_confirmed") == []


def test_a_forged_scan_row_with_auto_confirm_is_not_confirmed(db):
    # DB 가 신뢰 경계 -- scan 배치 행에 auto_confirm_by 를 직접 써도 확인 경로가 없다(scan 은 확인 단계가 없다).
    repos = Repositories(db)
    _ops(repos)
    bid = _batch(repos, op="scan", status="Running")
    assert auto_confirm_hold(repos, _S(), repos.batches.get(bid)) == "auto_confirm_sync_only"


# --- 4) 단건 sync·rm 은 그대로 사람이 컨펌한다 ------------------------------------------------------------------------

def test_single_sync_job_is_never_auto_confirmed_by_the_orchestrator(db):
    repos = Repositories(db)
    _ops(repos)
    rid = repos.requests.create(operation="sync", requester_id="ops", actor="ops", resource_key="k-single",
                                payload=dict(SYNC_ITEM), priority="mid", auth_method="session")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination="b", options={},
                                     tool="dsync", worker_pool={}, precondition={}, actor="planner")
    repos.data_jobs.set_preview(jid, fingerprint="sha256:x", expires_at="2099-01-01T00:00:00Z",
                                artifact_uri="x", summary={"files": 1})
    repos.data_jobs.set_job_state(jid, DataJobState.CONFIRM_PENDING, actor="stepper")
    BatchOrchestrator(repos, settings=_S()).run_once()
    job = repos.data_jobs.get_job(jid)
    assert job["state"] == DataJobState.CONFIRM_PENDING.value and job["confirmed_fingerprint"] is None


def test_migrate_adds_auto_confirm_by_to_existing_batches(db):
    # 구형 batches 흉내: 새 컬럼을 빼고 재생성 -- 한쪽(CREATE)만 넣으면 기배포 DB 에서만 컬럼이 없다(슬라이스 14 교훈).
    db.execute("DROP TABLE batches")
    db.execute("""CREATE TABLE batches (batch_id TEXT PRIMARY KEY, operation TEXT NOT NULL,
        requester_id TEXT NOT NULL, actor TEXT NOT NULL, status TEXT NOT NULL,
        max_concurrency INTEGER NOT NULL, options TEXT NOT NULL, note TEXT,
        item_count INTEGER NOT NULL DEFAULT 0, succeeded_count INTEGER NOT NULL DEFAULT 0,
        failed_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO batches (batch_id, operation, requester_id, actor, status, max_concurrency, options,
        created_at, updated_at) VALUES ('old', 'sync', 'ops', 'ops', 'PreviewReady', 1, '{}', 'x', 'x')""")
    from dms.migrations import migrate, _column_exists
    migrate(db)
    assert _column_exists(db, "batches", "auto_confirm_by")
    b = Repositories(db).batches.get("old")
    assert b["auto_confirm"] is False and b["auto_confirm_by"] is None     # 기배포 행 = 꺼짐(종전 동작)
