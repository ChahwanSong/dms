"""배치 목록 「대상 스토리지」 열 + 상세 조회 방식(view=summary|items|payloads|reasons|all) -- 2026-11-16.

- 목록(BatchesRepository.list): 첫 항목(MIN(seq)) payload 에서 storage·source_storage·destination_storage 를 파이썬으로
  뽑는다(_storage_fields). 깨진 JSON·dict 아님·문자열 아님 → None, 원문 payload 는 응답에 없다.
- 상세 view 없음·all: 지금 그대로(items 포함) -- 옛 탭이 항목 없는 응답으로 「0개」 확인을 하면 root 삭제의 맹목 승인이다.
- summary: items 없이 머리 집계. executing_count·direct_tools 는 포탈 BatchDetail(executing·directNote)과 같은 규칙.
- items: 가볍게 거르고 자른 뒤 그 쪽의 seq 만 상세 조인 -- 행은 전체 조회와 같다. reason(2026-12-09) 거르기는 검색어 없는 SQL
  갈래(item_seq_page)와 검색어 갈래(list_item_heads + _item_matches) 둘 다에 걸리고, filters 는 받은 값의 메아리다.
- payloads: 전 항목 {seq, payload, status}.
- reasons(2026-12-09 dms-k8s 3f039ceb·68d61a2a·b9eaae5a 이식): 실패·거부·취소 사유 요약(batch_reasons) -- 근거는 항목이 Failed 로
  끝날 때 남긴 failure_evidence(상한 없음), 근거 없는 옛 항목만 최신 cap 개의 result_summary.
"""
import json

import pytest
from fastapi.testclient import TestClient

from dms import batch_reasons
from dms.batch_orchestrator import direct_tool_counts, preview_files
from dms.domain import DataJobState, RequestState
from dms.repositories import Repositories
from dms.repositories import batches as batches_mod

SYNC = {"source_storage": "s1", "source": "src/a", "destination_storage": "s2", "destination": "dst/a"}


def _admin(client):  # test_api_batches 와 같은 세션 로그인(admin)
    client.app.state.repos.accounts.create("admin", "pw", "admin", actor="t")
    client.post("/api/auth/login", json={"username": "admin", "password": "pw"})


def _create(repos, op, items, *, status=None, options=None):
    default = {"scan": "Running"}.get(op, "Previewing")
    return repos.batches.create(operation=op, requester_id="admin", actor="admin", max_concurrency=2,
                                options={} if options is None else options, note=None, items=items,
                                status=status or default, auth_method="session")


def _child(repos, bid, seq, *, state=DataJobState.CONFIRM_PENDING, tool="dsync", summary=None, created_at=None):
    """항목 seq 를 materialize 하고(이미 됐으면 그 요청에) 자식 잡 하나를 만든다. created_at 을 주면 잡 행의 생성 시각을
    고정한다(「최신 잡 하나」 판정을 결정적으로)."""
    item = repos.batches.get_item(bid, seq)
    rid = item["request_id"]
    if rid is None:
        rid = repos.requests.create(operation="sync", requester_id="admin", actor="admin",
                                    resource_key=f"k-{bid}-{seq}", payload=dict(SYNC), priority="mid",
                                    batch_id=bid, auth_method="session")
        repos.batches.set_item_materialized(bid, seq, rid)
        repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination="b", options={},
                                     tool=tool, worker_pool={}, precondition={}, actor="planner")
    repos.data_jobs.set_preview(jid, fingerprint=f"sha256:{jid}", expires_at="2099-01-01T00:00:00Z",
                                artifact_uri="x", summary=summary if summary is not None else {"files": 3})
    repos.data_jobs.set_job_state(jid, state, actor="stepper")
    if created_at is not None:
        repos.data_jobs._db.execute("UPDATE data_jobs SET created_at = :t WHERE job_id = :j",
                                    {"t": created_at, "j": jid})
    return rid, jid


def _set_payload_text(db, bid, seq, text):
    db.execute("UPDATE batch_items SET payload = :p WHERE batch_id = :b AND seq = :s", {"p": text, "b": bid, "s": seq})


def _spy(db):
    seen = []
    real = db.query

    def spy(sql, params=None):
        seen.append(sql)
        return real(sql, params)
    db.query = spy
    return seen, real


# --- 목록: 대상 스토리지 열 ---------------------------------------------------------------------------

def test_list_carries_storage_fields_from_the_first_item(db):
    repos = Repositories(db)
    scan = _create(repos, "scan", [{"storage": "s1", "target": "a"}])
    rm = _create(repos, "rm", [{"storage": "s3", "target": "x"}], options={"recursive": True})
    sync = _create(repos, "sync", [dict(SYNC)])
    rows = {r["batch_id"]: r for r in repos.batches.list()}
    assert {k: rows[scan][k] for k in ("storage", "source_storage", "destination_storage")} == {
        "storage": "s1", "source_storage": None, "destination_storage": None}
    assert rows[rm]["storage"] == "s3"
    assert (rows[sync]["storage"], rows[sync]["source_storage"], rows[sync]["destination_storage"]) == (None, "s1", "s2")
    # 원문 payload 는 응답에 싣지 않는다 -- 옵션 hydrate 는 그대로(test_ops_hardening_small 의 그물)
    assert all("first_item_payload" not in r and "payload" not in r for r in rows.values())
    assert rows[rm]["options"] == {"recursive": True}


def test_list_reads_the_lowest_remaining_seq_and_none_for_an_emptied_batch(db):
    repos = Repositories(db)
    holed = _create(repos, "scan", [{"storage": "s1", "target": "a"}, {"storage": "s1", "target": "b"}],
                    status="Completed")
    _set_payload_text(db, holed, 1, '{"storage": "s9", "target": "b"}')   # seq 1 만 다른 값 -- 무엇을 읽는지 가른다
    assert repos.batches.delete_item(holed, 0, only_queued=False)
    emptied = _create(repos, "scan", [{"storage": "s1", "target": "a"}], status="Completed")
    repos.batches.delete_item(emptied, 0, only_queued=False)
    rows = {r["batch_id"]: r for r in repos.batches.list()}
    assert rows[holed]["storage"] == "s9"                 # seq 0 이 지워진 구멍 -- seq 1 을 읽는다
    assert rows[emptied]["item_count"] == 0
    assert (rows[emptied]["storage"], rows[emptied]["source_storage"], rows[emptied]["destination_storage"]) == (
        None, None, None)


