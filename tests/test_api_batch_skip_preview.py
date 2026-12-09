"""배치 미리보기 생략(2026-12-08 dms-k8s 사용자 요청 「"미리보기 후 자동 실행" … 미리보기도 skip 하는 기능」, 2026-12-09 ssc
이식) -- 모델·라우트 계약(dms-k8s 3fb89486·55f72f3e 의 tests/test_api_batch_skip_preview.py 를 ssc 픽스처로 옮기고, ssc 고유
두 단계의 시험을 더했다).

1) 켜기: 생성 또는 종단 배치의 실행 설정 변경에서만(특권 3중 게이트 -- 공유 토큰·특권 목록 밖 관리자 403). 명시 true 만
   (StrictBool). 자동 확인의 상위 단계라 결과 자동 실행이 켜져 있어야 하고(422 batch_skip_preview_requires_auto_confirm),
   sync·rm 만(422 skip_preview_sync_rm_only -- 생성의 scan 은 자동 실행 규칙 auto_confirm_sync_only 가 먼저). 파괴적 배치
   (rm·delete sync)는 「미리보기 없이」 동의(acknowledge_skip_preview -- 422 batch_skip_preview_ack_required), rm 은 자동 실행
   소유가 이 사람으로 바뀌는 순간 「되돌릴 수 없음」 동의(acknowledge_irreversible -- 422 batch_rm_auto_confirm_ack_required)도.
   켜면 skip_preview_by = auto_confirm_by = 켠 사람(불변식), 감사 행에 받은 동의가 남는다.
2) 끄기: :skip-preview-off(→ 미리보기 후 자동 실행)·:auto-confirm-off(→ 직접 확인, 둘 다) -- 어느 상태에서나(묘비만 409),
   require_admin, 멱등. 생략이 꺼진 배치의 :auto-confirm-off 감사 모양은 이 기능 전과 같다(test_batch_auto_confirm 의 골든).
3) 상세 GET 의 skip_preview_hold: 켜진 배치의 Previewing·PreviewReady·Running 에서 같은 술어(skip_preview.skip_preview_hold).
4) ssc 고유(이식 설계 §2-7·§2-2):
   - 스토리지 경로 바인딩(batches.skip_preview_binding): 생략을 켜는 순간의 {이름: [mount_path, managed_root]} 를 찍고, 끄는
     모든 곳이 함께 지운다. 생략 칸이 있는 배치는 auto_confirm_hold 가 지금 경로와 대조해 다르면 auto_confirm_storage_changed
     (생략 hold 도 그 값을 물려받는다). 생략 배치의 항목 추가·수정·교체는 바인딩 밖 스토리지면 422
     batch_skip_preview_storage_mismatch. 자동 확인만 켠 배치는 바뀌지 않는다.
   - 배치 요청자 자격 단계: 생략 hold 의 마지막 단계 -- 요청자가 지금 자격 있는 활성 관리자 + 세션 배치가 아니면
     skip_preview_requester_not_privileged(술어 privileged.batch_requester_problem, 스케줄 arm_problem 6단계와 공용).
"""
import json

import pytest
from fastapi.testclient import TestClient

from dms.batch_orchestrator import auto_confirm_hold
from dms.config import Settings
from dms.domain import AUTO_CONFIRMABLE_OPERATIONS, SKIP_PREVIEW_OPERATIONS, skip_previewable
from dms.repositories import Repositories
from dms.skip_preview import SKIP_PREVIEW_OFF, SKIP_PREVIEW_TOOLS, skip_preview_hold

TOKEN = {"Authorization": "Bearer tok-shared"}
SYNC_ITEM = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}
SCAN_ITEM = {"storage": "s1", "target": "a"}
RM_ITEM = {"storage": "s1", "target": "old"}
RM_OPTIONS = {"recursive": True}


def _path(name, root="managed"):
    return [f"/mnt/{name}", f"/mnt/{name}/{root}"]


SYNC_BIND = {"s1": _path("s1"), "s2": _path("s2")}
RM_BIND = {"s1": _path("s1")}


class _S:
    preview_ttl_seconds = 900
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops", "ops2"})


def _seed(repos):
    """항목이 가리키는 스토리지(s1·s2, 교체 시험용 s3) -- 생략을 켜는 순간의 경로 바인딩이 이 행들을 읽는다(없으면
    storage_missing)."""
    for name in ("s1", "s2", "s3"):
        if repos.storages.get(name) is None:
            repos.storages.create(storage_name=name, mount_path=f"/mnt/{name}", managed_root=f"/mnt/{name}/managed",
                                  backend_type="cephfs", actor="t")


def _app(db, **overrides):
    from dms.api.app import create_app
    base = {"DMS_DATABASE_URL": "unused", "DMS_SHARED_TOKEN": "tok-shared",
            "DMS_ADMIN_TOKEN": "tok-admin", "DMS_SESSION_SECRET": "sess",
            "DMS_ALLOW_PRIVILEGED_REQUESTERS": "true", "DMS_PRIVILEGED_REQUESTERS": "ops,ops2", **overrides}
    app = create_app(Settings.from_env(base), db)
    _seed(app.state.repos)
    return app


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


def _account(repos, name="ops", role="admin"):
    if repos.accounts.get(name) is None:
        repos.accounts.create(name, "p", role, actor="t")


def _batch(repos, *, status="Completed", auto_by="ops", skip_by="ops", op="sync", options=None, n=1,
           requester="ops", auth="session", items=None, bind=True):
    """배치 행을 직접 만든다. 생략 칸(skip_by)이 있으면 라우트처럼 그 순간의 스토리지 경로 바인딩도 찍는다(bind=False 면
    찍지 않는다 -- 바인딩 없는 행). 요청자는 기본 ops(특권 목록 + 활성 관리자) + 세션 -- 요청자 단계를 통과한다."""
    from dms.batch_scheduler import storage_binding
    _seed(repos)
    if items is None:
        item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, SCAN_ITEM)
        items = [{**item, ("destination" if op == "sync" else "target"): f"d{i}"} for i in range(n)]
    if options is None:
        options = RM_OPTIONS if op == "rm" else {}
    binding = (storage_binding(repos, [{"payload": it} for it in items])
               if skip_by is not None and bind else None)
    return repos.batches.create(operation=op, requester_id=requester, actor=requester, max_concurrency=2,
                                options=options, items=items, note=None, status=status,
                                auth_method=auth, auto_confirm_by=auto_by, skip_preview_by=skip_by,
                                skip_preview_binding=binding)


