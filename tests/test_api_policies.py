import pytest

ADMIN = {"Authorization": "Bearer tok-shared"}
BODY = {"max_nodes": 3, "procs_per_node": 8, "queue": "dms-data",
        "default_priority": "mid", "max_priority": "high",
        "preview_timeout_seconds": 3600, "execution_timeout_seconds": 3600,
        "enabled": True}


def test_policies_require_admin(client):
    assert client.get("/api/admin/policies").status_code == 401
    client.post("/api/auth/signup", json={"username": "u1", "password": "p"})
    client.post("/api/auth/login", json={"username": "u1", "password": "p"})
    assert client.get("/api/admin/policies").status_code == 403


def test_policy_crud(client):
    assert client.put("/api/admin/policies/dsync", json=BODY,
                      headers=ADMIN).status_code == 200
    assert client.get("/api/admin/policies/dsync",
                      headers=ADMIN).json()["max_nodes"] == 3
    listed = client.get("/api/admin/policies", headers=ADMIN).json()
    # migrate()가 4개 도구를 시드하므로 목록은 항상 4행이고 정렬돼 있다
    assert [p["tool"] for p in listed] == ["dsync", "nsync", "rm", "scan"]
    # 시드된 scan 정책은 조회된다 (시드 전에는 404였다)
    assert client.get("/api/admin/policies/scan", headers=ADMIN).status_code == 200
    assert client.put("/api/admin/policies/dcp", json=BODY,
                      headers=ADMIN).status_code == 422
    assert client.put("/api/admin/policies/scan",
                      json={**BODY, "max_nodes": 0},
                      headers=ADMIN).status_code == 422


@pytest.mark.parametrize("value", [0, -1])
def test_preview_timeout_must_be_positive_or_null(client, value):
    # 0/음수는 그대로 activeDeadlineSeconds로 흘러가 파드 생성이 거부되고
    # 잡이 submit_failed로 죽는다 — execution_timeout_seconds와 같은 하한을 건다.
    assert client.put("/api/admin/policies/scan",
                      json={**BODY, "preview_timeout_seconds": value},
                      headers=ADMIN).status_code == 422
    # null(타임아웃 없음)은 여전히 유효하다
    assert client.put("/api/admin/policies/scan",
                      json={**BODY, "preview_timeout_seconds": None},
                      headers=ADMIN).status_code == 200


def test_procs_per_node_is_capped_at_the_worker_builder_limit(client):
    # 2026-10-16 리뷰: 빌더(execution_manifests.processes_per_node)는 워커당 1024 rank 를 넘으면 ValueError 다 -- 정책이
    # 그 위를 저장하면, 노드 CPU 상한을 모르는 동안 계획된 잡이 사전 점검까지 돈 뒤 submit_failed 로 불투명하게 끝났다.
    # 상한은 같은 상수를 import 한다(두 벌로 갈라지지 않게).
    from dms.execution_manifests import MAX_PROCESSES_PER_WORKER
    assert MAX_PROCESSES_PER_WORKER == 1024
    assert client.put("/api/admin/policies/scan", json={**BODY, "procs_per_node": 1025},
                      headers=ADMIN).status_code == 422
    assert client.get("/api/admin/policies/scan", headers=ADMIN).json()["procs_per_node"] != 1025
    assert client.put("/api/admin/policies/scan", json={**BODY, "procs_per_node": 1024},
                      headers=ADMIN).status_code == 200


@pytest.mark.parametrize("field", ["max_nodes", "preview_timeout_seconds", "execution_timeout_seconds"])
def test_integer_fields_are_capped_at_int4(client, field):
    # 2026-11-11: policies 의 정수 칸은 INTEGER(int4) -- 상한이 없으면 9999999999 가 검증을 다 통과한 뒤 PostgreSQL 22003 으로
    # 처리되지 않은 500 이 됐다(SQLite 테스트 DB 는 그대로 받아 못 잡는다). 저장 전에 422 로 막는다.
    from dms.api.routes_policies import INT4_MAX
    assert INT4_MAX == 2147483647
    assert client.put("/api/admin/policies/scan", json={**BODY, field: INT4_MAX + 1},
                      headers=ADMIN).status_code == 422
    assert client.put("/api/admin/policies/scan", json={**BODY, field: INT4_MAX},
                      headers=ADMIN).status_code == 200


