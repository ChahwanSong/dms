"""정책 배치 지정 상한의 서버·프런트 공용 계약(2026-12-15, placement 모듈 docstring).

실효 배치 지정 상한 = placement.batch_limit(기본값, override, 위생 상한) 이고 프런트 lib/fanoutLimits.batchLimit 이 미러다
(정책 화면·배치 생성 경고가 「정책 상한 N 까지만 적용됩니다」를 계산한다). 두 쪽이 갈라지면 화면이 계획과 다른 수를 말한다 --
이번 사고(지정 32 가 8 로 잘린 것이 화면 어디에도 없었다)의 같은 꼴이다. 그래서 사례를 한 파일(frontend/src/lib/
fanoutLimitCases.json)에 두고 이 시험과 fanoutLimits.test.ts 가 함께 읽는다(progressContract.json 선례). 한쪽만 고치면 빨간불.
expect "invalid" = 서버는 PlacementError("invalid_policy")(변조된 정책 행 -- fail-closed 거부), 프런트는 null(모름).

kind 어휘(2026-12-15 dms-ssc 이식 검토): worker_pool.fanout_limits 의 kind 는 포탈 jobTool 이 정책 단계 줄을 그리는 열쇠다 --
서버에서만 이름을 바꾸면(planner·pytest 까지 고쳐도) vitest 는 초록인 채 포탈이 「프로세스: 지정 → …」 줄을 조용히 생략했다. 그래서
같은 파일의 "kinds"(면별 목록)를 두 쪽이 읽는다: 여기서는 resolve_fanout 을 갈래마다 돌려 **실제로 내는** kind 집합이 면마다 목록과
정확히 같은지(목록의 kind 는 모두 나오고, 목록 밖은 안 나온다), 포탈은 목록의 kind 마다 단계 줄을 그리는지(jobTool.test.ts).

Site 쌍 한도(2026-12-22): worker_pool.fanout_limits.site_pair 의 키도 같은 이유로 "site_pair.keys" 를 두 쪽이 읽는다 -- 포탈은 그 키로
「Site 쌍 한도」 단계를 그린다. 쌍 한도는 정책 단계의 kind 어휘를 늘리지 않는다(위 갈래 돌리기에 쌍 한도를 함께 태운다).
"""
import itertools
import json
import types
from pathlib import Path

import pytest

from dms.execution_manifests import MAX_PROCESSES_PER_WORKER
from dms.placement import INT4_MAX, PlacementError, batch_limit, resolve_fanout
from dms.planner import Planner

CASES_FILE = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "fanoutLimitCases.json"
SHARED = json.loads(CASES_FILE.read_text())
CASES = SHARED["cases"]
KINDS = SHARED["kinds"]
SIDES = ("procs_per_node", "nodes")
SITE_PAIR_KEYS = SHARED["site_pair"]["keys"]


def test_cases_file_is_nonempty_and_covers_both_outcomes():
    # 추출 자기 검증 -- 파일이 비거나 한 갈래만 남으면 아래 매개변수 시험이 공허해진다.
    assert len(CASES) >= 10
    assert any(c["expect"] == "invalid" for c in CASES)
    assert any(isinstance(c["expect"], int) for c in CASES)
    # 위생 상한은 서버 상수와 같은 값만 쓴다(사례 파일이 다른 hi 를 지어내면 계약이 서버 규칙을 말하지 않는다)
    assert {c["hi"] for c in CASES} <= {INT4_MAX, MAX_PROCESSES_PER_WORKER}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_batch_limit_matches_the_shared_cases(case):
    if case["expect"] == "invalid":
        with pytest.raises(PlacementError) as e:
            batch_limit(case["default"], case["override"], case["hi"])
        assert e.value.reason_code == "invalid_policy"
    else:
        assert batch_limit(case["default"], case["override"], case["hi"]) == case["expect"]


# ---- kind 어휘(모듈 docstring) ----