def _audit(db, operation):
    return db.query("SELECT target_key, actor, before_state, after_state FROM audit_log "
                    "WHERE mutation_class = 'batch' AND operation = :o ORDER BY id", {"o": operation})


def _create(client, op="sync", **extra):
    item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, SCAN_ITEM)
    body = {"operation": op, "max_concurrency": 1, "items": [item], **extra}
    if op == "rm":
        body.setdefault("options", dict(RM_OPTIONS))
    return client.post("/api/admin/batches", json=body)


def _move(client, name="s1", root="other"):
    """공유 토큰으로 스토리지 경로를 바꾼다(PUT /api/admin/storages 는 require_admin -- 종단 배치는 활성 배치 가드 밖)."""
    r = client.put(f"/api/admin/storages/{name}", headers=TOKEN,
                   json={"mount_path": f"/mnt/{name}", "managed_root": f"/mnt/{name}/{root}",
                         "backend_type": "cephfs", "enabled": True})
    assert r.status_code == 200, r.text


# --- 도메인·술어 -----------------------------------------------------------------------------------------------------

def test_skip_preview_operations_are_a_subset_of_auto_confirm_and_match_the_tool_table():
    # 생략은 자동 실행의 상위 단계다 -- 생략 집합 ⊆ 자동 확인 집합. 승인 SQL 의 도구 표도 같은 연산 집합이다.
    assert SKIP_PREVIEW_OPERATIONS <= AUTO_CONFIRMABLE_OPERATIONS
    assert set(SKIP_PREVIEW_TOOLS) == set(SKIP_PREVIEW_OPERATIONS)
    assert skip_previewable("sync") and skip_previewable("rm")
    for op in ("scan", "mv", "", None):
        assert not skip_previewable(op)


def test_skip_preview_hold_matrix(db):
    repos = Repositories(db)
    _account(repos)
    ok = repos.batches.get(_batch(repos, status="Previewing"))
    assert ok["skip_preview_binding"] == SYNC_BIND
    assert skip_preview_hold(repos, _S(), ok) is None
    assert skip_preview_hold(repos, _S(), {**ok, "skip_preview_by": None}) == SKIP_PREVIEW_OFF == "skip_preview_off"
    assert skip_preview_hold(repos, _S(), {**ok, "operation": "scan"}) == "skip_preview_sync_rm_only"
    assert skip_preview_hold(repos, _S(), {**ok, "operation": "weird"}) == "skip_preview_sync_rm_only"
    # 불변식 위반(DB 변조·옛 행): 두 칸이 다르거나 자동 확인이 없다
    assert skip_preview_hold(repos, _S(), {**ok, "auto_confirm_by": None}) == "skip_preview_without_auto_confirm"
    assert skip_preview_hold(repos, _S(), {**ok, "auto_confirm_by": "ops2"}) == "skip_preview_without_auto_confirm"
    # 나머지는 auto_confirm_hold 그대로(상위 집합) -- 자격·사이트 스위치·옵션
    assert skip_preview_hold(repos, type("Off", (_S,), {"allow_privileged_requesters": False})(), ok) == \
        "auto_confirm_privileged_disabled"
    assert skip_preview_hold(repos, type("Nope", (_S,), {"privileged_requesters": frozenset()})(), ok) == \
        "auto_confirm_not_privileged"
    db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops'")
    assert skip_preview_hold(repos, _S(), ok) == "auto_confirm_not_admin"
    db.execute("UPDATE accounts SET disabled = 0 WHERE username = 'ops'")
    rm = repos.batches.get(_batch(repos, status="Previewing", op="rm", options={}))
    assert skip_preview_hold(repos, _S(), rm) == "rm_recursive_required"           # 옵션도 지금 규칙으로


def test_skip_preview_hold_requester_step_truth_table(db):
    # ssc 고유(이식 설계 §2-2, T-I4): ssc 배치 자식은 요청자가 자격을 잃으면 거부가 아니라 LDAP 신원으로 조용히 강등된다 --
    # 미리보기 없는 경로에선 그 강등 자식이 깊은 권한 오류를 실제 쓰기 도중에 만난다. 그래서 생략 hold 의 마지막 단계에서
    # 「배치 요청자가 지금 자격 있는 활성 관리자 + 세션 배치」를 본다(스케줄 arm_problem 6단계와 같은 술어).
    repos = Repositories(db)
    _account(repos)
    _account(repos, "ops2")
    _account(repos, "alice")                                            # 관리자지만 특권 목록 밖
    # 넘겨받기(켠 사람 ops ≠ 요청자 ops2, 둘 다 자격 있음) → 생략
    take = repos.batches.get(_batch(repos, status="Previewing", requester="ops2"))
    assert skip_preview_hold(repos, _S(), take) is None
    for bad in ({"auth_method": None}, {"auth_method": "token"}, {"requester_id": "alice"},
                {"requester_id": "ghost"}, {"requester_id": None}):
        assert skip_preview_hold(repos, _S(), {**take, **bad}) == "skip_preview_requester_not_privileged", bad
    db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops2'")
    assert skip_preview_hold(repos, _S(), take) == "skip_preview_requester_not_privileged"
    db.execute("UPDATE accounts SET disabled = 0, role = 'user' WHERE username = 'ops2'")
    assert skip_preview_hold(repos, _S(), take) == "skip_preview_requester_not_privileged"
    db.execute("UPDATE accounts SET role = 'admin' WHERE username = 'ops2'")
    # 사이트 특권 꺼짐은 4단계(auto_confirm_hold)가 먼저 말한다
    assert skip_preview_hold(repos, type("Off", (_S,), {"allow_privileged_requesters": False})(), take) == \
        "auto_confirm_privileged_disabled"
    # 요청자 단계는 생략 hold 에만 있다 -- 자동 확인은 이 사유로 보류되지 않는다(기존 동작 불변)
    assert auto_confirm_hold(repos, _S(), {**take, "auth_method": "token"}) is None


