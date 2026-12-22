"""nsync Site 쌍별 추가 한도(2026-12-22 사용자 요청 「nsync 의 경우, source 와 destination 스토리지의 Site 가 특정 pair 인 경우 실행
한도를 추가적으로 거는 것도 추가해 줘」, repositories/nsync_site_limits 모듈 docstring).

층별: ① 저장소(정규화·멱등·감사·unknown_site·경합) ② 라우트(세션 전용·형 검증·슬래시 든 이름) ③ placement.resolve_fanout(정책 단계 →
Site 쌍 한도 → 노드 CPU 상한 모름 접기 → 노드 CPU 상한 -- 절대 상한, min 뿐) ④ planner(실제 두 스토리지·에이전트 보고로 nsync 를 태운다).
화면이 읽는 worker_pool.fanout_limits.site_pair 의 모양은 test_fanout_limit_contract 가 공용 사례와 대조한다.
"""
import pytest

from dms.db import load_json
from dms.domain import DomainValidationError
from dms.execution_manifests import MAX_PROCESSES_PER_WORKER
from dms.placement import INT4_MAX, PlacementError, resolve_fanout
from dms.planner import Planner
from dms.repositories import Repositories
from dms.repositories.nsync_site_limits import site_limit_for

ADMIN = {"Authorization": "Bearer tok-shared"}
URL = "/api/admin/nsync-site-limits"
NOW = "2026-08-02T10:00:00Z"


def _storage(repos, name, site=None):
    repos.storages.create(storage_name=name, mount_path=f"/mnt/{name}", managed_root=f"/mnt/{name}/dms",
                          backend_type="cephfs", actor="ops", site=site)
    repos.storages.set_status(name, "Ready", "ready_nodes=1")


def _audit(db):
    return [(a["operation"], a["target_key"], a["actor"],
             load_json(a["before_state"]) if a["before_state"] else None,
             load_json(a["after_state"]) if a["after_state"] else None)
            for a in db.query("SELECT * FROM audit_log WHERE mutation_class = 'nsync_site_limit' ORDER BY id")]


# --- ① 저장소 ---------------------------------------------------------------------------------------

def test_upsert_creates_updates_and_audits(db):
    repos = Repositories(db)
    _storage(repos, "src", "본사"); _storage(repos, "dst", "DC2")
    limits = repos.nsync_site_limits
    row = limits.upsert(" 본사 ", "DC2", max_nodes=2, procs_per_node=None, actor="ops")
    assert (row["source_site"], row["destination_site"], row["max_nodes"], row["procs_per_node"]) == ("본사", "DC2", 2, None)
    assert row["created_by"] == row["updated_by"] == "ops"
    db.execute("UPDATE nsync_site_limits SET created_at = 't0', updated_at = 't0'")
    row = limits.upsert("본사", "DC2", max_nodes=None, procs_per_node=4, actor="kim")      # 두 칸 전체 치환
    assert (row["max_nodes"], row["procs_per_node"]) == (None, 4)
    assert (row["created_at"], row["created_by"], row["updated_by"]) == ("t0", "ops", "kim") and row["updated_at"] != "t0"
    assert limits.get("본사", "DC2") == row and limits.list() == [row]
    audit = _audit(db)
    assert [(a[0], a[1], a[2]) for a in audit] == [("upsert", "본사->DC2", "ops"), ("upsert", "본사->DC2", "kim")]
    assert audit[0][3] is None and audit[0][4]["max_nodes"] == 2
    assert (audit[1][3]["max_nodes"], audit[1][4]["procs_per_node"]) == (2, 4)


def test_saving_the_same_values_again_is_a_no_op(db):
    repos = Repositories(db)
    _storage(repos, "s", "DC1")
    first = repos.nsync_site_limits.upsert("DC1", "DC1", max_nodes=2, procs_per_node=4, actor="ops")
    db.execute("UPDATE nsync_site_limits SET updated_at = 't0'")
    again = repos.nsync_site_limits.upsert("DC1", "DC1", max_nodes=2, procs_per_node=4, actor="kim")
    assert again == {**first, "updated_at": "t0"}                  # 「마지막 수정」이 바뀌지 않은 저장으로 오염되지 않는다
    assert len(_audit(db)) == 1


