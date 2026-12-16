"""노드 CPU 상한(2026-10-16, src/dms/node_cpu.py 모듈 docstring) -- 워커가 노드당 프로세스 수만큼 CPU 를 요청하므로
planner·stepper 가 노드가 담을 수 있는 만큼으로 줄이고(클램프), 1코어도 못 담는 노드는 빼고, 0대면 거부한다.

층별로 고정한다: ① 수량 파싱·상한 공식 ② 에이전트 보고 모양(마지막으로 읽은 allocatable 이어 싣기) ③ placement(제외·
사유·거부 코드·fail-open) ④ resolve_fanout(클램프·실제로 고른 노드 집합·고르는 순서·nsync 양면·worker_pool 기록 키)
⑤ planner(worker_pool·이벤트 1회·즉시 거부·부하 분산) ⑥ stepper(이미 계획된 잡의 재클램프 -- 줄이기만·멱등·fail-closed·
fail-open, 제출된 vcjob 의 PENDING 재검사) ⑦ 설정."""
import itertools
import sys
import types

import pytest

from dms.agent.probes import _read_node_incluster, k8s_node_cpu, probe_k8s_node
from dms.agent.runner import AgentRunner, build_report, carry_node_cpu
from dms.config import Settings, SettingsError
from dms.domain import DataJobState, RequestState
from dms.execution import ExecStatus, StubExecutionAdapter
from dms.identity import ResolvedIdentity, StubIdentityResolver
from dms.node_cpu import (DEFAULT_NODE_CPU_RESERVE_MILLICORES, LAUNCHER_CPU_REQUEST_MILLICORES, node_cpu_cap,
                          parse_cpu_millicores, per_node_limit)
from dms.placement import (PlacementError, dms_node_load, eligible_nodes, resolve_fanout,
                           select_tool_and_candidates)
from dms.planner import Planner
from dms.repositories import Repositories
from dms.stepper import JobStepper

NOW = "2026-08-02T10:00:00Z"
ALICE = ResolvedIdentity("alice", 10001, 10000, ("dmsusers",), False)
TOOLS = ("dscan", "dsync", "nsync", "drm")
POLICY = {"max_nodes": 3, "procs_per_node": 8, "queue": "dms-data", "default_priority": "mid",
          "max_priority": "high", "execution_timeout_seconds": 3600, "enabled": 1}


def _report(node, storages=("s1",), *, alloc=None, identities=("alice",), tools=TOOLS):
    """alloc: 밀리코어 int(보고된 allocatable) | None(k8s_node 없음 -- 옛 에이전트)."""
    r = {"node_name": node,
         "mounts": [{"storage_name": s, "mount_path": f"/mnt/{s}", "status": "Ready", "writable": True}
                    for s in storages],
         "tools": [{"name": t, "status": "Ready"} for t in tools],
         "identities": [{"username": u, "status": "Ready"} for u in identities]}
    if alloc is not None:
        r["k8s_node"] = {"schedulable": True, "reason": None, "transient": False,
                         "allocatable_cpu_m": alloc, "capacity_cpu_m": alloc + 200}
    return r


def _fresh(*reports):
    return [{"node_name": r["node_name"], "report": r} for r in reports]


def _scan(fresh, **kw):
    return select_tool_and_candidates("scan", fresh, storage_name="s1", owner="alice", privileged=False, **kw)


# ---- ① 수량 파싱·상한 공식 ----

@pytest.mark.parametrize("raw,want", [
    ("1800m", 1800), ("2", 2000), ("1.5", 1500), ("0.5", 500), (".25", 250), ("250u", 0), ("1500000u", 1500),
    ("2000000000n", 2000), ("1e3", 1_000_000), ("1E0", 1000), ("2k", 2_000_000), ("+3", 3000), (" 4 ", 4000),
    ("1Ki", 1_024_000), (2, 2000), (1.5, 1500), ("0", 0),
])
def test_parse_cpu_quantity(raw, want):
    assert parse_cpu_millicores(raw) == want


@pytest.mark.parametrize("raw", [None, "", "abc", "-1", "1.8.0", "1800mm", "m", "1e", "1e99999", "1e30", True, False,
                                 float("nan"), float("inf"), -2, [1], {"cpu": "1"}])
def test_unparsable_or_absurd_quantity_is_unknown(raw):
    # 모름 = None -- 0(정상값, 「1코어도 없다」)과 다르다. 지수 폭탄은 int 로 만들기 전에 끊는다.
    assert parse_cpu_millicores(raw) is None


def test_cap_formula_floor_of_allocatable_minus_launcher_and_reserve():
    assert LAUNCHER_CPU_REQUEST_MILLICORES == 100 and DEFAULT_NODE_CPU_RESERVE_MILLICORES == 500

    def cap(alloc, reserve=500):
        return node_cpu_cap({"k8s_node": {"allocatable_cpu_m": alloc}}, reserve)
    assert cap(1800) == 1              # 테스트베드: 1800 − 100 − 500 = 1200 → 1
    assert cap(1599) == 0 and cap(1600) == 1
    assert cap(4000) == 3 and cap(64000) == 63
    assert cap(1800, reserve=0) == 1 and cap(2100, reserve=0) == 2
    assert cap(0) == 0 and cap(100) == 0   # 음수로 내려가지 않는다(0 = 1코어도 없음)


@pytest.mark.parametrize("report", [
    None, {}, {"k8s_node": None}, {"k8s_node": {"schedulable": None, "reason": "not_in_cluster"}},
    {"k8s_node": {"allocatable_cpu_m": None}}, {"k8s_node": {"allocatable_cpu_m": "1800m"}},
    {"k8s_node": {"allocatable_cpu_m": True}}, {"k8s_node": {"allocatable_cpu_m": -5}},
    {"k8s_node": {"allocatable_cpu_m": 1800.0}}, {"k8s_node": "x"}, "x",
])
def test_cap_is_unknown_for_missing_or_malformed_reports(report):
    # 보고는 DB 신뢰 경계 밖 -- 모양이 틀리면 모름(fail-open). cpu_count 로 대신하지 않는다.
    assert node_cpu_cap(report, 500) is None


def test_per_node_limit_min_over_known_and_duplicate_nodes_split_the_cap():
    assert per_node_limit(["a", "b"], {"a": 3, "b": 1}) == 1
    assert per_node_limit(["a", "b"], {"a": 3, "b": None}) == 3          # 모르는 노드는 제약을 더하지 않는다
    assert per_node_limit(["a", "b"], {"a": None, "b": None}) is None
    assert per_node_limit(["a", "a", "b"], {"a": 3, "b": 4}) == 1        # a 에 워커 둘(nsync 양면) → 3 // 2
    assert per_node_limit([], {}) is None


# ---- ② 에이전트 보고 ----

def test_agent_reports_allocatable_and_capacity_in_millicores():
    node = {"unschedulable": False, "taints": [], "allocatable_cpu": "1800m", "capacity_cpu": "2"}
    assert k8s_node_cpu(node) == {"allocatable_cpu_m": 1800, "capacity_cpu_m": 2000}
    out = probe_k8s_node("n1", read_node=lambda n: node)
    assert out == {"schedulable": True, "reason": None, "transient": False,
                   "allocatable_cpu_m": 1800, "capacity_cpu_m": 2000}
    # 옛 읽기 함수(키 없음)·이상한 수량은 그 값만 모름 -- 스케줄 판정은 그대로
    out = probe_k8s_node("n1", read_node=lambda n: {"unschedulable": True, "allocatable_cpu": "lots"})
    assert out["schedulable"] is False and out["allocatable_cpu_m"] is None and out["capacity_cpu_m"] is None
    # 실패 경로의 모양은 그대로(CPU 키 없음 = 모름)
    assert probe_k8s_node("n1", environ={}) == {"schedulable": None, "reason": "not_in_cluster"}


def test_incluster_reader_takes_cpu_from_node_status(monkeypatch):
    ns = types.SimpleNamespace
    node = ns(spec=ns(unschedulable=None, taints=None),
              status=ns(allocatable={"cpu": "1800m", "memory": "3Gi"}, capacity={"cpu": "2"}))
    k8s = types.ModuleType("kubernetes")
    k8s.config = ns(load_incluster_config=lambda: None)
    k8s.client = ns(CoreV1Api=lambda: ns(read_node=lambda name, _request_timeout: node))
    monkeypatch.setitem(sys.modules, "kubernetes", k8s)
    raw = _read_node_incluster("n1")
    assert raw == {"unschedulable": False, "taints": [], "allocatable_cpu": "1800m", "capacity_cpu": "2"}
    node.status = None                         # status 가 비면 모름
    assert _read_node_incluster("n1")["allocatable_cpu"] is None


def test_agent_report_carries_cpu_fields_under_k8s_node():
    r = build_report("n1", [], [], mountinfo_text="", tools_fn=lambda names: [],
                     identities_fn=lambda t: [], os_fn=lambda *a, **k: {},
                     k8s_node_fn=lambda name: {"schedulable": True, "reason": None, "transient": False,
                                               "allocatable_cpu_m": 1800, "capacity_cpu_m": 2000})
    assert r["k8s_node"]["allocatable_cpu_m"] == 1800 and r["k8s_node"]["capacity_cpu_m"] == 2000


def test_agent_carries_the_last_read_allocatable_when_node_get_fails():
    # 2026-10-16 리뷰: 서버는 노드의 최신 보고 하나만 읽는다 -- Node GET 이 한 번 실패한 보고가 상한을 「모름」으로 만들어,
    # 그 창에 제출된 vcjob 이 클램프 없이 나가 영원히 Pending 이었다. allocatable 은 정적이라 마지막 값을 이어 싣는다.
    ok = {"schedulable": True, "reason": None, "transient": False, "allocatable_cpu_m": 1800, "capacity_cpu_m": 2000}
    failed = {"schedulable": None, "reason": "probe_failed:ReadTimeoutError"}
    node, last = carry_node_cpu(None, ok)
    assert node == ok and last == {"allocatable_cpu_m": 1800, "capacity_cpu_m": 2000}
    node, last2 = carry_node_cpu(last, failed)
    assert node == {**failed, "allocatable_cpu_m": 1800, "capacity_cpu_m": 2000, "allocatable_stale": True}
    assert last2 == last
    assert node["schedulable"] is None                    # 스케줄 판정은 지어내지 않는다(모름은 모름)
    assert node_cpu_cap({"k8s_node": node}, 500) == 1     # 상한은 이어 실은 값으로 안다
    # 이상한 수량(읽었지만 allocatable 모름)도 마지막 값으로
    weird = {**ok, "allocatable_cpu_m": None, "capacity_cpu_m": None}
    assert carry_node_cpu(last, weird)[0]["allocatable_cpu_m"] == 1800
    # 새로 읽으면 그 값이 기억을 바꾼다(노드 크기 변경), 표식은 붙지 않는다
    node, last3 = carry_node_cpu(last, {**ok, "allocatable_cpu_m": 3800, "capacity_cpu_m": 4000})
    assert "allocatable_stale" not in node and last3 == {"allocatable_cpu_m": 3800, "capacity_cpu_m": 4000}
    # 한 번도 못 읽었으면(재시작 직후·클러스터 밖) 그대로 모름(fail-open)
    assert carry_node_cpu(None, failed) == (failed, None)
    assert carry_node_cpu(None, {"schedulable": None, "reason": "not_in_cluster"})[0] == {
        "schedulable": None, "reason": "not_in_cluster"}
    assert carry_node_cpu(last, None) == (None, last)    # 모양이 다르면 손대지 않는다


