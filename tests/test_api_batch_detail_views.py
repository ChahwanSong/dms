"""배치 상세 조회 방식(GET /api/admin/batches/{id}?view=summary|items|payloads|reasons|all, 2026-11-16 -- 큰 배치 상세가 폴링마다 전
항목 상세 조인·수 MB 응답을 내던 것을 쪼갰다)과 항목 검색(q -- 경로·PV 이름, batch_item_search)의 계약. reasons(2026-12-09)는 실패·
거부·취소 사유 요약(batch_reasons), items 의 reason 은 그 막대를 누른 거르기다."""
import json

import pytest
from fastapi.testclient import TestClient

from dms import batch_item_search, batch_reasons
from dms.api.app import create_app

from test_k8s_submit import _k8s_settings, _login, world  # noqa: F401 -- world 는 픽스처(k8s 실데이터 동기화)

GPFS_ROOT = "pvc-52c6132d-bce6-4cbe-842a-dbe35245ab2c/pvc-52c6132d-bce6-4cbe-842a-dbe35245ab2c-data"   # PV 이름 models


def _admin(client):
    client.app.state.repos.accounts.create("admin", "pw", "admin", actor="t")
    client.post("/api/auth/login", json={"username": "admin", "password": "pw"})


def _scan_batch(repos, targets, *, storage="s1", status="Running", options=None):
    return repos.batches.create(operation="scan", requester_id="admin", actor="admin", max_concurrency=1,
                                options=options or {}, note=None, status=status,
                                items=[{"storage": storage, "target": t} for t in targets])


