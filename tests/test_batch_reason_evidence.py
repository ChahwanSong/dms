"""배치 항목 실패 근거(batch_items.failure_evidence, 2026-12-09 dms-k8s b9eaae5a·a00442f9 이식 -- batch_reasons 모듈 docstring
「항목 근거」)의 계약: 순수 접기(failure_evidence·_normalized)의 가장자리, 쓰기(항목이 Failed 로 종단하는 CAS 와 같은 UPDATE ·
Queued 로 되돌리는 모든 길이 지운다), 읽기(근거는 상한 없이 · 근거 없는 옛 항목만 result_summary · 새 항목만이면 data_jobs 를
읽지 않는다). ssc 고유: 거울 상수(러너 summary 판·orchestrator 의 실행 안 됨 집합), 스케줄 회차(BatchSchedulesRepository.fire →
_rescan_locked)가 근거를 지운다, 미리보기 생략 배치 자식(확인 도장 없이 원자 승인)이 실행에서 실패해도 근거가 남고 그 배치의
재실행(queued_audit_actor 감사 갈래)도 근거를 지운다. 끝 절은 새 SQL(요약·reason 거르기·Failed CAS)을 sqlite 와 일회용
PostgreSQL(DMS_TEST_PG_URL -- 없으면 그 매개변수만 건너뛴다) 두 방언에서 같은 기대값으로 돌린다."""
import ast
import inspect
import json
import os
import textwrap
import uuid

import pytest

from dms import batch_reasons
from dms.batch_cancel import record_item_terminal
from dms.batch_orchestrator import BatchOrchestrator
from dms.db import Database
from dms.domain import DataJobState, RequestState
from dms.migrations import migrate
from dms.repositories import Repositories
from dms.repositories import batches as batches_module

EV = batch_reasons.failure_evidence


def _v2(**detail):
    return {"returncode": 1, "files": None, "bytes": None, "detail_version": 2, "tool": "dsync", "dryrun": False, **detail}


# --- 거울 상수(ssc) -------------------------------------------------------------------------------------------------------

def test_mirrored_constants_match_their_sources():
    # batch_reasons 는 러너 패키지·orchestrator 를 import 하지 않고 값을 거울로 적는다(이미지가 다르다·순환 import) -- 원본이
    # 바뀌면 여기가 먼저 빨개진다. 러너 summary 판(SUMMARY_DETAIL_VERSION)은 metrics._SUMMARY_V2_LIKE 와도 같은 값이다.
    from dms.batch_orchestrator import _ITEM_NOT_RUN
    from dms.repositories.metrics import _SUMMARY_V2_LIKE
    from dms_job_runner.runner import SUMMARY_DETAIL_VERSION
    assert batch_reasons._SUMMARY_V2 == SUMMARY_DETAIL_VERSION
    assert f'detail\\_version": {batch_reasons._SUMMARY_V2},' in _SUMMARY_V2_LIKE
    assert set(batch_reasons.REASON_STATUSES) == set(_ITEM_NOT_RUN)
    assert set(batch_reasons.REASON_STATUSES) <= set(batches_module._ITEM_STATUSES)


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


def test_evidence_ignores_the_runner_counters_it_does_not_count():
    # ssc 러너(P1)가 dsync summary 에 싣는 카운터(metadata_errors·write_back_failed·write_back_truncated -- 0 은 정상값)는 근거
    # 밖이다: 근거는 failed_detail 이 잡마다 세는 것(errno·연산·중단·도구)만 담는다(카운터는 잡 상세 화면이 읽는다).
    s = _v2(metadata_errors=4, write_back_failed=2, write_back_truncated=1,
            failure_samples=[{"op": "fsync", "path": "/d/f", "errno": 122}, {"op": "truncate", "path": "/d/f", "errno": None}])
    ev = EV(json.dumps(s), "dsync")
    assert ev == {"v": 1, "tool": "dsync", "read": True, "aborted": False, "abort_op": None, "errnos": [122],
                  "ops": ["fsync", "truncate"]}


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