def test_list_tolerates_broken_or_tampered_first_payloads(db):
    repos = Repositories(db)
    cases = {"{not json": None, "[1, 2]": None, '"s1"': None, '{"storage": 7}': None,
             '{"storage": null}': None, '{"storage": ""}': ""}
    ids = {}
    for text in cases:
        bid = _create(repos, "scan", [{"storage": "s1", "target": "a"}])
        _set_payload_text(db, bid, 0, text)
        ids[bid] = text
    rows = {r["batch_id"]: r for r in repos.batches.list()}     # 행 하나 때문에 목록 전체가 500 이 되지 않는다
    for bid, text in ids.items():
        assert rows[bid]["storage"] == cases[text], text
        assert rows[bid]["source_storage"] is None and rows[bid]["destination_storage"] is None


def test_list_reads_the_first_payload_through_a_bounded_derived_table(db):
    # 문장 모양 고정: 파생 테이블이 먼저 limit 행을 고르고 그 행마다 seq 순 첫 항목만 -- `FROM batches b ... LIMIT` 로 풀면
    # sqlite 가 정렬 전에 모든 배치 행에서 서브쿼리를 돈다.
    repos = Repositories(db)
    _create(repos, "scan", [{"storage": "s1", "target": "a"}])
    seen, real = _spy(db)
    try:
        repos.batches.list(limit=7)
    finally:
        db.query = real
    [sql] = seen
    assert "FROM (SELECT * FROM batches ORDER BY created_at DESC LIMIT :n) b" in sql
    assert "ORDER BY bi.seq LIMIT 1" in sql


def test_list_route_returns_storage_fields(client):
    _admin(client)
    scan = client.post("/api/admin/batches", json={"operation": "scan", "max_concurrency": 1, "options": {},
                                                   "items": [{"storage": "s1", "target": "a"}]}).json()["batch_id"]
    sync = client.post("/api/admin/batches", json={"operation": "sync", "max_concurrency": 1, "options": {},
                                                   "items": [dict(SYNC)]}).json()["batch_id"]
    rows = {r["batch_id"]: r for r in client.get("/api/admin/batches").json()}
    assert rows[scan]["storage"] == "s1" and rows[scan]["source_storage"] is None
    assert rows[sync]["source_storage"] == "s1" and rows[sync]["destination_storage"] == "s2"
    assert rows[sync]["storage"] is None


# --- list_items_detail 의 seq 부분 조회 ----------------------------------------------------------------

def _rich_batch(repos, n=6):
    bid = _create(repos, "sync", [dict(SYNC, destination=f"dst/{i}") for i in range(n)], status="PreviewReady")
    _child(repos, bid, 0, summary={"files": 1, "tool": "nsync"}, tool="nsync")
    _child(repos, bid, 2, state=DataJobState.EXECUTING)
    _child(repos, bid, 3, summary={"files": 0})
    repos.batches.set_item_status(bid, 4, "Rejected", reason_code="preview_expired")
    return bid


def test_list_items_detail_seq_subset_rows_equal_the_full_rows(db):
    repos = Repositories(db)
    bid = _rich_batch(repos)
    full = repos.batches.list_items_detail(bid)
    by_seq = {r["seq"]: r for r in full}
    for seqs in ([0], [3, 1], [5, 0, 2, 2], [0, 1, 2, 3, 4, 5]):
        part = repos.batches.list_items_detail(bid, seqs=seqs)
        assert part == [by_seq[s] for s in sorted(set(seqs))]          # 같은 행, seq 순, 중복 없음
    # 없는 seq(쪽을 고른 뒤 지워진 항목)는 조용히 빠지고, 빈 목록은 문장 없이 []
    assert repos.batches.list_items_detail(bid, seqs=[1, 99]) == [by_seq[1]]
    seen, real = _spy(db)
    try:
        assert repos.batches.list_items_detail(bid, seqs=[]) == []
    finally:
        db.query = real
    assert seen == []


def test_list_items_detail_chunks_long_seq_lists_in_seq_order(db, monkeypatch):
    repos = Repositories(db)
    bid = _rich_batch(repos)
    monkeypatch.setattr(batches_mod, "_SEQ_CHUNK", 2)
    seen, real = _spy(db)
    try:
        part = repos.batches.list_items_detail(bid, seqs=[5, 4, 3, 2, 1])
    finally:
        db.query = real
    assert [r["seq"] for r in part] == [1, 2, 3, 4, 5]
    assert len(seen) == 3 and all("AND bi.seq IN (" in q for q in seen)
    assert part == [r for r in repos.batches.list_items_detail(bid) if r["seq"] != 0]


def test_confirm_audit_summary_input_is_unchanged_by_the_subset_argument(db):
    # 확인 감사 요약(preview_files(list_items_detail(...)))은 seqs 없는 전체 경로 그대로다 -- 전 seq 를 넘긴 부분 조회와
    # 같은 행·같은 요약이어야 한다(두 경로가 갈라지면 화면 쪽 행과 감사 행이 다른 사실을 말한다).
    repos = Repositories(db)
    bid = _rich_batch(repos)
    full = repos.batches.list_items_detail(bid)
    every = repos.batches.list_items_detail(bid, seqs=[r["seq"] for r in full])
    assert every == full
    assert preview_files(full) == preview_files(every) == {
        "files_total": 1, "files_unknown": 0, "files_by_tool": {"nsync": 1, "dsync": 0}}


# --- 요약 재료: item_overview · count_executing_items · direct_tool_counts ------------------------------