def _view(client, bid, **params):
    r = client.get(f"/api/admin/batches/{bid}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_no_view_and_all_are_the_old_full_response(client):
    # 롤링 중 옛 포탈 탭은 view 를 모른다 -- 항목 없는 응답을 받으면 확인 창이 「0 / 전체 0」으로 열려 root 삭제를 맹목 승인한다.
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b"])
    old = _view(client, bid)
    assert [it["seq"] for it in old["items"]] == [0, 1] and "auto_confirm_hold" in old
    assert "item_total" not in old and "filters" not in old
    assert _view(client, bid, view="all") == old


def test_summary_has_no_items_and_counts_every_known_status(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b", "c"])
    repos.batches.set_item_status(bid, 1, "Succeeded")
    s = _view(client, bid, view="summary")
    assert "items" not in s
    assert s["item_total"] == 3 and s["item_count"] == 3
    assert s["status_counts"] == {"Queued": 2, "Materialized": 0, "Stopped": 0, "Succeeded": 1, "Failed": 0, "Rejected": 0,
                                  "Cancelled": 0}
    assert s["first_payload"] == {"storage": "s1", "target": "a"}
    assert (s["storage"], s["source_storage"], s["destination_storage"]) == ("s1", None, None)
    # scan 은 확인 단계가 없어 실행 중 배너 재료를 세지 않는다(null = 말할 것 없음), direct 꺼짐도 null
    assert s["executing_count"] is None and s["direct_tools"] is None and s["auto_confirm_hold"] is None


def test_summary_executing_count_only_in_the_preview_phase_and_direct_tools_only_when_direct(client):
    _admin(client)
    repos = client.app.state.repos
    items = [{"source_storage": "s1", "source": f"a{i}", "destination_storage": "s2", "destination": f"b{i}"}
             for i in range(3)]
    bid = repos.batches.create(operation="sync", requester_id="admin", actor="admin", max_concurrency=2,
                               options={"direct": True}, note=None, status="Previewing", items=items)
    rid = repos.requests.create(operation="sync", requester_id="admin", actor="admin", resource_key="k-v-0",
                                payload={}, priority="mid", batch_id=bid)
    repos.batches.set_item_materialized(bid, 0, rid)
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a0", destination="b0", options={},
                                     tool="nsync", worker_pool={}, precondition={}, actor="planner")
    client.app.state.repos.batches._db.execute("UPDATE data_jobs SET state = 'Executing' WHERE job_id = :j", {"j": jid})
    repos.batches.set_item_status(bid, 2, "Rejected", reason_code="x")
    s = _view(client, bid, view="summary")
    assert s["executing_count"] == 1
    # 도구를 아는 항목 1(nsync), 미정 = 도구 모름이고 앞으로 돌 수 있는 항목(거부로 끝난 #2 는 빼고 #1 만)
    assert s["direct_tools"] == {"tools_known": 1, "nsync": 1, "undecided": 1}
    assert (s["source_storage"], s["destination_storage"], s["storage"]) == ("s1", "s2", None)
    repos.batches.set_status(bid, "Running")
    assert _view(client, bid, view="summary")["executing_count"] is None          # 미리보기 단계가 아니면 배너 없음


def test_items_pages_cover_the_whole_list_in_seq_order(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, [f"t{i}" for i in range(230)])
    for s in (0, 1, 2, 3):
        repos.batches.delete_item(bid, s * 50, only_queued=False)        # seq 구멍(단건 삭제는 다시 매기지 않는다)
    full = [it["seq"] for it in _view(client, bid)["items"]]
    got, offset = [], 0
    while True:
        p = _view(client, bid, view="items", offset=offset, limit=100)
        assert p["total"] == 226 and p["offset"] == offset and p["limit"] == 100
        assert p["filters"] == {"q": None, "status": None, "reason": None}
        if not p["items"]:
            break
        got += [it["seq"] for it in p["items"]]
        offset += 100
    assert got == full and len(set(got)) == 226
    # 쪽 행은 전체 조회의 그 seq 행과 같은 모양(상세 조인 열 포함)
    row = _view(client, bid, view="items", limit=1)["items"][0]
    assert row == _view(client, bid)["items"][0]
    assert {"request_state", "files_count", "job_state", "preview_summary", "job_tool", "completed_at"} <= set(row)


def test_items_limit_is_clamped_and_bad_values_are_422(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, [f"t{i}" for i in range(600)])
    assert _view(client, bid, view="items")["limit"] == 100                       # 기본 = 화면 쪽 크기
    assert len(_view(client, bid, view="items", limit=0)["items"]) == 1          # 0 → 1 로 접는다
    big = _view(client, bid, view="items", limit=9999, offset=0)
    assert big["limit"] == 500 and len(big["items"]) == 500
    tail = _view(client, bid, view="items", limit=500, offset=500)
    assert [it["seq"] for it in tail["items"]] == list(range(500, 600))
    out = _view(client, bid, view="items", offset=10_000)
    assert out["items"] == [] and out["total"] == 600                             # 범위 밖 = 빈 쪽, 수는 그대로
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "offset": -1}).status_code == 422
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "bogus"}).status_code == 422
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "q": "x" * 513}).status_code == 422
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "reason": "x" * 513}).status_code == 422
    assert client.get("/api/admin/batches/nope", params={"view": "items"}).status_code == 404


def test_items_status_filter_is_exact_and_unknown_is_empty(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b", "c", "d"])
    repos.batches.set_item_status(bid, 1, "Failed", reason_code="x")
    repos.batches.set_item_status(bid, 3, "Failed", reason_code="x")
    p = _view(client, bid, view="items", status="Failed")
    assert [it["seq"] for it in p["items"]] == [1, 3] and p["total"] == 2
    assert p["filters"] == {"q": None, "status": "Failed", "reason": None}
    none = _view(client, bid, view="items", status="Nope")
    assert none["items"] == [] and none["total"] == 0                              # 0 = 결과 없음(정상값)
    assert _view(client, bid, view="items", status="")["total"] == 4             # 빈 값 = 거르지 않음


def test_items_search_tokens_and_case_insensitive_on_paths(client):
    # 사용량 검색과 같은 뜻: 토큰마다 대소문자 무시 부분 일치, 토큰 사이 AND, 화살표는 구분자. 스토리지 이름은 칸이 아니다.
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["Team/Alpha/run1", "team/beta/run2", "other/alpha", "x_y%z"], storage="nfs-store")
    seqs = lambda **kw: [it["seq"] for it in _view(client, bid, view="items", **kw)["items"]]  # noqa: E731
    assert seqs(q="alpha") == [0, 2]
    assert seqs(q="TEAM alpha") == [0]
    assert seqs(q="team → run2") == [1]
    assert seqs(q="nfs") == []                                                      # 스토리지 이름은 거르지 않는다
    assert seqs(q="x_y%") == [3] and seqs(q="_") == [3]                            # 와일드카드 없음(글자 그대로)
    assert seqs(q="   ") == [0, 1, 2, 3]                                            # 토큰 없음 = 거르지 않음
    p = _view(client, bid, view="items", q="alpha", status="Queued", limit=1)
    assert p["total"] == 2 and [it["seq"] for it in p["items"]] == [0]
    assert p["filters"] == {"q": "alpha", "status": "Queued", "reason": None}