def _site_pair(max_nodes, procs_per_node):
    """저장소 행 모양(repositories.nsync_site_limits -- 시각·작성자 칸 포함)."""
    return {"source_site": "본사", "destination_site": "DC2", "max_nodes": max_nodes, "procs_per_node": procs_per_node,
            "created_at": "t", "created_by": "ops", "updated_at": "t", "updated_by": "ops"}


def _drive_resolve_fanout():
    """resolve_fanout 의 정책 단계 갈래를 두루 돈다 -> {면: 실제로 나온 kind 집합}. 갈래: 지정 없음 · 지정(단건 · 배치 자식) ·
    한도 안/밖, 노드 CPU 상한 아는/모름/섞임(기본값 위 지정의 접기), primary · nsync, 배치 지정 상한이 있는/없는(옛 행) 정책,
    Site 쌍 한도 없음 · 기본값 아래 · 기본값 위(2026-12-22)."""
    seen = {side: set() for side in SIDES}
    base = {"tool": "dsync", "max_nodes": 2, "procs_per_node": 8, "queue": "dms-data", "max_priority": "high",
            "enabled": 1}
    policies = (base, {**base, "override_max_nodes": 4, "override_max_procs_per_node": 32})
    topologies = ({"primary": ["n1", "n2", "n3"]}, {"source": ["n1", "n2"], "destination": ["n3", "n4"]})
    caps_sets = ({}, {n: 63 for n in ("n1", "n2", "n3", "n4")}, {"n1": 63, "n2": None, "n3": 4, "n4": None})
    pairs = (None, _site_pair(1, 2), _site_pair(3, 12))
    for policy, cand, caps, batch, nodes, procs, pair in itertools.product(
            policies, topologies, caps_sets, (False, True), (None, 1, 5), (None, 4, 8, 32), pairs):
        out = resolve_fanout(policy, cand, priority="mid", requested_node_count=nodes, requested_procs_per_node=procs,
                             node_cpu_caps=caps, allow_batch_limit=batch, site_pair=pair)
        for side in SIDES:
            seen[side].add(out["fanout_limits"][side]["kind"])
    return seen


@pytest.fixture(scope="module")
def emitted():
    return _drive_resolve_fanout()


def test_kinds_block_is_well_formed():
    # 추출 자기 검증 -- 면 이름이 틀리거나 목록이 비면 아래 대조가 공허해진다.
    assert set(KINDS) - {"_comment"} == set(SIDES)
    for side in SIDES:
        assert KINDS[side] and all(isinstance(k, str) and k for k in KINDS[side])
        assert len(set(KINDS[side])) == len(KINDS[side])


@pytest.mark.parametrize("side", SIDES)
def test_resolve_fanout_emits_exactly_the_shared_kinds(emitted, side):
    # 목록 밖 kind 를 내면 포탈이 그 단계를 조용히 생략하고, 목록의 kind 가 안 나오면 목록(과 포탈의 그 갈래)이 죽은 어휘다.
    assert emitted[side] == set(KINDS[side])


def _planner_policy_message(side, kind):
    """planner._record_policy_clamp_event 의 문구 -- side 칸 하나만 정책이 줄인 계획(지정 32 > 한도 8, 후보 16대)."""
    events = []
    stub = types.SimpleNamespace(_repos=types.SimpleNamespace(
        observability=types.SimpleNamespace(record_event=lambda **kw: events.append(kw))))
    cut = {"asked": 32, "limit": 8, "kind": kind}
    idle = {"asked": None, "limit": 8, "kind": "default"}
    limits = {"policy": "dsync", "procs_per_node": dict(cut if side == "procs_per_node" else idle),
              "nodes": {**(cut if side == "nodes" else idle), "per_side": False}}
    Planner._record_policy_clamp_event(stub, "r1", {"procs_per_node_requested": 8, "fanout_limits": limits},
                                       {"primary": [f"n{i}" for i in range(16)]})
    [event] = events
    return event["message"]