def test_batch_requester_problem_is_the_schedule_arm_step_six(db):
    # privileged.batch_requester_problem = 스케줄 arm_problem 6단계 술어(동작 불변 리팩터) -- 사유 코드는 호출자가 각자 고른다.
    from dms.batch_scheduler import arm_problem
    from dms.privileged import batch_requester_problem
    repos = Repositories(db)
    _account(repos)
    _account(repos, "alice")
    b = repos.batches.get(_batch(repos, status="Completed", skip_by=None, auto_by=None))
    cases = [({}, None), ({"auth_method": "token"}, "not_session"), ({"auth_method": None}, "not_session"),
             ({"requester_id": "alice"}, "not_privileged"), ({"requester_id": None}, "not_privileged")]
    for patch, want in cases:
        assert batch_requester_problem(_S(), repos, {**b, **patch}) == want, patch
        held = arm_problem(repos, _S(), {**b, **patch})
        assert (held is None) == (want is None), patch
        if held is not None:
            assert (held.outcome, held.reason_code) == ("paused", "batch_schedule_requester_not_privileged")
    db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops'")
    assert batch_requester_problem(_S(), repos, b) == "not_admin"
    off = type("Off", (_S,), {"allow_privileged_requesters": False})()
    assert batch_requester_problem(off, repos, b) == "privileged_disabled"


def test_storage_binding_step_holds_skip_and_auto_confirm_but_not_auto_confirm_only(db):
    # ssc 고유(이식 설계 §2-7): 생략 칸이 있는 배치는 켤 때 찍은 경로와 지금 경로가 같아야 한다 -- 다르거나 바인딩이 없거나
    # 깨졌으면(변조) auto_confirm_storage_changed(생략 hold 는 4단계로 같은 값). 자동 확인만 켠 배치는 이 단계 밖.
    repos = Repositories(db)
    _account(repos)
    ok = repos.batches.get(_batch(repos, status="PreviewReady"))
    plain = repos.batches.get(_batch(repos, status="PreviewReady", skip_by=None))
    assert plain["skip_preview_binding"] is None
    for bad in (None, "{", "[1, 2]", {}, {"s1": "x", "s2": _path("s2")}, {"s1": _path("s1", "zz"), "s2": _path("s2")},
                {"ghost": _path("ghost")}):
        row = {**ok, "skip_preview_binding": bad}
        assert auto_confirm_hold(repos, _S(), row) == "auto_confirm_storage_changed", bad
        assert skip_preview_hold(repos, _S(), row) == "auto_confirm_storage_changed", bad
    # 바인딩이 JSON 문자열이어도(수화 전 행) 같은 판정
    assert skip_preview_hold(repos, _S(), {**ok, "skip_preview_binding": json.dumps(SYNC_BIND)}) is None
    repos.storages.update("s2", mount_path="/mnt/s2", managed_root="/mnt/s2/moved", backend_type="cephfs",
                          enabled=True, actor="t")
    assert auto_confirm_hold(repos, _S(), ok) == "auto_confirm_storage_changed"
    assert skip_preview_hold(repos, _S(), ok) == "auto_confirm_storage_changed"
    assert auto_confirm_hold(repos, _S(), plain) is None                # 자동 확인만 -- 기존 동작 불변(NULL 회귀 없음)
    repos.storages.delete("s1", actor="t")
    assert auto_confirm_hold(repos, _S(), {**ok, "skip_preview_binding": {"s1": _path("s1")}}) == \
        "auto_confirm_storage_changed"                                   # 행 없는 스토리지


# --- 1) 생성 ---------------------------------------------------------------------------------------------------------