def test_direction_matters_and_one_site_can_pair_with_itself(db):
    repos = Repositories(db)
    _storage(repos, "a", "DC1"); _storage(repos, "b", "DC2")
    limits = repos.nsync_site_limits
    limits.upsert("DC2", "DC1", max_nodes=1, procs_per_node=None, actor="ops")
    limits.upsert("DC1", "DC2", max_nodes=2, procs_per_node=None, actor="ops")
    limits.upsert("DC1", "DC1", max_nodes=3, procs_per_node=None, actor="ops")
    assert [(r["source_site"], r["destination_site"], r["max_nodes"]) for r in limits.list()] == [
        ("DC1", "DC1", 3), ("DC1", "DC2", 2), ("DC2", "DC1", 1)]
    assert limits.get("DC2", "DC2") is None


def test_both_limits_empty_is_refused(db):
    repos = Repositories(db)
    _storage(repos, "a", "DC1")
    with pytest.raises(DomainValidationError) as e:
        repos.nsync_site_limits.upsert("DC1", "DC1", max_nodes=None, procs_per_node=None, actor="ops")
    assert e.value.reason_code == "site_limit_empty"
    assert repos.nsync_site_limits.list() == [] and _audit(db) == []


def test_a_new_pair_needs_sites_in_use_but_an_existing_pair_can_be_edited(db):
    # 오타 난 Site 의 한도가 조용히 안 걸리지 않게 새 쌍은 쓰이는 Site 만. 있던 쌍의 숫자 수정은 그 Site 를 쓰는 스토리지가
    # 사라졌어도 된다(지우고 다시 만들게 하지 않는다).
    repos = Repositories(db)
    _storage(repos, "a", "DC1"); _storage(repos, "b", "DC2"); _storage(repos, "legacy")
    limits = repos.nsync_site_limits
    for src, dst in (("DC1", "DC3"), ("DC3", "DC1"), ("dc1", "DC2")):      # 대소문자도 다른 이름이다
        with pytest.raises(DomainValidationError) as e:
            limits.upsert(src, dst, max_nodes=1, procs_per_node=None, actor="ops")
        assert e.value.reason_code == "unknown_site", (src, dst)
    assert limits.list() == [] and _audit(db) == []
    limits.upsert("DC1", "DC2", max_nodes=1, procs_per_node=None, actor="ops")
    repos.storages.delete("b", actor="ops")
    assert limits.get("DC1", "DC2") is not None                             # 스토리지 삭제는 이 표를 건드리지 않는다
    assert limits.upsert("DC1", "DC2", max_nodes=2, procs_per_node=8, actor="ops")["max_nodes"] == 2


def test_concurrent_first_insert_updates_instead_of_failing(db, monkeypatch):
    # 두 관리자가 같은 쌍을 동시에 처음 추가: 둘 다 「행 없음」을 읽고 INSERT 로 간다 -- PK 충돌이 500 이 아니라 수정이 된다
    # (ON CONFLICT DO UPDATE). created_* 는 먼저 만든 쪽 것이 남는다.
    repos = Repositories(db)
    _storage(repos, "a", "DC1")
    limits = repos.nsync_site_limits
    limits.upsert("DC1", "DC1", max_nodes=1, procs_per_node=None, actor="first")
    monkeypatch.setattr(limits, "_lock", lambda *a: None)                    # 내 읽기 때는 아직 없었다
    row = limits.upsert("DC1", "DC1", max_nodes=5, procs_per_node=6, actor="second")
    assert (row["max_nodes"], row["procs_per_node"], row["created_by"], row["updated_by"]) == (5, 6, "first", "second")
    assert len(limits.list()) == 1


def test_remove_is_normalized_audited_and_reports_absence(db):
    repos = Repositories(db)
    _storage(repos, "a", "서울 1")
    repos.nsync_site_limits.upsert("서울 1", "서울 1", max_nodes=1, procs_per_node=None, actor="ops")
    assert repos.nsync_site_limits.remove(" 서울  1", "서울 1 ", actor="kim") is True
    assert repos.nsync_site_limits.remove("서울 1", "서울 1", actor="kim") is False
    [_, (op, key, actor, before, after)] = _audit(db)
    assert (op, key, actor, before["max_nodes"], after) == ("remove", "서울 1->서울 1", "kim", 1, None)


@pytest.mark.parametrize("src, dst", [
    (None, "DC2"), ("DC1", None), ("", "DC2"), ("DC1", "  "), (7, "DC2"), ("DC1", True)])