def test_write_side_names_flags_and_list_cap_are_bounded_on_their_own():
    # 쓰는 쪽 판정은 읽는 쪽 재검증(_normalized)과 **따로** 선다 -- 한쪽만 시험하면 다른 쪽을 빼도 초록이다(리뷰 지적). 문자열이라도
    # 모르는 abort.op·32자를 넘는 연산 이름은 unknown 이다: 항목마다 근거가 작게 남고(긴 글자가 failure_evidence 에 실리지 않는다)
    # 같은 실패가 글자 하나 차이로 GROUP BY 묶음을 흩뜨리지 않는다.
    ev = EV(json.dumps(_v2(abort={"op": "x" * 5000, "errnos": [5]},
                           failure_samples=[{"op": "a" * 33, "errno": 5}])), "dsync")
    assert ev["abort_op"] == "unknown" and ev["ops"] == ["unknown"]
    assert len(batch_reasons.evidence_json(ev)) < 200
    assert EV(json.dumps(_v2(failure_samples=[{"op": "a" * 32}])), "dsync")["ops"] == ["a" * 32]   # 32자까지는 이름
    # aborted 는 True 일 때만 중단이다(abort 키가 없으면 「yes」 같은 참 값은 중단 흔적이 아니다)
    assert EV(json.dumps(_v2(aborted="yes")), "dsync")["aborted"] is False
    # 목록이 정확히 상한이면 넘친 것이 아니다 -- *_more 를 남기면 그 잡이 OTHER 에 거짓으로 세진다
    cap = batch_reasons.EVIDENCE_LIST_CAP
    names = [f"op{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(cap)]
    ev = EV(json.dumps(_v2(abort={"op": "read", "errnos": list(range(1, cap + 1))},
                           failure_samples=[{"op": n} for n in names])), "dsync")
    assert len(ev["errnos"]) == len(ev["ops"]) == cap
    assert "errnos_more" not in ev and "ops_more" not in ev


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
    # 키 순서도 정규형이다 -- 사전 삽입 순서에 기대면 키를 더한 이미지와 옛 이미지가 같은 근거를 다른 글자로 써 롤링 배포 중
    # GROUP BY 묶음이 갈라진다.
    assert batch_reasons.evidence_json({"b": 1, "a": 2}) == batch_reasons.evidence_json({"a": 2, "b": 1}) == '{"a":2,"b":1}'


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


def test_stored_abort_op_and_ops_more_are_re_validated_on_their_own():
    # 읽는 쪽 재검증도 쓰는 쪽과 따로 선다(위 쓰기 시험의 짝): 변조된 abort_op(경로 같은 글자)는 unknown 키로만 세서 응답에 글자가
    # 새지 않고, 저장된 ops_more 는 True 일 때만 그 잡을 OTHER 에 센다(errnos_more 와 같은 규칙 -- 「yes」는 참이 아니다).
    base = {"v": 1, "tool": "dsync", "read": True, "aborted": False, "abort_op": None, "errnos": [], "ops": ["read"]}
    rows = [{"failure_evidence": json.dumps({**base, "aborted": True, "abort_op": "/etc/passwd"}), "n": 1},
            {"failure_evidence": json.dumps({**base, "ops_more": True}), "n": 2},
            {"failure_evidence": json.dumps({**base, "ops_more": "yes"}), "n": 1}]
    d = batch_reasons.failed_detail(evidence_rows=rows)
    assert d["abort_ops"] == {"unknown": 1} and "passwd" not in json.dumps(d)
    assert d["ops"] == {"read": 4, "other": 2}


def test_no_job_marker_is_outside_the_denominator():
    rows = [{"failure_evidence": batch_reasons.evidence_json(batch_reasons.NO_JOB_EVIDENCE), "n": 4}]
    d = batch_reasons.failed_detail(evidence_rows=rows)
    assert (d["jobs_total"], d["jobs_scanned"], d["jobs_read"], d["tools"]) == (0, 0, 0, {})


def test_failed_detail_tail_arguments_are_keyword_only():
    # 호출은 failed_detail(rows, legacy_total=…, evidence_rows=[…]) 하나다 -- 위치 인자로 넘기면 legacy 행 수와 근거 행이 자리를
    # 바꿔도 조용히 받아들여진다(② 판의 jobs_total 위치 호출이 남아 있으면 TypeError 로 드러나게).
    params = inspect.signature(batch_reasons.failed_detail).parameters
    assert [p.kind for p in params.values()] == [inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                                 inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.KEYWORD_ONLY]
    with pytest.raises(TypeError):
        batch_reasons.failed_detail([], 3)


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


def _legacy(i, *, tool="dsync", errno=None):
    samples = [] if errno is None else [{"op": "write", "errno": errno}]
    return {"seq": i, "tool": tool, "result_summary": json.dumps(_v2(failure_samples=samples))}


def test_fold_at_exactly_the_cap_keeps_every_key(monkeypatch):
    # 키가 정확히 DETAIL_KEY_CAP 개면 접지 않는다 -- 넘칠 때만 OTHER(접으면 실제 errno 하나가 「기타」로 숨는다)
    monkeypatch.setattr(batch_reasons, "DETAIL_KEY_CAP", 3)
    rows = [_legacy(i, errno=e) for i, e in enumerate((1, 2, 3))]
    assert batch_reasons.failed_detail(rows, legacy_total=3)["errnos"] == {"1": 1, "2": 1, "3": 1}


def test_fold_of_one_key_per_job_merges_into_a_literal_other(monkeypatch):
    # 잡 하나가 키 하나인 사전(tools·abort_ops)을 접을 때 글자 그대로 「other」(도구 이름 패턴이 허용한다)가 상위에 있으면 접힌 수를
    # 그 칸에 **더한다** -- 덮어쓰면 그 도구로 돈 잡 5개가 사라져 tools 의 합이 jobs_scanned 와 맞지 않는다.
    monkeypatch.setattr(batch_reasons, "DETAIL_KEY_CAP", 3)
    rows = [_legacy(i, tool=t) for i, t in enumerate(["other"] * 5 + ["a"] * 4 + ["b", "c"])]
    d = batch_reasons.failed_detail(rows, legacy_total=len(rows))
    assert d["tools"] == {"other": 7, "a": 4} and sum(d["tools"].values()) == d["jobs_scanned"] == 11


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
    assert all("failure_evidence" not in it for it in repos.batches.list_items_detail(bid, seqs=[0]))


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


def test_cancel_sweep_direct_cancelled_write_stores_null(db):
    # Failed 진입이 record_item_terminal 하나뿐이라고 가정하지 않는다: 취소 그물의 「요청 행 없음」 갈래(batch_cancel.sweep_cancelled)는
    # finish_item_if_materialized(..., "Cancelled") 를 직접 부른다 -- Failed 가 아니므로 근거는 NULL(찌꺼기도 지운다).
    repos = Repositories(db)
    bid = _batch(repos)
    _child(repos, bid, 0, summary=W28)
    db.execute("UPDATE batch_items SET failure_evidence = 'stale' WHERE batch_id = :b", {"b": bid})
    assert repos.batches.finish_item_if_materialized(bid, 0, "Cancelled", reason_code="cancelled_by_batch")
    assert _evidence(repos, bid, 0) is None


@pytest.mark.parametrize("bound", [True, False], ids=["request_changed", "null_request_bound"])
def test_failed_cas_loses_when_the_item_was_rebound_between_evidence_read_and_update(db, monkeypatch, bound):
    # request_id 가드(dms-k8s 리뷰 지적 bl1209-batch-nit-1): 근거를 읽은 뒤 UPDATE 전에 항목이 다른 자식에 묶이면(Materialized(r1) →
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
    bid = _batch(repos, 3)
    db.execute("UPDATE batch_items SET failure_evidence = 'stale' WHERE batch_id = :b", {"b": bid})
    payload = repos.batches.get_item(bid, 0)["payload"]
    assert repos.batches.reject_queued_item(bid, 0, reason_code="x", expected_payload=payload)
    assert repos.batches.begin_cancel(bid, from_states=("Running",))
    assert _evidence(repos, bid, 0) is None and _evidence(repos, bid, 1) is None
    # 그물의 재차단(Cancelling 에 경합으로 끼어든 Queued)도 NULL 로 쓴다
    db.execute("UPDATE batch_items SET status = 'Queued', failure_evidence = 'stale' WHERE batch_id = :b AND seq = 2",
               {"b": bid})
    assert repos.batches.bar_queued_if_cancelling(bid) == 1
    assert _evidence(repos, bid, 2) is None


def _sql_strings(fn) -> list:
    """함수 소스의 문자열 상수. f-string 은 상수 조각을 이어 붙인 한 글자로만 낸다 -- 조각(JoinedStr 의 Constant 자식)을 따로 또
    내면 같은 쓰기가 두 번 세진다(dms-k8s 판은 그래서 ssc 의 쓰기 7곳을 9로 셌다)."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    pieces = {id(v) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for v in node.values}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in pieces:
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            out.append("".join(v.value for v in node.values if isinstance(v, ast.Constant)))
    return out


# 항목 상태를 문장으로 쓰는 BatchesRepository 함수(2026-12-09 ssc 기준) -- 아래 그물의 자기 검증 집합.
_STATUS_WRITERS = frozenset({"begin_cancel", "bar_queued_if_cancelling", "reject_queued_item", "update_item_payload",
                             "finish_item_if_materialized", "_rescan_locked", "reset_items_to_queued"})


def test_every_item_status_update_also_writes_the_evidence():
    # 그물: 항목 상태를 쓰는 UPDATE 는 실패 근거도 쓴다(Failed = 근거, 그 밖 = NULL) -- Queued 로 되돌리는 새 길이 근거를 지우지
    # 않으면 재실행한 항목에 옛 근거가 남는다. 예외는 Queued → Materialized(claim -- 근거 NULL 인 Queued 에서만 온다).
    writers = set()
    for name, fn in inspect.getmembers(batches_module.BatchesRepository, inspect.isfunction):
        for sql in _sql_strings(fn):
            if "UPDATE batch_items SET" not in sql:
                continue
            set_clause = sql.split("WHERE")[0]
            if "status" not in set_clause or "status = 'Materialized'" in set_clause:
                continue
            writers.add(name)
            assert "failure_evidence" in set_clause, (name, sql)
    # 자기 검증 -- 문장 수가 아니라 쓰는 함수 **이름**으로 본다(수만 세면 f-string 이중 계수 같은 부풀림이 사라진 길을 가린다).
    # 아는 쓰기가 추출에서 빠지면(동적 SQL·클래스 밖 도우미로 옮김) 그 길은 그물 밖이다 -- 빨간불로 드러내고, 옮긴 길이 근거 칸을
    # 함께 쓰는지 따로 고정한 뒤 이 집합을 고친다. 새 쓰기는 위 루프가 이미 검사한다(집합에 없어도 근거 칸이 없으면 빨간불).
    assert _STATUS_WRITERS <= writers, sorted(_STATUS_WRITERS - writers)
    # 동적 쓰기(_touch_item)는 상태를 쓰는 두 호출자가 근거 칸을 함께 넘긴다
    for fn in (batches_module.BatchesRepository.set_item_status, batches_module.BatchesRepository.reset_item_to_queued):
        assert "failure_evidence=" in inspect.getsource(fn), fn.__name__


# --- ssc 고유 경로: 스케줄 회차 · 미리보기 생략 배치 자식 ------------------------------------------------------------------

class _Ops:
    """스케줄 회차·미리보기 생략 판정이 읽는 설정(tests/test_batch_scheduler_tick.py·test_batch_skip_preview.py 와 같은 모양)."""
    allow_privileged_requesters = True
    privileged_requesters = frozenset({"ops"})
    preview_ttl_seconds = 900


def _seed_ops(repos):
    repos.accounts.create("ops", "p", "admin", actor="t")
    for name in ("s1", "s2"):
        repos.storages.create(storage_name=name, mount_path=f"/mnt/{name}", managed_root=f"/mnt/{name}/managed",
                              backend_type="cephfs", actor="t")


def test_schedule_fire_clears_the_evidence_of_a_failed_item(db):
    # 스케줄 회차(BatchSchedulesRepository.fire)는 사람의 :rescan 과 같은 _rescan_locked 를 지난다 -- 그 몸통이 근거를 지우므로
    # 회차가 Queued 로 되돌린 Failed 항목에 앞 회차의 근거가 남지 않는다(다음 종단이 새로 쓴다).
    from dms.batch_scheduler import BatchScheduler, storage_binding_digest
    repos = Repositories(db)
    _seed_ops(repos)
    bid = repos.batches.create(operation="scan", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               items=[{"storage": "s1", "target": "a"}], note=None, status="Running",
                               auth_method="session")
    _failed_item(repos, bid, 0)
    repos.batches.set_status(bid, "Completed")
    sid = repos.batch_schedules.create(
        batch_id=bid, kind="daily", spec={"hour": 2, "minute": 0}, enabled=True, next_run_at="2026-11-16T17:00:00Z",
        actor="ops", arm=lambda b, i: (None, storage_binding_digest(repos, i)))
    assert BatchScheduler(repos, settings=_Ops, now="2026-11-16T17:00:05Z").run_once() == [(sid, "fired")]
    item = repos.db.query_one("SELECT status, request_id, reason_code, failure_evidence FROM batch_items "
                              "WHERE batch_id = :b AND seq = 0", {"b": bid})
    assert dict(item) == {"status": "Queued", "request_id": None, "reason_code": None, "failure_evidence": None}


def test_skip_preview_child_that_fails_in_execution_still_leaves_evidence(db):
    # 미리보기 생략 배치의 자식은 확인 도장 없이 원자 승인(data_jobs.skip_preview_grant)으로 실행에 든다 -- 근거 쓰기는 확인
    # 도장·미리보기 사본에 기대지 않고 Failed 로 끝나는 CAS(record_item_terminal → finish_item_if_materialized)에서만 남는다.
    from dms.batch_scheduler import storage_binding
    repos = Repositories(db)
    _seed_ops(repos)
    item = {"source_storage": "s1", "source": "a", "destination_storage": "s2", "destination": "b"}
    bid = repos.batches.create(operation="sync", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               items=[item], note=None, status="Running", auth_method="session", auto_confirm_by="ops",
                               skip_preview_by="ops", skip_preview_binding=storage_binding(repos, [{"payload": item}]))
    rid = repos.requests.create(operation="sync", requester_id="ops", actor="ops", resource_key=f"k-{bid}-0",
                                payload=item, priority="mid", batch_id=bid, auth_method="session")
    assert repos.batches.set_item_materialized(bid, 0, rid)
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    plan = repos.data_jobs.create_plan(rid, actor="planner")
    jid = repos.data_jobs.create_job(rid, plan, operation="sync", priority="mid", source_storage="s1",
                                     destination_storage="s2", source="a", destination="b", options={}, tool="dsync",
                                     worker_pool={}, precondition={}, actor="planner")
    repos.data_jobs.set_job_state(jid, DataJobState.PREFLIGHT, actor="stepper")
    assert repos.data_jobs.enter_execution_skipping_preview(jid, request_id=rid, batch_id=bid, operation="sync",
                                                            by="ops", env_listed=True) is True
    job = repos.data_jobs.get_job(jid)
    assert job["skip_preview_grant"] is not None and job["preview_summary"] is None
    repos.db.execute("UPDATE data_jobs SET result_summary = :s WHERE job_id = :j", {"s": json.dumps(W28), "j": jid})
    repos.data_jobs.set_job_state(jid, DataJobState.FAILED, actor="stepper")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="t")
    repos.requests.finalize_from_job(rid, DataJobState.FAILED, reason_code="destination_full", actor="stepper")
    BatchOrchestrator(repos, settings=_Ops()).run_once()
    got = repos.batches.get_item(bid, 0)
    assert (got["status"], got["reason_code"]) == ("Failed", "destination_full")
    assert _evidence(repos, bid, 0) == batch_reasons.evidence_json(EV(json.dumps(W28), "dsync"))
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_read"], d["legacy_total"]) == (1, 1, 0) and d["errnos"] == {"28": 1}


@pytest.mark.parametrize("via", ["rerun", "rerun_failed"])
def test_skip_preview_batch_requeue_with_the_audit_actor_clears_the_evidence(db, via):
    # 미리보기 생략 배치의 재실행은 라우트가 queued_audit_actor 를 넘겨 같은 트랜잭션에 대기열 감사 행을 남긴다(ssc 고유 갈래) --
    # 그 갈래가 있어도 항목을 Queued 로 되돌리는 문장은 같아서 근거가 지워진다(선택 재실행·실패분 재실행 둘 다).
    from dms.batch_scheduler import storage_binding
    repos = Repositories(db)
    _seed_ops(repos)
    items = [{"source_storage": "s1", "source": s, "destination_storage": "s2", "destination": d}
             for s, d in (("a", "b"), ("c", "d"))]
    bid = repos.batches.create(operation="sync", requester_id="ops", actor="ops", max_concurrency=1, options={},
                               items=items, note=None, status="Running", auth_method="session", auto_confirm_by="ops",
                               skip_preview_by="ops",
                               skip_preview_binding=storage_binding(repos, [{"payload": i} for i in items]))
    for seq in range(2):
        _failed_item(repos, bid, seq)
    repos.batches.set_status(bid, "Completed")
    if via == "rerun":
        assert repos.batches.reset_items_to_queued(bid, [0, 1], queued_audit_actor="ops") == [0, 1]
    else:
        assert repos.batches.reset_failed_items(bid, queued_audit_actor="ops") == 2
    assert [_evidence(repos, bid, s) for s in range(2)] == [None, None]
    audit = repos.db.query("SELECT actor, after_state FROM audit_log WHERE operation = 'skip_preview_items_queued' "
                           "AND target_key = :b", {"b": bid})
    assert [(a["actor"], json.loads(a["after_state"])["via"], json.loads(a["after_state"])["count"]) for a in audit] \
        == [("ops", via, 2)]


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
    # 근거가 NULL 인 행이 있어도 「Failed 이고 요청이 있는」 것만 옛 항목이다: 성공 자식(요청 있음·근거 NULL)이나 요청 없는 옛
    # Failed 항목(materialize_failed 따위)이 있다고 폴링마다 data_jobs 를 읽지 않는다 -- ③ 질의를 Failed 로 좁히고, legacy 두 문은
    # NULL 묶음의 COUNT(request_id) 가 0 이면 돌지 않는다(둘 중 하나만 빠져도 결과는 같고 비용만 새서 결과 시험으로는 안 보인다).
    repos = Repositories(db)
    bid = _batch(repos, 6)
    for seq in range(3):
        _failed_item(repos, bid, seq)
    rid = _child(repos, bid, 3, summary=W28)
    assert record_item_terminal(repos, bid, 3, rid, RequestState.SUCCEEDED.value)
    repos.batches.set_item_status(bid, 4, "Failed", reason_code="materialize_failed")
    db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b AND seq = 4", {"b": bid})  # 기능 전 모양
    spy = _Spy(db, monkeypatch)
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["jobs_scanned"], d["legacy_total"], d["capped"]) == (3, 3, 0, False)
    # 같은 근거 셋은 GROUP BY 한 행(n=3)으로 온다 -- 중단·중단 연산도 그 행의 잡 수로 센다(gpu1 의 ENOSPC 중단 163 이 1 이 되지 않게)
    assert (d["jobs_read"], d["aborted"], d["abort_ops"]) == (3, 3, {"write": 3})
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
    # ⑤ 는 data_jobs 를 조인하지 않는다(2026-12-09 ssc PG16 EXPLAIN): `JOIN data_jobs d ON d.job_id = (스칼라 서브쿼리)` 는 PG 가 Hash
    # Join 으로 풀어 data_jobs 를 통째로 훑고 해시를 임시 파일로 흘렸다(잡 31만 행 157 ms·~80 MB/폴링) -- 결과는 같아 결과 시험으로는
    # 안 보인다. 스칼라 서브쿼리(최신 잡 id → PK 탐침)만이면 늘 상한 × 탐침이다.
    flat = [" ".join(s.upper().split()) for s in spy.sql if "data_jobs" in s]
    assert flat and not any("JOIN DATA_JOBS" in s for s in flat), flat


def test_legacy_rows_read_the_newest_job_by_scalar_subqueries_never_a_join(db, monkeypatch):
    # ⑤ 모양 고정(2026-12-10 dms-k8s 579f0d55 의 시험 이식, reason_overview docstring): 잘린 옛 항목의 최신 잡 id 는 LIMIT 서브쿼리
    # x 의 목록 칸, summary·tool 은 그 id 의 PK 스칼라 탐침 둘이다. `JOIN data_jobs … ON d.job_id = (스칼라 서브쿼리)` 로 되돌리면 PG 가
    # Hash Join 을 골라 data_jobs 전체를 넓은 result_summary 째 해시하고 temp 로 흘린다(ssc PG16 잡 31만 행 157ms·~80MB; generic
    # plan 에서도). ④ 분모는 EXISTS 그대로다(스칼라 판정은 옛 항목마다 탐침이라 PG 16·17 실측에서 늘 더 느렸다).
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
    # 요청은 있는데 잡이 없는 옛 항목(드물다)을 **최신** 자리에(2026-12-10 dms-k8s 579f0d55 의 시험 이식 -- 위
    # test_legacy_item_with_a_request_but_no_job_is_outside_the_denominator 는 잡 없는 항목을 오래된 seq 0 에 두고 분모만 본다):
    # ④ 분모(EXISTS)에도 ⑤ 행(jid NULL -- 빠진다)에도 없다. 그 항목이 상한 안 최신 자리를 차지하면 그만큼 덜 읽고, capped 가
    # 「분모 > 읽은 수」로 그대로 말한다(지어낸 「모름」 행이 없다) -- reason_overview ⑤ docstring 「잘린 범위에 있으면 그만큼 덜 읽는다」.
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


def test_legacy_item_with_a_request_but_no_job_is_outside_the_denominator(db):
    # ④ 분모는 「근거 NULL 이고 자식 **잡**이 있는」 Failed 항목이다(요청만 있는 것이 아니다 -- 계획 전에 실패한 자식): 요청만 보고
    # 세면 ⑤ 가 잇지 못하는 그 항목만큼 legacy_scanned 보다 커져, 아무것도 건너뛰지 않았는데 capped(「옛 항목 일부만 읽음」)가 선다.
    repos = Repositories(db)
    bid = _batch(repos, 2)
    rid = _child(repos, bid, 0, job=False)
    assert record_item_terminal(repos, bid, 0, rid, RequestState.FAILED.value, reason_code="x")
    _failed_item(repos, bid, 1)
    db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b", {"b": bid})
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["jobs_total"], d["legacy_total"], d["legacy_scanned"], d["capped"]) == (1, 1, 1, False)
    assert d["errnos"] == {"28": 1}


@pytest.mark.parametrize("path", ["evidence", "legacy"])
def test_same_second_jobs_resolve_to_the_job_list_items_detail_shows(db, path):
    # created_at 은 초 단위(utc_now_iso)라 한 요청의 두 잡이 같은 초에 만들어지면 동률이다 -- 「최신 잡 하나」는 근거 쓰기
    # (_failure_evidence_text)·legacy 행(⑤)·list_items_detail 모두 job_id DESC 로 끊는다. 동률에서 큰 job_id 쪽에 W28(nsync)을
    # 싣는다(어느 uuid 가 나와도 결정적) -- 끊는 방향을 뒤집으면 화면의 job_tool 과 다른 잡(R5·dsync)을 센다.
    repos = Repositories(db)
    bid = _batch(repos)
    rid = _child(repos, bid, 0, summary=R5)
    _job(repos, rid, 0, summary=R5)
    db.execute("UPDATE data_jobs SET created_at = '2026-12-09T00:00:00Z' WHERE request_id = :r", {"r": rid})
    hi, lo = [r["job_id"] for r in db.query("SELECT job_id FROM data_jobs WHERE request_id = :r ORDER BY job_id DESC",
                                           {"r": rid})]
    db.execute("UPDATE data_jobs SET tool = 'nsync', result_summary = :s WHERE job_id = :j", {"s": json.dumps(W28), "j": hi})
    db.execute("UPDATE data_jobs SET tool = 'dsync', result_summary = :s WHERE job_id = :j", {"s": json.dumps(R5), "j": lo})
    assert record_item_terminal(repos, bid, 0, rid, RequestState.FAILED.value, reason_code="x")
    assert repos.batches.list_items_detail(bid)[0]["job_tool"] == "nsync"
    if path == "evidence":
        assert _evidence(repos, bid, 0) == batch_reasons.evidence_json(EV(json.dumps(W28), "nsync"))
    else:
        db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b", {"b": bid})
    d = repos.batches.reason_overview(bid)["failed_detail"]
    assert (d["tools"], d["errnos"], d["legacy_total"]) == ({"nsync": 1}, {"28": 1}, int(path == "legacy"))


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


# --- 두 방언: 새 SQL 이 PostgreSQL 에서도 같은 답을 내는가 ------------------------------------------------------------------

@pytest.fixture(params=["sqlite", "postgresql"])
def both_db(request, tmp_path):
    """sqlite 와 일회용 PostgreSQL(DMS_TEST_PG_URL -- tests/test_api_request_search.py 와 같은 스키마 격리) 두 방언. 이 파일의 다른
    시험은 sqlite 만 돈다 -- 새 SQL(창 함수 ROW_NUMBER 의 바인드 상한 · 널 가능 TEXT 의 GROUP BY·COUNT(request_id) · 스칼라 서브쿼리를
    조인 키로 쓰는 legacy 행 · 파생 테이블의 LIMIT :cap · reason 거르기 · request_id 가드 CAS 와 NULL 바인드)를 PG 에서 실제로 돌리는
    곳은 여기뿐이다. URL 이 없으면 그 매개변수만 건너뛴다."""
    if request.param == "sqlite":
        database = Database.connect(f"sqlite:///{tmp_path}/both.db")
        migrate(database)
        yield database
        return
    url = os.environ.get("DMS_TEST_PG_URL")
    if not url:
        pytest.skip("DMS_TEST_PG_URL 없음(일회용 PostgreSQL 에서만 돈다)")
    import psycopg
    schema = "dms_breason_" + uuid.uuid4().hex[:12]
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
    database = Database.connect(f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}")
    try:
        migrate(database)
        yield database
    finally:
        database._conn.close()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def test_reason_overview_and_reason_filter_sql_answer_the_same_on_both_dialects(both_db):
    # 근거 둘(같은 글자 -- GROUP BY 한 행) + 옛 항목 둘(하나는 잡 있음, 하나는 요청만 -- ④ EXISTS·⑤ 조인 밖) + 사유 없는 거부 +
    # 취소 + 대기. 기대값을 글자로 적는다 -- 두 매개변수가 같은 dict 에 닿아야 한다.
    repos = Repositories(both_db)
    bid = _batch(repos, 7)
    _failed_item(repos, bid, 0)
    _failed_item(repos, bid, 1)
    _failed_item(repos, bid, 2, summary=R5)
    rid = _child(repos, bid, 3, job=False)
    assert record_item_terminal(repos, bid, 3, rid, RequestState.FAILED.value, reason_code="x")
    both_db.execute("UPDATE batch_items SET failure_evidence = NULL WHERE batch_id = :b AND seq IN (2, 3)", {"b": bid})
    _child(repos, bid, 4, job=False)
    assert repos.batches.finish_item_if_materialized(bid, 4, "Rejected")
    _child(repos, bid, 5, job=False)
    assert repos.batches.finish_item_if_materialized(bid, 5, "Cancelled", reason_code="cancelled_by_batch")
    out = repos.batches.reason_overview(bid)
    assert out["item_total"] == 7
    assert {k: v for k, v in out["status_counts"].items() if v != 0} == {"Failed": 4, "Rejected": 1, "Cancelled": 1,
                                                                         "Queued": 1}
    assert out["groups"] == [
        {"status": "Failed", "reason_code": "x", "count": 4, "seqs": [0, 1, 2, 3]},
        {"status": "Rejected", "reason_code": None, "count": 1, "seqs": [4]},
        {"status": "Cancelled", "reason_code": "cancelled_by_batch", "count": 1, "seqs": [5]}]
    assert out["groups_omitted"] == {}
    assert out["failed_detail"] == {
        "jobs_total": 3, "jobs_scanned": 3, "jobs_read": 3, "aborted": 2, "abort_ops": {"write": 2},
        "errnos": {"28": 2, "5": 1}, "ops": {"write": 2, "read": 1}, "tools": {"dsync": 3},
        "legacy_total": 1, "legacy_scanned": 1, "capped": False, "cap": batch_reasons.FAILED_DETAIL_CAP}
    page = repos.batches.item_seq_page
    assert page(bid, status=None, reason="-", offset=0, limit=50) == (2, [4, 6])          # 「-」 = reason_code IS NULL
    assert page(bid, status="Rejected", reason="-", offset=0, limit=50) == (1, [4])
    assert page(bid, status=None, reason="x", offset=1, limit=2) == (4, [1, 2])
    assert page(bid, status=None, reason="nope", offset=0, limit=50) == (0, [])


def test_failed_cas_sql_answers_the_same_on_both_dialects(both_db, monkeypatch):
    repos = Repositories(both_db)
    bid = _batch(repos, 4)
    _child(repos, bid, 0, summary=W28)
    assert repos.batches.finish_item_if_materialized(bid, 0, "Failed", reason_code="x") is True
    assert repos.batches.finish_item_if_materialized(bid, 0, "Failed", reason_code="x") is False   # 두 번째는 CAS 에 진다
    assert _evidence(repos, bid, 0) == batch_reasons.evidence_json(EV(json.dumps(W28), "dsync"))
    rid = repos.requests.create(operation="scan", requester_id="admin", actor="admin", resource_key=f"k-{bid}-2",
                                payload={}, priority="mid", batch_id=bid)                  # 요청 NULL 인 비정상 행
    assert repos.batches.set_item_materialized(bid, 2, rid)
    both_db.execute("UPDATE batch_items SET request_id = NULL WHERE batch_id = :b AND seq = 2", {"b": bid})
    assert repos.batches.finish_item_if_materialized(bid, 2, "Failed", reason_code="x") is True
    assert _evidence(repos, bid, 2) == batch_reasons.evidence_json(batch_reasons.NO_JOB_EVIDENCE)
    _child(repos, bid, 3, summary=W28)                                                      # Failed 밖 = NULL 바인드
    both_db.execute("UPDATE batch_items SET failure_evidence = 'stale' WHERE batch_id = :b AND seq = 3", {"b": bid})
    assert repos.batches.finish_item_if_materialized(bid, 3, "Cancelled", reason_code="cancelled_by_batch") is True
    assert _evidence(repos, bid, 3) is None
    # 근거를 읽은 뒤 UPDATE 전에 다른 자식에 묶이면 request_id = :rid 가드가 진다
    _child(repos, bid, 1, summary=W28)
    r2 = repos.requests.create(operation="scan", requester_id="admin", actor="admin", resource_key=f"k-{bid}-1b",
                               payload={}, priority="mid", batch_id=bid)
    real = batches_module.BatchesRepository._failure_evidence_text

    def rebinding(self, request_id):
        text = real(self, request_id)
        self._db.execute("UPDATE batch_items SET request_id = :r WHERE batch_id = :b AND seq = 1", {"r": r2, "b": bid})
        return text

    monkeypatch.setattr(batches_module.BatchesRepository, "_failure_evidence_text", rebinding)
    assert repos.batches.finish_item_if_materialized(bid, 1, "Failed", reason_code="x") is False
    item = both_db.query_one("SELECT status, request_id, failure_evidence FROM batch_items WHERE batch_id = :b AND seq = 1",
                             {"b": bid})
    assert dict(item) == {"status": "Materialized", "request_id": r2, "failure_evidence": None}
