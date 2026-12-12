"""배치 항목 실패 근거(batch_items.failure_evidence, 2026-12-09 BACKLOG 「사유 요약의 실패 근거 상한」 -- batch_reasons 모듈 docstring
「항목 근거」)의 계약: 순수 접기(failure_evidence·_normalized)의 가장자리, 쓰기(항목이 Failed 로 종단하는 CAS 와 같은 UPDATE ·
Queued 로 되돌리는 모든 길이 지운다), 읽기(근거는 상한 없이 · 근거 없는 옛 항목만 result_summary · 새 항목만이면 data_jobs 를
읽지 않는다)."""
import ast
import inspect
import json
import textwrap

import pytest

from dms import batch_reasons
from dms.batch_cancel import record_item_terminal
from dms.batch_orchestrator import BatchOrchestrator
from dms.domain import DataJobState, RequestState
from dms.repositories import Repositories
from dms.repositories import batches as batches_module

EV = batch_reasons.failure_evidence


def _v2(**detail):
    return {"returncode": 1, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": False, **detail}


# --- 순수 접기 -----------------------------------------------------------------------------------------------------------

def test_evidence_of_a_v2_summary_is_exactly_what_failed_detail_counts_per_job():
    s = _v2(aborted=False, abort={"op": "write", "errnos": [28, 5, 28], "site": "mfu_io.c:1055"},
            failure_samples=[{"op": "write", "path": "/secret/a", "errno": 28}, {"op": "mkdir", "path": "/secret/b",
                                                                                   "errno": None}],
            files=3, unknown_future_key={"x": [1, 2, 3]})
    ev = EV(json.dumps(s), "dsync")
    # errno 는 표본 ∪ abort.errnos 를 잡당 한 번(작은 값부터), abort 키가 있으면 중단, 경로·site·모르는 키는 싣지 않는다
    assert ev == {"v": 1, "tool": "dsync", "read": True, "aborted": True, "abort_op": "write", "errnos": [5, 28],
                  "ops": ["mkdir", "write"]}
    text = batch_reasons.evidence_json(ev)
    assert "secret" not in text and "mfu_io" not in text and "unknown_future_key" not in text


@pytest.mark.parametrize("raw", [None, "", "{broken", "[1, 2]", "null", "42", '"str"', "[" * 100000 + "]" * 100000,
                                 json.dumps({"returncode": 1, "files": None, "bytes": None}),         # v1(옛 3키)
                                 json.dumps(_v2(detail_version=True)), json.dumps(_v2(detail_version="2")),
                                 json.dumps(_v2(detail_version=3))])
def test_unreadable_summary_is_an_explicit_unread_evidence_never_an_exception(raw):
    assert EV(raw, "nsync") == {"v": 1, "tool": "nsync", "read": False}


@pytest.mark.parametrize("tool", [None, "", "Weird Tool", "x" * 40, 7, ["dsync"], "dsync;rm"])
def test_tool_outside_the_name_pattern_is_unknown(tool):
    assert EV(None, tool)["tool"] == "unknown"


def test_strange_shapes_inside_a_v2_summary_are_dropped_or_unknown():
    s = _v2(aborted="yes", abort={"op": ["write"], "errnos": "28"},
            failure_samples=[{"op": "DROP TABLE", "errno": True}, {"op": 7, "errno": 0}, "nope", {"errno": 99999},
                             {"op": "read", "errno": 4095}, {"op": "read", "errno": 4096}, {"op": "read", "errno": 2.0}])
    ev = EV(json.dumps(s), "dsync")
    assert ev["aborted"] is True                         # abort 가 dict 면 중단(aborted 칸이 참이 아니어도)
    assert ev["abort_op"] == "unknown"                   # 모르는 op(목록 포함)
    assert ev["errnos"] == [4095]                        # bool·0·범위 밖·실수·문자열 목록은 errno 가 아니다
    assert ev["ops"] == ["read", "unknown"]
    s = _v2(aborted=True, abort="not a dict", failure_samples="nope")
    assert EV(json.dumps(s), "dsync") == {"v": 1, "tool": "dsync", "read": True, "aborted": True, "abort_op": None,
                                         "errnos": [], "ops": []}


def test_huge_sample_lists_are_capped_and_marked():
    many = [{"op": f"op{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}", "path": "/p" * 100, "errno": i % 4000 + 1}
            for i in range(20000)]
    ev = EV(json.dumps(_v2(failure_samples=many, abort={"op": "read", "errnos": list(range(1, 5000))})), "dsync")
    assert len(ev["errnos"]) == len(ev["ops"]) == batch_reasons.EVIDENCE_LIST_CAP
    assert ev["errnos"] == list(range(1, batch_reasons.EVIDENCE_LIST_CAP + 1))           # 작은 값부터
    assert ev["errnos_more"] is True and ev["ops_more"] is True
    text = batch_reasons.evidence_json(ev)
    assert len(text) < 2000 and text.isascii()                                           # 항목마다 작고 ASCII 뿐


def test_evidence_json_is_canonical_so_equal_evidence_is_equal_text():
    a = EV(json.dumps(_v2(failure_samples=[{"op": "write", "errno": 28}, {"op": "read", "errno": 5}])), "dsync")
    b = EV(json.dumps(_v2(failure_samples=[{"op": "read", "errno": 5}, {"op": "write", "errno": 28},
                                           {"op": "write", "errno": 28}])), "dsync")
    assert batch_reasons.evidence_json(a) == batch_reasons.evidence_json(b)
    assert " " not in batch_reasons.evidence_json(a)


def test_stored_evidence_is_re_validated_on_read():
    # DB 가 신뢰 경계 -- 저장된 근거도 쓸 때와 같은 판정을 다시 건다. 깨진 값은 읽지 못한 잡(도구 unknown), 예외 없음
    rows = [{"failure_evidence": t, "n": 1} for t in (
        "{broken", "[1]", "null", "", json.dumps({"v": 2, "read": True}), json.dumps({"v": True, "read": True}),
        json.dumps({"v": 1, "tool": "DROP TABLE", "read": True, "aborted": False, "abort_op": "write",
                    "errnos": [True, 0, 99999, "28", 28, 28], "ops": ["X", "write", 7], "errnos_more": "yes"}),
        json.dumps({"v": 1, "tool": "dsync", "read": "true", "errnos": [5]}),
    )]
    d = batch_reasons.failed_detail(evidence_rows=rows)
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (8, 8, 1)
    assert d["tools"] == {"unknown": 7, "dsync": 1}
    assert d["aborted"] == 1 and d["abort_ops"] == {"write": 1}                          # abort_op 가 있으면 중단
    assert d["errnos"] == {"28": 1} and d["ops"] == {"unknown": 1, "write": 1}           # "yes" 는 참이 아니다


def test_no_job_marker_is_outside_the_denominator():
    rows = [{"failure_evidence": batch_reasons.evidence_json(batch_reasons.NO_JOB_EVIDENCE), "n": 4}]
    d = batch_reasons.failed_detail(evidence_rows=rows)
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["tools"]) == (0, 0, 0, {})


