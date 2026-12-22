"""스토리지 Site(위치, 2026-12-22 사용자 요청 「스토리지를 등록할 때, Site (위치) 를 필수적으로 같이 등록하게 할것」).

정규화(repositories.storages.normalize_site) 하나가 스토리지 행과 nsync Site 쌍 한도(repositories/nsync_site_limits)의 이름을 같은
모양으로 만든다 -- 두 쪽이 갈라지면 화면엔 같은 이름인데 한도가 조용히 안 걸린다. 「필수」는 등록 라우트의 규칙이고(저장소 create 는
None = NULL = 미지정), 수정 PUT 은 생략·null = 유지(옛 클라이언트·목록 화면의 사용 범위 PUT)다. 구형 DB 업그레이드는 test_migrations.
"""
import pytest

from dms.db import load_json
from dms.domain import DomainValidationError
from dms.repositories import Repositories
from dms.repositories.storages import SITE_MAX, SiteChangeForbidden, normalize_site

ADMIN = {"Authorization": "Bearer tok-shared"}
PATHS = {"mount_path": "/mnt/ceph", "managed_root": "/mnt/ceph/dms", "backend_type": "cephfs"}


def _post(client, name="ceph-a", **kw):
    return client.post("/api/admin/storages", json={"storage_name": name, **PATHS, **kw}, headers=ADMIN)


def _put(client, name="ceph-a", headers=ADMIN, **kw):
    return client.put(f"/api/admin/storages/{name}", json={**PATHS, "enabled": True, **kw}, headers=headers)


def _login_admin(client, name="ops1"):
    client.app.state.repos.accounts.create(name, "pw", "admin")
    assert client.post("/api/auth/login", json={"username": name, "password": "pw"}).status_code == 200


# --- 정규화 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, want", [
    ("DC1", "DC1"),
    ("  본사  ", "본사"),
    ("본사   제2 \u00a0 전산실", "본사 제2 전산실"),              # 안쪽 연속 공백(줄바꿈 없는 공백 포함)은 한 칸
    ("DC\u00a01", "DC 1"), ("DC\u30001", "DC 1"),                 # 붙여넣은 특수 공백 한 개도 보통 공백으로 -- 눈으로 못 가른다
    ("DC1\n", "DC1"),                                             # 끝의 줄바꿈은 앞뒤 공백이다(복사해 붙인 값)
    ("\u1107\u1169\u11ab\u1109\u1161", "본사"),                    # NFD 자모(macOS 붙여넣기) → NFC
    ("서울/판교 (IDC-2)", "서울/판교 (IDC-2)"),                    # 슬래시·괄호 허용
    ("dc1", "dc1"),                                               # 대소문자는 구별한다(조용히 바꾸지 않는다)
    ("가" * SITE_MAX, "가" * SITE_MAX),
    (" " + "a" * SITE_MAX + " ", "a" * SITE_MAX),                 # 길이는 정규화한 뒤에 잰다
])
def test_normalize_site(raw, want):
    assert normalize_site(raw) == want
    assert normalize_site(want) == want                            # 멱등 -- 저장된 값을 다시 넣어도 같은 키다


@pytest.mark.parametrize("raw", ["", " ", " \t\n ", "\u00a0\u3000"])
def test_blank_site_is_required(raw):
    with pytest.raises(DomainValidationError) as e:
        normalize_site(raw)
    assert e.value.reason_code == "storage_site_required"


@pytest.mark.parametrize("raw", [
    None, 5, True, ["DC1"], {"a": 1}, b"DC1",                      # 문자열 아님
    "a" * (SITE_MAX + 1),
    "DC\n1", "DC\t1", "DC\x001", "DC\x7f1",                        # 안쪽 제어 문자는 공백으로 뭉개지 않고 거부
    "DC\u200b1", "\u200b", "\ufeffDC1", "DC1\u200d", "DC\u202e1",  # 폭 없는·방향 문자 -- 같아 보이는 이름 둘
    "DC\u20281", "DC\u20291",                                      # 줄·문단 구분자
    "DC\ud8001",                                                   # 짝 없는 서로게이트(저장소 인코딩이 터진다)
])
def test_unusable_site_is_invalid(raw):
    with pytest.raises(DomainValidationError) as e:
        normalize_site(raw)
    assert e.value.reason_code == "invalid_storage_site"


# --- 저장소 -----------------------------------------------------------------------------------------

def test_repo_create_site_is_optional_but_a_given_value_is_normalized(db):
    repos = Repositories(db)
    row = repos.storages.create(storage_name="s0", **PATHS, actor="ops")
    assert row["site"] is None                                    # 필수의 강제는 라우트다(저장소 docstring)
    row = repos.storages.create(storage_name="s1", **PATHS, actor="ops", site="  본사  1 ")
    assert row["site"] == "본사 1"
    for bad, code in (("", "storage_site_required"), ("a\nb", "invalid_storage_site"), (7, "invalid_storage_site")):
        with pytest.raises(DomainValidationError) as e:
            repos.storages.create(storage_name="s2", **PATHS, actor="ops", site=bad)
        assert e.value.reason_code == code
    assert repos.storages.get("s2") is None