def test_lookup_skips_unassigned_sites(db, src, dst):
    # 모름(NULL)·빈칸·변조 = 한도 없음 -- 표를 읽지도 않는다(fail-open: 옛 스토리지의 sync 를 막지 않는다).
    class _Boom:
        nsync_site_limits = property(lambda self: pytest.fail("미지정 Site 로 조회했다"))
    assert site_limit_for(_Boom(), {"site": src}, {"site": dst}) is None
    assert site_limit_for(_Boom(), None, {"site": "DC2"}) is None
    assert site_limit_for(_Boom(), {}, {"site": "DC2"}) is None               # 칸 이전 행


# --- ② 라우트 ---------------------------------------------------------------------------------------

def _login(client, name="opadm", role="admin"):
    client.app.state.repos.accounts.create(name, "pw", role)
    assert client.post("/api/auth/login", json={"username": name, "password": "pw"}).status_code == 200


def _body(src="본사", dst="DC2", **kw):
    return {"source_site": src, "destination_site": dst, **kw}


@pytest.fixture
def sites(client):
    _storage(client.app.state.repos, "src", "본사"); _storage(client.app.state.repos, "dst", "DC2")
    return client


def test_routes_need_admin_and_writes_need_a_session(sites):
    client = sites
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=ADMIN).json() == []                       # 조회는 토큰도 된다
    # 한도를 푸는 손잡이라 변경은 세션 관리자만 -- 모든 노드 에이전트가 공유 토큰을 갖는다.
    for headers in (ADMIN, {**ADMIN, "x-dms-actor": "node:storage-01"}):
        for r in (client.put(URL, json=_body(max_nodes=1), headers=headers),
                  client.delete(URL, params=_body(), headers=headers)):
            assert (r.status_code, r.json()["detail"]) == (403, "admin_session_required")
    _login(client, "u1", "user")
    for r in (client.get(URL), client.put(URL, json=_body(max_nodes=1)), client.delete(URL, params=_body())):
        assert (r.status_code, r.json()["detail"]) == (403, "admin_required")
    assert client.app.state.repos.nsync_site_limits.list() == []


def test_put_get_delete_round_trip(sites):
    client = sites
    _login(client)
    r = client.put(URL, json=_body(" 본사 ", max_nodes=2, procs_per_node=4))
    assert r.status_code == 200
    assert (r.json()["source_site"], r.json()["max_nodes"], r.json()["procs_per_node"], r.json()["updated_by"]) == (
        "본사", 2, 4, "opadm")
    r = client.put(URL, json=_body(max_nodes=3))                             # 두 숫자 칸은 전체 치환 -- 부재 = 한도 없음
    assert r.status_code == 200 and (r.json()["max_nodes"], r.json()["procs_per_node"]) == (3, None)
    assert client.get(URL).json() == [r.json()]
    r = client.delete(URL, params=_body(dst="DC2 "))
    assert r.status_code == 200
    assert r.json() == {"source_site": "본사", "destination_site": "DC2", "deleted": True}
    r = client.delete(URL, params=_body())
    assert (r.status_code, r.json()["detail"]) == (404, "site_limit_not_found")
    assert client.get(URL).json() == []


def test_site_names_with_a_slash_can_be_deleted(client):
    # 이름에 「/」 가 들어갈 수 있어 경로가 아니라 쿼리로 받는다.
    repos = client.app.state.repos
    _storage(repos, "a", "서울/판교 (A&B)"); _storage(repos, "b", "DC+2")
    _login(client)
    body = _body("서울/판교 (A&B)", "DC+2")
    assert client.put(URL, json={**body, "max_nodes": 1}).status_code == 200
    assert client.delete(URL, params=body).json() == {**body, "deleted": True}
    assert repos.nsync_site_limits.list() == []


def test_put_refusals_use_reason_codes(sites):
    client = sites
    _login(client)
    for body, code in ((_body(), "site_limit_empty"), (_body(max_nodes=None, procs_per_node=None), "site_limit_empty"),
                       (_body(dst="DC9", max_nodes=1), "unknown_site"),
                       (_body(src="", max_nodes=1), "storage_site_required"),
                       (_body(src=None, max_nodes=1), "storage_site_required"),
                       ({"source_site": "본사", "max_nodes": 1}, "storage_site_required"),
                       (_body(src="a\nb", max_nodes=1), "invalid_storage_site")):
        r = client.put(URL, json=body)
        assert (r.status_code, r.json()["detail"]) == (422, code), body
    for params, code in (({"source_site": "본사"}, "storage_site_required"),
                         ({"source_site": "본사", "destination_site": " "}, "storage_site_required"),
                         ({"source_site": "본사", "destination_site": "a\tb"}, "invalid_storage_site")):
        r = client.delete(URL, params=params)
        assert (r.status_code, r.json()["detail"]) == (422, code), params
    assert client.get(URL).json() == []