def test_grouped_evidence_rows_count_the_same_as_one_row_per_job(monkeypatch):
    # reason_overview 는 같은 근거 글자끼리 묶어 (글자, 수) 로 준다 -- 잡 하나씩 읽은 것과 같은 결과여야 한다(접힌 OTHER 포함)
    monkeypatch.setattr(batch_reasons, "DETAIL_KEY_CAP", 3)
    many = lambda *es: [{"op": "op" + chr(96 + e), "errno": e} for e in es]  # noqa: E731
    sums = [many(1, 2), many(1, 2), many(1, 3, 4, 5), many(6, 7, 8), many(1, 2)]
    legacy = [{"seq": i, "tool": "dsync", "result_summary": json.dumps(_v2(failure_samples=s))} for i, s in enumerate(sums)]
    texts = [batch_reasons.evidence_json(EV(json.dumps(_v2(failure_samples=s)), "dsync")) for s in sums]
    grouped = [{"failure_evidence": t, "n": texts.count(t)} for t in dict.fromkeys(texts)]
    assert len(grouped) == 3
    a = batch_reasons.failed_detail(legacy, legacy_total=len(legacy))
    b = batch_reasons.failed_detail(evidence_rows=grouped)
    keys = ("jobs_total", "jobs_scanned", "jobs_read", "aborted", "abort_ops", "errnos", "ops", "tools")
    assert {k: a[k] for k in keys} == {k: b[k] for k in keys}
    assert b["errnos"] == {"1": 4, "2": 3, "other": 2}


