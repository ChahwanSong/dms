"""배치 미리보기 생략(2026-12-08 사용자 요청 「"미리보기 후 자동 실행" … 미리보기도 skip 하는 기능」) -- 모델·라우트 계약.

1) 켜기: 생성 또는 종단 배치의 실행 설정 변경에서만(특권 3중 게이트 -- 공유 토큰·특권 목록 밖 관리자 403). 명시 true 만
   (StrictBool). 자동 확인의 상위 단계라 결과 자동 실행이 켜져 있어야 하고(422 batch_skip_preview_requires_auto_confirm),
   sync·rm 만(422 skip_preview_sync_rm_only -- 생성의 scan 은 자동 실행 규칙 auto_confirm_sync_only 가 먼저). 파괴적 배치
   (rm·delete sync)는 「미리보기 없이」 동의(acknowledge_skip_preview -- 422 batch_skip_preview_ack_required), rm 은 자동 실행
   소유가 이 사람으로 바뀌는 순간 「되돌릴 수 없음」 동의(acknowledge_irreversible -- 422 batch_rm_auto_confirm_ack_required)도.
   켜면 skip_preview_by = auto_confirm_by = 켠 사람(불변식), 감사 행에 받은 동의가 남는다.
2) 끄기: :skip-preview-off(→ 미리보기 후 자동 실행)·:auto-confirm-off(→ 직접 확인, 둘 다) -- 어느 상태에서나, require_admin,
   멱등. 생략이 꺼진 배치의 :auto-confirm-off 감사 모양은 이 기능 전과 같다(test_batch_auto_confirm 의 골든).
3) 상세 GET 의 skip_preview_hold: 켜진 배치의 Previewing·PreviewReady·Running 에서 같은 술어(skip_preview.skip_preview_hold).
"""
import json

import pytest
from fastapi.testclient import TestClient

from dms.config import Settings
from dms.domain import AUTO_CONFIRMABLE_OPERATIONS, SKIP_PREVIEW_OPERATIONS, skip_previewable
from dms.repositories import Repositories
from dms.skip_preview import SKIP_PREVIEW_OFF, SKIP_PREVIEW_TOOLS, skip_preview_hold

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
            "DMS_ALLOW_PRIVILEGED_REQUESTERS": "true", "DMS_PRIVILEGED_REQUESTERS": "ops,ops2", **overrides}
    return create_app(Settings.from_env(base), db)


def _login(client, username, role="admin"):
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


def _batch(repos, *, status="Completed", auto_by="ops", skip_by="ops", op="sync", options=None, n=1):
    item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, SCAN_ITEM)
    items = [{**item, ("destination" if op == "sync" else "target"): f"d{i}"} for i in range(n)]
    if options is None:
        options = RM_OPTIONS if op == "rm" else {}
    return repos.batches.create(operation=op, requester_id="ops", actor="ops", max_concurrency=2,
                                options=options, items=items, note=None, status=status,
                                auth_method="session", auto_confirm_by=auto_by, skip_preview_by=skip_by)


def _audit(db, operation):
    return db.query("SELECT target_key, actor, before_state, after_state FROM audit_log "
                    "WHERE mutation_class = 'batch' AND operation = :o ORDER BY id", {"o": operation})


def _create(client, op="sync", **extra):
    item = {"sync": SYNC_ITEM, "rm": RM_ITEM}.get(op, SCAN_ITEM)
    body = {"operation": op, "max_concurrency": 1, "items": [item], **extra}
    if op == "rm":
        body.setdefault("options", dict(RM_OPTIONS))
    return client.post("/api/admin/batches", json=body)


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
    on = _audit(db, "auto_confirm_on")
    skip = _audit(db, "skip_preview_on")
    assert len(on) == 1 and len(skip) == 1 and skip[0]["actor"] == "ops" and skip[0]["target_key"] == bid
    assert json.loads(skip[0]["before_state"]) == {"skip_preview_by": None}
    # 비파괴 sync 는 동의를 받지 않는다 -- 감사 행에 동의를 지어 쓰지 않는다
    assert json.loads(skip[0]["after_state"]) == {"skip_preview_by": "ops", "operation": "sync", "destructive": False}