def test_agent_runner_reports_the_carried_allocatable(monkeypatch):
    import json

    import httpx
    from dms.config import AgentSettings
    posted = []

    def handler(request):
        posted.append(json.loads(request.content))
        return httpx.Response(200, json={"storages": [], "identity_probe_targets": [], "report_interval_seconds": 60})
    reads = iter([{"unschedulable": False, "allocatable_cpu": "1800m", "capacity_cpu": "2"}, OSError("timeout")])

    def read_node(name):
        v = next(reads)
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr("dms.agent.runner._read_text", lambda path: "")
    monkeypatch.setattr("dms.agent.runner.probe_tools", lambda names, **k: [])
    monkeypatch.setattr("dms.agent.runner.probe_identities", lambda users, **k: [])
    monkeypatch.setattr("dms.agent.runner.probe_k8s_node", lambda name: probe_k8s_node(name, read_node=read_node))
    settings = AgentSettings(api_url="http://api", shared_token="tok", node_name="n1", mountinfo_path="/x")
    runner = AgentRunner(settings, httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api"))
    state = {"storages": [], "probe_targets": [], "interval": 60}
    runner.run_once(state)
    runner.run_once(state)
    first, second = posted[0]["k8s_node"], posted[1]["k8s_node"]
    assert first["allocatable_cpu_m"] == 1800 and "allocatable_stale" not in first
    assert second["reason"] == "probe_failed:OSError" and second["schedulable"] is None
    assert (second["allocatable_cpu_m"], second["capacity_cpu_m"], second["allocatable_stale"]) == (1800, 2000, True)


# ---- ③ placement ----

def test_node_without_one_core_leaves_candidates_with_insufficient_cpu():
    out = _scan(_fresh(_report("n1", alloc=1800), _report("n2", alloc=1500), _report("n3")))
    assert out["candidates"] == {"primary": ["n1", "n3"]}        # n3 = 모름 = 막지 않는다(fail-open)
    assert out["rejections"] == {"n2": "insufficient_cpu"}
    assert out["node_cpu_caps"] == {"n1": 1, "n3": None}


def test_cpu_check_is_after_tool_and_exclusion_and_before_identity():
    reports = _fresh(_report("n1", alloc=1800), _report("n2", alloc=900, tools=("dsync",)),
                     _report("n3", alloc=900), _report("n4", alloc=900, identities=()))
    out = _scan(reports, excluded_nodes={"n3"})
    assert out["rejections"] == {"n2": "missing_tool:dscan", "n3": "node_excluded", "n4": "insufficient_cpu"}


def test_reserve_setting_moves_the_cap():
    reports = _fresh(_report("n1", alloc=1800), _report("n2", alloc=1800))
    assert _scan(reports, cpu_reserve_m=0)["node_cpu_caps"] == {"n1": 1, "n2": 1}
    with pytest.raises(PlacementError) as e:
        _scan(reports, cpu_reserve_m=800)                       # 1800 − 100 − 800 = 900 → 0
    assert e.value.reason_code == "node_cpu_insufficient"


@pytest.mark.parametrize("op, kwargs", [
    ("scan", {"storage_name": "s1"}),
    ("rm", {"storage_name": "s1"}),
    ("sync", {"source_storage": "s1", "destination_storage": "s1"}),
])
def test_every_node_too_small_rejects_with_node_cpu_insufficient(op, kwargs):
    with pytest.raises(PlacementError) as e:
        select_tool_and_candidates(op, _fresh(_report("n1", alloc=1000), _report("n2", alloc=1599)),
                                   owner="alice", privileged=False, **kwargs)
    assert e.value.reason_code == "node_cpu_insufficient"


def test_exclusion_is_reported_before_cpu_when_un_excluding_would_work():
    # n1 은 막혔지만 CPU 는 충분, n2 는 CPU 부족 -- 관리자가 풀 수 있는 원인(nodes_excluded)을 먼저 말한다
    reports = _fresh(_report("n1", alloc=1800), _report("n2", alloc=1000))
    with pytest.raises(PlacementError) as e:
        _scan(reports, excluded_nodes={"n1"})
    assert e.value.reason_code == "nodes_excluded"
    # 막힌 노드도 CPU 가 부족하면 원인은 CPU 다
    with pytest.raises(PlacementError) as e:
        _scan(_fresh(_report("n1", alloc=1000), _report("n2", alloc=1000)), excluded_nodes={"n1"})
    assert e.value.reason_code == "node_cpu_insufficient"


def test_identity_pending_node_keeps_the_grace_code():
    # CPU 부족 노드와 신원 대기 노드가 섞여 0대면 기존 코드 -- planner 신원 유예가 걸려야 한다
    with pytest.raises(PlacementError) as e:
        _scan(_fresh(_report("n1", alloc=1000), _report("n2", alloc=1800, identities=())))
    assert e.value.reason_code == "no_eligible_nodes"


def test_mount_problem_is_not_blamed_on_cpu():
    with pytest.raises(PlacementError) as e:
        _scan(_fresh(_report("n1", storages=(), alloc=1000)))
    assert e.value.reason_code == "no_eligible_nodes"


def test_eligible_nodes_unknown_allocatable_is_fail_open():
    ok, reasons = eligible_nodes(_fresh(_report("n1"), _report("n2", alloc=None)), "s1", tool="dscan",
                                 owner="alice", privileged=False, require_writable=False)
    assert ok == ["n1", "n2"] and reasons == {}


# ---- ④ resolve_fanout ----

def test_fanout_clamps_per_node_to_min_cap_and_records_both_values():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2"]}, priority="mid", node_cpu_caps={"n1": 4, "n2": 2})
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (2, 8, 4)
    assert out["node_cpu_caps"] == {"n1": 4, "n2": 2} and out["cpu_cap_known"] is True
    assert out["candidates"] == {"primary": ["n1", "n2"]}


def test_fanout_does_not_raise_per_node_above_policy_or_request():
    out = resolve_fanout(POLICY, {"primary": ["n1"]}, priority="mid", requested_procs_per_node=2,
                         node_cpu_caps={"n1": 63})
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (2, 2, 2)


def test_fanout_unknown_caps_are_fail_open_and_recorded():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2"]}, priority="mid", node_cpu_caps={"n1": None})
    assert out["procs_per_node"] == 8 and out["process_count"] == 16
    assert out["node_cpu_caps"] == {"n1": None, "n2": None} and out["cpu_cap_known"] is False
    partly = resolve_fanout(POLICY, {"primary": ["n1", "n2"]}, priority="mid", node_cpu_caps={"n1": 3, "n2": None})
    assert partly["procs_per_node"] == 3 and partly["cpu_cap_known"] is False
    # 인자 생략(옛 호출자)도 모름
    assert resolve_fanout(POLICY, {"primary": ["n1"]}, priority="mid")["procs_per_node"] == 8


def test_fanout_caps_only_the_nodes_it_actually_picks():
    # max_nodes 3: 고른 3대만 상한을 본다 -- 고르지 않은 n4 의 작은 상한이 프로세스 수를 줄이면 안 된다(planner 가 굳히는
    # 집합 == 상한을 본 집합).
    cand = {"primary": ["n1", "n2", "n3", "n4"]}
    out = resolve_fanout(POLICY, cand, priority="mid", node_cpu_caps={"n1": 8, "n2": 8, "n3": 8, "n4": 1})
    assert out["candidates"] == {"primary": ["n1", "n2", "n3"]} and out["procs_per_node"] == 8
    assert set(out["node_cpu_caps"]) == {"n1", "n2", "n3"}
    # 2026-10-16 리뷰로 바뀐 기대(의도된 변경): 예전엔 이름순 앞 3대(n1..n3)를 고정으로 골라 n2 의 상한 2 가 잡 전체를
    # 노드당 2 로 끌어내렸다(process_count 6). 이제 요청(8)을 다 담는 노드가 충분하면 상한 미달 노드(n2)는 뒤로 밀린다.
    out = resolve_fanout(POLICY, cand, priority="mid", node_cpu_caps={"n1": 8, "n2": 2, "n3": 8, "n4": 8})
    assert out["candidates"] == {"primary": ["n1", "n3", "n4"]}
    assert (out["procs_per_node"], out["process_count"]) == (8, 24)
    assert set(out["node_cpu_caps"]) == {"n1", "n3", "n4"}
    # 담을 노드가 모자라 작은 노드를 써야 하면 그 노드의 상한으로 줄인다(고른 집합의 최솟값 -- 불변식은 그대로).
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3"]}, priority="mid",
                         node_cpu_caps={"n1": 8, "n2": 2, "n3": 8})
    assert out["candidates"] == {"primary": ["n1", "n2", "n3"]}
    assert (out["procs_per_node"], out["process_count"]) == (2, 6)


def test_fanout_prefers_nodes_that_hold_the_request_over_a_small_infra_node():
    # 리뷰 재현(이질 클러스터): 이름순 첫 노드가 작은 인프라 노드(allocatable 3800m → 상한 3)이고 큰 노드(상한 126)가 넉넉하면
    # 예전엔 [a-infra, c01, c02, c03] 를 골라 노드당 3(요청 64) · 12 프로세스였다.
    caps = {"a-infra": 3, **{f"c{i:02d}": 126 for i in range(1, 6)}}
    policy = {**POLICY, "max_nodes": 4, "procs_per_node": 64}
    out = resolve_fanout(policy, {"primary": sorted(caps)}, priority="mid", node_cpu_caps=caps)
    assert out["candidates"] == {"primary": ["c01", "c02", "c03", "c04"]}
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (64, 64, 256)
    # 모르는 상한(None)은 담는 쪽으로 친다(fail-open -- 모르는 노드를 벌하지 않는다)
    out = resolve_fanout({**policy, "max_nodes": 1}, {"primary": ["a-infra", "z-new"]}, priority="mid",
                         node_cpu_caps={"a-infra": 3, "z-new": None})
    assert out["candidates"] == {"primary": ["z-new"]} and out["cpu_cap_known"] is False