@pytest.mark.parametrize("field, top", [("max_nodes", INT4_MAX), ("procs_per_node", MAX_PROCESSES_PER_WORKER)])
def test_put_numbers_are_strict_and_bounded(sites, field, top):
    client = sites
    _login(client)
    for bad in (True, False, "4", 4.0, 4.5, 0, -1, top + 1, [4]):
        r = client.put(URL, json=_body(**{field: bad}))
        assert r.status_code == 422 and isinstance(r.json()["detail"], list), bad
    assert client.get(URL).json() == []
    assert client.put(URL, json=_body(**{field: top})).json()[field] == top
    assert client.put(URL, json=_body(**{field: 1})).json()[field] == 1


# --- ③ resolve_fanout -------------------------------------------------------------------------------

POLICY = {"tool": "nsync", "max_nodes": 8, "procs_per_node": 8, "queue": "dms-data", "default_priority": "mid",
          "max_priority": "high", "execution_timeout_seconds": 3600, "enabled": 1,
          "override_max_nodes": 12, "override_max_procs_per_node": 32}
SIDES = {"source": [f"s{i:02d}" for i in range(16)], "destination": [f"d{i:02d}" for i in range(16)]}
ALL = SIDES["source"] + SIDES["destination"]
BIG = {n: 63 for n in ALL}


def _pair(max_nodes=None, procs_per_node=None):
    # 저장소가 돌려주는 행 그대로(시각·작성자 칸 포함) -- fanout_limits 에는 네 칸만 실린다.
    return {"source_site": "본사", "destination_site": "DC2", "max_nodes": max_nodes, "procs_per_node": procs_per_node,
            "created_at": "t", "created_by": "ops", "updated_at": "t", "updated_by": "ops"}


def _fan(site_pair, *, cand=SIDES, caps=BIG, policy=POLICY, **kw):
    return resolve_fanout(policy, cand, priority="mid", node_cpu_caps=caps, site_pair=site_pair, **kw)


def _shape(out):
    return out["source_count"], out["destination_count"], out["procs_per_node"]


BATCH = {"allow_batch_limit": True, "requested_node_count": 10, "requested_procs_per_node": 16}


@pytest.mark.parametrize("kw, free", [
    ({}, (8, 8, 8)),                                                         # 단건·비운 배치 = 정책 기본값
    ({"allow_batch_limit": True}, (8, 8, 8)),
    (BATCH, (10, 10, 16)),                                                   # 배치 지정(기본값 위 · 배치 지정 상한 안)
    ({"requested_node_count": 10, "requested_procs_per_node": 16}, (8, 8, 8)),   # 배치 아닌 지정(변조·시험 경로)
], ids=["single", "batch-blank", "batch-asked", "single-asked"])
def test_pair_limit_is_an_absolute_ceiling_for_every_kind_of_job(kw, free):
    assert _shape(_fan(None, **kw)) == free
    assert _shape(_fan(_pair(2, 4), **kw)) == (2, 2, 4)                      # max_nodes 는 면당
    assert _shape(_fan(_pair(max_nodes=2), **kw)) == (2, 2, free[2])          # 한 칸만 = 다른 칸은 정책 그대로
    assert _shape(_fan(_pair(procs_per_node=4), **kw)) == (free[0], free[1], 4)
    out = _fan(_pair(2, 4), **kw)
    assert (out["node_count"], out["process_count"], out["procs_per_node_requested"]) == (4, 16, 4)


@pytest.mark.parametrize("kw", [{}, BATCH], ids=["blank", "asked"])
@pytest.mark.parametrize("pair", [(12, 32), (INT4_MAX, MAX_PROCESSES_PER_WORKER), (None, 32), (100, None)])
def test_a_looser_pair_limit_never_raises_anything(kw, pair):
    # min 뿐이다 -- 정책보다 큰 쌍 한도는 효과가 없다(늘리는 손잡이가 아니다). 기록(site_pair)은 남는다.
    free, out = _fan(None, **kw), _fan(_pair(*pair), **kw)
    assert out["fanout_limits"].pop("site_pair")["max_nodes"] == pair[0]
    assert out == free