@pytest.mark.parametrize("side", SIDES)
def test_planner_policy_event_names_a_distinct_cause_for_every_shared_kind(side):
    # 서버 쪽의 같은 계약: 계획 뒤 이벤트 fanout_clamped_to_policy 의 원인 문구가 목록의 kind 마다 따로다. 새 kind 를 목록과
    # placement 에만 더하면 프로세스 칸은 KeyError(계획은 됐는데 이벤트가 없다), 노드 칸은 「정책 기본값」으로 뭉개진다.
    messages = {_planner_policy_message(side, kind) for kind in KINDS[side]}
    assert len(messages) == len(KINDS[side])


# ---- Site 쌍 한도의 모양(모듈 docstring, 2026-12-22) ----

NSYNC = {"tool": "nsync", "max_nodes": 8, "procs_per_node": 16, "queue": "dms-data", "max_priority": "high", "enabled": 1}
NSYNC_SIDES = {"source": [f"s{i}" for i in range(9)], "destination": ["d0"]}


@pytest.mark.parametrize("max_nodes, procs", [(2, 4), (2, None), (None, 4), (99, 99)])
def test_site_pair_carries_exactly_the_shared_keys(max_nodes, procs):
    assert len(SITE_PAIR_KEYS) == len(set(SITE_PAIR_KEYS)) == 4                # 추출 자기 검증
    out = resolve_fanout(NSYNC, NSYNC_SIDES, priority="mid", site_pair=_site_pair(max_nodes, procs))
    # 키 순서까지 볼 이유는 없다 -- 빠지거나(포탈이 단계를 생략) 더 실리면(작성자·시각이 잡 상세에 샌다) 빨간불.
    assert set(out["fanout_limits"]["site_pair"]) == set(SITE_PAIR_KEYS)
    assert out["fanout_limits"]["site_pair"] == {k: _site_pair(max_nodes, procs)[k] for k in SITE_PAIR_KEYS}


def test_site_pair_key_is_absent_without_a_row_or_on_a_single_side():
    assert "site_pair" not in resolve_fanout(NSYNC, NSYNC_SIDES, priority="mid")["fanout_limits"]
    assert "site_pair" not in resolve_fanout({**NSYNC, "tool": "dsync"}, {"primary": ["n1"]}, priority="mid",
                                             site_pair=_site_pair(1, 1))["fanout_limits"]


def _planner_site_pair_events(pair, candidates=NSYNC_SIDES):
    events = []
    stub = types.SimpleNamespace(_repos=types.SimpleNamespace(
        observability=types.SimpleNamespace(record_event=lambda **kw: events.append(kw))))
    Planner._record_site_pair_clamp_event(
        stub, "r1", resolve_fanout(NSYNC, candidates, priority="mid", site_pair=pair), candidates)
    return events


def test_planner_site_pair_event_message_and_shape():
    # 화면 타임라인이 그대로 보이는 문구다 -- 정책 이벤트(fanout_clamped_to_policy)와 같은 「A → B (원인)」 모양.
    [event] = _planner_site_pair_events(_site_pair(2, 4))
    assert (event["component"], event["severity"], event["event_type"], event["request_id"]) == (
        "planner", "info", "fanout_clamped_to_site_pair", "r1")
    assert event["message"] == "노드당 프로세스 16 → 4 · 노드 수(소스·목적지 각각) 8 → 2 (nsync Site 쌍 한도 — 본사 → DC2)"
    assert set(event["payload"]["site_pair"]) == set(SITE_PAIR_KEYS)


@pytest.mark.parametrize("pair", [None, (8, 16), (99, 99), (None, 16)])
def test_planner_records_no_site_pair_event_when_nothing_was_cut(pair):
    assert _planner_site_pair_events(None if pair is None else _site_pair(*pair)) == []