def test_capped_lists_count_the_job_under_other():
    ev = {"v": 1, "tool": "dsync", "read": True, "aborted": False, "abort_op": None, "errnos": [5], "ops": ["read"],
          "errnos_more": True}
    d = batch_reasons.failed_detail(evidence_rows=[{"failure_evidence": json.dumps(ev), "n": 2}])
    assert d["errnos"] == {"5": 2, "other": 2} and d["ops"] == {"read": 2}               # 접힌 키를 가진 잡 = OTHER


# --- 쓰기: 항목이 Failed 로 종단하는 CAS 와 같은 UPDATE -------------------------------------------------------------------

def _batch(repos, n=1, status="Running"):
    return repos.batches.create(operation="scan", requester_id="admin", actor="admin", max_concurrency=1, options={},
                                note=None, status=status, items=[{"storage": "s1", "target": f"t{i}"} for i in range(n)])


def _child(repos, bid, seq, *, summary=None, raw=None, tool="dsync", job=True):
    rid = repos.requests.create(operation="scan", requester_id="admin", actor="admin", resource_key=f"k-{bid}-{seq}",
                                payload={}, priority="mid", batch_id=bid)
    assert repos.batches.set_item_materialized(bid, seq, rid)
    if job:
        _job(repos, rid, seq, summary=summary, raw=raw, tool=tool)
    return rid


def _job(repos, rid, seq, *, summary=None, raw=None, tool="dsync"):
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="scan", priority="mid", storage_name="s1", target=f"t{seq}",
                                     options={}, tool=tool, worker_pool={}, precondition={}, actor="planner")
    text = json.dumps(summary) if summary is not None else raw
    repos.db.execute("UPDATE data_jobs SET result_summary = :s WHERE job_id = :j", {"s": text, "j": jid})
    return jid


def _evidence(repos, bid, seq):
    return repos.db.query_one("SELECT failure_evidence FROM batch_items WHERE batch_id = :b AND seq = :s",
                              {"b": bid, "s": seq})["failure_evidence"]


W28 = _v2(aborted=True, abort={"op": "write", "errnos": [28]}, failure_samples=[{"op": "write", "path": "/x", "errno": 28}])
R5 = _v2(failure_samples=[{"op": "read", "errno": 5}])


def test_failed_terminal_stores_the_evidence_of_the_newest_job_in_the_cas(db):
    repos = Repositories(db)
    bid = _batch(repos)
    rid = _child(repos, bid, 0, summary=R5)
    old = repos.db.query_one("SELECT job_id FROM data_jobs WHERE request_id = :r", {"r": rid})["job_id"]
    _job(repos, rid, 0, summary=W28, tool="nsync")
    repos.db.execute("UPDATE data_jobs SET created_at = '2000-01-01T00:00:00Z' WHERE job_id = :j", {"j": old})
    assert record_item_terminal(repos, bid, 0, rid, RequestState.FAILED.value, reason_code="destination_full")
    assert _evidence(repos, bid, 0) == batch_reasons.evidence_json(EV(json.dumps(W28), "nsync"))
    assert repos.batches.get(bid)["failed_count"] == 1
    # 두 번째 기록(취소 라우트·그물과의 경합)은 CAS 에 진다 -- 근거도 집계도 그대로
    assert record_item_terminal(repos, bid, 0, rid, RequestState.FAILED.value) is False
    assert repos.batches.get(bid)["failed_count"] == 1
    item = repos.batches.get_item(bid, 0)
    assert "failure_evidence" not in item                                                # 항목 응답엔 원문을 싣지 않는다
    assert all("failure_evidence" not in it for it in repos.batches.list_items(bid))
    assert all("failure_evidence" not in it for it in repos.batches.list_items_detail(bid))