def test_repo_update_none_keeps_the_locked_row_value_and_audits_changes(db):
    repos = Repositories(db)
    repos.storages.create(storage_name="s1", **PATHS, actor="ops", site="DC1")
    base = dict(**PATHS, enabled=True, actor="ops")
    assert repos.storages.update("s1", **base)["site"] == "DC1"
    assert repos.storages.update("s1", **base, site=" DC2 ")["site"] == "DC2"
    for bad, code in (("  ", "storage_site_required"), ("a" * (SITE_MAX + 1), "invalid_storage_site")):
        with pytest.raises(DomainValidationError) as e:
            repos.storages.update("s1", **base, site=bad)
        assert e.value.reason_code == code
    assert repos.storages.get("s1")["site"] == "DC2"
    audit = db.query("""SELECT operation, before_state, after_state FROM audit_log
                        WHERE mutation_class = 'storage' AND target_key = 's1' ORDER BY id""")
    assert [(a["operation"], (load_json(a["before_state"]) or {}).get("site") if a["before_state"] else None,
             load_json(a["after_state"])["site"]) for a in audit] == [
        ("create", None, "DC1"), ("update", "DC1", "DC1"), ("update", "DC1", "DC2")]


def test_repo_update_keep_reads_the_locked_row_not_the_earlier_read(db, monkeypatch):
    # 유지(None)는 잠근 행 기준이다 -- 앞서 읽은 before 로 되쓰면 그 사이 다른 PUT 이 바꾼 Site 를 조용히 되돌린다.
    repos = Repositories(db)
    repos.storages.create(storage_name="s1", **PATHS, actor="ops", site="DC1")
    real, raced = repos.storages.get, []

    def get(name):
        row = real(name)
        if not raced:                                              # update 의 첫 읽기 직후 다른 PUT 이 끝난 모양
            raced.append(1)
            db.execute("UPDATE storages SET site = 'DC2' WHERE storage_name = 's1'")
        return row
    monkeypatch.setattr(repos.storages, "get", get)
    assert repos.storages.update("s1", **PATHS, enabled=True, actor="ops")["site"] == "DC2"


def test_repo_site_change_gate_judges_the_locked_row(db, monkeypatch):
    # 미지정으로 읽은 직후 관리자가 Site 를 채웠다 -- 먼저 읽은 값으로 판정하면 「처음 채우기」로 보고 그 값을 덮는다.
    repos = Repositories(db)
    repos.storages.create(storage_name="s1", **PATHS, actor="ops")
    real, raced = repos.storages.get, []

    def get(name):
        row = real(name)
        if not raced:
            raced.append(1)
            db.execute("UPDATE storages SET site = 'DC1' WHERE storage_name = 's1'")
        return row
    monkeypatch.setattr(repos.storages, "get", get)
    with pytest.raises(SiteChangeForbidden):
        repos.storages.update("s1", **PATHS, enabled=True, actor="token:shared-token", site="DC2", allow_site_change=False)
    assert real("s1")["site"] == "DC1"


# --- 등록·수정 라우트 ---------------------------------------------------------------------------------

def test_create_requires_a_site_with_the_reason_code(client):
    # 부재·null·빈칸 모두 pydantic 원시 목록이 아니라 사유 코드다 -- 화면(옛 탭 포함)이 한국어 문구를 보인다.
    for body in ({}, {"site": None}, {"site": ""}, {"site": "  \u3000 "}):
        r = _post(client, **body)
        assert (r.status_code, r.json()["detail"]) == (422, "storage_site_required"), body
    for bad in ("a" * (SITE_MAX + 1), "DC\n1", "DC\u200b1"):
        r = _post(client, site=bad)
        assert (r.status_code, r.json()["detail"]) == (422, "invalid_storage_site"), bad
    assert _post(client, site=5).status_code == 422
    assert client.get("/api/admin/storages", headers=ADMIN).json() == []


def test_create_stores_the_normalized_site_and_lists_it(client):
    r = _post(client, site=" 본사 ")
    assert r.status_code == 201 and r.json()["site"] == "본사"
    [row] = client.get("/api/admin/storages", headers=ADMIN).json()
    assert row["site"] == "본사"