def test_items_search_never_matches_a_broken_payload_and_only_that_page_fails(db, settings):
    client = TestClient(create_app(settings, db), raise_server_exceptions=False)
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, [f"t{i}" for i in range(150)])
    db.execute("UPDATE batch_items SET payload = '{broken' WHERE batch_id = :b AND seq = 120", {"b": bid})
    assert _view(client, bid, view="summary")["item_total"] == 150               # 요약은 산다
    assert len(_view(client, bid, view="items", limit=100)["items"]) == 100      # 다른 쪽도 산다
    hits = _view(client, bid, view="items", q="t12")
    assert [it["seq"] for it in hits["items"]] == [12] + list(range(121, 130))   # 깨진 #120 은 어떤 검색어에도 안 걸린다
    # 그 행이 든 쪽은 view 없음과 같이 실패한다(행 payload 를 지어내지 않는다)
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "offset": 100}).status_code == 500


def test_payloads_is_every_item_without_the_join(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b"])
    repos.batches.set_item_status(bid, 1, "Succeeded")
    assert _view(client, bid, view="payloads") == {"items": [
        {"seq": 0, "payload": {"storage": "s1", "target": "a"}, "status": "Queued"},
        {"seq": 1, "payload": {"storage": "s1", "target": "b"}, "status": "Succeeded"}]}


def test_list_rows_carry_the_target_storage(client):
    _admin(client)
    repos = client.app.state.repos
    _scan_batch(repos, ["a"], storage="cephfs-dms")
    repos.batches.create(operation="sync", requester_id="admin", actor="admin", max_concurrency=1, options={},
                         note=None, status="Previewing",
                         items=[{"source_storage": "k8s-pv-nfs", "source": "a", "destination_storage": "k8s-pv-gpfs",
                                 "destination": "b"}])
    rows = client.get("/api/admin/batches", params={"limit": 101}).json()
    got = sorted((r["operation"], r["storage"], r["source_storage"], r["destination_storage"]) for r in rows)
    assert got == [("scan", "cephfs-dms", None, None), ("sync", None, "k8s-pv-nfs", "k8s-pv-gpfs")]


def test_detail_views_are_readable_with_the_shared_token(client):
    # 읽기라 require_admin(다른 관리 GET 과 같다) -- 공유 토큰 조회는 지금도 된다(변경 라우트가 아니다).
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a"])
    for view in ("summary", "items", "payloads", "reasons", "all"):
        r = client.get(f"/api/admin/batches/{bid}", params={"view": view},
                       headers={"Authorization": "Bearer tok-shared"})
        assert r.status_code == 200, (view, r.text)


# --- 사유 요약(view=reasons, 2026-12-09) · 사유 거르기(view=items&reason=) ---

def _add_job(repos, rid, seq, *, summary=None, raw=None, tool="dsync"):
    """요청 rid 에 잡 하나 -- result_summary 는 summary(dict → JSON) 또는 raw(원문 그대로)."""
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target=f"t{seq}",
                                     options={}, tool=tool, worker_pool={}, precondition={}, actor="planner")
    text = json.dumps(summary) if summary is not None else raw
    repos.batches._db.execute("UPDATE data_jobs SET result_summary = :s WHERE job_id = :j", {"s": text, "j": jid})
    return jid


def _child(repos, bid, seq):
    rid = repos.requests.create(operation="scan", requester_id="admin", actor="admin", resource_key=f"k-{bid}-{seq}",
                                payload={}, priority="mid", batch_id=bid)
    repos.batches.set_item_materialized(bid, seq, rid)
    return rid