@pytest.mark.parametrize("state", [RequestState.SUCCEEDED, RequestState.CANCELLED, RequestState.REJECTED])
def test_non_failed_terminal_stores_null(db, state):
    repos = Repositories(db)
    bid = _batch(repos)
    rid = _child(repos, bid, 0, summary=W28)
    db.execute("UPDATE batch_items SET failure_evidence = 'stale' WHERE batch_id = :b", {"b": bid})   # 옛 파드가 남긴 찌꺼기
    assert record_item_terminal(repos, bid, 0, rid, state.value, reason_code="x")
    assert _evidence(repos, bid, 0) is None


def test_failed_without_a_job_or_request_stores_the_no_job_marker(db):
    repos = Repositories(db)
    bid = _batch(repos, 2)
    rid = _child(repos, bid, 0, job=False)
    assert record_item_terminal(repos, bid, 0, rid, RequestState.FAILED.value, reason_code="x")
    marker = batch_reasons.evidence_json(batch_reasons.NO_JOB_EVIDENCE)
    assert _evidence(repos, bid, 0) == marker
    # Materialized 인데 요청이 NULL 인 비정상 행(그물의 「요청 행 없음」 갈래와 같은 행)도 IS NULL 가드로 끝난다
    db.execute("UPDATE batch_items SET status = 'Materialized', request_id = NULL WHERE batch_id = :b AND seq = 1",
               {"b": bid})
    assert repos.batches.finish_item_if_materialized(bid, 1, "Failed", reason_code="x")
    assert _evidence(repos, bid, 1) == marker
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["legacy_total"]) == (0, 0)                                # 잡 없음 = 분모 밖, 옛 항목도 아님


@pytest.mark.parametrize("bound", [True, False], ids=["request_changed", "null_request_bound"])
def test_failed_cas_loses_when_the_item_was_rebound_between_evidence_read_and_update(db, monkeypatch, bound):
    # request_id 가드(리뷰 지적 bl1209-batch-nit-1): 근거를 읽은 뒤 UPDATE 전에 항목이 다른 자식에 묶이면(Materialized(r1) →
    # 종단 → Queued → Materialized(r2)) 옛 자식 r1 의 잡에서 접은 근거·Failed·실패 수를 r2 를 가리키는 항목에 쓰지 않는다.
    # 두 갈래 -- 요청 = :rid, 비정상 행의 요청 IS NULL -- 모두 CAS 에 진다. 가드를 빼면 이 시험이 빨간불이다.
    repos = Repositories(db)
    bid = _batch(repos)
    r1 = _child(repos, bid, 0, summary=W28)
    if not bound:
        db.execute("UPDATE batch_items SET request_id = NULL WHERE batch_id = :b AND seq = 0", {"b": bid})
    r2 = repos.requests.create(operation="scan", requester_id="admin", actor="admin", resource_key=f"k-{bid}-0b",
                               payload={}, priority="mid", batch_id=bid)
    real = batches_module.BatchesRepository._failure_evidence_text

    def rebinding(self, request_id):
        text = real(self, request_id)                                                    # 옛 자식(또는 NULL)의 근거
        self._db.execute("UPDATE batch_items SET request_id = :r WHERE batch_id = :b AND seq = 0", {"r": r2, "b": bid})
        return text

    monkeypatch.setattr(batches_module.BatchesRepository, "_failure_evidence_text", rebinding)
    if bound:
        assert record_item_terminal(repos, bid, 0, r1, RequestState.FAILED.value, reason_code="destination_full") is False
    else:
        # 자식을 가리키지 않는 항목은 record_item_terminal 이 근거를 읽기 전에 거부한다(request_id 가드, 2026-12-12) -- 자식을 말하지 않는
        # 호출(그물의 「요청 행 없음」)이 쓰는 IS NULL 가드는 저장소 함수로 본다.
        assert repos.batches.finish_item_if_materialized(bid, 0, "Failed", reason_code="destination_full") is False
    item = repos.db.query_one(
        "SELECT status, request_id, reason_code, failure_evidence FROM batch_items WHERE batch_id = :b AND seq = 0",
        {"b": bid})
    assert dict(item) == {"status": "Materialized", "request_id": r2, "reason_code": None, "failure_evidence": None}
    assert repos.batches.get(bid)["failed_count"] == 0