@pytest.mark.parametrize("queue", ["", "   ", "dms data", "DMS-DATA", "-dms", "dms-", "x" * 254])
def test_queue_must_be_a_k8s_name(client, queue):
    # 2026-11-11: 빈 큐는 Volcano 가 default 큐로 채워 dms-data 한도 밖에서 돌고, 공백·대문자 섞인 이름은 없는 큐라 그 도구의
    # 잡이 전부 생성 실패한다 -- 저장 시점에 422 invalid_policy.
    before = client.get("/api/admin/policies/scan", headers=ADMIN).json()["queue"]
    r = client.put("/api/admin/policies/scan", json={**BODY, "queue": queue}, headers=ADMIN)
    assert r.status_code == 422 and r.json()["detail"] == "invalid_policy"
    assert client.get("/api/admin/policies/scan", headers=ADMIN).json()["queue"] == before


def test_queue_surrounding_whitespace_is_trimmed(client):
    r = client.put("/api/admin/policies/scan", json={**BODY, "queue": "  dms-data.q1 "}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["queue"] == "dms-data.q1"


# --- 2026-12-15 배치 지정 상한(override_max_nodes·override_max_procs_per_node) ---
# 키 부재 = 유지, 명시 null = NULL, 값 = 값. 기본값 미만 422, 기본값과 같으면 NULL, 기본값을 올리면 유지한 상한이 NULL 로 접힌다.
# 올리기는 세션 관리자만(공유 토큰 403 admin_session_required) -- 낮추기·비우기·기본값 변경은 토큰도 된다.

DSYNC = {**BODY, "max_nodes": 2, "procs_per_node": 8}


def _session(client, name="opadm"):
    """세션 관리자 로그인. Bearer 헤더가 세션 쿠키보다 우선하므로 세션 호출엔 헤더를 싣지 않는다(test_api_builds 관례)."""
    client.app.state.repos.accounts.create(name, "p", "admin", actor="t")
    assert client.post("/api/auth/login", json={"username": name, "password": "p"}).status_code == 200


def _row(client, tool="dsync"):
    return client.get(f"/api/admin/policies/{tool}", headers=ADMIN).json()


def _limits(client, tool="dsync"):
    row = _row(client, tool)
    return row["override_max_nodes"], row["override_max_procs_per_node"]


def test_seeded_and_listed_policies_carry_null_batch_limits(client):
    for row in client.get("/api/admin/policies", headers=ADMIN).json():
        assert row["override_max_nodes"] is None and row["override_max_procs_per_node"] is None


def test_session_admin_sets_both_batch_limits(client):
    _session(client)
    r = client.put("/api/admin/policies/dsync",
                   json={**DSYNC, "override_max_nodes": 4, "override_max_procs_per_node": 32})
    assert r.status_code == 200
    body = r.json()
    assert (body["max_nodes"], body["procs_per_node"]) == (2, 8)
    assert (body["override_max_nodes"], body["override_max_procs_per_node"]) == (4, 32)


def test_absent_keys_keep_the_stored_batch_limits(client):
    # 롤링 배포 중 두 칸을 모르는 옛 포탈 탭의 저장(키 부재)이 상한을 지우지 않는다 -- 토큰이어도(올리기가 아니다)
    _session(client)
    client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": 4, "override_max_procs_per_node": 32})
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "queue": "dms-data"}, headers=ADMIN)
    assert r.status_code == 200 and _limits(client) == (4, 32)
    # 한 칸만 보내면 그 칸만 바뀐다
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": None},
                      headers=ADMIN).status_code == 200
    assert _limits(client) == (None, 32)


def test_explicit_null_and_equal_to_default_store_null(client):
    _session(client)
    client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": 4, "override_max_procs_per_node": 32})
    # 비우기 -- 토큰도 된다(줄이기 전용)
    assert client.put("/api/admin/policies/dsync",
                      json={**DSYNC, "override_max_nodes": None, "override_max_procs_per_node": None},
                      headers=ADMIN).status_code == 200
    assert _limits(client) == (None, None)
    # 기본값과 같은 수 = 같은 뜻 → NULL(같은 수를 박아 두면 나중에 기본값을 올릴 때 422 함정이 된다)
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": 2, "override_max_procs_per_node": 8})
    assert r.status_code == 200 and (r.json()["override_max_nodes"], r.json()["override_max_procs_per_node"]) == (None, None)


@pytest.mark.parametrize("field,value", [("override_max_nodes", 1), ("override_max_procs_per_node", 4)])
def test_explicit_batch_limit_below_the_default_is_422(client, field, value):
    _session(client)
    before = _row(client)
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, field: value})
    assert r.status_code == 422 and r.json()["detail"] == "policy_override_below_default"
    assert _row(client) == before                       # 아무것도 쓰지 않았다(트랜잭션 롤백)