def test_the_record_keeps_the_policy_stage_and_adds_the_pair():
    free, out = _fan(None, **BATCH), _fan(_pair(2, 4), **BATCH)
    assert "site_pair" not in free["fanout_limits"]                           # 행이 없으면 키 자체가 없다
    assert out["fanout_limits"] == {
        "policy": "nsync",
        "procs_per_node": {"asked": 16, "limit": 32, "kind": "batch"},        # 정책 단계의 기록은 그대로
        "nodes": {"asked": 10, "limit": 12, "kind": "batch", "per_side": True},
        "site_pair": {"source_site": "본사", "destination_site": "DC2", "max_nodes": 2, "procs_per_node": 4}}
    assert _fan(_pair(max_nodes=2))["fanout_limits"]["site_pair"]["procs_per_node"] is None


def test_pair_limit_comes_before_the_unknown_cpu_fold():
    # 쌍 한도 뒤 값이 기본값(8) 이하면 접기가 없다 -- 모름 노드도 「담음」이라 지금 규칙(fail-open) 그대로다.
    unknown = {n: None for n in ALL}
    out = _fan(_pair(procs_per_node=6), caps=unknown, **BATCH)
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["cpu_cap_known"]) == (6, 6, False)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 16, "limit": 32, "kind": "batch"}
    # 쌍 한도가 기본값 위면(12) 접기가 이어서 더 낮춘다 -- 결정한 것은 접기다(kind cpu_unknown, limit 기본값).
    out = _fan(_pair(procs_per_node=12), caps=unknown, **BATCH)
    assert (out["procs_per_node"], out["procs_per_node_requested"]) == (8, 8)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 16, "limit": 8, "kind": "cpu_unknown"}
    # 고르는 순서도 쌍 한도 뒤 값으로 본다: 6 이면 상한 7 인 노드가 「담는」 노드다(16 이면 못 담음이라 뒤로 밀렸다).
    cand = {"source": ["a", "b"], "destination": ["d"]}
    caps = {"a": 7, "b": 63, "d": 63}
    one = {**BATCH, "requested_node_count": 1}
    assert _fan(None, cand=cand, caps=caps, **one)["candidates"]["source"] == ["b"]
    assert _fan(_pair(procs_per_node=6), cand=cand, caps=caps, **one)["candidates"]["source"] == ["a"]


def test_pair_limit_comes_before_the_node_cpu_clamp():
    caps = {**BIG, **{n: 3 for n in ALL}}
    out = _fan(_pair(procs_per_node=4), caps=caps, **BATCH)
    # procs_per_node_requested = 정책·쌍 한도 뒤, CPU 클램프 전 -- stepper 재클램프가 이 뜻으로 읽는다.
    assert (out["procs_per_node"], out["procs_per_node_requested"]) == (3, 4)


def test_pair_limit_is_ignored_for_single_side_candidates():
    # dsync·scan·rm 은 한 면이다 -- 행이 넘어와도 걸지 않고 기록도 남기지 않는다(변조 값이어도 막지 않는다).
    cand = {"primary": SIDES["source"]}
    free = _fan(None, cand=cand, **BATCH)
    assert _fan(_pair(1, 1), cand=cand, **BATCH) == free
    assert _fan(_pair("x", 0), cand=cand, **BATCH) == free


@pytest.mark.parametrize("bad", [0, -1, True, False, "4", 4.0, [4]])
@pytest.mark.parametrize("field", ["max_nodes", "procs_per_node"])
def test_tampered_pair_limit_is_refused(field, bad):
    # 라우트가 못 만드는 값 = 변조 -- 조용히 한도 없음으로 풀지 않는다(batch_limit 관례, fail-closed).
    with pytest.raises(PlacementError) as e:
        _fan(_pair(**{field: bad}))
    assert e.value.reason_code == "invalid_policy"


@pytest.mark.parametrize("pair", [(INT4_MAX + 1, None), (None, MAX_PROCESSES_PER_WORKER + 1)])
def test_pair_limit_above_the_hygiene_bound_is_refused(pair):
    with pytest.raises(PlacementError) as e:
        _fan(_pair(*pair))
    assert e.value.reason_code == "invalid_policy"