def test_create_turns_skip_preview_on_with_auto_confirm_and_records_both_audit_rows(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    r = _create(client, auto_confirm=True, skip_preview=True)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "Previewing"                  # 생성 상태는 바꾸지 않는다(orchestrator 가 넘긴다)
    bid = r.json()["batch_id"]
    b = client.get(f"/api/admin/batches/{bid}").json()
    assert (b["auto_confirm_by"], b["skip_preview_by"], b["skip_preview"]) == ("ops", "ops", True)
    assert b["skip_preview_hold"] is None and b["auto_confirm_hold"] is None
    assert b["skip_preview_binding"] == SYNC_BIND                 # ssc: 켜는 순간의 스토리지 경로
    on = _audit(db, "auto_confirm_on")
    skip = _audit(db, "skip_preview_on")
    assert len(on) == 1 and len(skip) == 1 and skip[0]["actor"] == "ops" and skip[0]["target_key"] == bid
    assert json.loads(skip[0]["before_state"]) == {"skip_preview_by": None}
    # 비파괴 sync 는 동의를 받지 않는다 -- 감사 행에 동의를 지어 쓰지 않는다. 켠 사람이 동의한 경로가 남는다(ssc).
    assert json.loads(skip[0]["after_state"]) == {"skip_preview_by": "ops", "operation": "sync", "destructive": False,
                                                  "skip_preview_binding": SYNC_BIND}


def test_create_default_is_off_and_rows_carry_skip_preview_false(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    bid = _create(client, auto_confirm=True).json()["batch_id"]
    b = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert (b["skip_preview"], b["skip_preview_by"], b["skip_preview_hold"]) == (False, None, None)
    assert b["skip_preview_binding"] is None
    assert _audit(db, "skip_preview_on") == []
    rows = client.get("/api/admin/batches").json()
    assert rows[0]["skip_preview"] is False and rows[0]["skip_preview_by"] is None


def test_create_requires_auto_confirm_and_sync_or_rm(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    r = _create(client, skip_preview=True)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_requires_auto_confirm"
    r = _create(client, op="scan", auto_confirm=True, skip_preview=True)
    assert r.status_code == 422 and r.json()["detail"] == "auto_confirm_sync_only"   # 자동 실행 규칙이 먼저
    r = _create(client, op="scan", skip_preview=True)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_requires_auto_confirm"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0


def test_create_accepts_only_explicit_booleans(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    for bad in ("yes", 1, "true", None):
        r = _create(client, auto_confirm=True, skip_preview=bad)
        assert r.status_code == 422, (bad, r.text)
    for bad in ("yes", 1, "true"):
        r = _create(client, op="rm", auto_confirm=True, skip_preview=True, acknowledge_irreversible=True,
                    acknowledge_skip_preview=bad)
        assert r.status_code == 422, (bad, r.text)
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0


def test_create_rm_needs_both_consents(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    r = _create(client, op="rm", auto_confirm=True, skip_preview=True, acknowledge_irreversible=True)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    r = _create(client, op="rm", auto_confirm=True, skip_preview=True, acknowledge_skip_preview=True)
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required"
    r = _create(client, op="rm", auto_confirm=True, skip_preview=True, acknowledge_skip_preview=False,
                acknowledge_irreversible=True)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0
    r = _create(client, op="rm", auto_confirm=True, skip_preview=True, acknowledge_irreversible=True,
                acknowledge_skip_preview=True)
    assert r.status_code == 202, r.text
    on = json.loads(_audit(db, "auto_confirm_on")[0]["after_state"])
    skip = json.loads(_audit(db, "skip_preview_on")[0]["after_state"])
    assert on["acknowledged_irreversible"] is True
    assert skip == {"skip_preview_by": "ops", "operation": "rm", "destructive": True, "acknowledged_skip_preview": True,
                    "skip_preview_binding": RM_BIND}


def test_create_delete_sync_needs_the_skip_consent_but_plain_sync_does_not(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    r = _create(client, auto_confirm=True, skip_preview=True, options={"delete": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    r = _create(client, auto_confirm=True, skip_preview=True, options={"delete": True}, acknowledge_skip_preview=True)
    assert r.status_code == 202, r.text
    assert json.loads(_audit(db, "skip_preview_on")[0]["after_state"])["acknowledged_skip_preview"] is True
    assert _create(client, auto_confirm=True, skip_preview=True, options={"delete": False}).status_code == 202


def test_token_and_admin_outside_allowlist_cannot_turn_skip_preview_on(db):
    client = TestClient(_app(db))
    r = client.post("/api/admin/batches", json={"operation": "sync", "max_concurrency": 1, "items": [SYNC_ITEM],
                                                 "auto_confirm": True, "skip_preview": True}, headers=TOKEN)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    _login(client, "other")                                     # 관리자지만 특권 목록 밖
    r = _create(client, auto_confirm=True, skip_preview=True)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0


def test_create_refuses_to_bind_a_missing_storage(db):
    # ssc 고유(T-B5): 항목이 가리키는 스토리지 행이 없으면 묶을 경로가 없다 -- 같은 이름으로 다시 만든 경로를 미리보기 없이
    # 쓰게 되므로 켜지 않는다(스케줄 무장의 storage_missing 과 같은 이유). 생략을 켜지 않는 생성은 그대로다.
    client = TestClient(_app(db))
    _login(client, "ops")
    ghost = {"storage": "ghost", "target": "old"}
    r = client.post("/api/admin/batches", json={"operation": "rm", "max_concurrency": 1, "options": dict(RM_OPTIONS),
                                                 "items": [ghost], "auto_confirm": True, "skip_preview": True,
                                                 "acknowledge_irreversible": True, "acknowledge_skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "storage_missing"
    assert db.query("SELECT COUNT(*) AS n FROM batches")[0]["n"] == 0
    r = client.post("/api/admin/batches", json={"operation": "rm", "max_concurrency": 1, "options": dict(RM_OPTIONS),
                                                 "items": [ghost], "auto_confirm": True,
                                                 "acknowledge_irreversible": True})
    assert r.status_code == 202, r.text


# --- 1) 실행 설정 변경 ------------------------------------------------------------------------------------------------

def _patch(client, bid, body):
    return client.patch(f"/api/admin/batches/{bid}/execution", json=body)


def test_execution_settings_skip_preview_is_locked_on_an_active_batch_and_needs_the_session_gate(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    live = _batch(repos, status="Running", skip_by=None)
    done = _batch(repos, status="Completed", skip_by=None)
    r = client.patch(f"/api/admin/batches/{done}/execution", json={"skip_preview": True}, headers=TOKEN)
    assert r.status_code == 403 and r.json()["detail"] == "privileged_not_authorized"     # 공유 토큰(세션 아님)
    _login(client, "ops")
    r = _patch(client, live, {"skip_preview": True})
    assert r.status_code == 409 and r.json()["detail"] == "batch_settings_locked"
    assert _patch(client, done, {"skip_preview": None}).json()["detail"] == "invalid_option"
    assert _patch(client, done, {"skip_preview": "yes"}).status_code == 422
    assert all(repos.batches.get(b)["skip_preview_by"] is None for b in (live, done))


def test_execution_settings_turning_skip_on_reclaims_the_auto_confirm_owner(db):
    # 다른 사람(ops2)이 켠 자동 실행 위에 ops 가 생략을 켜면 두 칸 모두 ops -- 불변식 「같은 사람」.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos, "ops2")
    bid = _batch(repos, auto_by="ops2", skip_by=None)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": True})
    assert r.status_code == 200, r.text
    assert (r.json()["auto_confirm_by"], r.json()["skip_preview_by"], r.json()["skip_preview"]) == ("ops", "ops", True)
    assert r.json()["skip_preview_binding"] == SYNC_BIND
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["before_state"]) == {"auto_confirm_by": "ops2", "skip_preview_by": None,
                                             "skip_preview_binding": None}
    assert json.loads(a["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops",
                                            "skip_preview_binding": SYNC_BIND}     # 비파괴 sync -- 동의 없음
    # 이미 켜진 생략에 true 를 다시 보냄 -- 변경 없음(감사 행도 없다, 바인딩도 다시 찍지 않는다)
    assert _patch(client, bid, {"skip_preview": True}).status_code == 200
    assert len(_audit(db, "execution_settings")) == 1


def test_execution_settings_skip_and_auto_together_from_off(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, auto_by=None, skip_by=None)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_requires_auto_confirm"
    r = _patch(client, bid, {"auto_confirm": True, "skip_preview": True})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", "ops")


def test_execution_settings_rm_takeover_needs_the_irreversible_consent_too(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos, "ops2")
    bid = _batch(repos, op="rm", auto_by="ops2", skip_by=None)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": True, "acknowledge_skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_rm_auto_confirm_ack_required"
    r = _patch(client, bid, {"skip_preview": True, "acknowledge_irreversible": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    assert repos.batches.get(bid)["skip_preview_by"] is None and repos.batches.get(bid)["auto_confirm_by"] == "ops2"
    r = _patch(client, bid, {"skip_preview": True, "acknowledge_skip_preview": True, "acknowledge_irreversible": True})
    assert r.status_code == 200, r.text
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops",
                                            "skip_preview_binding": RM_BIND,
                                            "acknowledged_irreversible": True, "acknowledged_skip_preview": True}


def test_execution_settings_rm_owner_turning_skip_on_needs_only_the_skip_consent(db):
    # 자동 실행을 켠 사람 자신이면 그때 「되돌릴 수 없음」에 이미 동의했다 -- 생략 동의만 받는다(감사 행에도 그것만).
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, op="rm", auto_by="ops", skip_by=None)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": True, "acknowledge_skip_preview": True})
    assert r.status_code == 200, r.text
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"skip_preview_by": "ops", "skip_preview_binding": RM_BIND,
                                            "acknowledged_skip_preview": True}


def test_execution_settings_auto_off_also_turns_skip_off_and_rejects_a_contradiction(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos)
    _login(client, "ops")
    r = _patch(client, bid, {"auto_confirm": False, "skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_requires_auto_confirm"
    r = _patch(client, bid, {"auto_confirm": False})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == (None, None)
    assert r.json()["skip_preview_binding"] is None                  # 끄는 곳마다 바인딩도(T-B6)
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"auto_confirm_by": None, "skip_preview_by": None,
                                            "skip_preview_binding": None}


def test_execution_settings_skip_off_alone_keeps_auto_confirm(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": False})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", None)
    assert r.json()["skip_preview_binding"] is None
    [a] = _audit(db, "execution_settings")
    assert (json.loads(a["before_state"]), json.loads(a["after_state"])) == \
        ({"skip_preview_by": "ops", "skip_preview_binding": SYNC_BIND},
         {"skip_preview_by": None, "skip_preview_binding": None})


def test_execution_settings_making_a_skip_batch_destructive_needs_the_consent(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, options={"delete": False})
    _login(client, "ops")
    r = _patch(client, bid, {"options": {"delete": True}})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    assert repos.batches.get(bid)["options"] == {"delete": False}
    r = _patch(client, bid, {"options": {"delete": True}, "acknowledge_skip_preview": True})
    assert r.status_code == 200, r.text
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"options": {"delete": True}, "acknowledged_skip_preview": True}
    assert repos.batches.get(bid)["skip_preview_binding"] == SYNC_BIND   # 생략은 그대로 -- 바인딩도 그대로
    # 이미 파괴적이면 다른 옵션 변경엔 동의를 다시 보지 않는다(전환이 아니다)
    assert _patch(client, bid, {"options": {"delete": True, "chown": "1000:1000"}}).status_code == 200
    # 생략이 꺼진 배치는 이 규칙 밖(자동 확인도 delete 전환에 동의가 없다)
    plain = _batch(repos, skip_by=None, options={"delete": False})
    assert _patch(client, plain, {"options": {"delete": True}}).status_code == 200


def test_execution_settings_stale_skip_column_is_cleared_not_revived_when_auto_comes_back(db):
    # 2026-12-08 리뷰: skip_preview_by 만 남은 낡은 행(auto_confirm_by NULL -- 롤링 배포 중 옛 파드의 자동 확인 끄기·겹친 PATCH)을
    # 「이미 켜진 생략」으로 보면, 같은 사람이 자동 실행만 다시 켜는 요청이 생략 동의·감사 없이 rm·delete sync 의 생략을 되살린다.
    # 유효한 생략 = skip_preview_by == auto_confirm_by -- 아니면 꺼짐으로 다루고, 본문이 생략을 켜지 않으면 그 칸을 지운다
    # (ssc: 옛 파드는 바인딩을 모르므로 남아 있다 -- 함께 지운다).
    client = TestClient(_app(db))
    repos = client.app.state.repos
    rm = _batch(repos, op="rm", auto_by=None, skip_by="ops")
    dsync = _batch(repos, auto_by=None, skip_by="ops", options={"delete": True})
    _login(client, "ops")
    r = _patch(client, rm, {"auto_confirm": True, "acknowledge_irreversible": True})
    assert r.status_code == 200, r.text
    assert (r.json()["auto_confirm_by"], r.json()["skip_preview_by"], r.json()["skip_preview"]) == ("ops", None, False)
    assert r.json()["skip_preview_binding"] is None
    r = _patch(client, dsync, {"auto_confirm": True})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", None)
    rows = {a["target_key"]: a for a in _audit(db, "execution_settings")}
    # 지운 칸은 감사 before·after 에 남는다(생략이 다시 켜졌다는 거짓 기록도, 말없이 사라진 칸도 없다)
    assert json.loads(rows[rm]["before_state"]) == {"auto_confirm_by": None, "skip_preview_by": "ops",
                                                    "skip_preview_binding": RM_BIND}
    assert json.loads(rows[rm]["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": None,
                                                   "skip_preview_binding": None, "acknowledged_irreversible": True}
    assert json.loads(rows[dsync]["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": None,
                                                      "skip_preview_binding": None}


def test_execution_settings_stale_skip_column_turned_on_again_goes_through_the_consents(db):
    # 낡은 칸 위에 생략을 다시 켜는 본문은 꺼짐 → 켜짐과 같다 -- rm 은 두 동의, 감사 행에 받은 동의가 남는다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, op="rm", auto_by=None, skip_by="ops", bind=False)
    _login(client, "ops")
    r = _patch(client, bid, {"auto_confirm": True, "skip_preview": True, "acknowledge_irreversible": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    assert (repos.batches.get(bid)["auto_confirm_by"], repos.batches.get(bid)["skip_preview_by"]) == (None, "ops")
    r = _patch(client, bid, {"auto_confirm": True, "skip_preview": True, "acknowledge_irreversible": True,
                             "acknowledge_skip_preview": True})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", "ops")
    assert r.json()["skip_preview_binding"] == RM_BIND               # 다시 켜면 그 순간의 경로로 묶인다
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops",
                                            "skip_preview_binding": RM_BIND,
                                            "acknowledged_irreversible": True, "acknowledged_skip_preview": True}


def test_execution_settings_stale_skip_owned_by_someone_else_is_cleared_by_any_settings_change(db):
    # 두 칸이 다른 사람(ops2 의 자동 실행, ops 의 생략 칸)이면 생략은 보류 중(skip_preview_without_auto_confirm)이다 -- 다른 설정만
    # 바꾸는 요청도 그 칸을 지운다(줄이기만 한다). 「이미 켜짐」으로 보고 파괴적 전환 동의를 묻지도 않는다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos, "ops2")
    bid = _batch(repos, auto_by="ops2", skip_by="ops", options={"delete": False})
    _login(client, "ops")
    r = _patch(client, bid, {"options": {"delete": True}})
    assert r.status_code == 200, r.text
    assert (r.json()["auto_confirm_by"], r.json()["skip_preview_by"], r.json()["options"]) == \
        ("ops2", None, {"delete": True})
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["before_state"]) == {"options": {"delete": False}, "skip_preview_by": "ops",
                                             "skip_preview_binding": SYNC_BIND}
    assert json.loads(a["after_state"]) == {"options": {"delete": True}, "skip_preview_by": None,
                                            "skip_preview_binding": None}


def test_execution_settings_refuses_to_bind_a_missing_storage_or_an_empty_batch(db):
    # ssc 고유(T-B5): 켜는 순간 항목이 가리키는 스토리지 행이 없으면 422 storage_missing, 항목이 하나도 없으면(삭제로 비운 배치)
    # 묶을 경로가 없다 -- 422 empty_batch. 아무것도 쓰지 않는다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    ghost = _batch(repos, op="rm", skip_by=None, items=[{"storage": "ghost", "target": "old"}])
    empty = _batch(repos, op="rm", skip_by=None)
    db.execute("DELETE FROM batch_items WHERE batch_id = :b", {"b": empty})
    _login(client, "ops")
    r = _patch(client, ghost, {"skip_preview": True, "acknowledge_skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "storage_missing"
    r = _patch(client, empty, {"skip_preview": True, "acknowledge_skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "empty_batch"
    for bid in (ghost, empty):
        assert (repos.batches.get(bid)["skip_preview_by"], repos.batches.get(bid)["skip_preview_binding"]) == (None, None)
    assert _audit(db, "execution_settings") == []


def _interleave(monkeypatch, repos, between):
    """라우트가 배치를 읽은 뒤 · 저장소가 쓰기 전에 다른 쓰기(between)가 커밋된 경합을 재현한다."""
    real = repos.batches.update_execution_settings

    def wrapped(*a, **kw):
        between()
        return real(*a, **kw)
    monkeypatch.setattr(repos.batches, "update_execution_settings", wrapped)


def test_execution_settings_write_rechecks_what_it_read_against_a_brake(db, monkeypatch):
    # 겹친 「생략 켜기」와 「자동 실행 끄기」(:auto-confirm-off -- 어느 상태에서나): 상태 가드만으론 자동 실행 NULL·생략만 남는다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, auto_by="ops", skip_by=None)
    _login(client, "ops")
    _interleave(monkeypatch, repos, lambda: repos.batches.disable_auto_confirm(bid, actor="ops2"))
    r = _patch(client, bid, {"skip_preview": True})
    assert r.status_code == 409 and r.json()["detail"] == "batch_settings_changed"
    got = repos.batches.get(bid)
    assert (got["auto_confirm_by"], got["skip_preview_by"], got["skip_preview_binding"]) == (None, None, None)
    assert _audit(db, "execution_settings") == []


def test_execution_settings_write_rechecks_the_options_it_judged(db, monkeypatch):
    # 겹친 「delete 켜기」와 비파괴 sync 의 「생략 켜기」: 각자 읽은 옵션으로는 동의가 필요 없어 보였다 -- 뒤에 쓰는 쪽이 409.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, auto_by="ops", skip_by=None, options={"delete": False})
    _login(client, "ops")
    real = repos.batches.update_execution_settings          # 겹친 쪽은 감싸기 전 원본으로 쓴다
    _interleave(monkeypatch, repos, lambda: real(bid, {"options": {"delete": True}},
                                                 before={"options": {"delete": False}}, actor="ops2"))
    r = _patch(client, bid, {"skip_preview": True})
    assert r.status_code == 409 and r.json()["detail"] == "batch_settings_changed"
    assert (repos.batches.get(bid)["skip_preview_by"], repos.batches.get(bid)["options"]) == (None, {"delete": True})


def test_turning_skip_on_rechecks_the_items_it_bound_against_a_concurrent_replace(db, monkeypatch):
    # ssc 고유(바인딩의 TOCTOU): 라우트가 항목을 읽어 경로를 묶은 뒤 · 쓰기 전에 종단 배치의 항목 전체 교체(생략이 아직 꺼져 있어
    # 이름 검증 밖)가 커밋되면, 바인딩 밖 스토리지 항목을 가진 생략 배치가 남는다(hold 는 이름을 다시 세지 않는다). 쓰기 트랜잭션이
    # 항목 → 배치 순으로 잠그고 지금 항목의 스토리지 ⊆ 바인딩을 다시 본다 -- 아니면 아무것도 쓰지 않는다(409 batch_settings_changed).
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, op="rm", skip_by=None)
    _login(client, "ops")
    _interleave(monkeypatch, repos, lambda: repos.batches.replace_items(bid, [{"storage": "s3", "target": "x"}]))
    r = _patch(client, bid, {"skip_preview": True, "acknowledge_skip_preview": True})
    assert r.status_code == 409 and r.json()["detail"] == "batch_settings_changed"
    got = repos.batches.get(bid)
    assert (got["skip_preview_by"], got["skip_preview_binding"]) == (None, None)
    assert _audit(db, "execution_settings") == []


def test_update_execution_settings_expect_contract(db):
    repos = Repositories(db)
    bid = _batch(repos, auto_by="ops", skip_by="ops", options={"delete": False})
    bt = repos.batches
    same = {"auto_confirm_by": "ops", "skip_preview_by": "ops", "options": {"delete": False}}
    assert bt.update_execution_settings(bid, {"max_concurrency": 3}, before={"max_concurrency": 2}, actor="a",
                                        expect=same) is True
    for key, other in (("auto_confirm_by", None), ("skip_preview_by", "ops2"), ("options", {"delete": True})):
        assert bt.update_execution_settings(bid, {"max_concurrency": 4}, before={"max_concurrency": 3}, actor="a",
                                            expect={**same, key: other}) == "settings_changed"
    assert bt.get(bid)["max_concurrency"] == 3 and len(_audit(db, "execution_settings")) == 1
    with pytest.raises(ValueError):
        bt.update_execution_settings(bid, {"max_concurrency": 4}, before={}, actor="a", expect={"priority": "mid"})
    with pytest.raises(ValueError):
        # 바인딩은 사람이 고르는 설정이 아니다 -- 생략 칸과 함께 움직일 뿐, 대조 대상이 아니다
        bt.update_execution_settings(bid, {"max_concurrency": 4}, before={}, actor="a",
                                     expect={"skip_preview_binding": None})
    assert bt.update_execution_settings("nope", {"max_concurrency": 4}, before={}, actor="a", expect=same) is False


# --- 2) 브레이크 -----------------------------------------------------------------------------------------------------

def test_skip_preview_off_works_in_any_state_is_idempotent_and_audited(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    for status in ("Previewing", "PreviewReady", "Running", "Completed"):
        bid = _batch(repos, status=status)
        # 실행을 줄이기만 하는 라우트 -- 공유 토큰도 끌 수 있다(require_admin)
        r = client.post(f"/api/admin/batches/{bid}:skip-preview-off", headers=TOKEN)
        assert r.status_code == 200, (status, r.text)
        assert (r.json()["skip_preview"], r.json()["auto_confirm_by"]) == (False, "ops")   # 결과 = 미리보기 후 자동 실행
        assert r.json()["skip_preview_binding"] is None                                    # ssc: 바인딩도 함께(T-B6)
        assert repos.batches.get(bid)["status"] == status
    rows = _audit(db, "skip_preview_off")
    assert len(rows) == 4 and all(json.loads(r["before_state"]) == {"skip_preview_by": "ops"} for r in rows)
    assert all(json.loads(r["after_state"]) == {"skip_preview_by": None} for r in rows)
    assert {r["actor"] for r in rows} != {"ops"}                # 공유 토큰 호출은 출처가 남는다(audit_actor)
    assert client.post(f"/api/admin/batches/{bid}:skip-preview-off", headers=TOKEN).status_code == 200
    assert len(_audit(db, "skip_preview_off")) == 4             # 이미 꺼짐 -- 쓰지 않는다
    assert client.post("/api/admin/batches/nope:skip-preview-off", headers=TOKEN).status_code == 404


def test_skip_preview_off_clears_a_skip_column_left_without_auto_confirm(db):
    # 변조·옛 행(auto_confirm_by NULL, skip_preview_by 만 남음): :auto-confirm-off 는 일찍 돌아가고 :skip-preview-off 가 지운다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, status="Running", auto_by=None)
    b = client.get(f"/api/admin/batches/{bid}?view=summary", headers=TOKEN).json()
    assert b["skip_preview_hold"] == "skip_preview_without_auto_confirm"
    assert client.post(f"/api/admin/batches/{bid}:auto-confirm-off", headers=TOKEN).json()["skip_preview_by"] == "ops"
    r = client.post(f"/api/admin/batches/{bid}:skip-preview-off", headers=TOKEN).json()
    assert (r["skip_preview_by"], r["skip_preview_binding"]) == (None, None)
    assert len(_audit(db, "skip_preview_off")) == 1


def test_auto_confirm_off_turns_both_off_and_adds_the_skip_key_only_when_it_was_on(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    skip = _batch(repos, status="Running")
    plain = _batch(repos, status="Running", skip_by=None)
    for bid in (skip, plain):
        r = client.post(f"/api/admin/batches/{bid}:auto-confirm-off", headers=TOKEN)
        assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == (None, None)
        assert r.json()["skip_preview_binding"] is None
    rows = {r["target_key"]: r for r in _audit(db, "auto_confirm_off")}
    assert json.loads(rows[skip]["before_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops"}
    assert json.loads(rows[skip]["after_state"]) == {"auto_confirm_by": None, "skip_preview_by": None}
    # 생략이 꺼진 배치는 이 기능 전과 바이트 단위로 같은 모양(test_batch_auto_confirm 의 골든)
    assert json.loads(rows[plain]["before_state"]) == {"auto_confirm_by": "ops"}
    assert json.loads(rows[plain]["after_state"]) == {"auto_confirm_by": None}


@pytest.mark.parametrize("brake", ["skip-preview-off", "auto-confirm-off"])
def test_brakes_fold_a_tombstone_raised_after_the_route_read_into_batch_deleting(db, monkeypatch, brake):
    # 「어느 상태에서나」의 예외는 묘비(Deleting) 하나 -- 라우트가 읽은 뒤 묘비가 서도 저장소가 같은 사유로 접는다(쓰지 않는다).
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    method = {"skip-preview-off": "disable_skip_preview", "auto-confirm-off": "disable_auto_confirm"}[brake]
    tomb = "UPDATE batches SET status = 'Deleting' WHERE batch_id = :b"
    # ① 라우트가 읽은 뒤 · 저장소가 읽기 전
    bid = _batch(repos, status="Running")
    real = getattr(repos.batches, method)

    def raised_first(batch_id, **kw):
        db.execute(tomb, {"b": batch_id})
        return real(batch_id, **kw)
    monkeypatch.setattr(repos.batches, method, raised_first)
    r = client.post(f"/api/admin/batches/{bid}:{brake}", headers=TOKEN)
    assert (r.status_code, r.json().get("detail")) == (409, "batch_deleting"), r.text
    monkeypatch.undo()
    # ② 저장소가 읽은 뒤 · UPDATE 전(원자 가드 0 행 → 다시 읽어 sentinel)
    bid2 = _batch(repos, status="Running")
    real_q = db.query_one
    seen = {"n": 0}

    def stale_read(sql, params=None):
        row = real_q(sql, params)
        if row is not None and "status" in row and params == {"b": bid2} and seen["n"] == 0:
            seen["n"] += 1
            db.execute(tomb, {"b": bid2})
            row = {**row, "status": "Running"}
        return row
    monkeypatch.setattr(db, "query_one", stale_read)
    assert getattr(repos.batches, method)(bid2, actor="ops") == "Deleting"
    monkeypatch.undo()
    for b in (bid, bid2):
        got = repos.batches.get(b)
        assert (got["status"], got["auto_confirm_by"], got["skip_preview_by"]) == ("Deleting", "ops", "ops")
        assert got["skip_preview_binding"] == SYNC_BIND
    assert _audit(db, "skip_preview_off") == [] and _audit(db, "auto_confirm_off") == []
    # 취소 중(Cancelling)은 브레이크라 받는다
    c = _batch(repos, status="Cancelling")
    assert client.post(f"/api/admin/batches/{c}:{brake}", headers=TOKEN).status_code == 200


# --- 3) 상세 GET ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["Previewing", "PreviewReady", "Running"])
def test_detail_computes_skip_preview_hold_in_the_three_live_states(db, status):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, status=status)
    for view in ("", "?view=summary", "?view=all"):
        assert client.get(f"/api/admin/batches/{bid}{view}", headers=TOKEN).json()["skip_preview_hold"] is None
    db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")          # 켠 사람 강등 -- 보류
    for view in ("", "?view=summary"):
        assert client.get(f"/api/admin/batches/{bid}{view}", headers=TOKEN).json()["skip_preview_hold"] == \
            "auto_confirm_not_admin"


def test_detail_skip_preview_hold_is_null_when_off_or_terminal(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    off = _batch(repos, status="Running", skip_by=None)
    done = _batch(repos, status="Completed")
    db.execute("UPDATE accounts SET role = 'user' WHERE username = 'ops'")
    for bid in (off, done):
        for view in ("", "?view=summary"):
            assert client.get(f"/api/admin/batches/{bid}{view}", headers=TOKEN).json()["skip_preview_hold"] is None


def test_detail_shows_the_requester_step(db):
    # ssc 고유(T-I4 의 화면 몫): 요청자가 자격을 잃은 생략 배치는 상세가 같은 사유를 싣는다. 자동 확인 보류는 아니다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    _account(repos, "ops2")
    bid = _batch(repos, status="PreviewReady", requester="ops2")
    db.execute("UPDATE accounts SET disabled = 1 WHERE username = 'ops2'")
    b = client.get(f"/api/admin/batches/{bid}?view=summary", headers=TOKEN).json()
    assert (b["skip_preview_hold"], b["auto_confirm_hold"]) == ("skip_preview_requester_not_privileged", None)


def test_schedule_list_batch_summary_carries_skip_preview(db):
    # ssc 의 스케줄 요약은 켠 사람 이름(auto_confirm_by)을 싣지 않는다 -- 생략도 bool 만(이식 설계 D-7).
    repos = Repositories(db)
    _account(repos)
    on = _batch(repos)
    off = _batch(repos, skip_by=None)
    for bid in (on, off):
        repos.batch_schedules.create(batch_id=bid, kind="daily", spec={"hour": 2, "minute": 0}, enabled=False,
                                     next_run_at=None, actor="ops", arm=lambda b, i: (None, None))
    rows = {r["batch_id"]: r["batch"] for r in repos.batch_schedules.list()}
    assert rows[on]["skip_preview"] is True and rows[off]["skip_preview"] is False
    assert "skip_preview_by" not in rows[on] and "auto_confirm_by" not in rows[on]


# --- 4) ssc 고유: 스토리지 경로 바인딩 -----------------------------------------------------------------------------------

def test_token_path_change_then_rescan_holds_skip_and_auto_confirm(db):
    # T-B1(라우트 몫 -- 넘김·승인은 orchestrator·stepper 시험): 종단 생략 배치의 스토리지 경로를 공유 토큰으로 바꾸고(종단 배치는
    # 활성 배치 가드 밖 -- 200) 사람이 :rescan 하면, 생략도 자동 확인도 같은 사유로 보류다(사람이 새 경로의 미리보기를 보고
    # 「배치 확인」). 화면(상세 GET)과 동작이 같은 술어다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, status="Completed")
    _move(client, "s2")
    _login(client, "ops")
    r = client.post(f"/api/admin/batches/{bid}:rescan")
    assert r.status_code == 200 and r.json()["status"] == "Previewing", r.text
    b = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert (b["skip_preview_hold"], b["auto_confirm_hold"]) == ("auto_confirm_storage_changed",) * 2
    assert b["skip_preview_binding"] == SYNC_BIND                     # :rescan 은 다시 묶지 않는다(세탁 없음)


def test_turning_skip_off_and_on_again_rebinds_to_the_current_path(db):
    # T-B2: 끄면 바인딩이 지워지고(:skip-preview-off), 종단에서 다시 켜면 그 순간의 경로로 묶인다 -- 다음 :rescan 은 보류 없음.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, status="Completed")
    _move(client, "s1")
    assert client.post(f"/api/admin/batches/{bid}:skip-preview-off", headers=TOKEN).json()["skip_preview_binding"] is None
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": True})
    assert r.status_code == 200, r.text
    assert r.json()["skip_preview_binding"] == {"s1": _path("s1", "other"), "s2": _path("s2")}
    assert client.post(f"/api/admin/batches/{bid}:rescan").status_code == 200
    b = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert (b["skip_preview_hold"], b["auto_confirm_hold"]) == (None, None)


def test_auto_confirm_only_batch_is_unchanged_by_the_binding(db):
    # T-B3: 생략 칸이 NULL 인 배치(자동 확인만)는 경로 변경 뒤 :rescan 에도 기존처럼 자동 확인이 선다(NULL 회귀 없음 -- 자동 확인
    # 경로 바인딩은 BACKLOG 🔒 그대로).
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, status="Completed", skip_by=None)
    _move(client, "s1")
    _login(client, "ops")
    assert client.post(f"/api/admin/batches/{bid}:rescan").status_code == 200
    b = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert (b["auto_confirm_hold"], b["skip_preview_hold"], b["skip_preview_binding"]) == (None, None, None)


def test_skip_batch_items_stay_inside_the_bound_storages(db):
    # T-B4: 생략 배치의 항목 교체·추가·수정은 바인딩 밖 스토리지면 422 batch_skip_preview_storage_mismatch(잠근 배치 행으로 같은
    # 트랜잭션에서 판정). 같은 스토리지면 통과 -- 그 스토리지 경로를 바꿨다면 hold 가 잡는다(교체가 다시 묶지 않는다). 깨진
    # 바인딩은 어떤 항목도 받지 않는다(fail-closed). 생략이 꺼진 배치는 이 규칙 밖.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    _account(repos)
    bid = _batch(repos, op="rm", status="Completed", n=2)
    plain = _batch(repos, op="rm", status="Completed", skip_by=None)
    _login(client, "ops")
    other = {"storage": "s3", "target": "x"}
    r = client.put(f"/api/admin/batches/{bid}/items", json={"items": [other]})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_storage_mismatch"
    r = client.put(f"/api/admin/batches/{bid}/items/0", json=other)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_storage_mismatch"
    r = client.post(f"/api/admin/batches/{bid}/items", json=other)
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_storage_mismatch"
    assert [it["payload"]["storage"] for it in repos.batches.list_items(bid)] == ["s1", "s1"]
    r = client.put(f"/api/admin/batches/{bid}/items", json={"items": [{"storage": "s1", "target": "new"}]})
    assert r.status_code == 200, r.text
    assert repos.batches.get(bid)["skip_preview_binding"] == RM_BIND       # 교체는 다시 묶지 않는다
    db.execute("UPDATE batches SET skip_preview_binding = '{' WHERE batch_id = :b", {"b": bid})
    r = client.post(f"/api/admin/batches/{bid}/items", json={"storage": "s1", "target": "y"})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_storage_mismatch"
    r = client.put(f"/api/admin/batches/{plain}/items", json={"items": [other]})
    assert r.status_code == 200, r.text