def test_item_overview_counts_every_known_status_with_zeros_and_reads_min_seq(db):
    repos = Repositories(db)
    bid = _create(repos, "scan", [{"storage": "s1", "target": t} for t in ("a", "b", "c")], status="Completed")
    repos.batches.set_item_status(bid, 1, "Succeeded")
    repos.batches.set_item_status(bid, 2, "Failed", reason_code="x")
    db.execute("UPDATE batch_items SET status = 'Weird' WHERE batch_id = :b AND seq = 0", {"b": bid})
    ov = repos.batches.item_overview(bid)
    assert ov["item_total"] == 3
    assert ov["status_counts"] == {"Queued": 0, "Materialized": 0, "Stopped": 0, "Succeeded": 1, "Failed": 1, "Rejected": 0,
                                   "Cancelled": 0, "Weird": 1}
    assert ov["first_payload"] == {"storage": "s1", "target": "a"}
    repos.batches.delete_item(bid, 0, only_queued=False)
    ov = repos.batches.item_overview(bid)
    assert ov["first_payload"] == {"storage": "s1", "target": "b"} and ov["storage"] == "s1"
    assert ov["item_total"] == 2


def test_item_overview_of_an_emptied_batch_is_zero_not_unknown(db):
    repos = Repositories(db)
    bid = _create(repos, "scan", [{"storage": "s1", "target": "a"}], status="Completed")
    repos.batches.delete_item(bid, 0, only_queued=False)
    ov = repos.batches.item_overview(bid)
    assert ov["item_total"] == 0 and set(ov["status_counts"].values()) == {0}
    assert ov["first_payload"] is None and ov["storage"] is None


def test_count_executing_items_follows_the_latest_job_like_the_portal(db):
    repos = Repositories(db)
    bid = _create(repos, "sync", [dict(SYNC, destination=f"d{i}") for i in range(4)], status="Previewing")
    _child(repos, bid, 0, state=DataJobState.EXECUTING)                                   # 센다
    # 옛 잡이 Executing 이어도 최신 잡이 ConfirmPending 이면 세지 않는다(같은 「최신 잡 하나」 -- created_at DESC)
    _child(repos, bid, 1, state=DataJobState.EXECUTING, created_at="2026-01-01T00:00:00Z")
    _child(repos, bid, 1, state=DataJobState.CONFIRM_PENDING, created_at="2026-01-02T00:00:00Z")
    _child(repos, bid, 2, state=DataJobState.EXECUTING)
    repos.batches.set_item_status(bid, 2, "Succeeded")                                   # Materialized 가 아니다
    n = repos.batches.count_executing_items(bid)
    portal = sum(1 for it in repos.batches.list_items_detail(bid)
                 if it["status"] == "Materialized" and it["job_state"] == "Executing")
    assert n == portal == 1


def test_direct_tool_counts_mirror_the_portal_direct_note_rule(db):
    repos = Repositories(db)
    bid = _create(repos, "sync", [dict(SYNC, destination=f"d{i}") for i in range(7)], status="Previewing",
                  options={"direct": True})
    _child(repos, bid, 0, tool="nsync", summary={"tool": "dsync"})     # 잡 행이 권위 -- nsync
    _child(repos, bid, 1, tool="bogus", summary={"tool": "nsync"})     # 행이 허용 밖 → summary v2 의 tool
    _child(repos, bid, 2, tool="bogus", summary={"tool": "weird"})     # 둘 다 밖 → 모름(미정)
    _child(repos, bid, 3, tool="dsync")
    repos.batches.set_item_status(bid, 4, "Rejected", reason_code="r")  # 도구 없이 끝남 -- 미정에 넣지 않는다
    repos.batches.set_item_status(bid, 5, "Succeeded")                  # 성공인데 도구 모름 -- 미정(포탈 ITEM_NOT_RUN 밖)
    # seq 6: Queued, 잡 없음 -- 미정
    light = direct_tool_counts(repos.batches.list_item_tools(bid))
    assert light == {"tools_known": 3, "nsync": 2, "undecided": 3}
    assert direct_tool_counts(repos.batches.list_items_detail(bid)) == light     # 같은 열·같은 「최신 잡 하나」


def test_list_item_tools_tolerates_a_broken_preview_summary(db):
    repos = Repositories(db)
    bid = _create(repos, "sync", [dict(SYNC)], status="Previewing", options={"direct": True})
    _, jid = _child(repos, bid, 0, tool="bogus")
    db.execute("UPDATE data_jobs SET preview_summary = '{broken' WHERE job_id = :j", {"j": jid})
    assert direct_tool_counts(repos.batches.list_item_tools(bid)) == {"tools_known": 0, "nsync": 0, "undecided": 1}


def test_list_item_tools_reads_preview_summary_only_when_the_job_tool_is_not_authoritative(db):
    # 2026-11-16 리뷰: docstring 은 「job_tool 을 모를 때만 읽는다」였는데 SQL 이 늘 두 번째 상관 서브쿼리를 돌고 원문을 실어
    # 파싱했다(direct 배치의 2.5초 요약 폴링마다 항목 수만큼). 잡 행 tool 이 권위면 preview_summary 는 None 이고 결과는 같다.
    repos = Repositories(db)
    bid = _create(repos, "sync", [dict(SYNC, destination=f"d{i}") for i in range(3)], status="Previewing",
                  options={"direct": True})
    _child(repos, bid, 0, tool="nsync", summary={"tool": "dsync", "files": 1})
    _child(repos, bid, 1, tool="bogus", summary={"tool": "nsync", "files": 2})
    rows = {r["seq"]: r for r in repos.batches.list_item_tools(bid)}
    assert (rows[0]["job_tool"], rows[0]["preview_summary"]) == ("nsync", None)
    assert (rows[1]["job_tool"], rows[1]["preview_summary"]) == ("bogus", {"tool": "nsync", "files": 2})
    assert (rows[2]["job_tool"], rows[2]["preview_summary"]) == (None, None)
    assert direct_tool_counts(rows.values()) == direct_tool_counts(repos.batches.list_items_detail(bid)) == \
        {"tools_known": 2, "nsync": 2, "undecided": 1}


def test_authoritative_job_tools_mirror_the_orchestrator_set():
    from dms.batch_orchestrator import _PREVIEW_TOOLS
    assert set(batches_mod._AUTHORITATIVE_JOB_TOOLS) == set(_PREVIEW_TOOLS)


# --- 상세 라우트: view 별 응답 ---------------------------------------------------------------------------

def _post_sync(client, n, **extra):
    items = [dict(SYNC, source=f"src/f{i}", destination=f"dst/F{i}") for i in range(n)]
    return client.post("/api/admin/batches", json={"operation": "sync", "max_concurrency": 1, "options": {},
                                                   "items": items, **extra}).json()["batch_id"]