def test_raising_the_default_folds_a_kept_lower_limit_to_null(client):
    # 기본값을 유지 중인 상한 이상으로 올리는 저장(키 부재 -- 옛 탭)은 422 가 아니라 NULL 로 접는다(감사에 남는다)
    _session(client)
    client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": 4, "override_max_procs_per_node": 32})
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "max_nodes": 4, "procs_per_node": 16}, headers=ADMIN)
    assert r.status_code == 200
    assert _limits(client) == (None, 32)                # 노드 4 ≤ 새 기본 4 → NULL, 프로세스 32 > 16 → 유지
    # 명시로 준 값이 새 기본값보다 작으면 그때는 422
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "procs_per_node": 64, "override_max_procs_per_node": 32})
    assert r.status_code == 422 and r.json()["detail"] == "policy_override_below_default"


@pytest.mark.parametrize("field,bad,good", [
    ("override_max_nodes", 2147483648, 2147483647),
    ("override_max_procs_per_node", 1025, 1024),
    ("override_max_nodes", 0, 3), ("override_max_procs_per_node", -1, 9),
])
def test_batch_limit_sanity_bounds(client, field, bad, good):
    # 위생 상한은 기본값 칸과 같다(노드 int4 -- PostgreSQL 22003 500 방지, 프로세스 워커 빌더 1024)
    _session(client)
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, field: bad}).status_code == 422
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, field: good}).status_code == 200
    assert _row(client)[field] == good


def test_shared_token_cannot_raise_a_batch_limit(client):
    # 배치 지정 상한의 유일한 효과는 특권(root) 배치의 실효 자원이다 -- 배치 실행 설정의 3중 게이트를 공유 토큰이 정책 화면으로
    # 돌아가지 못하게 올리기는 세션 관리자만(새로 정하기도 올리기다).
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 32}, headers=ADMIN)
    assert r.status_code == 403 and r.json()["detail"] == "admin_session_required"
    assert _limits(client) == (None, None)
    _session(client)
    assert client.put("/api/admin/policies/dsync",
                      json={**DSYNC, "override_max_nodes": 4, "override_max_procs_per_node": 32}).status_code == 200
    client.post("/api/auth/logout")
    # 토큰: 올리기 403, 같은 값 다시 쓰기·낮추기·비우기·기본값 변경은 된다
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 64}, headers=ADMIN)
    assert r.status_code == 403 and r.json()["detail"] == "admin_session_required"
    assert _limits(client) == (4, 32)
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 32},
                      headers=ADMIN).status_code == 200
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 16},
                      headers=ADMIN).status_code == 200
    assert _limits(client) == (4, 16)
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_nodes": None},
                      headers=ADMIN).status_code == 200
    assert _limits(client) == (None, 16)
    # 낮춘 뒤 다시 올리기도 올리기다(옛 실효 상한 16 기준)
    assert client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 24},
                      headers=ADMIN).status_code == 403


def test_shared_token_can_still_change_the_default(client):
    # 기본값 변경은 지금처럼 require_admin(토큰 포함) -- 기본값을 올리면 실효 배치 상한도 따라 오르지만 그건 모든 잡에 보이는 변경이다
    r = client.put("/api/admin/policies/dsync", json={**DSYNC, "max_nodes": 6, "procs_per_node": 16}, headers=ADMIN)
    assert r.status_code == 200 and (r.json()["max_nodes"], r.json()["procs_per_node"]) == (6, 16)


def test_batch_limit_change_is_audited_with_the_locked_before_row(client):
    import json
    _session(client)
    client.put("/api/admin/policies/dsync", json={**DSYNC, "override_max_procs_per_node": 32})
    client.put("/api/admin/policies/dsync", json={**DSYNC, "procs_per_node": 64}, headers=ADMIN)   # 32 → NULL 로 접힘
    entries = [e for e in client.app.state.repos.control.audit_entries(limit=10)
               if e["mutation_class"] == "policy" and e["target_key"] == "dsync"]
    latest, first = entries[0], entries[1]
    assert latest["actor"] != first["actor"]            # 토큰 · 세션
    assert first["actor"] == "opadm"
    assert json.loads(first["after_state"])["override_max_procs_per_node"] == 32
    assert json.loads(latest["before_state"])["override_max_procs_per_node"] == 32
    after = json.loads(latest["after_state"])
    assert (after["procs_per_node"], after["override_max_procs_per_node"]) == (64, None)