# --- ④ planner --------------------------------------------------------------------------------------

class _Settings:
    agent_report_stale_seconds = 300
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})


def _report(repos, node, storages, *, cores=64, tools=("nsync",)):
    repos.agents.ingest(node, {
        "node_name": node,
        "mounts": [{"storage_name": s, "mount_path": f"/mnt/{s}", "status": "Ready", "writable": True} for s in storages],
        "tools": [{"name": t, "status": "Ready"} for t in tools],
        "k8s_node": {"schedulable": True, "reason": None, "transient": False,
                     "allocatable_cpu_m": cores * 1000, "capacity_cpu_m": cores * 1000}},
        reported_at="2026-08-02T09:59:00Z")


@pytest.fixture
def world(db):
    """본사(src) → DC2(dst) 두 스토리지, 면마다 노드 3대(서로 다른 노드 -- dsync 후보가 없어 nsync), 정책 노드 3(면당)·프로세스 8,
    배치 지정 상한 노드 3·프로세스 16, 쌍 한도(면당 2대·노드당 4)."""
    repos = Repositories(db)
    repos.accounts.create("ops", "pw", "admin")
    _storage(repos, "src", "본사"); _storage(repos, "dst", "DC2")
    for tool in ("nsync", "dsync"):
        repos.control.upsert_policy(tool, max_nodes=3, procs_per_node=8, queue="dms-data", default_priority="mid",
                                    max_priority="high", preview_timeout_seconds=3600, execution_timeout_seconds=3600,
                                    enabled=True, actor="admin", override_max_procs_per_node=16)
    for i in range(1, 4):
        _report(repos, f"s{i}", ["src"]); _report(repos, f"d{i}", ["dst"])
    repos.nsync_site_limits.upsert("본사", "DC2", max_nodes=2, procs_per_node=4, actor="ops")
    return repos


def _plan(repos, *, src="src", dst="dst", batch=False, **payload):
    rid = repos.requests.create(
        operation="sync", requester_id="ops", actor="ops", auth_method="session", priority="mid",
        resource_key=f"k:{src}:{dst}:{batch}:{sorted(payload.items())}", batch_id="b" * 32 if batch else None,
        payload={"source_storage": src, "source": "a", "destination_storage": dst, "destination": "b", "options": {},
                 "run_as_root": True, "owner_username": None, **payload})
    outcome = Planner(repos, settings=_Settings()).run_once(now_iso=NOW)[rid]
    jobs = repos.data_jobs.list_jobs(request_id=rid)
    events = [e for e in repos.observability.events_for_request(rid)
              if e["event_type"] in ("fanout_clamped_to_policy", "fanout_clamped_to_site_pair", "procs_clamped_to_node_cpu")]
    return outcome, (jobs[0]["worker_pool"] if jobs else None), events


def test_planner_applies_the_pair_limit_to_a_single_sync_and_says_so(world):
    outcome, wp, events = _plan(world)
    assert (outcome, wp["tool"]) == ("planned", "nsync")
    assert (wp["source_count"], wp["destination_count"], wp["procs_per_node"], wp["process_count"]) == (2, 2, 4, 16)
    assert wp["candidates"] == {"source": ["s1", "s2"], "destination": ["d1", "d2"]}
    assert wp["fanout_limits"]["site_pair"] == {"source_site": "본사", "destination_site": "DC2",
                                               "max_nodes": 2, "procs_per_node": 4}
    [ev] = events                                                            # 지정이 없어 기본값이 줄어든 경우도 남긴다
    assert (ev["event_type"], ev["component"], ev["severity"]) == ("fanout_clamped_to_site_pair", "planner", "info")
    assert ev["message"] == "노드당 프로세스 8 → 4 · 노드 수(소스·목적지 각각) 3 → 2 (nsync Site 쌍 한도 — 본사 → DC2)"
    assert ev["payload"] == {
        "site_pair": {"source_site": "본사", "destination_site": "DC2", "max_nodes": 2, "procs_per_node": 4},
        "procs_per_node": {"before": 8, "limit": 4, "applied": 4},
        "nodes": {"before": 3, "limit": 2, "applied": 2, "per_side": True}}