def test_detail_without_view_is_unchanged_and_all_is_the_same_response(client):
    _admin(client)
    bid = _post_sync(client, 3)
    plain = client.get(f"/api/admin/batches/{bid}")
    assert plain.status_code == 200
    body = plain.json()
    assert len(body["items"]) == 3 and "auto_confirm_hold" in body
    for key in ("item_total", "status_counts", "first_payload", "executing_count", "direct_tools", "storage"):
        assert key not in body
    assert client.get(f"/api/admin/batches/{bid}?view=all").json() == body
    # 키 순서까지 지금과 같다 -- 끝에 더해지기만 했다(덧붙이기라 옛 탭은 모른 채 무시한다): 2026-12-09 skip_preview_hold(꺼진 배치는 null),
    # 2026-12-13 requester_problem(배치 요청자가 지금 root 자격을 잃은 이유 -- 있으면 null).
    assert list(body)[-4:] == ["items", "auto_confirm_hold", "skip_preview_hold", "requester_problem"]
    assert body["skip_preview_hold"] is None and body["requester_problem"] is None


def test_view_all_reads_the_batch_row_before_the_items(client, monkeypatch):
    # 확인 창이 고정하는 회차가 보여 준 항목보다 오래되지 않게 -- 배치 행 먼저, 항목 나중.
    _admin(client)
    bid = _post_sync(client, 2)
    repo = client.app.state.repos.batches
    order = []
    real_get, real_detail = repo.get, repo.list_items_detail
    monkeypatch.setattr(repo, "get", lambda *a, **k: (order.append("batch"), real_get(*a, **k))[1])
    monkeypatch.setattr(repo, "list_items_detail", lambda *a, **k: (order.append("items"), real_detail(*a, **k))[1])
    assert client.get(f"/api/admin/batches/{bid}?view=all").status_code == 200
    assert order == ["batch", "items"]


def test_view_summary_shape(client):
    _admin(client)
    bid = _post_sync(client, 3)
    repos = client.app.state.repos
    repos.batches.set_item_status(bid, 2, "Cancelled", reason_code="c")
    s = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert "items" not in s
    assert s["batch_id"] == bid and s["status"] == "Previewing" and s["preview_round"] == 0
    assert s["item_total"] == 3
    assert s["status_counts"] == {"Queued": 2, "Materialized": 0, "Stopped": 0, "Succeeded": 0, "Failed": 0, "Rejected": 0,
                                  "Cancelled": 1}
    assert s["first_payload"] == dict(SYNC, source="src/f0", destination="dst/F0")
    assert (s["storage"], s["source_storage"], s["destination_storage"]) == (None, "s1", "s2")
    assert s["executing_count"] == 0                     # 미리보기 단계 확인 게이트 배치 -- 셌고 0(정상값)
    assert s["direct_tools"] is None                     # direct 꺼짐 -- 말할 것 없음
    assert s["auto_confirm_hold"] is None
    assert client.get(f"/api/admin/batches/{bid}").json()["auto_confirm_hold"] == s["auto_confirm_hold"]


def test_view_summary_executing_count_only_in_the_preview_phase(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _post_sync(client, 2)
    _child(repos, bid, 0, state=DataJobState.EXECUTING)
    get = lambda: client.get(f"/api/admin/batches/{bid}?view=summary").json()["executing_count"]  # noqa: E731
    assert get() == 1
    repos.batches.set_status(bid, "PreviewReady")
    assert get() == 1
    repos.batches.set_status(bid, "Running")
    assert get() is None                                 # 배너가 없는 상태 -- 세지 않는다(null ≠ 0)
    scan = client.post("/api/admin/batches", json={"operation": "scan", "max_concurrency": 1, "options": {},
                                                   "items": [{"storage": "s1", "target": "a"}]}).json()["batch_id"]
    assert client.get(f"/api/admin/batches/{scan}?view=summary").json()["executing_count"] is None


def test_view_summary_direct_tools_only_for_an_explicit_true(client):
    _admin(client)
    repos = client.app.state.repos
    for options, expected in (({"direct": True}, {"tools_known": 1, "nsync": 1, "undecided": 1}),
                              ({"direct": "true"}, None), ({"direct": False}, None), ({}, None)):
        bid = _create(repos, "sync", [dict(SYNC, destination=f"d{i}") for i in range(2)], options=options)
        _child(repos, bid, 0, tool="nsync")
        got = client.get(f"/api/admin/batches/{bid}?view=summary").json()["direct_tools"]
        assert got == expected, options


def test_view_summary_survives_a_broken_first_payload(client):
    _admin(client)
    bid = _post_sync(client, 2)
    _set_payload_text(client.app.state.repos.batches._db, bid, 0, "{broken")
    r = client.get(f"/api/admin/batches/{bid}?view=summary")
    assert r.status_code == 200
    s = r.json()
    assert s["first_payload"] is None and s["source_storage"] is None and s["item_total"] == 2


def test_view_items_pages_and_reports_the_filtered_total(client):
    _admin(client)
    bid = _post_sync(client, 7)
    page = client.get(f"/api/admin/batches/{bid}?view=items&offset=2&limit=3").json()
    assert set(page) == {"total", "offset", "limit", "items", "filters"}
    assert page["filters"] == {"q": None, "status": None, "reason": None}       # 받은 값의 메아리(포탈 pageOf 의 표지)
    assert (page["total"], page["offset"], page["limit"]) == (7, 2, 3)
    assert [it["seq"] for it in page["items"]] == [2, 3, 4]
    full = {it["seq"]: it for it in client.get(f"/api/admin/batches/{bid}").json()["items"]}
    assert page["items"] == [full[s] for s in (2, 3, 4)]          # 행 모양은 전체 조회와 같다
    tail = client.get(f"/api/admin/batches/{bid}?view=items&offset=6&limit=3").json()
    assert [it["seq"] for it in tail["items"]] == [6] and tail["total"] == 7
    past = client.get(f"/api/admin/batches/{bid}?view=items&offset=50").json()
    assert past["items"] == [] and past["total"] == 7 and past["offset"] == 50


def test_view_items_clamps_limit_and_rejects_negative_offset(client):
    _admin(client)
    bid = _post_sync(client, 2)
    lim = lambda qs: client.get(f"/api/admin/batches/{bid}?view=items{qs}").json()["limit"]  # noqa: E731
    assert lim("") == 100
    assert lim("&limit=0") == 1 and lim("&limit=-5") == 1
    assert lim("&limit=9999") == 500 and lim("&limit=500") == 500
    assert len(client.get(f"/api/admin/batches/{bid}?view=items&limit=0").json()["items"]) == 1
    assert client.get(f"/api/admin/batches/{bid}?view=items&offset=-1").status_code == 422
    # 사유 거르기는 512자까지(사유 코드는 짧은 식별자 -- 상한은 위생값, 검색어 q 와 같다)
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "reason": "x" * 512}).status_code == 200
    assert client.get(f"/api/admin/batches/{bid}", params={"view": "items", "reason": "x" * 513}).status_code == 422