def _forget_evidence(repos, bid, seq):
    """근거 칸 이전에 끝난 옛 항목 흉내(failure_evidence NULL -- 업그레이드 전 행·롤링 배포 중 옛 파드가 기록한 행)."""
    repos.batches._db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b AND seq = :s",
                              {"b": bid, "s": seq})


def _fail_with_job(repos, bid, seq, *, summary=None, raw=None, tool="dsync", reason="tool_aborted", legacy=False):
    """항목 seq 를 자식 요청·잡이 있는 Failed 로 -- 최신 잡의 result_summary 는 summary(dict → JSON) 또는 raw(원문 그대로).
    Failed 로 만드는 순간 근거가 남는다(set_item_status -- 운영 경로 finish_item_if_materialized 와 같은 접기). legacy=True 면 그
    근거를 지워 옛 항목(result_summary 를 읽는 상한 경로)으로 만든다."""
    rid = _child(repos, bid, seq)
    jid = _add_job(repos, rid, seq, summary=summary, raw=raw, tool=tool)
    repos.batches.set_item_status(bid, seq, "Failed", reason_code=reason)
    if legacy:
        _forget_evidence(repos, bid, seq)
    return jid


# failed_detail 응답 키 -- 2026-12-09 첫 판의 열 개 그대로 + 옛 항목 둘(legacy_*, 항목 근거). 옛 포탈은 모르는 키를 무시한다.
_DETAIL_KEYS_V1 = {"jobs_total", "jobs_scanned", "jobs_read", "aborted", "abort_ops", "errnos", "ops", "tools", "capped", "cap"}


def _v2(**detail):
    return {"returncode": 1, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": False, **detail}


def test_reasons_on_an_empty_batch_is_all_zero_not_unknown(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a"])
    repos.batches.delete_item(bid, 0, only_queued=False)
    r = _view(client, bid, view="reasons")
    assert r["item_total"] == 0 and r["groups"] == [] and r["groups_omitted"] == {}
    assert r["status_counts"] == {s: 0 for s in ("Queued", "Materialized", "Stopped", "Succeeded", "Failed", "Rejected",
                                                 "Cancelled")}
    d = r["failed_detail"]
    # 0 은 정상값(실패 항목이 없다) -- null(모름)이 아니다
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["aborted"]) == (0, 0, 0, 0)
    assert d["errnos"] == {} and d["ops"] == {} and d["tools"] == {} and d["abort_ops"] == {}
    assert d["capped"] is False and d["cap"] == batch_reasons.FAILED_DETAIL_CAP
    assert (d["legacy_total"], d["legacy_scanned"]) == (0, 0)
    assert set(d) == _DETAIL_KEYS_V1 | {"legacy_total", "legacy_scanned"}                 # 옛 키는 그대로, 둘만 더했다
    assert client.get("/api/admin/batches/nope", params={"view": "reasons"}).status_code == 404


def test_reasons_groups_by_status_then_count_with_smallest_seqs(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, [f"t{i}" for i in range(14)])
    for seq in (9, 2, 4, 6, 8, 11, 13):
        repos.batches.set_item_status(bid, seq, "Failed", reason_code="destination_full")
    repos.batches.set_item_status(bid, 3, "Failed", reason_code="tool_aborted")
    repos.batches.set_item_status(bid, 5, "Failed", reason_code=None)              # 사유 기록 없음 = 자기 그룹(null)
    repos.batches.set_item_status(bid, 7, "Rejected", reason_code="pv_moved")
    repos.batches.set_item_status(bid, 10, "Cancelled", reason_code="cancelled_by_batch")
    repos.batches.set_item_status(bid, 12, "Succeeded")
    r = _view(client, bid, view="reasons")
    assert r["item_total"] == 14
    assert r["status_counts"] == {"Queued": 2, "Materialized": 0, "Stopped": 0, "Succeeded": 1, "Failed": 9, "Rejected": 1,
                                  "Cancelled": 1}
    assert r["groups"] == [
        {"status": "Failed", "reason_code": "destination_full", "count": 7, "seqs": [2, 4, 6, 8, 9]},  # 작은 seq 5개
        {"status": "Failed", "reason_code": "tool_aborted", "count": 1, "seqs": [3]},
        {"status": "Failed", "reason_code": None, "count": 1, "seqs": [5]},                            # 같은 수면 없음이 끝
        {"status": "Rejected", "reason_code": "pv_moved", "count": 1, "seqs": [7]},
        {"status": "Cancelled", "reason_code": "cancelled_by_batch", "count": 1, "seqs": [10]},
    ]
    assert "t2" not in json.dumps(r)                                                   # 경로는 싣지 않는다(집계만)


def test_reasons_group_cap_reports_what_was_left_out(client, monkeypatch):
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "GROUP_CAP", 2)
    bid = _scan_batch(repos, [f"t{i}" for i in range(6)])
    for seq, code in ((0, "a"), (1, "a"), (2, "a"), (3, "b"), (4, "b"), (5, "c:detail")):
        repos.batches.set_item_status(bid, seq, "Failed", reason_code=code)
    r = _view(client, bid, view="reasons")
    assert [(g["reason_code"], g["count"]) for g in r["groups"]] == [("a", 3), ("b", 2)]
    assert r["groups_omitted"] == {"Failed": {"groups": 1, "count": 1}} and r["group_cap"] == 2