def test_planner_pair_limit_wins_over_the_batch_limit_and_events_read_in_order(world):
    # 지정 32 → 배치 지정 상한 16 → 쌍 한도 4 → 노드 CPU 상한 2. 정책 이벤트의 applied 는 정책 단계 뒤 값(16)이다 --
    # procs_per_node_requested(쌍 한도까지 거친 4)를 그대로 쓰면 정책이 4 로 줄였다고 말한다.
    for n in ("s1", "s2", "s3", "d1", "d2", "d3"):
        _report(world, n, ["src" if n[0] == "s" else "dst"], cores=3)
    outcome, wp, events = _plan(world, batch=True, procs_per_node=32, node_count=5)
    assert outcome == "planned"
    assert (wp["procs_per_node"], wp["procs_per_node_requested"], wp["source_count"]) == (2, 4, 2)
    assert [e["event_type"] for e in events] == [
        "fanout_clamped_to_policy", "fanout_clamped_to_site_pair", "procs_clamped_to_node_cpu"]
    policy, pair, cpu = events
    assert policy["message"] == "노드당 프로세스 32 → 16 (nsync 정책 배치 지정 상한)"      # 노드 후보 3대 = 한도 3 -- 정책 탓이 아니다
    assert (policy["payload"]["procs_per_node"]["applied"], policy["payload"]["nodes"]["applied"]) == (16, 3)
    assert pair["message"] == "노드당 프로세스 16 → 4 · 노드 수(소스·목적지 각각) 3 → 2 (nsync Site 쌍 한도 — 본사 → DC2)"
    assert cpu["message"] == "노드당 프로세스 4 → 2 (노드 CPU 상한)"


def test_planner_event_names_only_the_field_the_pair_cut(world):
    limits = world.nsync_site_limits
    limits.upsert("본사", "DC2", max_nodes=None, procs_per_node=4, actor="ops")
    _, wp, [ev] = _plan(world)
    assert (wp["source_count"], ev["message"]) == (3, "노드당 프로세스 8 → 4 (nsync Site 쌍 한도 — 본사 → DC2)")
    assert ev["payload"]["nodes"] == {"before": 3, "limit": None, "applied": 3, "per_side": True}
    limits.upsert("본사", "DC2", max_nodes=1, procs_per_node=8, actor="ops")           # 프로세스는 기본값과 같다 = 줄지 않음
    _, wp, [ev] = _plan(world, node_count=2)
    assert (wp["source_count"], ev["message"]) == (1, "노드 수(소스·목적지 각각) 2 → 1 (nsync Site 쌍 한도 — 본사 → DC2)")
    limits.upsert("본사", "DC2", max_nodes=3, procs_per_node=8, actor="ops")           # 둘 다 정책과 같다 -- 이벤트 없음, 기록은 남는다
    _, wp, events = _plan(world, node_count=3)
    assert events == [] and wp["fanout_limits"]["site_pair"]["max_nodes"] == 3


def test_planner_does_not_blame_the_pair_for_short_candidates(world):
    # 정책(면당 8) · 쌍 한도(면당 3) · 후보 면마다 3대 -- 노드 수를 정한 것은 후보 수다. 한 면이라도 후보가 더 많으면 쌍 한도다.
    world.control.upsert_policy("nsync", max_nodes=8, procs_per_node=8, queue="dms-data", default_priority="mid",
                                max_priority="high", preview_timeout_seconds=3600, execution_timeout_seconds=3600,
                                enabled=True, actor="admin")
    world.nsync_site_limits.upsert("본사", "DC2", max_nodes=3, procs_per_node=None, actor="ops")
    _, wp, events = _plan(world)
    assert (wp["source_count"], wp["destination_count"], events) == (3, 3, [])
    _report(world, "d4", ["dst"])
    _, wp, [ev] = _plan(world, node_count=8)
    assert (wp["source_count"], wp["destination_count"]) == (3, 3)
    assert ev["message"] == "노드 수(소스·목적지 각각) 8 → 3 (nsync Site 쌍 한도 — 본사 → DC2)"