def test_finish_does_not_touch_an_item_that_is_not_materialized(db):
    repos = Repositories(db)
    bid = _batch(repos)
    assert repos.batches.finish_item_if_materialized(bid, 0, "Failed", reason_code="x") is False      # Queued
    assert repos.batches.get_item(bid, 0)["status"] == "Queued" and _evidence(repos, bid, 0) is None
    assert repos.batches.finish_item_if_materialized(bid, 99, "Failed", reason_code="x") is False     # 없는 seq


def test_orchestrator_records_the_evidence_when_the_child_fails(db):
    class _S:
        preview_ttl_seconds = 900
        allow_privileged_requesters = False
    repos = Repositories(db)
    bid = _batch(repos)
    rid = _child(repos, bid, 0, summary=W28)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="t")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="t")
    repos.requests.finalize_from_job(rid, DataJobState.FAILED, reason_code="destination_full", actor="stepper")
    BatchOrchestrator(repos, settings=_S()).run_once()
    item = repos.batches.get_item(bid, 0)
    assert (item["status"], item["reason_code"]) == ("Failed", "destination_full")
    assert json.loads(_evidence(repos, bid, 0))["errnos"] == [28]


def _failed_item(repos, bid, seq, summary=W28):
    rid = _child(repos, bid, seq, summary=summary)
    assert record_item_terminal(repos, bid, seq, rid, RequestState.FAILED.value, reason_code="x")
    assert _evidence(repos, bid, seq) is not None
    return rid


def test_every_requeue_path_clears_the_evidence(db):
    repos = Repositories(db)
    bid = _batch(repos, 6, status="Completed")
    for seq in range(6):
        _failed_item(repos, bid, seq)
    assert repos.batches.reset_items_to_queued(bid, [0]) == [0]                          # 선택 재실행
    repos.batches.update_item_payload(bid, 1, {"storage": "s1", "target": "t1b"}, only_queued=False)   # 항목 편집
    repos.batches.reset_item_to_queued(bid, 2)
    assert [_evidence(repos, bid, s) for s in (0, 1, 2)] == [None, None, None]
    assert repos.batches.reset_failed_items(bid) == 3                                    # 실패분 재실행(#3·#4·#5)
    assert all(_evidence(repos, bid, s) is None for s in range(6))
    for seq in range(6):                                                                 # 다시 실패 → 전체 재실행
        _failed_item(repos, bid, seq)
    assert repos.batches.rescan_if_terminal(bid, actor="admin") == {"status": "Running", "requeued": 6}
    assert all(_evidence(repos, bid, s) is None for s in range(6))
    for seq in range(6):
        _failed_item(repos, bid, seq)
    repos.batches.set_status(bid, "Completed")
    assert repos.batches.reset_all_items(bid) == 6
    assert all(_evidence(repos, bid, s) is None for s in range(6))
    for seq in range(6):
        _failed_item(repos, bid, seq)
    repos.batches.set_status(bid, "Completed")
    assert repos.batches.replace_items(bid, [{"storage": "s1", "target": "n"}]) is True   # 전체 교체 = 새 행
    assert _evidence(repos, bid, 0) is None


def test_re_failing_replaces_the_evidence(db):
    repos = Repositories(db)
    bid = _batch(repos, status="Completed")
    _failed_item(repos, bid, 0, summary=W28)
    assert json.loads(_evidence(repos, bid, 0))["errnos"] == [28]
    repos.batches.reset_items_to_queued(bid, [0])
    repos.batches.set_status(bid, "Running")
    _failed_item(repos, bid, 0, summary=R5)                                               # 새 자식 -- 새 근거
    assert json.loads(_evidence(repos, bid, 0))["errnos"] == [5]
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert d["errnos"] == {"5": 1} and d["jobs_total"] == 1