def test_view_items_search_is_a_case_sensitive_path_substring(client):
    _admin(client)
    bid = _post_sync(client, 3)                      # source src/f{i}, destination dst/F{i}
    q = lambda term: [it["seq"] for it in client.get(  # noqa: E731
        f"/api/admin/batches/{bid}", params={"view": "items", "q": term}).json()["items"]]
    assert q("f1") == [1]                            # source
    assert q("F2") == [2]                            # destination
    assert q("dst/") == [0, 1, 2]
    assert q("DST/") == []                           # 대소문자를 접지 않는다(사용량 검색과 같다)
    assert q("s1") == []                             # 스토리지 이름은 검색 대상이 아니다
    assert q("") == [0, 1, 2]                        # 빈 검색어 = 거르지 않음
    scan = client.post("/api/admin/batches", json={"operation": "scan", "max_concurrency": 1, "options": {},
                                                   "items": [{"storage": "s1", "target": "x/abc"},
                                                             {"storage": "s1", "target": "y"}]}).json()["batch_id"]
    r = client.get(f"/api/admin/batches/{scan}", params={"view": "items", "q": "ab"}).json()
    assert [it["seq"] for it in r["items"]] == [0] and r["total"] == 1


def test_view_items_status_filter_is_exact_and_unknown_is_empty(client):
    _admin(client)
    bid = _post_sync(client, 4)
    repo = client.app.state.repos.batches
    repo.set_item_status(bid, 1, "Failed", reason_code="x")
    repo.set_item_status(bid, 3, "Failed", reason_code="x")
    st = lambda v: client.get(f"/api/admin/batches/{bid}", params={"view": "items", "status": v}).json()  # noqa: E731
    r = st("Failed")
    assert r["total"] == 2 and [it["seq"] for it in r["items"]] == [1, 3]
    assert st("failed")["total"] == 0                       # 정확 일치
    assert st("NoSuchStatus") == {"total": 0, "offset": 0, "limit": 100, "items": [],
                                  "filters": {"q": None, "status": "NoSuchStatus", "reason": None}}
    both = client.get(f"/api/admin/batches/{bid}", params={"view": "items", "status": "Failed", "q": "F3"}).json()
    assert [it["seq"] for it in both["items"]] == [3]


def test_view_items_joins_only_the_page_seqs(client, monkeypatch):
    _admin(client)
    bid = _post_sync(client, 6)
    repo = client.app.state.repos.batches
    calls = []
    real = repo.list_items_detail

    def spy(batch_id, seqs=None):
        calls.append(seqs)
        return real(batch_id, seqs=seqs)
    monkeypatch.setattr(repo, "list_items_detail", spy)
    client.get(f"/api/admin/batches/{bid}", params={"view": "items", "offset": 1, "limit": 2, "q": "dst/"})
    assert calls == [[1, 2]]
    calls.clear()
    client.get(f"/api/admin/batches/{bid}", params={"view": "items", "q": "nothing"})
    assert calls == [[]]                                    # 0건 쪽은 조인할 seq 가 없다


def test_view_items_without_a_search_term_pages_in_sql_without_reading_payloads(client, monkeypatch):
    # 2026-11-16 리뷰: 기본 화면(검색어 없음)의 2.5초 폴링마다 전 항목 payload 를 읽어 파싱했다 -- 검색어가 없으면 거르기에
    # payload 가 필요 없으니 SQL 로 센다. 응답은 거르는 경로와 같다(상태 규칙: 빈 값 = 전체, 그 밖 정확 일치).
    _admin(client)
    bid = _post_sync(client, 7)
    repo = client.app.state.repos.batches
    repo.set_item_status(bid, 2, "Failed", reason_code="x")
    repo.set_item_status(bid, 5, "Failed", reason_code="x")
    repo.set_item_status(bid, 6, "Rejected", reason_code="y")
    # reason(2026-12-09 사유 요약 막대의 거르기)도 SQL 갈래에 건다 -- 빠지면 이 갈래에서 reason 이 조용히 무시돼 거르지 않은
    # 목록이 「사유: …」 칩 밑에 보인다. 「-」 = 사유 기록 없음(reason_code IS NULL), 빈 값 = 거르지 않음.
    expected = {qs: client.get(f"/api/admin/batches/{bid}?view=items&q=dst/{qs}").json()
                for qs in ("&offset=2&limit=3", "&status=Failed", "&status=Failed&offset=1", "&status=nope",
                           "&offset=50", "&reason=x", "&reason=-", "&reason=y&status=Rejected",
                           "&reason=x&status=Rejected", "&reason=nope", "&reason=", "&reason=-&status=Queued&limit=2")}
    assert [it["seq"] for it in expected["&reason=x"]["items"]] == [2, 5]
    assert [it["seq"] for it in expected["&reason=-"]["items"]] == [0, 1, 3, 4]
    assert expected["&reason="]["total"] == 7

    def no_heads(batch_id):
        raise AssertionError("payload read on the no-search path")
    monkeypatch.setattr(repo, "list_item_heads", no_heads)
    for qs, want in expected.items():
        got = client.get(f"/api/admin/batches/{bid}?view=items{qs}")
        assert got.status_code == 200, qs
        body = got.json()
        # 메아리는 받은 값 그대로라 q 만 다르다(None) -- 나머지(수·쪽·행)는 거르는 갈래와 같다
        assert body.pop("filters") == {**want.pop("filters"), "q": None}, qs
        assert body == want, qs
    assert client.get(f"/api/admin/batches/{bid}?view=items&status=").json()["total"] == 7   # 빈 상태 = 전체
    # 검색어가 없으면 깨진 payload 도 세어진다(거르는 경로도 검색어가 없으면 거르지 않는다 -- 같다).
    _set_payload_text(repo._db, bid, 6, "{broken")
    assert client.get(f"/api/admin/batches/{bid}?view=items&limit=2").json()["total"] == 7