def test_fanout_spreads_by_dms_load_then_name():
    cand = {"primary": ["n1", "n2", "n3"]}
    caps = {"n1": 1, "n2": 1, "n3": 1}
    one = {**POLICY, "max_nodes": 1, "procs_per_node": 1}
    # 부하 없음 = 이름순(동률은 이름으로 -- 결정적)
    for _ in range(3):
        assert resolve_fanout(one, cand, priority="mid", node_cpu_caps=caps)["candidates"] == {"primary": ["n1"]}
    # n1 에 DMS 잡이 1코어 예약 -- 다음 잡은 n2(동률 n2·n3 는 이름순)
    assert resolve_fanout(one, cand, priority="mid", node_cpu_caps=caps,
                          node_load={"n1": 1})["candidates"] == {"primary": ["n2"]}
    assert resolve_fanout(one, cand, priority="mid", node_cpu_caps=caps,
                          node_load={"n1": 1, "n2": 1})["candidates"] == {"primary": ["n3"]}
    # 2대를 고르면 가장 한가한 2대, 굳힌 목록은 이름순
    two = {**one, "max_nodes": 2}
    assert resolve_fanout(two, cand, priority="mid", node_cpu_caps=caps,
                          node_load={"n1": 5, "n2": 0, "n3": 1})["candidates"] == {"primary": ["n2", "n3"]}
    # 상한 충족이 부하보다 먼저다: 한가해도 요청을 못 담는 노드는 바쁜 큰 노드 뒤
    out = resolve_fanout({**one, "procs_per_node": 4}, {"primary": ["big", "small"]}, priority="mid",
                         node_cpu_caps={"big": 8, "small": 2}, node_load={"big": 6})
    assert out["candidates"] == {"primary": ["big"]} and out["procs_per_node"] == 4


def test_fanout_nsync_orders_each_side():
    out = resolve_fanout({**POLICY, "max_nodes": 1}, {"source": ["s1", "s2"], "destination": ["d1", "d2"]},
                         priority="mid", node_cpu_caps={"s1": 8, "s2": 8, "d1": 2, "d2": 8},
                         node_load={"s1": 3})
    assert out["candidates"] == {"source": ["s2"], "destination": ["d2"]}
    assert (out["procs_per_node"], out["process_count"]) == (8, 16)


# ---- ④b CPU 상한 모름 규칙(2026-12-15, placement.resolve_fanout docstring) -- 기본값 위로 올린 프로세스는 고른 노드의 상한을
# 모두 알 때만. 배치 지정 상한이 fail-open 경로의 코어 요청을 감사된 기본값(8)에서 최대 1024 까지 넓히기 때문이다.

BATCH32 = {**POLICY, "tool": "dsync", "max_nodes": 1, "override_max_procs_per_node": 32}