def test_queued_to_terminal_writes_also_store_null(db):
    # Queued 는 근거가 NULL 이지만(되돌리는 길이 지운다) 롤링 배포 중 옛 파드가 되돌린 행엔 찌꺼기가 남을 수 있다 -- 거부·취소
    # 장벽도 NULL 로 쓴다(「Failed 가 아니면 NULL」).
    repos = Repositories(db)
    bid = _batch(repos, 2)
    db.execute("UPDATE batch_items SET failure_evidence = 'stale' WHERE batch_id = :b", {"b": bid})
    payload = repos.batches.get_item(bid, 0)["payload"]
    assert repos.batches.reject_queued_item(bid, 0, reason_code="x", expected_payload=payload)
    assert repos.batches.begin_cancel(bid, from_states=("Running",))
    assert _evidence(repos, bid, 0) is None and _evidence(repos, bid, 1) is None


def _sql_strings(fn) -> list:
    """함수 소스의 문자열 상수(f-string 은 상수 조각을 이어 붙인다)."""
    out = []
    for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(fn)))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            out.append("".join(v.value for v in node.values if isinstance(v, ast.Constant)))
    return out


def test_every_item_status_update_also_writes_the_evidence():
    # 그물: 항목 상태를 쓰는 UPDATE 는 실패 근거도 쓴다(Failed = 근거, 그 밖 = NULL) -- Queued 로 되돌리는 새 길이 근거를 지우지
    # 않으면 재실행한 항목에 옛 근거가 남는다. 예외는 Queued → Materialized(claim -- 근거 NULL 인 Queued 에서만 온다).
    found = 0
    for _, fn in inspect.getmembers(batches_module.BatchesRepository, inspect.isfunction):
        for sql in _sql_strings(fn):
            if "UPDATE batch_items SET" not in sql:
                continue
            set_clause = sql.split("WHERE")[0]
            if "status" not in set_clause or "status = 'Materialized'" in set_clause:
                continue
            found += 1
            assert "failure_evidence" in set_clause, (fn.__name__, sql)
    assert found >= 7                                     # 자기 검증 -- 추출이 0 이면 그물이 공허하다
    # 동적 쓰기(_touch_item)는 상태를 쓰는 두 호출자가 근거 칸을 함께 넘긴다
    for fn in (batches_module.BatchesRepository.set_item_status, batches_module.BatchesRepository.reset_item_to_queued):
        assert "failure_evidence=" in inspect.getsource(fn), fn.__name__


# --- 읽기: 근거는 상한 없이, 옛 항목만 result_summary ----------------------------------------------------------------------

class _Spy:
    """db.query·query_one 의 SQL 을 모은다(새 항목만 있는 배치의 요약이 data_jobs 를 읽지 않는지)."""

    def __init__(self, db, monkeypatch):
        self.sql = []
        for name in ("query", "query_one"):
            real = getattr(db, name)
            monkeypatch.setattr(db, name, self._wrap(real))

    def _wrap(self, real):
        def run(sql, params=None):
            self.sql.append(sql)
            return real(sql, params)
        return run


def test_new_items_only_never_read_data_jobs(db, monkeypatch):
    repos = Repositories(db)
    bid = _batch(repos, 4)
    for seq in range(3):
        _failed_item(repos, bid, seq)
    spy = _Spy(db, monkeypatch)
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["legacy_total"], d["capped"]) == (3, 3, 0, False)
    assert spy.sql and not any("data_jobs" in s for s in spy.sql), spy.sql


def test_legacy_items_take_the_capped_result_summary_path(db, monkeypatch):
    repos = Repositories(db)
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 1)
    bid = _batch(repos, 4)
    for seq in range(4):
        _failed_item(repos, bid, seq, summary=R5 if seq < 2 else W28)
    db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b AND seq < 2", {"b": bid})
    spy = _Spy(db, monkeypatch)
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["legacy_total"], d["legacy_scanned"], d["capped"]) == (4, 3, 2, 1, True)
    assert d["errnos"] == {"28": 2, "5": 1}                                              # 근거 #2·#3 + 옛 항목 최신 #1
    assert any("data_jobs" in s for s in spy.sql)