def test_view_items_survives_a_broken_payload_outside_the_page(client):
    _admin(client)
    bid = _post_sync(client, 3)
    _set_payload_text(client.app.state.repos.batches._db, bid, 2, "{broken")
    r = client.get(f"/api/admin/batches/{bid}?view=items&limit=2")
    assert r.status_code == 200 and r.json()["total"] == 3 and [it["seq"] for it in r.json()["items"]] == [0, 1]
    # 깨진 항목은 어떤 검색어에도 걸리지 않는다 -- 검색은 산다
    hit = client.get(f"/api/admin/batches/{bid}", params={"view": "items", "q": "dst/"}).json()
    assert [it["seq"] for it in hit["items"]] == [0, 1] and hit["total"] == 2
    # 깨진 항목이 든 쪽의 행은 payload 를 지어내지 않는다 -- view 없음과 같이 그 응답만 실패한다
    raw = TestClient(client.app, raise_server_exceptions=False)
    raw.cookies.update(client.cookies)
    assert raw.get(f"/api/admin/batches/{bid}?view=items&offset=2").status_code == 500
    assert raw.get(f"/api/admin/batches/{bid}?view=summary").status_code == 200


def test_view_payloads_lists_every_item_lightly(client):
    _admin(client)
    bid = _post_sync(client, 3)
    repo = client.app.state.repos.batches
    repo.set_item_status(bid, 1, "Succeeded")
    repo.delete_item(bid, 0, only_queued=True)
    r = client.get(f"/api/admin/batches/{bid}?view=payloads").json()
    assert r == {"items": [
        {"seq": 1, "payload": dict(SYNC, source="src/f1", destination="dst/F1"), "status": "Succeeded"},
        {"seq": 2, "payload": dict(SYNC, source="src/f2", destination="dst/F2"), "status": "Queued"}]}


def test_views_of_an_empty_batch(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _create(repos, "scan", [{"storage": "s1", "target": "a"}], status="Completed")
    repos.batches.delete_item(bid, 0, only_queued=False)
    s = client.get(f"/api/admin/batches/{bid}?view=summary").json()
    assert s["item_total"] == 0 and s["first_payload"] is None and s["storage"] is None
    assert client.get(f"/api/admin/batches/{bid}?view=items").json() == {
        "total": 0, "offset": 0, "limit": 100, "items": [], "filters": {"q": None, "status": None, "reason": None}}
    assert client.get(f"/api/admin/batches/{bid}?view=payloads").json() == {"items": []}
    assert client.get(f"/api/admin/batches/{bid}").json()["items"] == []


def test_unknown_view_is_a_plain_422_and_missing_batch_is_404_in_every_view(client):
    _admin(client)
    bid = _post_sync(client, 1)
    r = client.get(f"/api/admin/batches/{bid}?view=everything")
    assert r.status_code == 422 and not isinstance(r.json()["detail"], str)   # pydantic 일반 422 -- 새 사유 코드 없음
    assert client.get(f"/api/admin/batches/{bid}?view=").status_code == 422
    for view in ("", "?view=summary", "?view=items", "?view=payloads", "?view=reasons", "?view=all"):
        r = client.get(f"/api/admin/batches/{'0' * 32}{view}")
        assert r.status_code == 404 and r.json()["detail"] == "batch_not_found", view


def test_every_view_requires_admin(client):
    for view in ("", "?view=summary", "?view=items", "?view=payloads", "?view=reasons", "?view=all"):
        assert client.get(f"/api/admin/batches/x{view}").status_code == 401


def test_detail_views_are_readable_with_the_shared_token(client):
    # 읽기라 require_admin(다른 관리 GET 과 같다) -- 공유 토큰 조회는 reasons 를 포함해 지금도 된다(변경 라우트가 아니다).
    bid = _create(client.app.state.repos, "scan", [{"storage": "s1", "target": "a"}])
    for view in ("summary", "items", "payloads", "reasons", "all"):
        r = client.get(f"/api/admin/batches/{bid}", params={"view": view},
                       headers={"Authorization": "Bearer tok-shared"})
        assert r.status_code == 200, (view, r.text)


# --- 사유 요약(view=reasons, 2026-12-09) · 사유 거르기(view=items&reason=) ---------------------------------------------

def _scan(repos, targets):
    return _create(repos, "scan", [{"storage": "s1", "target": t} for t in targets])


def _reasons(client, bid):
    r = client.get(f"/api/admin/batches/{bid}", params={"view": "reasons"})
    assert r.status_code == 200, r.text
    return r.json()


def _add_job(repos, rid, seq, *, summary=None, raw=None, tool="dsync"):
    """요청 rid 에 잡 하나 -- result_summary 는 summary(dict → JSON) 또는 raw(원문 그대로)."""
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target=f"t{seq}",
                                     options={}, tool=tool, worker_pool={}, precondition={}, actor="planner")
    text = json.dumps(summary) if summary is not None else raw
    repos.batches._db.execute("UPDATE data_jobs SET result_summary = :s WHERE job_id = :j", {"s": text, "j": jid})
    return jid


def _bind(repos, bid, seq):
    """항목 seq 를 자식 요청(scan)에 묶는다(Materialized) -- 잡은 따로 _add_job."""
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
    rid = _bind(repos, bid, seq)
    jid = _add_job(repos, rid, seq, summary=summary, raw=raw, tool=tool)
    repos.batches.set_item_status(bid, seq, "Failed", reason_code=reason)
    if legacy:
        _forget_evidence(repos, bid, seq)
    return jid


# failed_detail 응답 키 -- dms-k8s 2026-12-09 첫 판의 열 개 그대로 + 옛 항목 둘(legacy_*, 항목 근거). 옛 포탈은 모르는 키를 무시한다.
_DETAIL_KEYS_V1 = {"jobs_total", "jobs_scanned", "jobs_read", "aborted", "abort_ops", "errnos", "ops", "tools", "capped", "cap"}