def test_create_default_is_off_and_rows_carry_skip_preview_false(db):
    client = TestClient(_app(db))
    _login(client, "ops")
    bid = _create(client, auto_confirm=True).json()["batch_id"]
    b = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert (b["skip_preview"], b["skip_preview_by"], b["skip_preview_hold"]) == (False, None, None)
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
    assert skip == {"skip_preview_by": "ops", "operation": "rm", "destructive": True, "acknowledged_skip_preview": True}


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
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["before_state"]) == {"auto_confirm_by": "ops2", "skip_preview_by": None}
    assert json.loads(a["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops"}    # 비파괴 sync -- 동의 없음
    # 이미 켜진 생략에 true 를 다시 보냄 -- 변경 없음(감사 행도 없다)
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
    assert json.loads(a["after_state"]) == {"skip_preview_by": "ops", "acknowledged_skip_preview": True}


def test_execution_settings_auto_off_also_turns_skip_off_and_rejects_a_contradiction(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos)
    _login(client, "ops")
    r = _patch(client, bid, {"auto_confirm": False, "skip_preview": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_requires_auto_confirm"
    r = _patch(client, bid, {"auto_confirm": False})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == (None, None)
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"auto_confirm_by": None, "skip_preview_by": None}


def test_execution_settings_skip_off_alone_keeps_auto_confirm(db):
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos)
    _login(client, "ops")
    r = _patch(client, bid, {"skip_preview": False})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", None)
    [a] = _audit(db, "execution_settings")
    assert (json.loads(a["before_state"]), json.loads(a["after_state"])) == \
        ({"skip_preview_by": "ops"}, {"skip_preview_by": None})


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
    # 이미 파괴적이면 다른 옵션 변경엔 동의를 다시 보지 않는다(전환이 아니다)
    assert _patch(client, bid, {"options": {"delete": True, "chown": "1000:1000"}}).status_code == 200
    # 생략이 꺼진 배치는 이 규칙 밖(자동 확인도 delete 전환에 동의가 없다)
    plain = _batch(repos, skip_by=None, options={"delete": False})
    assert _patch(client, plain, {"options": {"delete": True}}).status_code == 200


def test_execution_settings_stale_skip_column_is_cleared_not_revived_when_auto_comes_back(db):
    # 2026-12-08 리뷰: skip_preview_by 만 남은 낡은 행(auto_confirm_by NULL -- 롤링 배포 중 옛 파드의 자동 확인 끄기·겹친 PATCH)을
    # 「이미 켜진 생략」으로 보면, 같은 사람이 자동 실행만 다시 켜는 요청이 생략 동의·감사 없이 rm·delete sync 의 생략을 되살린다.
    # 유효한 생략 = skip_preview_by == auto_confirm_by -- 아니면 꺼짐으로 다루고, 본문이 생략을 켜지 않으면 그 칸을 지운다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    rm = _batch(repos, op="rm", auto_by=None, skip_by="ops")
    dsync = _batch(repos, auto_by=None, skip_by="ops", options={"delete": True})
    _login(client, "ops")
    r = _patch(client, rm, {"auto_confirm": True, "acknowledge_irreversible": True})
    assert r.status_code == 200, r.text
    assert (r.json()["auto_confirm_by"], r.json()["skip_preview_by"], r.json()["skip_preview"]) == ("ops", None, False)
    r = _patch(client, dsync, {"auto_confirm": True})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", None)
    rows = {a["target_key"]: a for a in _audit(db, "execution_settings")}
    # 지운 칸은 감사 before·after 에 남는다(생략이 다시 켜졌다는 거짓 기록도, 말없이 사라진 칸도 없다)
    assert json.loads(rows[rm]["before_state"]) == {"auto_confirm_by": None, "skip_preview_by": "ops"}
    assert json.loads(rows[rm]["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": None,
                                                   "acknowledged_irreversible": True}
    assert json.loads(rows[dsync]["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": None}


def test_execution_settings_stale_skip_column_turned_on_again_goes_through_the_consents(db):
    # 낡은 칸 위에 생략을 다시 켜는 본문은 꺼짐 → 켜짐과 같다 -- rm 은 두 동의, 감사 행에 받은 동의가 남는다.
    client = TestClient(_app(db))
    repos = client.app.state.repos
    bid = _batch(repos, op="rm", auto_by=None, skip_by="ops")
    _login(client, "ops")
    r = _patch(client, bid, {"auto_confirm": True, "skip_preview": True, "acknowledge_irreversible": True})
    assert r.status_code == 422 and r.json()["detail"] == "batch_skip_preview_ack_required"
    assert (repos.batches.get(bid)["auto_confirm_by"], repos.batches.get(bid)["skip_preview_by"]) == (None, "ops")
    r = _patch(client, bid, {"auto_confirm": True, "skip_preview": True, "acknowledge_irreversible": True,
                             "acknowledge_skip_preview": True})
    assert r.status_code == 200 and (r.json()["auto_confirm_by"], r.json()["skip_preview_by"]) == ("ops", "ops")
    [a] = _audit(db, "execution_settings")
    assert json.loads(a["after_state"]) == {"auto_confirm_by": "ops", "skip_preview_by": "ops",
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
    assert json.loads(a["before_state"]) == {"options": {"delete": False}, "skip_preview_by": "ops"}
    assert json.loads(a["after_state"]) == {"options": {"delete": True}, "skip_preview_by": None}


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
    assert (repos.batches.get(bid)["auto_confirm_by"], repos.batches.get(bid)["skip_preview_by"]) == (None, None)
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
    assert client.post(f"/api/admin/batches/{bid}:skip-preview-off", headers=TOKEN).json()["skip_preview_by"] is None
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


def test_schedule_list_batch_summary_carries_skip_preview(db):
    repos = Repositories(db)
    _account(repos)
    on = _batch(repos)
    off = _batch(repos, skip_by=None)
    for bid in (on, off):
        repos.batch_schedules.create(batch_id=bid, kind="daily", spec={"hour": 2, "minute": 0}, enabled=False,
                                     next_run_at=None, actor="ops", arm=lambda b, i: None)
    rows = {r["batch_id"]: r["batch"] for r in repos.batch_schedules.list()}
    assert (rows[on]["skip_preview"], rows[on]["skip_preview_by"]) == (True, "ops")
    assert (rows[off]["skip_preview"], rows[off]["skip_preview_by"]) == (False, None)