def test_legacy_rows_read_the_newest_job_by_scalar_subqueries_never_a_join(db, monkeypatch):
    # ⑤ 모양 고정(2026-12-10, reason_overview docstring): 잘린 옛 항목의 최신 잡 id 는 LIMIT 서브쿼리 x 의 목록 칸, summary·tool
    # 은 그 id 의 PK 스칼라 탐침 둘이다. `JOIN data_jobs … ON d.job_id = (스칼라 서브쿼리)` 로 되돌리면 PG 가 Hash Join 을 골라
    # data_jobs 전체를 넓은 result_summary 째 해시하고 temp 로 흘린다(비용 = 시스템 전체 잡 수 -- dms-ssc PG16 잡 31만 행 157ms·
    # temp ~80MB). ④ 분모는 EXISTS 그대로다(스칼라 판정은 옛 항목마다 탐침이라 PG 16·17 실측에서 늘 더 느렸다).
    repos = Repositories(db)
    bid = _batch(repos, 2)
    for seq in range(2):
        _failed_item(repos, bid, seq, summary=R5)
    db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b", {"b": bid})
    spy = _Spy(db, monkeypatch)
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["legacy_total"], d["legacy_scanned"], d["errnos"]) == (2, 2, {"5": 2})
    # 서로 다른 문장만(순서 유지) -- query_one 은 안에서 query 를 불러 _Spy 에 같은 문장이 두 번 잡힌다
    reads = list(dict.fromkeys(" ".join(s.split()) for s in spy.sql if "data_jobs" in s))
    assert len(reads) == 2, reads                                                        # ④ 분모 + ⑤ 행, 그 밖엔 없다
    denominator, rows = reads
    assert "AND EXISTS (SELECT 1 FROM data_jobs d WHERE d.request_id = bi.request_id)" in denominator
    assert "JOIN" not in rows.upper(), rows
    assert "ORDER BY d2.created_at DESC, d2.job_id DESC LIMIT 1) AS jid" in rows          # 최신 잡 id = 목록 칸
    assert "ORDER BY bi.seq DESC LIMIT :cap) x WHERE x.jid IS NOT NULL" in rows            # 자른 뒤에만 잡을 읽는다
    assert rows.count("FROM data_jobs d WHERE d.job_id = x.jid") == 2                      # summary·tool = PK 탐침 둘


def test_a_legacy_item_with_a_request_but_no_job_is_in_neither_count(db, monkeypatch):
    # 요청은 있는데 잡이 없는 옛 항목(드물다): ④ 분모(EXISTS)에도 ⑤ 행(jid NULL -- 예전 JOIN 이 떨군 것과 같다)에도 없다. 그
    # 항목이 상한 안 최신 자리를 차지하면 그만큼 덜 읽고, capped 가 「분모 > 읽은 수」로 그대로 말한다(지어낸 「모름」 행이 없다).
    repos = Repositories(db)
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 1)
    bid = _batch(repos, 2)
    _failed_item(repos, bid, 0, summary=W28)
    rid = _child(repos, bid, 1, job=False)
    assert record_item_terminal(repos, bid, 1, rid, RequestState.FAILED.value, reason_code="x")
    db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b", {"b": bid})   # 둘 다 옛 항목으로
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"]) == (1, 0, 0)
    assert (d["legacy_total"], d["legacy_scanned"], d["capped"], d["errnos"]) == (1, 0, True, {})
    monkeypatch.setattr(batch_reasons, "FAILED_DETAIL_CAP", 2)                           # 상한이 넉넉하면 잡 있는 #0 을 읽는다
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["legacy_total"], d["legacy_scanned"], d["capped"], d["errnos"]) == (1, 1, False, {"28": 1})


def test_tampered_stored_evidence_does_not_break_the_summary(db):
    repos = Repositories(db)
    bid = _batch(repos, 2)
    _failed_item(repos, bid, 0)
    _failed_item(repos, bid, 1)
    db.execute("UPDATE batch_items SET failure_evidence = '{\"v\": 1, \"tool\": \"<script>\", \"read\": true, "
               "\"errnos\": [\"28\", 9999999], \"ops\": [\"/etc/passwd\"]}' WHERE batch_id = :b AND seq = 1", {"b": bid})
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_read"]) == (2, 2)
    assert d["tools"] == {"dsync": 1, "unknown": 1} and d["ops"] == {"unknown": 1, "write": 1}
    assert "passwd" not in json.dumps(d) and "script" not in json.dumps(d)