@pytest.mark.parametrize("legacy", [False, True], ids=["evidence", "legacy"])
def test_reasons_failed_detail_reads_the_latest_job_summary_once_per_job(client, legacy):
    # 근거(항목이 Failed 로 끝날 때 남긴 것)든 옛 항목의 result_summary 든 같은 판정·같은 집계다(batch_reasons._normalized·_aggregate)
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, [f"t{i}" for i in range(9)])
    fail = lambda seq, **kw: _fail_with_job(repos, bid, seq, legacy=legacy, **kw)  # noqa: E731
    # #0: 같은 errno 28 을 두 번 + abort 키(새 러너) -- 잡 하나는 errno 28 을 한 번만 센다(abort.errnos 와 합쳐도)
    fail(0, reason="destination_full", summary=_v2(
        aborted=True, abort={"op": "write", "errnos": [28, 5], "site": "mfu_io.c:1055"},
        failure_samples=[{"op": "write", "path": "/secret/a", "errno": 28},
                         {"op": "write", "path": "/secret/b", "errno": 28},
                         {"op": "mkdir", "path": "/secret/c", "errno": None}]))
    # #1: 지금 러너(abort 키 없음) -- aborted 만, abort_ops 에는 없다
    fail(1, summary=_v2(aborted=True, failure_samples=[{"op": "read", "path": "x", "errno": 5}]))
    # #2: 이상한 모양 -- 이름이 아닌 op·bool/0/큰 errno·dict 아닌 표본·모르는 abort.op 는 세지 않거나 unknown
    fail(2, tool="Weird Tool", summary=_v2(
        abort={"op": "explode", "errnos": "28"},
        failure_samples=[{"op": "DROP TABLE", "errno": True}, {"op": 7, "errno": 0}, "nope", {"errno": 99999}]))
    fail(3, raw="{broken")                                                              # 깨진 JSON = 모름
    fail(4, summary={"returncode": 1, "files": None, "bytes": None})                    # 옛 3키 = 모름
    fail(5, raw="[1, 2]")                                                               # dict 아님 = 모름
    fail(6, summary=_v2(detail_version=True))                                           # bool 은 2 가 아니다
    fail(7, raw=None, tool="nsync")                                                     # 요약 없음 = 모름
    repos.batches.set_item_status(bid, 8, "Failed", reason_code="materialize_failed")  # 자식 잡 없음 = 분모 밖
    if legacy:
        _forget_evidence(repos, bid, 8)
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (8, 8, 3)
    assert (d["legacy_total"], d["legacy_scanned"]) == ((8, 8) if legacy else (0, 0))
    assert d["aborted"] == 3                                                            # #0·#1(aborted) + #2(abort 키)
    assert d["abort_ops"] == {"write": 1, "unknown": 1}
    assert d["errnos"] == {"5": 2, "28": 1}
    assert d["ops"] == {"mkdir": 1, "read": 1, "unknown": 1, "write": 1}
    assert d["tools"] == {"dsync": 6, "nsync": 1, "unknown": 1}
    assert d["capped"] is False
    assert "secret" not in json.dumps(d)                                                # 경로 없음