def test_put_omission_and_null_keep_the_site_and_blank_is_refused(client):
    _post(client, site="DC1")
    # 목록 화면의 사용 범위 PUT·옛 클라이언트는 site 를 보내지 않는다 -- 유지.
    for kw in ({"user_enabled": False}, {"site": None}):
        r = _put(client, **kw)
        assert r.status_code == 200 and r.json()["site"] == "DC1", kw
    r = _put(client, site="DC1")                                    # 같은 값을 다시 보내는 것은 바꾸는 것이 아니다
    assert r.status_code == 200 and r.json()["site"] == "DC1"
    for bad, code in (("", "storage_site_required"), ("   ", "storage_site_required"), ("x\x00", "invalid_storage_site")):
        r = _put(client, site=bad)
        assert (r.status_code, r.json()["detail"]) == (422, code)
    assert client.app.state.repos.storages.get("ceph-a")["site"] == "DC1"


def test_unassigned_legacy_row_stays_unassigned_until_a_site_is_given(client):
    # 옛 행(NULL = 미지정)은 site 를 모르는 PUT 으로 막히지도, 지어낸 값으로 채워지지도 않는다.
    client.app.state.repos.storages.create(storage_name="ceph-a", **PATHS, actor="seed")
    r = _put(client, enabled=False)
    assert r.status_code == 200 and r.json()["site"] is None
    assert _put(client, site="본사").json()["site"] == "본사"


def test_site_change_is_allowed_while_a_request_is_active(client):
    # 경로·백엔드 가드(storage_in_use_path_change)와 다르다 -- Site 는 경로가 아니라 계획 입력이라 진행 중 요청이 막지 않는다.
    _post(client, site="DC1")
    repos = client.app.state.repos
    repos.requests.create(operation="scan", requester_id="ops", actor="ops", resource_key="k", priority="mid",
                          payload={"storage": "ceph-a", "target": "t"}, auth_method="session")
    assert _put(client, mount_path="/mnt/other", managed_root="/mnt/other").json()["detail"] == "storage_in_use_path_change"
    _login_admin(client)
    r = _put(client, headers={}, site="DC2")
    assert r.status_code == 200 and r.json()["site"] == "DC2"


def test_changing_a_recorded_site_needs_a_session(client, db):
    # nsync Site 쌍 한도는 Site 이름에 걸리고 그 변경은 세션 전용이다 -- 모든 노드 에이전트가 가진 공유 토큰이 스토리지의 Site 를
    # 바꾸면 한도를 두고 쌍만 벗어난다(2026-12-22 사용자 결정: 이미 적힌 Site 의 변경만 막는다).
    _post(client, site="DC1")
    repos = client.app.state.repos
    before = repos.storages.get("ceph-a")
    audits = db.query_one("SELECT COUNT(*) AS n FROM audit_log")["n"]
    for headers in (ADMIN, {**ADMIN, "x-dms-actor": "node:storage-01"}):
        # 대소문자만 달라도 다른 Site 다. 같은 PUT 의 다른 칸(비활성화)도 함께 거부된다 -- 절반만 저장하지 않는다.
        for kw in ({"site": "DC2"}, {"site": "dc1"}, {"site": "DC2", "enabled": False}):
            r = _put(client, headers=headers, **kw)
            assert (r.status_code, r.json()["detail"]) == (403, "admin_session_required"), kw
    assert repos.storages.get("ceph-a") == before
    assert db.query_one("SELECT COUNT(*) AS n FROM audit_log")["n"] == audits
    # 바꾸는 것이 아니면 토큰도 그대로 된다: 생략·null·같은 값(정규화 뒤), 비상 비활성화.
    for kw in ({}, {"site": None}, {"site": " DC1 "}, {"enabled": False}):
        r = _put(client, **kw)
        assert r.status_code == 200 and r.json()["site"] == "DC1", kw
    assert repos.storages.get("ceph-a")["enabled"] == 0
    # 포탈(세션 관리자)은 바꿀 수 있다 -- 특권 목록 밖의 관리자도.
    _login_admin(client)
    r = _put(client, headers={}, site="DC2")
    assert r.status_code == 200 and (r.json()["site"], r.json()["updated_by"]) == ("DC2", "ops1")


@pytest.mark.parametrize("unset", [None, "", "  "])
def test_token_may_fill_an_unassigned_site_once(client, db, unset):
    # 미지정(NULL -- 변조된 빈칸도 쌍 한도는 미지정으로 읽는다)을 채우면 한도가 걸리기 시작할 뿐 풀리지 않는다. 채운 뒤에는 막힌다.
    client.app.state.repos.storages.create(storage_name="ceph-a", **PATHS, actor="seed")
    db.execute("UPDATE storages SET site = :s WHERE storage_name = 'ceph-a'", {"s": unset})
    r = _put(client, site="본사")
    assert r.status_code == 200 and r.json()["site"] == "본사"
    assert _put(client, site="DC2").status_code == 403
    assert client.app.state.repos.storages.get("ceph-a")["site"] == "본사"


def test_user_storage_list_does_not_carry_the_site(client):
    _post(client, site="DC1")
    [row] = client.get("/api/user/storages", headers=ADMIN).json()
    assert "site" not in row