def _v2(**detail):
    return {"returncode": 1, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": False, **detail}


def test_reasons_on_an_empty_batch_is_all_zero_not_unknown(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan(repos, ["a"])
    repos.batches.delete_item(bid, 0, only_queued=False)
    r = _reasons(client, bid)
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
    bid = _scan(repos, [f"t{i}" for i in range(14)])
    for seq in (9, 2, 4, 6, 8, 11, 13):
        repos.batches.set_item_status(bid, seq, "Failed", reason_code="destination_full")
    repos.batches.set_item_status(bid, 3, "Failed", reason_code="tool_aborted")
    repos.batches.set_item_status(bid, 5, "Failed", reason_code=None)              # 사유 기록 없음 = 자기 그룹(null)
    # ssc 의 거부 사유(LDAP 신원 -- 위치 인자 IdentityRejected 라 AST 추출기 밖이지만 양쪽에 등록돼 있다)도 코드 그대로 묶인다
    repos.batches.set_item_status(bid, 7, "Rejected", reason_code="ldap_identity_not_found")
    repos.batches.set_item_status(bid, 10, "Cancelled", reason_code="cancelled_by_batch")
    repos.batches.set_item_status(bid, 12, "Succeeded")
    r = _reasons(client, bid)
    assert r["item_total"] == 14
    assert r["status_counts"] == {"Queued": 2, "Materialized": 0, "Stopped": 0, "Succeeded": 1, "Failed": 9, "Rejected": 1,
                                  "Cancelled": 1}
    assert r["groups"] == [
        {"status": "Failed", "reason_code": "destination_full", "count": 7, "seqs": [2, 4, 6, 8, 9]},  # 작은 seq 5개
        {"status": "Failed", "reason_code": "tool_aborted", "count": 1, "seqs": [3]},
        {"status": "Failed", "reason_code": None, "count": 1, "seqs": [5]},                            # 같은 수면 없음이 끝
        {"status": "Rejected", "reason_code": "ldap_identity_not_found", "count": 1, "seqs": [7]},
        {"status": "Cancelled", "reason_code": "cancelled_by_batch", "count": 1, "seqs": [10]},
    ]
    assert r["group_cap"] == batch_reasons.GROUP_CAP
    assert "t2" not in json.dumps(r)                                                   # 경로는 싣지 않는다(집계만)


def test_reasons_group_cap_reports_what_was_left_out(client, monkeypatch):
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "GROUP_CAP", 2)
    bid = _scan(repos, [f"t{i}" for i in range(6)])
    for seq, code in ((0, "a"), (1, "a"), (2, "a"), (3, "b"), (4, "b"), (5, "c:detail")):
        repos.batches.set_item_status(bid, seq, "Failed", reason_code=code)
    r = _reasons(client, bid)
    assert [(g["reason_code"], g["count"]) for g in r["groups"]] == [("a", 3), ("b", 2)]
    assert r["groups_omitted"] == {"Failed": {"groups": 1, "count": 1}} and r["group_cap"] == 2


@pytest.mark.parametrize("legacy", [False, True], ids=["evidence", "legacy"])
def test_reasons_failed_detail_reads_the_latest_job_summary_once_per_job(client, legacy):
    # 근거(항목이 Failed 로 끝날 때 남긴 것)든 옛 항목의 result_summary 든 같은 판정·같은 집계다(batch_reasons._normalized·_aggregate)
    _admin(client)
    repos = client.app.state.repos
    bid = _scan(repos, [f"t{i}" for i in range(9)])
    fail = lambda seq, **kw: _fail_with_job(repos, bid, seq, legacy=legacy, **kw)  # noqa: E731
    # #0: 같은 errno 28 을 두 번 + abort 키(새 러너) -- 잡 하나는 errno 28 을 한 번만 센다(abort.errnos 와 합쳐도)
    fail(0, reason="destination_full", summary=_v2(
        aborted=True, abort={"op": "write", "errnos": [28, 5], "site": "mfu_io.c:1055"},
        failure_samples=[{"op": "write", "path": "/secret/a", "errno": 28},
                         {"op": "write", "path": "/secret/b", "errno": 28},
                         {"op": "mkdir", "path": "/secret/c", "errno": None}]))
    # #1: abort 키 없는 옛 러너 -- aborted 만, abort_ops 에는 없다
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
    d = _reasons(client, bid)["failed_detail"]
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
    bid = _scan(repos, ["a"])
    rid = _bind(repos, bid, 0)
    old = _add_job(repos, rid, 0, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    _add_job(repos, rid, 0, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    repos.batches._db.execute("UPDATE data_jobs SET created_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": old})
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="tool_aborted")
    if legacy:
        _forget_evidence(repos, bid, 0)
    d = _reasons(client, bid)["failed_detail"]
    assert d["jobs_total"] == 1 and d["errnos"] == {"28": 1} and d["ops"] == {"write": 1}


def test_reasons_failed_detail_cap_reads_the_newest_legacy_seqs_and_says_so(client, monkeypatch):
    # 상한은 근거가 없는 옛 항목(result_summary 를 읽는 경로)에만 걸린다 -- capped = 「옛 항목 중 상한 밖은 읽지 않았다」
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan(repos, ["a", "b", "c"])
    _fail_with_job(repos, bid, 0, legacy=True, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    _fail_with_job(repos, bid, 1, legacy=True, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    _fail_with_job(repos, bid, 2, legacy=True, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    d = _reasons(client, bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["capped"], d["cap"]) == (3, 2, 2, True, 2)
    assert (d["legacy_total"], d["legacy_scanned"]) == (3, 2)
    assert d["errnos"] == {"28": 2}                                                      # 최신 seq(#2·#1)만 읽었다


def test_reasons_evidence_rows_have_no_cap(client, monkeypatch):
    # 근거가 남은 항목은 상한 없이 전부 센다(dms-k8s BACKLOG 「사유 요약의 실패 근거 상한」 -- 5만 항목이 대부분 실패해도 표본이 아니다)
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan(repos, [f"t{i}" for i in range(5)])
    for seq in range(5):
        _fail_with_job(repos, bid, seq, summary=_v2(failure_samples=[{"op": "write", "errno": 28 if seq else 5}]))
    d = _reasons(client, bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["capped"]) == (5, 5, 5, False)
    assert (d["legacy_total"], d["legacy_scanned"]) == (0, 0)
    assert d["errnos"] == {"28": 4, "5": 1}


def test_reasons_mixes_evidence_rows_with_capped_legacy_rows(client, monkeypatch):
    # 업그레이드 뒤 한동안: 새 항목(근거)은 전부, 옛 항목은 최신 cap 개 -- 둘이 한 집계에 섞인다
    _admin(client)
    repos = client.app.state.repos
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)
    bid = _scan(repos, [f"t{i}" for i in range(7)])
    for seq in (0, 1, 2):                                                                # 옛 항목 셋(#0 은 상한 밖)
        _fail_with_job(repos, bid, seq, legacy=True, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    for seq in (3, 4, 5):                                                                # 새 항목 셋(근거)
        _fail_with_job(repos, bid, seq, tool="nsync", summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    repos.batches.set_item_status(bid, 6, "Failed", reason_code="materialize_failed")   # 잡 없음(표지) -- 분모 밖
    d = _reasons(client, bid)["failed_detail"]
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
    # 포탈 비율이 150% 가 됐다(dms-k8s 2026-12-09 리뷰: jobs_read 4 · other 6).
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
    bid = _scan(repos, ["a", "b"])
    jid = _add_job(repos, _bind(repos, bid, 0), 0, raw=None)
    repos.data_jobs.set_preview(jid, fingerprint="f", expires_at="2999-01-01T00:00:00Z", artifact_uri=None,
                                summary=_v2(dryrun=True, failure_samples=[{"op": "write", "errno": 28}],
                                            abort={"op": "write", "errnos": [28], "site": "x"}))
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="execution_failed")
    if legacy:
        _forget_evidence(repos, bid, 0)
    _fail_with_job(repos, bid, 1, legacy=legacy, summary=_v2(failure_samples=[{"op": "read", "errno": 5}]))
    d = _reasons(client, bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (2, 2, 1)             # #0 은 읽지 못함 = 모름
    assert d["errnos"] == {"5": 1} and d["ops"] == {"read": 1}                           # dry-run 의 28·write 는 없다
    assert d["aborted"] == 0 and d["abort_ops"] == {}


def test_reasons_of_a_tombstoned_batch_still_aggregate(client):
    # 묘비(Deleting -- 백그라운드 배치 단위 삭제 진행 중)가 선 배치도 읽기는 그대로다: 상세 머리의 진행 카드와 함께 사유 요약도 보인다
    # (쓰기 경로만 _reject_frozen·저장소 원자 가드가 막는다).
    _admin(client)
    repos = client.app.state.repos
    bid = _scan(repos, ["a", "b"])
    _fail_with_job(repos, bid, 0, reason="destination_full", summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    repos.batches.set_status(bid, "Deleting")
    r = _reasons(client, bid)
    assert r["groups"] == [{"status": "Failed", "reason_code": "destination_full", "count": 1, "seqs": [0]}]
    assert r["failed_detail"]["errnos"] == {"28": 1}


def test_items_never_echo_the_stored_failure_evidence(client):
    # 근거 원문(DB 값)은 검증·집계를 거친 view=reasons 로만 화면에 간다 -- 항목 응답(view 없음·all·items)은 메아리하지 않는다.
    _admin(client)
    repos = client.app.state.repos
    bid = _scan(repos, ["a"])
    _fail_with_job(repos, bid, 0, summary=_v2(failure_samples=[{"op": "write", "errno": 28}]))
    assert repos.batches._db.query_one("SELECT failure_evidence FROM batch_items WHERE batch_id = :b",
                                       {"b": bid})["failure_evidence"] is not None
    for qs in ("", "?view=all", "?view=items", "?view=items&q=a"):
        body = client.get(f"/api/admin/batches/{bid}{qs}").json()
        assert body["items"] and all("failure_evidence" not in it for it in body["items"]), qs


def test_items_reason_filter_is_exact_and_dash_means_no_reason(client):
    _admin(client)
    repos = client.app.state.repos
    bid = _scan(repos, [f"t/{c}" for c in "abcde"])
    repos.batches.set_item_status(bid, 0, "Failed", reason_code="destination_full")
    repos.batches.set_item_status(bid, 1, "Failed", reason_code="destination_full:x")
    repos.batches.set_item_status(bid, 2, "Failed", reason_code=None)
    repos.batches.set_item_status(bid, 3, "Rejected", reason_code="destination_full")

    def seqs(**kw):
        return [it["seq"] for it in client.get(f"/api/admin/batches/{bid}",
                                                params={"view": "items", **kw}).json()["items"]]

    # 검색어 없는 SQL 갈래(item_seq_page)와 검색어 갈래(list_item_heads + _item_matches -- 「t/」는 전 항목에 걸린다)가 같은 답
    for extra in ({}, {"q": "t/"}):
        assert seqs(reason="destination_full", **extra) == [0, 3], extra               # 접두가 아니라 정확 일치
        assert seqs(reason="destination_full", status="Failed", **extra) == [0], extra  # 상태와 AND
        assert seqs(reason=batch_reasons.REASON_NONE, status="Failed", **extra) == [2], extra   # 「-」 = 사유 기록 없음
        assert seqs(reason="-", **extra) == [2, 4], extra                              # Queued(#4)도 사유가 없다
        assert seqs(reason="", **extra) == [0, 1, 2, 3, 4], extra                      # 빈 값 = 거르지 않음
    assert seqs(reason="destination_full", q="t/d") == [3]                             # 검색과도 AND
    p = client.get(f"/api/admin/batches/{bid}", params={"view": "items", "reason": "nope"}).json()
    assert p["total"] == 0 and p["filters"] == {"q": None, "status": None, "reason": "nope"}
    p = client.get(f"/api/admin/batches/{bid}", params={"view": "items", "reason": "-", "q": "t/", "status": "Queued"}).json()
    assert p["total"] == 1 and p["filters"] == {"q": "t/", "status": "Queued", "reason": "-"}