@pytest.mark.parametrize("legacy", [False, True], ids=["evidence", "legacy"])
def test_reasons_failed_detail_uses_the_newest_job_of_a_request(client, legacy):
    # 「최신 잡 하나」(created_at DESC, job_id DESC) -- 근거는 Failed 로 끝나는 순간에, 옛 항목은 요약을 읽을 때 같은 규칙으로 고른다
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a"])
    rid = _child(repos, bid, 0)
    old = _add_job(repos, rid, 0, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    _add_job(repos, rid, 0, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    repos.batches._db.execute("UPDATE data_jobs SET created_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": old})
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="tool_aborted")
    if legacy:
        _forget_evidence(repos, bid, 0)
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert d["jobs_total"] == 1 and d["errnos"] == {"28": 1} and d["ops"] == {"write": 1}


def test_reasons_failed_detail_cap_reads_the_newest_legacy_seqs_and_says_so(client, monkeypatch):
    # 상한은 근거가 없는 옛 항목(result_summary 를 읽는 경로)에만 걸린다 -- capped = 「옛 항목 중 상한 밖은 읽지 않았다」
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan_batch(repos, ["a", "b", "c"])
    _fail_with_job(repos, bid, 0, legacy=True, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    _fail_with_job(repos, bid, 1, legacy=True, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    _fail_with_job(repos, bid, 2, legacy=True, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["capped"], d["cap"]) == (3, 2, 2, True, 2)
    assert (d["legacy_total"], d["legacy_scanned"]) == (3, 2)
    assert d["errnos"] == {"28": 2}                                                      # 최신 seq(#2·#1)만 읽었다


def test_reasons_evidence_rows_have_no_cap(client, monkeypatch):
    # 근거가 남은 항목은 상한 없이 전부 센다(BACKLOG 「사유 요약의 실패 근거 상한」 -- 5만 항목이 대부분 실패해도 표본이 아니다)
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan_batch(repos, [f"t{i}" for i in range(5)])
    for seq in range(5):
        _fail_with_job(repos, bid, seq, summary=_v2(failure_samples=[{"op": "write", "errno": 28 if seq else 5}]))
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["capped"]) == (5, 5, 5, False)
    assert (d["legacy_total"], d["legacy_scanned"]) == (0, 0)
    assert d["errnos"] == {"28": 4, "5": 1}


def test_reasons_mixes_evidence_rows_with_capped_legacy_rows(client, monkeypatch):
    # 업그레이드 뒤 한동안: 새 항목(근거)은 전부, 옛 항목은 최신 cap 개 -- 둘이 한 집계에 섞인다
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan_batch(repos, [f"t{i}" for i in range(7)])
    for seq in (0, 1, 2):                                                                # 옛 항목 셋(#0 은 상한 밖)
        _fail_with_job(repos, bid, seq, legacy=True, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    for seq in (3, 4, 5):                                                                # 새 항목 셋(근거)
        _fail_with_job(repos, bid, seq, tool="nsync", summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    repos.batches.set_item_status(bid, 6, "Failed", reason_code="materialize_failed")   # 잡 없음(표지) -- 분모 밖
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (6, 5, 5)
    assert (d["legacy_total"], d["legacy_scanned"], d["capped"]) == (3, 2, True)
    assert d["errnos"] == {"28": 3, "5": 2} and d["tools"] == {"nsync": 3, "dsync": 2}


def test_reasons_detail_keys_fold_past_the_cap(monkeypatch):
    monkeypatch.setattr(batch_reasons, "DETAIL_KEY_CAP", 3)
    rows = [{"seq": i, "tool": "dsync", "result_summary": json.dumps(_v2(failure_samples=[{"op": "write", "errno": e}]))}
            for i, e in enumerate((1, 1, 1, 2, 2, 3, 4))]
    d = batch_reasons.failed_detail(rows, legacy_total=7)
    assert d["errnos"] == {"1": 3, "2": 2, "other": 2}                                   # 상위 2 + 나머지 합


def test_reasons_folded_other_counts_jobs_not_keys(monkeypatch):
    # 접힌 other 도 「잡 수」다 -- 잡 하나가 접힌 errno·연산을 여럿 가져도 1번. 키별 수를 더하던 때는 other 가 jobs_read 를 넘어
    # 포탈 비율이 150% 가 됐다(2026-12-09 리뷰: jobs_read 4 · other 6).
    monkeypatch.setattr(batch_reasons, "DETAIL_KEY_CAP", 3)
    many = lambda *es: [{"op": "op" + chr(96 + e), "errno": e} for e in es]  # noqa: E731 -- 연산 이름은 소문자만(_OP_RE)
    rows = [{"seq": i, "tool": "dsync", "result_summary": json.dumps(_v2(failure_samples=s))}
            for i, s in enumerate((many(1, 2), many(1, 2), many(1, 3, 4, 5), many(6, 7, 8)))]
    d = batch_reasons.failed_detail(rows, legacy_total=4)
    assert d["jobs_read"] == 4
    assert d["errnos"] == {"1": 3, "2": 2, "other": 2}                                   # 접힌 3·4·5 를 가진 #2 와 6·7·8 의 #3
    assert d["ops"] == {"opa": 3, "opb": 2, "other": 2}
    assert all(n <= d["jobs_read"] for n in (*d["errnos"].values(), *d["ops"].values()))
    # 글자 그대로 「other」인 연산 이름이 상위에 남아도 그 잡과 접힌 키를 가진 잡을 겹쳐 세지 않는다
    rows = [{"seq": i, "tool": "dsync", "result_summary": json.dumps(_v2(failure_samples=[
        {"op": o, "errno": None} for o in ops]))}
        for i, ops in enumerate((["other", "a"], ["other", "zz"], ["other", "a"], ["b"], ["a"]))]
    d = batch_reasons.failed_detail(rows, legacy_total=5)
    assert d["ops"] == {"a": 3, "other": 4}             # other 키 #0·#1·#2 + 접힌 zz·b 의 #1·#3 -- #1 은 한 번(더하면 5)


@pytest.mark.parametrize("legacy", [False, True], ids=["evidence", "legacy"])
def test_reasons_never_read_the_preview_summary_as_failure_evidence(client, legacy):
    # preview_summary 는 **성공한** 미리보기의 dry-run 사본이다(set_preview) -- 미리보기를 통과하고 실행 전(exec_preflight·제출)에
    # 실패한 잡은 result_summary 가 없고 preview_summary 만 있다. 그것을 실패 근거로 세면 지어낸 근거다(batch_reasons docstring).
    # 근거는 미리보기 사본이 이미 있는 채로 Failed 가 될 때 남긴다(실제 순서).
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b"])
    jid = _add_job(repos, _child(repos, bid, 0), 0, raw=None)
    repos.data_jobs.set_preview(jid, fingerprint="f", expires_at="2999-01-01T00:00:00Z", artifact_uri=None,
                                summary=_v2(dryrun=True, failure_samples=[{"op": "write", "errno": 28}],
                                            abort={"op": "write", "errnos": [28], "site": "x"}))
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="execution_failed")
    if legacy:
        _forget_evidence(repos, bid, 0)
    _fail_with_job(repos, bid, 1, legacy=legacy, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    d = _view(client, bid, view="reasons")["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (2, 2, 1)             # #0 은 읽지 못함 = 모름
    assert d["errnos"] == {"5": 1} and d["ops"] == {"read": 1}                           # dry-run 의 28·write 는 없다
    assert d["aborted"] == 0 and d["abort_ops"] == {}


def test_items_reason_filter_is_exact_and_dash_means_no_reason(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan_batch(repos, ["a", "b", "c", "d", "e"])
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="destination_full")
    repos.batches.set_item_status(bid, 1, "Failed", reason_code="destination_full:x")
    repos.batches.set_item_status(bid, 2, "Failed", reason_code=None)
    repos.batches.set_item_status(bid, 3, "Rejected", reason_code="destination_full")
    seqs = lambda **kw: [it["seq"] for it in _view(client, bid, view="items", **kw)["items"]]  # noqa: E731
    assert seqs(reason="destination_full") == [0, 3]                                     # 접두가 아니라 정확 일치
    assert seqs(reason="destination_full", status="Failed") == [0]                       # 상태와 AND
    assert seqs(reason=batch_reasons.REASON_NONE, status="Failed") == [2]                # 「-」 = 사유 기록 없음
    assert seqs(reason="-") == [2, 4]                                                    # Queued(#4)도 사유가 없다
    assert seqs(reason="") == [0, 1, 2, 3, 4]                                           # 빈 값 = 거르지 않음
    assert seqs(reason="destination_full", q="d") == [3]                                 # 검색과도 AND
    p = _view(client, bid, view="items", reason="nope")
    assert p["total"] == 0 and p["filters"] == {"q": None, "status": None, "reason": "nope"}


# --- PV 이름 검색(k8s -- 사용량 검색과 같은 판정: 지금 인벤토리의 가장 깊은 PV 루트의 PVC 이름) ---

@pytest.fixture
def pvclient(db, world):  # noqa: F811 -- world 는 위에서 가져온 픽스처
    return TestClient(create_app(_k8s_settings(), db))


def test_items_search_matches_the_pv_name_of_a_path(pvclient):
    c = _login(pvclient, "ops")
    repos = c.app.state.repos
    bid = _scan_batch(repos, [f"{GPFS_ROOT}/run1", f"{GPFS_ROOT}/run2/", "elsewhere/run1"], storage="k8s-pv-gpfs")
    seqs = lambda **kw: [it["seq"] for it in _view(c, bid, view="items", **kw)["items"]]  # noqa: E731
    assert seqs(q="models") == [0, 1]                    # 경로엔 없는 PV 이름(끝 「/」 표기도 정규화해 판정)
    assert seqs(q="MODELS run1") == [0]                  # 토큰마다 경로 또는 PV 이름, 토큰 사이 AND
    assert seqs(q="run1") == [0, 2]
    assert seqs(q="models elsewhere") == []


def test_items_search_on_sync_joins_both_sides(pvclient):
    c = _login(pvclient, "ops")
    repos = c.app.state.repos
    bid = repos.batches.create(operation="sync", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               note=None, status="Previewing",
                               items=[{"source_storage": "k8s-pv-gpfs", "source": f"{GPFS_ROOT}/a",
                                       "destination_storage": "k8s-pv-nfs", "destination": "team-a/datasets/copy"},
                                      {"source_storage": "k8s-pv-gpfs", "source": "plain/a",
                                       "destination_storage": "k8s-pv-nfs", "destination": "team-b/scratch/copy"}])
    seqs = lambda q: [it["seq"] for it in _view(c, bid, view="items", q=q)["items"]]  # noqa: E731
    assert seqs("models datasets") == [0]                # 출발 PV 이름 + 도착 경로(같은 항목 안에서 AND)
    assert seqs("scratch") == [1]
    assert seqs("models scratch") == []                  # 다른 항목의 칸끼리는 섞이지 않는다


def test_items_search_on_a_storage_without_pvs_is_path_only(pvclient, monkeypatch):
    c = _login(pvclient, "ops")
    repos = c.app.state.repos
    bid = _scan_batch(repos, ["models/a", "b"], storage="cephfs-dms")
    calls = []
    real = batch_item_search.collect
    monkeypatch.setattr(batch_item_search, "collect", lambda *a, **k: calls.append(a[1]) or real(*a, **k))
    assert [it["seq"] for it in _view(c, bid, view="items", q="models")["items"]] == [0]
    assert calls == []                                   # PV 가 생길 수 없는 스토리지는 소속 판정 재료를 모으지 않는다
    nfs = _scan_batch(repos, ["team-a/datasets/x"], storage="k8s-pv-nfs")
    assert [it["seq"] for it in _view(c, nfs, view="items", q="datasets")["items"]] == [0]
    assert calls == ["k8s-pv-nfs"]                       # 스토리지마다 한 번