def test_above_default_prefers_a_known_cap_node_over_an_unknown_one():
    # 비판 재현(critique probe): 예전 키는 모름을 「담음」으로 쳐서 상한 16 인 n1 대신 모름 n2 를 골라 32 코어를 무클램프로
    # 요청했다. 이제 모름은 못 담음 쪽이라 n1 을 고르고, n1 의 상한 16 으로 줄인다.
    out = resolve_fanout(BATCH32, {"primary": ["n1", "n2"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"n1": 16, "n2": None})
    assert out["candidates"] == {"primary": ["n1"]} and out["cpu_cap_known"] is True
    assert (out["procs_per_node"], out["procs_per_node_requested"]) == (16, 32)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 32, "limit": 32, "kind": "batch"}
    # 이름이 뒤집혀도(모름 노드가 이름순 앞) 상한이 지정을 담는 노드를 먼저 고른다
    out = resolve_fanout(BATCH32, {"primary": ["a-unknown", "z-big"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"a-unknown": None, "z-big": 64})
    assert out["candidates"] == {"primary": ["z-big"]} and out["procs_per_node"] == 32


def test_above_default_ranks_short_nodes_by_what_they_would_actually_give():
    # 2026-12-15 재검토: 못 담는 노드끼리는 기대 노드당 프로세스(아는 상한 | 모르면 접힐 기본값) 큰 순 -- 이름·예약 순이 아니다.
    # (a) 모름 vs 1코어: 지정 32 가 1코어 노드로 가서 지정하지 않은 배치(모름 노드 · 8)보다 덜 받는 역전이 없다
    for names in (["a-small", "b-unknown"], ["z-small", "b-unknown"]):
        out = resolve_fanout(BATCH32, {"primary": names}, priority="mid", allow_batch_limit=True,
                             requested_procs_per_node=32, node_cpu_caps={names[0]: 1, "b-unknown": None})
        assert out["candidates"] == {"primary": ["b-unknown"]}
        assert (out["procs_per_node"], out["fanout_limits"]["procs_per_node"]["kind"]) == (8, "cpu_unknown")
    # (b) nsync 양면이 같은 두 노드: 1코어 노드를 양면에 골라 1//2 = 0 → node_cpu_insufficient 로 거부되지 않는다
    out = resolve_fanout({**BATCH32, "tool": "nsync"},
                         {"source": ["a-small", "b-unknown"], "destination": ["a-small", "b-unknown"]},
                         priority="mid", allow_batch_limit=True, requested_procs_per_node=32,
                         node_cpu_caps={"a-small": 1, "b-unknown": None})
    assert out["candidates"] == {"source": ["b-unknown"], "destination": ["b-unknown"]}
    assert out["procs_per_node"] == 8
    # (c) 상한 16 노드에 예약이 있거나 이름순이 뒤여도 모름 노드(→ 8)보다 먼저
    out = resolve_fanout(BATCH32, {"primary": ["a-unknown", "z-16"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"a-unknown": None, "z-16": 16},
                         node_load={"z-16": 1})
    assert out["candidates"] == {"primary": ["z-16"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (16, True)
    # 기대값이 같으면(상한 = 기본값 8 vs 모름 → 8) 상한을 아는 쪽
    out = resolve_fanout(BATCH32, {"primary": ["a-unknown", "z-8"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"a-unknown": None, "z-8": 8})
    assert out["candidates"] == {"primary": ["z-8"]} and out["cpu_cap_known"] is True
    # 못 담는 아는 노드끼리는 큰 상한 먼저(이름순 앞의 작은 상한이 아니라)
    out = resolve_fanout(BATCH32, {"primary": ["a-12", "z-30"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"a-12": 12, "z-30": 30})
    assert out["candidates"] == {"primary": ["z-30"]} and out["procs_per_node"] == 30


def test_above_default_on_unknown_nodes_folds_to_the_default():
    # 후보가 모름뿐 → 기본값(8)으로 접는다(kind cpu_unknown) -- 집합은 다시 고르지 않는다
    out = resolve_fanout(BATCH32, {"primary": ["n2"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"n2": None})
    assert out["candidates"] == {"primary": ["n2"]} and out["cpu_cap_known"] is False
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (8, 8, 8)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 32, "limit": 8, "kind": "cpu_unknown"}
    # 고른 노드 중 하나만 몰라도 접는다 -- 그 뒤 아는 노드의 상한 클램프는 그대로
    two = {**BATCH32, "max_nodes": 2}
    out = resolve_fanout(two, {"primary": ["n1", "n2"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=32, node_cpu_caps={"n1": 4, "n2": None})
    assert out["candidates"] == {"primary": ["n1", "n2"]}
    assert (out["procs_per_node"], out["procs_per_node_requested"]) == (4, 8)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "cpu_unknown"


def test_at_or_below_default_keeps_the_fail_open_order():
    # per_node ≤ 기본값이면 지금과 같다 -- 모름은 담음 쪽(예전 키), 접기 없음
    out = resolve_fanout(BATCH32, {"primary": ["a-infra", "z-new"]}, priority="mid", allow_batch_limit=True,
                         requested_procs_per_node=8, node_cpu_caps={"a-infra": 3, "z-new": None})
    assert out["candidates"] == {"primary": ["z-new"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (8, False)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "batch"


def test_nsync_folds_when_either_side_is_unknown():
    out = resolve_fanout({**BATCH32, "tool": "nsync"}, {"source": ["s1"], "destination": ["d1"]}, priority="mid",
                         allow_batch_limit=True, requested_procs_per_node=32,
                         node_cpu_caps={"s1": 64, "d1": None})
    assert (out["procs_per_node"], out["process_count"]) == (8, 16)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "cpu_unknown"


@pytest.mark.parametrize("kw,kind", [({}, "default"), ({"allow_batch_limit": True, "requested_procs_per_node": 8}, "batch")],
                         ids=["unspecified", "asked-equals-default"])
def test_at_the_default_an_unknown_node_still_counts_as_fitting(kw, kind):
    # strict(모름 = 못 담음)는 per_node 가 기본값을 **넘을 때만**이다(ssc 이식 검토 시험 + dms-k8s d66 의 kind 단언) -- 같으면 예전 키라 이름순 앞의
    # 모름 노드가 상한 64 노드와 동점으로 먼저다(fail-open). 경계를 >= 로 바꾸면 지정 없는 모든 잡이 모름 노드를 뒤로 미루고
    # (옛 에이전트 노드가 늘 밀린다), 접기 경계를 >= 로 바꾸면 줄지 않은 단계가 「노드 CPU 상한 모름」으로 그려진다(kind).
    out = resolve_fanout(BATCH32, {"primary": ["a-unknown", "z-big"]}, priority="mid",
                         node_cpu_caps={"a-unknown": None, "z-big": 64}, **kw)
    assert out["candidates"] == {"primary": ["a-unknown"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (8, False)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == kind


# ---- ④c 집합 동점 규칙(2026-12-15 dms-ssc 이식 검토, placement._pick_nodes docstring) -- 기본값 위 지정에서 못 담는 노드로 자리를
# 채울 때, 잡 전체 노드당 프로세스(고른 집합의 기대값 최솟값)가 같으면 상한을 아는 노드를 먼저 쓴다. 실효값은 바뀌지 않고 모름
# 노드는 동점에서만 진다 -- 화면 「노드 CPU 상한 모름」 단계와 deploy/README 런북이 운영자를 헛되이 모름 노드의 에이전트로 보내지 않게.

BATCH16 = {**POLICY, "tool": "dsync", "override_max_procs_per_node": 16}       # 기본 노드 3 · 프로세스 8, 배치 지정 상한 16


def _ask12(cand, caps, nodes=2, policy=BATCH16, **kw):
    return resolve_fanout(policy, cand, priority="mid", allow_batch_limit=True, requested_node_count=nodes,
                          requested_procs_per_node=12, node_cpu_caps=caps, **kw)


def test_above_default_prefers_an_all_known_set_when_the_job_wide_value_is_the_same():
    # 검토 재현: 노드 2 · 프로세스 12 지정, 후보 a(모름)·b(6)·c(6). 예전 탐욕은 기대값(모름 → 접힐 기본값 8) 큰 순이라 [a, b] 를
    # 골라 「지정 12 → 정책 기본값 8(노드 CPU 상한 모름) → 노드 CPU 상한 6」 -- [b, c] 도 6 이고 상한을 다 안다(「→ 노드 CPU 상한 6」).
    out = _ask12({"primary": ["a", "b", "c"]}, {"a": None, "b": 6, "c": 6})
    assert out["candidates"] == {"primary": ["b", "c"]} and out["cpu_cap_known"] is True
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (6, 12, 12)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 12, "limit": 16, "kind": "batch"}
    # 지정을 담는 노드(상한 ≥ 12)는 그대로 쓰고, 못 담는 자리에만 같은 규칙 -- 예전엔 [a, b, big]
    out = _ask12({"primary": ["a", "b", "big", "c"]}, {"a": None, "b": 6, "big": 64, "c": 6}, nodes=3)
    assert out["candidates"] == {"primary": ["b", "big", "c"]} and out["cpu_cap_known"] is True
    assert out["procs_per_node"] == 6
    # 아는 노드끼리는 지금처럼 예약 적은 순 → 이름(b 는 바쁘다) -- 예전엔 [a, c]
    out = _ask12({"primary": ["a", "b", "c", "d"]}, {"a": None, "b": 6, "c": 6, "d": 6}, node_load={"b": 5})
    assert out["candidates"] == {"primary": ["c", "d"]} and out["procs_per_node"] == 6


def test_set_tie_rule_keeps_a_fitting_node_even_when_it_is_busy():
    # (ssc 이식 검토 2026-12-15 -- 변이로 찾은 빈칸) 담는 노드(head)는 상한 충족(short, 키의 첫 칸)으로 남긴다 -- 남은 여유(full)로
    # 가르면 상한 64 인데 바쁜 big 이 빠져 후보가 node_count 보다 적거나(아래 둘째) 모름 노드가 그 자리를 채운다(첫째). 기존 시험의
    # 담는 노드는 모두 한가해 short·full 이 같아 둘을 구분하지 못했다.
    out = _ask12({"primary": ["a", "b", "big", "c"]}, {"a": None, "b": 6, "big": 64, "c": 6}, nodes=3, node_load={"big": 60})
    assert out["candidates"] == {"primary": ["b", "big", "c"]} and out["cpu_cap_known"] is True
    assert out["procs_per_node"] == 6
    out = _ask12({"primary": ["b", "big"]}, {"b": 6, "big": 64}, node_load={"big": 60})
    assert out["candidates"] == {"primary": ["b", "big"]} and out["node_count"] == 2


def test_above_default_still_takes_an_unknown_node_that_gives_more():
    # 아는 노드만으로는 최솟값이 내려가면 모름 노드를 그대로 쓰고 접는다 -- [a, b] = 접힘 8 → 상한 7, [b, c] 였다면 6.
    out = _ask12({"primary": ["a", "b", "c"]}, {"a": None, "b": 7, "c": 6})
    assert out["candidates"] == {"primary": ["a", "b"]} and out["cpu_cap_known"] is False
    assert (out["procs_per_node"], out["procs_per_node_requested"]) == (7, 8)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 12, "limit": 8, "kind": "cpu_unknown"}
    # 1대: 모름(→ 8)이 상한 6 보다 많이 준다 -- 동점이 아니라 모름 노드
    out = _ask12({"primary": ["a", "b"]}, {"a": None, "b": 6}, nodes=1)
    assert out["candidates"] == {"primary": ["a"]}
    assert (out["procs_per_node"], out["fanout_limits"]["procs_per_node"]["kind"]) == (8, "cpu_unknown")
    # 아는 노드가 모자라면(6 이상이 b 하나) 모름 노드로 채운다
    out = _ask12({"primary": ["a", "b", "c"]}, {"a": None, "b": 6, "c": 2})
    assert out["candidates"] == {"primary": ["a", "b"]} and out["procs_per_node"] == 6


def test_set_tie_rule_leaves_choices_among_known_nodes_to_the_greedy_order():
    # 2026-12-15 재검토: 규칙은 모름 노드만 동점에서 지게 한다 -- 아는 노드끼리는 탐욕 순서(기대값 큰 순 → 예약 → 이름) 그대로다.
    # 못 담는 자리를 예약 순으로만 다시 고르면(기대값을 빼면) 실효값은 같아도 상한 7 인 바쁜 b 가 상한 6 인 한가한 e 에게 밀려,
    # 탐욕이 이미 상한을 다 아는 집합을 골랐을 때도 선택이 바뀐다.
    caps = {"b": 7, "c": 6, "d": 6, "e": 6}
    out = _ask12({"primary": ["b", "c", "d", "e"]}, caps, nodes=3, node_load={"b": 5})
    assert out["candidates"] == {"primary": ["b", "c", "d"]} and out["procs_per_node"] == 6
    # 모름 노드를 내보낼 때도 같다 -- 예전 [a, b, c] 에서 모름 a 의 자리만 m(6) 인 아는 노드가 채우고 b 는 남는다
    out = _ask12({"primary": ["a", "b", "c", "d", "e"]}, {"a": None, **caps}, nodes=3, node_load={"b": 5})
    assert out["candidates"] == {"primary": ["b", "c", "d"]} and out["cpu_cap_known"] is True
    # 같은 키는 후보 입력 순서가 아니라 이름순으로 가른다(결정적 -- 같은 DB 상태면 같은 선택)
    out = _ask12({"primary": ["d", "c", "b", "a"]}, {"a": None, "b": 6, "c": 6, "d": 6})
    assert out["candidates"] == {"primary": ["b", "c"]}


def test_set_tie_rule_runs_on_each_nsync_side():
    out = _ask12({"source": ["a", "b", "c"], "destination": ["d", "e", "f"]},
                 {"a": None, "b": 6, "c": 6, "d": None, "e": 7, "f": 7}, policy={**BATCH16, "tool": "nsync"})
    assert out["candidates"] == {"source": ["b", "c"], "destination": ["e", "f"]} and out["cpu_cap_known"] is True
    assert (out["procs_per_node"], out["process_count"]) == (6, 24)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "batch"
    # 한쪽 면만 모름 노드가 필요하면 그 면만 쓰고 잡 전체를 접는다(면마다 따로 고른다)
    out = _ask12({"source": ["a", "b", "c"], "destination": ["d", "e", "f"]},
                 {"a": None, "b": 6, "c": 6, "d": None, "e": 7, "f": 5}, policy={**BATCH16, "tool": "nsync"})
    assert out["candidates"] == {"source": ["b", "c"], "destination": ["d", "e"]} and out["cpu_cap_known"] is False
    assert out["procs_per_node"] == 6


NSYNC16 = {**BATCH16, "tool": "nsync"}


def _sides(src, dst, caps, **kw):
    return _ask12({"source": src, "destination": dst}, caps, policy=NSYNC16, **kw)


def test_nsync_shared_candidates_skip_the_rule_on_a_side_where_it_lowers_the_job_value():
    # 2026-12-15 사용자 결정 「nsync에 규칙 적용해」(placement._pick_nsync): 겹치는 nsync 도 면마다 규칙을 쓴·안 쓴 선택의 조합을 잡
    # 전체 값으로 비교한다. d66 반례 -- 소스에서 아는 노드 [b, c] 를 고르면 목적지도 c 라 c 의 상한 6 을 두 워커가 나눠 6 // 2 = 3.
    # 규칙을 끈 소스 [a, b] + [c] 는 접힘 8 → 상한 6 이라 그 조합이 이긴다(모름이 남아도 잡 전체 값이 먼저다).
    out = _sides(["a", "b", "c"], ["c"], {"a": None, "b": 6, "c": 6})
    assert out["candidates"] == {"source": ["a", "b"], "destination": ["c"]} and out["cpu_cap_known"] is False
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (6, 8, 18)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 12, "limit": 8, "kind": "cpu_unknown"}
    # 규칙 조합이 나눈 노드를 아예 못 담으면(1코어 c 에 워커 둘 → 0) 그 조합은 오류로 빠지고 나머지 조합으로 계획한다 --
    # 거부(node_cpu_insufficient)가 아니다. 오류를 후보에 남기거나 바로 던지면 규칙을 끈 탐욕이 계획하던 요청이 거부된다.
    out = _sides(["a", "b", "c"], ["c"], {"a": None, "b": 1, "c": 1})
    assert out["candidates"] == {"source": ["a", "b"], "destination": ["c"]}
    assert (out["procs_per_node"], out["process_count"], out["cpu_cap_known"]) == (1, 3, False)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "cpu_unknown"


def test_nsync_shared_candidates_skip_the_rule_on_the_destination_side_too():
    # 위 시험의 거울(d215 ssc 이식 검토가 찾은 빈칸 -- dms-k8s d67 이식(d216)에서 조합 비교로 옮김): 목적지에서 아는 노드 [b, c] 를
    # 고르면 소스도 c 라 c 의 상한 6 을 두 워커가 나눠 6 // 2 = 3 -- 규칙을 끈 목적지 [a, b] 조합이 이긴다. 위 시험은 목적지 후보가
    # 하나라 목적지 면의 조합 비교가 빠져도(목적지는 늘 규칙 선택) 초록이고, 이 시험은 소스 후보가 하나라 소스 면을 못 본다 -- 둘이 함께
    # 양면을 본다.
    out = _sides(["c"], ["a", "b", "c"], {"a": None, "b": 6, "c": 6})
    assert out["candidates"] == {"source": ["c"], "destination": ["a", "b"]} and out["cpu_cap_known"] is False
    assert (out["procs_per_node"], out["fanout_limits"]["procs_per_node"]["kind"]) == (6, "cpu_unknown")


def test_nsync_shared_candidates_use_the_rule_when_it_keeps_the_job_value():
    # 겹침 {c}. 소스 a(모름)·b(6)·c(6)·d(6) 중 2대: 탐욕 [a, b](m 6), 규칙 [b, c]. 목적지 c(6)·e(7)·f(7) 중 2대: 기대값 7 인 [e, f]
    # (규칙도 같음 -- c 는 목적지에 뽑히지 않는다). 규칙 조합 [b, c]+[e, f] 는 나누는 노드가 없어 클램프 min(6, 6, 7, 7) = 6 --
    # 탐욕 [a, b]+[e, f] 의 「접힘 8 → 상한 6」과 같은 값이고 상한을 다 안다. d66 은 후보가 겹친다는 이유만으로 규칙을 꺼서 탐욕 쪽
    # (「노드 CPU 상한 모름」 단계)을 냈다.
    out = _sides(["a", "b", "c", "d"], ["c", "e", "f"], {"a": None, "b": 6, "c": 6, "d": 6, "e": 7, "f": 7})
    assert out["candidates"] == {"source": ["b", "c"], "destination": ["e", "f"]} and out["cpu_cap_known"] is True
    assert (out["procs_per_node"], out["procs_per_node_requested"], out["process_count"]) == (6, 12, 24)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 12, "limit": 16, "kind": "batch"}
    assert out["node_cpu_caps"] == {"b": 6, "c": 6, "e": 7, "f": 7}


def test_nsync_rule_on_one_side_only_when_both_sides_would_share_a_node():
    # 조합 차례 고정(_pick_nsync): (잡 전체 값 큰 것 → 모름 워커 적은 것 → (T, T)·(T, G)·(G, T)·(G, G)). T = 그 면에 규칙, G = 끔.
    # (G, T): 소스 a(모름)·b(6)·c(6) 중 2대 -- T [b, c], G [a, b]. 목적지 x(모름)·c(6)·y(6) 중 2대 -- T [c, y], G [c, x].
    #   (T, T)·(T, G) 는 c 가 양면이라 3, (G, T) [a, b]+[c, y] 는 6 · 모름 1, (G, G) 는 6 · 모름 2 → 목적지에만 규칙.
    out = _sides(["a", "b", "c"], ["x", "c", "y"], {"a": None, "b": 6, "c": 6, "x": None, "y": 6})
    assert out["candidates"] == {"source": ["a", "b"], "destination": ["c", "y"]}
    assert (out["procs_per_node"], out["process_count"], out["cpu_cap_known"]) == (6, 24, False)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "cpu_unknown"
    # (T, G): 같은 모양의 양면을 맞바꾸면 소스에만 규칙 -- (G, T)·(T, T) 가 c 를 나눈다.
    out = _sides(["x", "c", "y"], ["a", "b", "c"], {"a": None, "b": 6, "c": 6, "x": None, "y": 6})
    assert out["candidates"] == {"source": ["c", "y"], "destination": ["a", "b"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (6, False)
    # 차례만 다른 동점: c 가 바빠(예약 1) 면마다 아는 노드 순서가 b → c, d → c. (T, T) [b, c]+[c, d] 는 3, (T, G) [b, c]+[d, x] 와
    # (G, T) [a, b]+[c, d] 는 둘 다 6 · 모름 1 → 규칙을 앞 면(소스)에 쓴 (T, G).
    out = _sides(["a", "b", "c"], ["x", "c", "d"], {"a": None, "b": 6, "c": 6, "d": 6, "x": None},
                 node_load={"c": 1})
    assert out["candidates"] == {"source": ["b", "c"], "destination": ["d", "x"]} and out["procs_per_node"] == 6
    # 모름 워커 수가 차례보다 먼저: 노드 3. 소스 a(모름)·b·c·d(6, d 예약 1) -- T [b, c, d], G [a, b, c]. 목적지 x·y(모름)·e·f·d(6)
    # -- T [d, e, f], G [e, x, y]. (T, T) 는 d 가 양면이라 3, (T, G) 6 · 모름 2, (G, T) 6 · 모름 1 → 차례가 뒤인 (G, T).
    caps = {"a": None, "b": 6, "c": 6, "d": 6, "e": 6, "f": 6, "x": None, "y": None}
    out = _sides(["a", "b", "c", "d"], ["x", "y", "e", "d", "f"], caps, nodes=3, node_load={"d": 1})
    assert out["candidates"] == {"source": ["a", "b", "c"], "destination": ["d", "e", "f"]}
    assert (out["procs_per_node"], out["process_count"]) == (6, 36)
    # 키 부재도 None 과 같은 모름 워커로 센다(resolve_fanout docstring 「None·키 부재 = 모름」, dms-ssc d216 이식 검토가 찾은 빈칸) --
    # 아는 것으로 세면 (T, G) 와 (G, T) 가 모름 0 으로 비겨 차례로 (T, G) [b, c, d]+[e, x, y] 가 이긴다(모름 워커 둘).
    out = _sides(["a", "b", "c", "d"], ["x", "y", "e", "d", "f"], {k: v for k, v in caps.items() if v is not None},
                 nodes=3, node_load={"d": 1})
    assert out["candidates"] == {"source": ["a", "b", "c"], "destination": ["d", "e", "f"]}
    assert out["node_cpu_caps"]["a"] is None and out["cpu_cap_known"] is False


def test_nsync_counts_unknown_workers_not_unique_unknown_nodes():
    # 모름 수는 양면 워커 목록으로 센다(_pick_nsync docstring -- 모름 노드에 클램프 없이 코어를 요청하는 워커 수). 노드 3, k 는 예약 1.
    # 소스 u(모름)·p·r·k(6) -- T [k, p, r], G [p, r, u]. 목적지 u·v(모름)·q·k(6) -- T [k, q, u], G [q, u, v]. (T, T) 는 k 가 양면이라 3.
    # (T, G) [k, p, r]+[q, u, v] 와 (G, T) [p, r, u]+[k, q, u] 는 둘 다 6 · 모름 워커 2 → 차례로 (T, G). 고유 노드로 세면 (G, T) 의
    # 모름은 u 하나라 그쪽이 이긴다(그 u 에는 워커 둘이 기본값 코어를 요청한다).
    caps = {"u": None, "v": None, "p": 6, "r": 6, "k": 6, "q": 6}
    out = _sides(["u", "p", "r", "k"], ["u", "v", "q", "k"], caps, nodes=3, node_load={"k": 1})
    assert out["candidates"] == {"source": ["k", "p", "r"], "destination": ["q", "u", "v"]}
    assert (out["procs_per_node"], out["process_count"], out["cpu_cap_known"]) == (6, 36, False)


def test_nsync_rejects_with_the_greedy_error_when_every_combination_splits_a_one_core_node():
    # 양면 후보 a(모름)·b(1)·c(1) 중 2대 -- T [b, c], G [a, b]. 네 조합 모두 b 가 양면이라 1 // 2 = 0 → 예전 탐욕과 같은 거부.
    with pytest.raises(PlacementError) as e:
        _sides(["a", "b", "c"], ["a", "b", "c"], {"a": None, "b": 1, "c": 1})
    assert e.value.reason_code == "node_cpu_insufficient" and e.value.rejections == {}


def test_nsync_known_limits_keep_an_unknown_node_that_a_cross_side_pick_would_drop():
    # 남는 한계 두 모양(_pick_nsync docstring 「한계」 (1)(2) -- deploy/README 정책 표·진단 표가 같은 말을 한다)을 고정한다. 둘 다
    # 면마다의 T·G 조합 밖에 같은 값의 상한을 다 아는 선택이 있다 -- 면을 넘어 다시 고르게 바꾸면(BACKLOG 📝 「기본 탐욕은 nsync
    # 양면 겹침을 보지 않는다」) 이 시험과 그 문서들을 함께 고친다. 대안이 정말 같은 값인지도 resolve_fanout 으로 확인한다.
    def known_alternative(src, dst, caps):
        alt = _sides(src, dst, caps, nodes=len(src))
        assert (alt["procs_per_node"], alt["cpu_cap_known"]) == (6, True)

    # (1) 다른 면이 값을 정함: 소스 a(모름)·b(6) 중 1대 -- 소스 m 은 a 의 접힐 기본값 8 이라 T == G == [a]. 목적지 c(6) 이 6 을 정한다.
    caps = {"a": None, "b": 6, "c": 6}
    out = _sides(["a", "b"], ["c"], caps, nodes=1)
    assert out["candidates"] == {"source": ["a"], "destination": ["c"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (6, False)
    assert out["fanout_limits"]["procs_per_node"]["kind"] == "cpu_unknown"
    known_alternative(["b"], ["c"], caps)
    # (2) 규칙 선택이 양면 나누기로 빠짐: 소스 T [b, c] 는 목적지 [c, d](T == G, 상한·예약이 같아 이름순)와 c 를 나눠 3 이라 (G, G)
    # [a, b]+[c, d] 가 이긴다. 잡 전체 값 6 은 소스의 m 과 같다 -- (1) 의 「다른 면이 더 작게 정함」이 아니다.
    caps = {"a": None, "b": 6, "c": 6, "d": 6, "f": 6}
    out = _sides(["a", "b", "c"], ["c", "d", "f"], caps)
    assert out["candidates"] == {"source": ["a", "b"], "destination": ["c", "d"]}
    assert (out["procs_per_node"], out["cpu_cap_known"]) == (6, False)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 12, "limit": 8, "kind": "cpu_unknown"}
    known_alternative(["b", "c"], ["d", "f"], caps)


def test_nsync_rule_combinations_keep_the_greedy_job_value_and_rejections(monkeypatch):
    # 불변식(_pick_nsync docstring): 조합에 (G, G) -- 예전 탐욕 -- 가 늘 있어 잡 전체 값·거부는 탐욕보다 나빠지지 않고, T 는 G 의
    # 아는 노드를 다 담으므로 실제로는 같다. 바뀌는 것은 노드 선택뿐이고 그때 면마다 모름 노드가 줄거나 같다. 작은 격자 전수 --
    # 노드 a·b·c·d, 상한 {모름, 1, 6, 7}, 겹치는 양면(모양마다 양면을 맞바꾼 것도 -- 원래 모양은 소스가 늘 큰 쪽이라 「목적지는 늘
    # 규칙 선택」 변이를 못 잡았다, dms-ssc d216 이식 검토), 노드 1·2·3 지정 -- 를 규칙을 끈 탐욕(set_ties 늘 False)과 대조한다.
    from dms import placement

    names = ["a", "b", "c", "d"]
    shapes = ((names[:3], names[1:], 2), (names[:3], names[2:], 2), (names, names[1:], 3),
              (names[:3], names[:3], 2), (names, ["c"], 2), (names, names[2:], 1))
    cases = []
    for caps in itertools.product((None, 1, 6, 7), repeat=4):
        for src, dst, nodes in shapes + tuple((dst, src, nodes) for src, dst, nodes in shapes):
            cases.append((src, dst, dict(zip(names, caps)), nodes))

    def run():
        got = []
        for src, dst, caps, nodes in cases:
            try:
                got.append(_sides(src, dst, caps, nodes=nodes))
            except PlacementError as exc:
                got.append(exc.reason_code)
        return got

    new = run()
    greedy = placement._pick_nodes
    monkeypatch.setattr(placement, "_pick_nodes", lambda *a, **kw: greedy(*a, **{**kw, "set_ties": False}))
    old = run()
    changed = rejected = 0
    for (src, dst, caps, nodes), n, o in zip(cases, new, old):
        if isinstance(o, str) or isinstance(n, str):
            assert n == o, (src, dst, caps, nodes)
            rejected += 1
            continue
        assert (n["procs_per_node"], n["process_count"]) == (o["procs_per_node"], o["process_count"]), (src, dst, caps)
        for side in ("source", "destination"):
            assert (sum(caps[x] is None for x in n["candidates"][side])
                    <= sum(caps[x] is None for x in o["candidates"][side])), (src, dst, caps, nodes)
        changed += n["candidates"] != o["candidates"]
    # 자기 검증 -- 격자가 규칙이 실제로 바꾸는 모양과 거부를 담는다(아니면 위 대조가 공허하다)
    assert changed >= 100 and rejected >= 50


def test_dms_node_load_counts_procs_per_node_on_every_candidate():
    pools = [
        {"candidates": {"primary": ["n1", "n2"]}, "process_count": 4, "procs_per_node": 2},
        # 이 기능 전에 계획된 잡(procs_per_node 없음) -- process_count // 워커 수
        {"candidates": {"primary": ["n2"]}, "process_count": 3},
        # nsync 양면에 같은 노드 -- 워커가 둘이라 두 번
        {"candidates": {"source": ["n3"], "destination": ["n3"]}, "process_count": 2, "procs_per_node": 1},
    ]
    assert dms_node_load(pools) == {"n1": 2, "n2": 5, "n3": 2}


@pytest.mark.parametrize("bad", [
    None, "x", [], {}, {"candidates": None}, {"candidates": {"primary": []}, "process_count": 2},
    {"candidates": {"primary": ["n1"]}, "process_count": "4"},          # 변조: 문자열
    {"candidates": {"primary": ["n1"]}, "process_count": True},
    {"candidates": {"primary": ["n1"]}, "process_count": 10 ** 9},     # 워커당 1024 초과
    {"candidates": {"primary": ["n1"]}, "procs_per_node": 0, "process_count": 0},
    {"candidates": {"primary": "n1"}, "process_count": 2},             # 목록이 아님
])
def test_dms_node_load_skips_tampered_rows(bad):
    # DB 신뢰 경계: 순서 어림값이라 깨진 행은 조용히 건너뛴다(계획 전체를 막지 않는다).
    assert dms_node_load([bad, {"candidates": {"primary": ["n9"]}, "process_count": 1}]) == {"n9": 1}


def test_fanout_nsync_uses_both_sides_and_splits_a_node_on_both_sides():
    out = resolve_fanout(POLICY, {"source": ["a", "b"], "destination": ["c"]}, priority="mid",
                         node_cpu_caps={"a": 4, "b": 8, "c": 3})
    assert out["candidates"] == {"source": ["a", "b"], "destination": ["c"]}
    assert (out["procs_per_node"], out["process_count"]) == (3, 9)
    # 같은 노드가 양면이면 그 노드에 워커가 둘 -- 상한을 나눈다(5 // 2 = 2)
    out = resolve_fanout(POLICY, {"source": ["a"], "destination": ["a"]}, priority="mid", node_cpu_caps={"a": 5})
    assert (out["procs_per_node"], out["process_count"]) == (2, 4)
    with pytest.raises(PlacementError) as e:
        resolve_fanout(POLICY, {"source": ["a"], "destination": ["a"]}, priority="mid", node_cpu_caps={"a": 1})
    assert e.value.reason_code == "node_cpu_insufficient"


# ---- ⑤ planner ----

class _PSettings:
    agent_report_stale_seconds = 300
    allow_privileged_requesters = False
    privileged_requesters = frozenset()
    planner_identity_grace_seconds = 300


def _planner_world(db, allocs, *, max_nodes=3, procs_per_node=2, settings=None):
    repos = Repositories(db)
    repos.storages.create(storage_name="s1", mount_path="/mnt/s1", managed_root="/mnt/s1/dms",
                          backend_type="cephfs", actor="admin")
    repos.storages.set_status("s1", "Ready", "ready_nodes=3")
    repos.control.upsert_policy("scan", max_nodes=max_nodes, procs_per_node=procs_per_node, queue="dms-data",
                                default_priority="mid", max_priority="high", preview_timeout_seconds=3600,
                                execution_timeout_seconds=3600, enabled=True, actor="admin")
    for n, alloc in allocs.items():
        repos.agents.ingest(n, _report(n, alloc=alloc), reported_at="2026-08-02T09:59:00Z")
    rid = repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key="k",
                                payload={"storage": "s1", "target": "t"}, priority="mid")
    planner = Planner(repos, StubIdentityResolver({"alice": ALICE}), settings=settings or _PSettings())
    return repos, rid, planner


def _events(repos, rid, kind):
    return [e for e in repos.observability.events_for_request(rid) if e["event_type"] == kind]


def test_planner_clamps_to_node_cpu_and_records_it_once(db):
    # 테스트베드 모양: 정책 ppn 2, 노드 allocatable 1800m → 상한 1
    repos, rid, planner = _planner_world(db, {"n1": 1800, "n2": 1800, "n3": 1800})
    assert planner.run_once(now_iso=NOW)[rid] == "planned"
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    wp = job["worker_pool"]
    assert wp["candidates"] == {"primary": ["n1", "n2", "n3"]}
    assert (wp["node_count"], wp["process_count"]) == (3, 3)
    assert (wp["procs_per_node"], wp["procs_per_node_requested"]) == (1, 2)
    assert wp["node_cpu_caps"] == {"n1": 1, "n2": 1, "n3": 1} and wp["cpu_cap_known"] is True
    [ev] = _events(repos, rid, "procs_clamped_to_node_cpu")
    assert ev["component"] == "planner" and ev["severity"] == "info"


def test_planner_without_clamp_records_no_event_and_keeps_policy_value(db):
    repos, rid, planner = _planner_world(db, {"n1": 4000, "n2": 4000})
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    assert (job["worker_pool"]["procs_per_node"], job["worker_pool"]["process_count"]) == (2, 4)
    assert _events(repos, rid, "procs_clamped_to_node_cpu") == []


def test_planner_candidates_and_cap_set_are_the_same_truncated_set(db):
    # n1..n3 고르고(max_nodes 2 → n1, n2) -- n3 의 상한은 계획에 끼지 않는다
    repos, rid, planner = _planner_world(db, {"n1": 4000, "n2": 4000, "n3": 1600}, max_nodes=2)
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    wp = job["worker_pool"]
    assert wp["candidates"] == {"primary": ["n1", "n2"]}
    assert set(wp["node_cpu_caps"]) == {"n1", "n2"} and wp["procs_per_node"] == 2


def test_planner_skips_small_nodes_and_rejects_when_none_fit(db):
    repos, rid, planner = _planner_world(db, {"n1": 1800, "n2": 1000})
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    assert job["worker_pool"]["candidates"] == {"primary": ["n1"]}
    assert job["worker_pool"]["rejections"] == {"n2": "insufficient_cpu"}

    rid2 = repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key="k2",
                                 payload={"storage": "s1", "target": "u"}, priority="mid")
    repos.agents.ingest("n1", _report("n1", alloc=1000), reported_at="2026-08-02T09:59:30Z")
    planner.run_once(now_iso=NOW)
    # 유예 없이 즉시 거부(allocatable 은 기다려도 늘지 않는다)
    assert repos.requests.get(rid2)["state"] == RequestState.REJECTED.value
    assert repos.requests.last_reason_code(rid2) == "node_cpu_insufficient"


def test_planner_unknown_allocatable_plans_unclamped(db):
    repos, rid, planner = _planner_world(db, {"n1": None, "n2": None})
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    wp = job["worker_pool"]
    assert (wp["procs_per_node"], wp["process_count"], wp["cpu_cap_known"]) == (2, 4, False)
    assert wp["node_cpu_caps"] == {"n1": None, "n2": None}


def test_planner_reads_the_reserve_setting(db):
    class _Reserve(_PSettings):
        node_cpu_reserve_millicores = 0
    repos, rid, planner = _planner_world(db, {"n1": 3000}, settings=_Reserve())   # (3000-100-0)//1000 = 2
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    assert job["worker_pool"]["procs_per_node"] == 2                               # 기본 500 이었으면 1


def _more_scans(repos, n):
    return [repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key=f"k{i}",
                                  payload={"storage": "s1", "target": f"t{i}"}, priority="mid")
            for i in range(2, 2 + n)]


def _picked(repos, rid):
    return repos.data_jobs.list_jobs(request_id=rid)[0]["worker_pool"]["candidates"]["primary"]


def test_planner_spreads_jobs_over_idle_nodes(db):
    # 리뷰 재현(test_f2): 상한 1(테스트베드 allocatable 1800m) · max_nodes 1 에서 같은 틱의 스캔 셋이 전부 이름순 첫 노드에
    # 굳어(required nodeAffinity) 한 줄로 기다리고 나머지 노드는 놀았다. 같은 틱에 계획한 잡도 부하로 센다.
    repos, rid, planner = _planner_world(db, {"n1": 1800, "n2": 1800, "n3": 1800}, max_nodes=1, procs_per_node=1)
    rids = [rid] + _more_scans(repos, 2)
    out = planner.run_once(now_iso=NOW)
    assert all(out[r] == "planned" for r in rids)
    assert [_picked(repos, r) for r in rids] == [["n1"], ["n2"], ["n3"]]
    # 다음 틱: 셋 다 1코어씩 예약 중 -- 동률은 이름순(결정적)
    r4 = repos.requests.create(operation="scan", requester_id="alice", actor="alice", resource_key="k-x",
                               payload={"storage": "s1", "target": "x"}, priority="mid")
    planner.run_once(now_iso=NOW)
    assert _picked(repos, r4) == ["n1"]


def test_planner_two_multi_node_jobs_take_disjoint_nodes(db):
    repos, rid, planner = _planner_world(db, {f"n{i}": 1800 for i in range(1, 5)}, max_nodes=2, procs_per_node=1)
    planner.run_once(now_iso=NOW)
    [rid2] = _more_scans(repos, 1)
    planner.run_once(now_iso=NOW)                 # 다른 틱 -- DB 의 비종단 잡에서 부하를 읽는다
    assert _picked(repos, rid) == ["n1", "n2"] and _picked(repos, rid2) == ["n3", "n4"]


def test_planner_load_counts_only_non_terminal_jobs(db):
    repos, rid, planner = _planner_world(db, {"n1": 1800, "n2": 1800}, max_nodes=1, procs_per_node=1)
    planner.run_once(now_iso=NOW)
    [job] = repos.data_jobs.list_jobs(request_id=rid)
    assert _picked(repos, rid) == ["n1"]
    repos.data_jobs.set_job_state(job["job_id"], DataJobState.SUCCEEDED, actor="stepper")   # 끝난 잡은 예약이 없다
    [rid2] = _more_scans(repos, 1)
    planner.run_once(now_iso=NOW)
    assert _picked(repos, rid2) == ["n1"]


def test_planner_skips_a_small_infra_node_when_bigger_nodes_fit(db):
    repos, rid, planner = _planner_world(db, {"a-infra": 3800, "c01": 127000, "c02": 127000},
                                         max_nodes=2, procs_per_node=64)
    planner.run_once(now_iso=NOW)
    wp = repos.data_jobs.list_jobs(request_id=rid)[0]["worker_pool"]
    assert wp["candidates"] == {"primary": ["c01", "c02"]}
    assert (wp["procs_per_node"], wp["process_count"]) == (64, 128)
    assert _events(repos, rid, "procs_clamped_to_node_cpu") == []


def test_planner_load_read_failure_falls_back_to_name_order(db, monkeypatch):
    repos, rid, planner = _planner_world(db, {"n1": 1800, "n2": 1800}, max_nodes=1, procs_per_node=1)

    def boom(**kw):
        raise RuntimeError("db hiccup")
    monkeypatch.setattr(repos.data_jobs, "active_worker_pools", boom)
    assert planner.run_once(now_iso=NOW)[rid] == "planned"    # 순서 어림값 읽기 실패가 계획을 막지 않는다
    assert _picked(repos, rid) == ["n1"]


def test_active_worker_pools_reads_non_terminal_rows_and_skips_bad_json(db):
    repos = Repositories(db)
    _, live = _planned_scan(repos, nodes=("n1",), process_count=1)
    _, done = _planned_scan(repos, nodes=("n2",), process_count=1)
    _, bad = _planned_scan(repos, nodes=("n3",), process_count=1)
    repos.data_jobs.set_job_state(done, DataJobState.FAILED, actor="stepper")
    db.execute("UPDATE data_jobs SET worker_pool = :w WHERE job_id = :j", {"w": "{not json", "j": bad})
    pools = repos.data_jobs.active_worker_pools()
    assert [p["candidates"] for p in pools] == [{"primary": ["n1"]}]
    assert repos.data_jobs.active_worker_pools(limit=0) == []


# ---- ⑥ stepper: 이미 계획된 잡 ----

class _SSettings:
    agent_report_stale_seconds = 300
    preview_ttl_seconds = 86400
    artifact_base_uri = "file:///art"
    allow_privileged_requesters = False
    privileged_requesters = frozenset()
    vcjob_ttl_seconds = 86400


def _planned_scan(repos, nodes=("n1", "n2"), *, process_count=16, state=None, extra_wp=None):
    """이 기능 전에 계획된 잡 모양(procs_per_node 키 없음, 노드당 8)."""
    if repos.storages.get("s1") is None:
        repos.storages.create(storage_name="s1", mount_path="/s1", managed_root="/s1/dms",
                              backend_type="cephfs", actor="test")
    rid = repos.requests.create(operation="scan", requester_id="alice", actor="alice",
                                resource_key=f"k-{len(repos.requests.list_pending())}",
                                payload={"storage": "s1", "target": "a"}, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    wp = {"tool": "dscan", "identity": {"uid": 10001, "gid": 10000, "username": "alice",
                                        "groups": [], "privileged": False},
          "candidates": {"primary": list(nodes)}, "node_count": len(nodes), "process_count": process_count,
          "queue": "dms-data", "priority_class": "dms-mid", **(extra_wp or {})}
    jid = repos.data_jobs.create_job(rid, plan_id, operation="scan", priority="mid", storage_name="s1",
                                     target="a", options={}, tool="dscan", worker_pool=wp,
                                     precondition={}, actor="planner")
    if state is not None:
        repos.data_jobs.set_job_state(jid, state, actor="stepper")
    return rid, jid


def _ingest(repos, allocs):
    for n, alloc in allocs.items():
        repos.agents.ingest(n, _report(n, alloc=alloc), reported_at="2026-08-02T09:59:00Z")


def test_stepper_reclamps_a_job_planned_before_the_cap_and_writes_it_back(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos)
    _ingest(repos, {"n1": 1800, "n2": 4000})
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_SSettings())
    assert stepper.run_once()[jid] == "Preflight"
    [spec] = adapter.submitted_specs()
    assert spec.process_count == 2                                 # 2노드 × 상한 1
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    assert (wp["process_count"], wp["procs_per_node"], wp["procs_per_node_requested"]) == (2, 1, 8)
    assert wp["node_cpu_caps"] == {"n1": 1, "n2": 3} and wp["cpu_cap_known"] is True
    [ev] = _events(repos, rid, "procs_clamped_to_node_cpu")
    assert ev["component"] == "stepper" and ev["payload"]["phase"] == "preflight"
    # 다음 제출(실행)은 줄어든 값을 그대로 읽는다 -- 다시 줄일 것이 없어 이벤트가 늘지 않는다(멱등)
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    specs = adapter.submitted_specs()
    assert [s.phase for s in specs] == ["preflight", "execution"] and specs[1].process_count == 2
    assert len(_events(repos, rid, "procs_clamped_to_node_cpu")) == 1


def test_stepper_reclamp_keeps_the_planner_fanout_limits(db):
    # 2026-12-15: 재클램프는 {**wp} 로 다시 쓴다 -- 정책 단계의 기록(fanout_limits)은 계획 때 그대로 남아야 화면이 「지정 32 →
    # 정책 상한 16 → 노드 CPU 상한 1」 연쇄를 그린다.
    limits = {"policy": "scan", "procs_per_node": {"asked": 32, "limit": 16, "kind": "batch"},
              "nodes": {"asked": 2, "limit": 4, "kind": "batch", "per_side": False}}
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=32,
                             extra_wp={"procs_per_node": 16, "procs_per_node_requested": 16, "fanout_limits": limits})
    _ingest(repos, {"n1": 1800, "n2": 1800})
    JobStepper(repos, StubExecutionAdapter(), settings=_SSettings()).run_once()
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    assert (wp["procs_per_node"], wp["procs_per_node_requested"], wp["process_count"]) == (1, 16, 2)
    assert wp["fanout_limits"] == limits


def test_stepper_never_raises_processes(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=2)               # 노드당 1
    _ingest(repos, {"n1": 64000, "n2": 64000})
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    assert adapter.submitted_specs()[0].process_count == 2
    assert "procs_per_node" not in repos.data_jobs.get_job(jid)["worker_pool"]   # 쓰지 않았다
    assert _events(repos, rid, "procs_clamped_to_node_cpu") == []


def test_stepper_unknown_allocatable_is_fail_open(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos)
    _ingest(repos, {"n1": None, "n2": 1800})                        # n2 만 알면 그 상한으로
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    assert adapter.submitted_specs()[0].process_count == 2
    rid2, jid2 = _planned_scan(repos, nodes=("n3",), process_count=8)   # 보고 없음(옛 에이전트) → 그대로
    adapter2 = StubExecutionAdapter()
    JobStepper(repos, adapter2, settings=_SSettings()).run_once()
    assert [s.process_count for s in adapter2.submitted_specs() if s.job_id == jid2] == [8]


def test_stepper_fails_closed_when_an_assigned_node_cannot_hold_one_worker(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos)
    _ingest(repos, {"n1": 1800, "n2": 1000})                         # n2 상한 0
    adapter = StubExecutionAdapter()
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Rejected"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"
    assert repos.requests.get(rid)["state"] == "Rejected"
    assert adapter.submitted_specs() == []
    [ev] = _events(repos, rid, "node_cpu_insufficient_at_step")
    assert ev["payload"]["node_cpu_caps"] == {"n1": 1, "n2": 0}


def test_stepper_executing_job_fails_with_the_execution_state_convention(db):
    # 컨펌 뒤(Executing) 실행 전 재점검 제출 직전 -- 실행 상태의 fail-closed 는 Failed
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, state=DataJobState.EXECUTING)
    _ingest(repos, {"n1": 1000, "n2": 1000})
    adapter = StubExecutionAdapter()
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Failed"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"
    assert adapter.submitted_specs() == []


def test_stepper_keeps_the_planner_recorded_request_value(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=4,
                             extra_wp={"procs_per_node": 2, "procs_per_node_requested": 8})
    _ingest(repos, {"n1": 1800, "n2": 1800})
    JobStepper(repos, StubExecutionAdapter(), settings=_SSettings()).run_once()
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    assert (wp["procs_per_node"], wp["procs_per_node_requested"], wp["process_count"]) == (1, 8, 2)


def test_stepper_leaves_tampered_process_count_to_the_builder_path(db):
    # 변조 행은 재클램프가 건드리지 않는다 -- 빌더가 ValueError → submit_failed 로 접는 기존 경로(여기선 스텁이라 그대로).
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count="16")
    _ingest(repos, {"n1": 1000, "n2": 1000})
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    assert repos.data_jobs.get_job(jid)["worker_pool"]["process_count"] == "16"
    assert _events(repos, rid, "node_cpu_insufficient_at_step") == []


def test_set_worker_pool_is_conditional_on_state(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos)
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    before = repos.data_jobs.get_job(jid)["updated_at"]
    assert repos.data_jobs.set_worker_pool(jid, {**wp, "process_count": 2}, expected_state="Running") is False
    assert repos.data_jobs.get_job(jid)["worker_pool"]["process_count"] == 16
    assert repos.data_jobs.set_worker_pool(jid, {**wp, "process_count": 2}, expected_state="Pending") is True
    job = repos.data_jobs.get_job(jid)
    assert job["worker_pool"]["process_count"] == 2 and job["updated_at"] == before


# ---- ⑥b stepper: 제출된 vcjob 의 PENDING 재검사(2026-10-16 리뷰) ----

def _unknown(repos, nodes):
    """옛 에이전트·Node 읽기 실패 보고 -- 상한 모름(fail-open)."""
    for n in nodes:
        repos.agents.ingest(n, _report(n), reported_at="2026-08-02T09:59:00Z")


def _cap_learned(repos, nodes, alloc=1800):
    for n in nodes:
        repos.agents.ingest(n, _report(n, alloc=alloc), reported_at="2026-08-02T10:01:00Z")


NEW_WP = {"procs_per_node": 2, "procs_per_node_requested": 2, "cpu_cap_known": False}


def test_pending_execution_fails_closed_when_the_cap_learned_after_submit_is_smaller(db):
    # 리뷰 재현(test_f2_pending_no_recheck): 상한을 모르는 창에 노드당 2(cpu "2")로 제출된 실행 vcjob 은, 상한 1 을 알게 된
    # 뒤에도 PENDING 폴링이 CPU 를 다시 보지 않아 영원히 기다리며 Inqueue 예약을 쥐었다.
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=4, extra_wp=NEW_WP)
    _unknown(repos, ("n1", "n2"))
    adapter = StubExecutionAdapter()
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Preflight"
    adapter.script(f"stub-execution-{jid}", [ExecStatus.PENDING] * 50)
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"
    assert adapter.submitted_specs()[-1].process_count == 4              # 모르는 창 -- 클램프 없이 나갔다
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"   # 아직 모름 = 기다린다
    _cap_learned(repos, ("n1", "n2"))
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Failed"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"
    assert adapter.poll(f"stub-execution-{jid}") == ExecStatus.FAILED           # vcjob 을 회수했다(terminate)
    assert len(adapter.submitted_specs()) == 2                                  # 줄여서 다시 내지 않는다
    [ev] = _events(repos, rid, "node_cpu_insufficient_at_step")
    assert ev["payload"]["phase"] == "execution" and ev["payload"]["submitted_procs_per_node"] == 2
    assert ev["payload"]["node_cpu_caps"] == {"n1": 1, "n2": 1}


def _planned_sync(repos, *, nodes=("n1",), process_count=2, extra_wp=None):
    for name in ("src", "dst"):
        if repos.storages.get(name) is None:
            repos.storages.create(storage_name=name, mount_path=f"/{name}", managed_root=f"/{name}/dms",
                                  backend_type="cephfs", actor="test")
    rid = repos.requests.create(operation="sync", requester_id="alice", actor="alice", resource_key="ks",
                                payload={"source_storage": "src", "source": "a", "destination_storage": "dst",
                                         "destination": "b"}, priority="mid")
    repos.requests.set_state(rid, RequestState.PLANNED, actor="planner")
    repos.requests.set_state(rid, RequestState.RUNNING, actor="planner")
    plan_id = repos.data_jobs.create_plan(rid, actor="planner")
    wp = {"tool": "dsync", "identity": {"uid": 10001, "gid": 10000, "username": "alice", "groups": [],
                                        "privileged": False},
          "candidates": {"primary": list(nodes)}, "node_count": len(nodes), "process_count": process_count,
          "queue": "dms-data", "priority_class": "dms-mid", **(extra_wp or {})}
    jid = repos.data_jobs.create_job(rid, plan_id, operation="sync", priority="mid", source_storage="src",
                                     source="a", destination_storage="dst", destination="b", options={},
                                     tool="dsync", worker_pool=wp, precondition={}, actor="planner")
    return rid, jid


def test_pending_preview_is_rejected_when_the_cap_learned_after_submit_is_smaller(db):
    repos = Repositories(db)
    rid, jid = _planned_sync(repos, extra_wp=NEW_WP)
    _unknown(repos, ("n1",))
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_SSettings())
    assert stepper.run_once()[jid] == "Preflight"
    adapter.script(f"stub-preview-{jid}", [ExecStatus.PENDING] * 50)
    assert stepper.run_once()[jid] == "PreviewRunning"
    assert stepper.run_once()[jid] == "PreviewRunning"
    _cap_learned(repos, ("n1",))
    # 미리보기 단계의 fail-closed 는 Rejected(실행 자원이 붙기 전 -- _fail_closed 관례)
    assert stepper.run_once()[jid] == "Rejected"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"
    assert repos.requests.get(rid)["state"] == "Rejected"
    assert adapter.poll(f"stub-preview-{jid}") == ExecStatus.FAILED
    [ev] = _events(repos, rid, "node_cpu_insufficient_at_step")
    assert ev["payload"]["phase"] == "preview"


def test_pending_execution_after_confirm_fails_with_the_execution_state_convention(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=4, extra_wp=NEW_WP, state=DataJobState.EXECUTING)
    _unknown(repos, ("n1", "n2"))
    adapter = StubExecutionAdapter()
    stepper = JobStepper(repos, adapter, settings=_SSettings())
    assert stepper.run_once()[jid] == "Executing"           # 실행 전 재점검 제출
    adapter.script(f"stub-execution-{jid}", [ExecStatus.PENDING] * 50)
    assert stepper.run_once()[jid] == "Executing"           # 재점검 통과 → 실행 제출(PENDING)
    assert [s.phase for s in adapter.submitted_specs()] == ["exec_preflight", "execution"]
    _cap_learned(repos, ("n1", "n2"))
    assert stepper.run_once()[jid] == "Failed"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"


def test_pending_vcjob_that_fits_or_is_unknown_keeps_waiting(db):
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=2, extra_wp={**NEW_WP, "procs_per_node": 1})
    _unknown(repos, ("n1", "n2"))
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    adapter.script(f"stub-execution-{jid}", [ExecStatus.PENDING] * 50)
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    _cap_learned(repos, ("n1", "n2"))                    # 상한 1 == 노드당 1 -- 정상 큐 대기다
    for _ in range(3):
        assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"
    _unknown(repos, ("n1",))                             # 모르게 되어도(옛 에이전트) 기다린다
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"
    assert _events(repos, rid, "node_cpu_insufficient_at_step") == []


def test_pending_besteffort_vcjob_from_before_worker_cpu_requests_is_not_killed(db):
    # 배포 순간: 워커 CPU 요청 이전 코드가 낸 vcjob(BestEffort)은 상한과 무관하게 앉는다 -- 표식(procs_per_node·
    # worker_cpu_requested) 없는 잡의 PENDING 은 끊지 않는다(일괄 거부 "강화" 금지).
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=4, state=DataJobState.PREFLIGHT)
    repos.data_jobs.set_phase_ref(jid, "execution", f"stub-execution-{jid}")
    repos.data_jobs.set_job_state(jid, DataJobState.RUNNING, actor="stepper")
    adapter = StubExecutionAdapter()
    adapter.script(f"stub-execution-{jid}", [ExecStatus.PENDING] * 50)
    _cap_learned(repos, ("n1", "n2"))                    # 상한 1 < 노드당 2
    for _ in range(3):
        assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"
    assert _events(repos, rid, "node_cpu_insufficient_at_step") == []


def test_legacy_job_submitted_by_this_code_is_marked_and_rechecked(db):
    # 이 기능 전에 계획된 잡(procs_per_node 없음)이라도 실행 vcjob 을 이 코드가 내면 워커가 CPU 를 요청한다 -- 표식을 남기고
    # PENDING 재검사 대상이 된다. preflight(맨 Pod, BestEffort)는 표식을 남기지 않는다.
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=4)
    _unknown(repos, ("n1", "n2"))
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    assert "worker_cpu_requested" not in repos.data_jobs.get_job(jid)["worker_pool"]
    adapter.script(f"stub-execution-{jid}", [ExecStatus.PENDING] * 50)
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Running"
    wp = repos.data_jobs.get_job(jid)["worker_pool"]
    assert wp["worker_cpu_requested"] is True and "procs_per_node" not in wp
    _cap_learned(repos, ("n1", "n2"))
    assert JobStepper(repos, adapter, settings=_SSettings()).run_once()[jid] == "Failed"
    assert repos.data_jobs.job_transitions(jid)[-1]["reason_code"] == "node_cpu_insufficient_at_step"