def test_planner_event_is_silent_on_processes_when_the_unknown_cpu_fold_went_lower(world):
    # 지정 32 → 상한 16 → 쌍 한도 12 → (상한 모름) 기본값 8: 결정한 것은 접기다 -- 쌍 한도 이벤트는 노드만 말한다.
    world.nsync_site_limits.upsert("본사", "DC2", max_nodes=2, procs_per_node=12, actor="ops")
    for i in range(1, 4):
        for side, storage in (("s", "src"), ("d", "dst")):
            world.agents.ingest(f"{side}{i}", {
                "node_name": f"{side}{i}",
                "mounts": [{"storage_name": storage, "mount_path": f"/mnt/{storage}", "status": "Ready", "writable": True}],
                "tools": [{"name": "nsync", "status": "Ready"}]}, reported_at="2026-08-02T09:59:00Z")
    _, wp, events = _plan(world, batch=True, procs_per_node=32)
    assert (wp["procs_per_node"], wp["fanout_limits"]["procs_per_node"]["kind"]) == (8, "cpu_unknown")
    assert [e["message"] for e in events] == [
        "노드당 프로세스 32 → 8 (nsync 정책 기본값 — 노드 CPU 상한 모름)",
        "노드 수(소스·목적지 각각) 3 → 2 (nsync Site 쌍 한도 — 본사 → DC2)"]


@pytest.mark.parametrize("column", ["source", "destination"])
@pytest.mark.parametrize("value", [None, ""])
def test_planner_skips_the_pair_when_a_site_is_unassigned(world, column, value):
    # 미지정(옛 행) = 모름 = 한도 없음 -- 거부하지 않는다(fail-open). 화면이 「그 스토리지엔 안 걸린다」를 말한다.
    world.db.execute("UPDATE storages SET site = :v WHERE storage_name = :n",
                     {"v": value, "n": "src" if column == "source" else "dst"})
    outcome, wp, events = _plan(world)
    assert outcome == "planned" and (wp["source_count"], wp["destination_count"], wp["procs_per_node"]) == (3, 3, 8)
    assert "site_pair" not in wp["fanout_limits"] and events == []


def test_planner_pair_limit_is_directional(world):
    # 본사 → DC2 만 걸었다 -- DC2 → 본사 는 따로 걸어야 한다.
    outcome, wp, events = _plan(world, src="dst", dst="src")
    assert outcome == "planned" and (wp["source_count"], wp["procs_per_node"]) == (3, 8)
    assert "site_pair" not in wp["fanout_limits"] and events == []


def test_planner_does_not_apply_the_pair_to_dsync(world):
    # 두 스토리지를 함께 마운트한 노드가 있으면 dsync 다 -- 같은 Site 쌍이어도 nsync 한도는 걸리지 않는다.
    for n in ("x1", "x2", "x3"):
        _report(world, n, ["src", "dst"], tools=("dsync", "nsync"))
    outcome, wp, events = _plan(world)
    assert (outcome, wp["tool"]) == ("planned", "dsync")
    assert (wp["node_count"], wp["procs_per_node"]) == (3, 8)
    assert "site_pair" not in wp["fanout_limits"] and events == []


def test_planner_applies_a_pair_within_one_site(world):
    _storage(world, "src2", "DC1"); _storage(world, "dst2", "DC1")
    for i in range(1, 4):
        _report(world, f"p{i}", ["src2"]); _report(world, f"q{i}", ["dst2"])
    world.nsync_site_limits.upsert("DC1", "DC1", max_nodes=1, procs_per_node=None, actor="ops")
    _, wp, [ev] = _plan(world, src="src2", dst="dst2")
    assert (wp["source_count"], wp["destination_count"], wp["procs_per_node"]) == (1, 1, 8)
    assert ev["message"] == "노드 수(소스·목적지 각각) 3 → 1 (nsync Site 쌍 한도 — DC1 → DC1)"


def test_planner_refuses_a_tampered_pair_row_for_that_pair_only(world):
    world.db.execute("UPDATE nsync_site_limits SET procs_per_node = 0")
    outcome, wp, _ = _plan(world)
    assert (outcome, wp) == ("rejected:invalid_policy", None)
    assert _plan(world, src="dst", dst="src")[0] == "planned"                # 그 행을 쓰지 않는 계획은 막지 않는다


def test_planner_uses_the_site_at_plan_time(world):
    # Site 는 계획 입력이다 -- 제출 뒤 바뀌면 이후 계획부터 새 값으로 찾고, 이미 계획된 잡은 그대로 둔다.
    _, planned, _ = _plan(world)
    world.storages.update("dst", mount_path="/mnt/dst", managed_root="/mnt/dst/dms", backend_type="cephfs",
                          enabled=True, actor="ops", site="DC3")
    outcome, wp, _ = _plan(world, node_count=3)
    assert outcome == "planned" and "site_pair" not in wp["fanout_limits"] and wp["source_count"] == 3
    assert planned["source_count"] == 2