def test_new_planner_job_is_not_restamped(db):
    # procs_per_node 키가 있는 잡(새 planner)은 그 키가 곧 근거다 -- 미리보기·실행 제출마다 추가 쓰기를 하지 않는다.
    repos = Repositories(db)
    rid, jid = _planned_scan(repos, process_count=2, extra_wp={**NEW_WP, "procs_per_node": 1})
    _unknown(repos, ("n1", "n2"))
    adapter = StubExecutionAdapter()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    JobStepper(repos, adapter, settings=_SSettings()).run_once()
    assert [s.phase for s in adapter.submitted_specs()] == ["preflight", "execution"]
    assert "worker_cpu_requested" not in repos.data_jobs.get_job(jid)["worker_pool"]


# ---- ⑦ 설정 ----

_VALID = {"DMS_DATABASE_URL": "postgresql://x/y", "DMS_SHARED_TOKEN": "s", "DMS_ADMIN_TOKEN": "a",
          "DMS_SESSION_SECRET": "z"}


def test_reserve_setting_default_override_and_validation():
    assert Settings.from_env(_VALID).node_cpu_reserve_millicores == 500
    assert Settings.from_env({**_VALID, "DMS_NODE_CPU_RESERVE_MILLICORES": "0"}).node_cpu_reserve_millicores == 0
    assert Settings.from_env({**_VALID, "DMS_NODE_CPU_RESERVE_MILLICORES": "1500"}).node_cpu_reserve_millicores == 1500
    for bad in ("-1", "half"):
        with pytest.raises(SettingsError):
            Settings.from_env({**_VALID, "DMS_NODE_CPU_RESERVE_MILLICORES": bad})


def test_pick_nodes_prefers_nodes_whose_remaining_room_fits_on_mixed_size_clusters():
    """크기가 섞인 클러스터(재검토 지적): 작은 노드(상한 3)는 워커(노드당 2) 하나만 담는다 -- 예약이 같다는 이유로 큰 노드와
    번갈아 뽑히면 둘째 잡부터 작은 노드에 줄을 섰다. 남은 여유가 노드당 프로세스를 못 담는 노드는 뒤로."""
    from dms.placement import _pick_nodes
    caps = {"a-infra": 3, "c01": 126}
    load = {}
    picks = []
    for _ in range(4):
        [node] = _pick_nodes(["a-infra", "c01"], 1, per_node=2, caps=caps, load=load)
        picks.append(node)
        load[node] = load.get(node, 0) + 2
    assert picks == ["a-infra", "c01", "c01", "c01"]       # 작은 노드는 하나만, 나머지는 큰 노드
    # 모름(None)은 fail-open -- 다 담는 쪽으로 본다. 동률은 이름순(결정적).
    assert _pick_nodes(["n2", "n1"], 1, per_node=2, caps={}, load={}) == ["n1"]

