import pytest
from dms.placement import PlacementError, eligible_nodes, select_tool_and_candidates


def _report(node, *, mounts, tools=("dscan", "dsync", "nsync", "drm"),
            identities=("alice",)):
    return {"node_name": node,
            "report": {
                "mounts": mounts,
                "tools": [{"name": t, "status": "Ready"} for t in tools],
                "identities": [{"username": u, "status": "Ready"} for u in identities]}}


def _mount(name, *, status="Ready", writable=True):
    return {"storage_name": name, "mount_path": f"/mnt/{name}",
            "status": status, "writable": writable}


def test_eligible_nodes_filters_and_reasons():
    reports = [
        _report("n1", mounts=[_mount("s1")]),
        _report("n2", mounts=[_mount("s1", status="Missing")]),
        _report("n3", mounts=[_mount("s1")], tools=("dsync",)),      # dscan 없음
        _report("n4", mounts=[_mount("s1")], identities=("bob",)),   # alice identity 없음
    ]
    ok, reasons = eligible_nodes(reports, "s1", tool="dscan", owner="alice",
                                 privileged=False, require_writable=False)
    assert ok == ["n1"]
    assert reasons["n2"] == "missing_target_mount"
    assert reasons["n3"] == "missing_tool:dscan"
    assert reasons["n4"] == "identity_not_ready_on_node"


def test_require_writable_rejects_ro_mount():
    reports = [_report("n1", mounts=[_mount("s1", writable=False)])]
    ok, reasons = eligible_nodes(reports, "s1", tool="drm", owner="alice",
                                 privileged=False, require_writable=True)
    assert ok == [] and reasons["n1"] == "target_mount_read_only"


def test_privileged_skips_identity_check():
    reports = [_report("n1", mounts=[_mount("s1")], identities=())]
    ok, _ = eligible_nodes(reports, "s1", tool="dscan", owner="root",
                           privileged=True, require_writable=False)
    assert ok == ["n1"]


def test_select_scan_and_rm():
    reports = [_report("n1", mounts=[_mount("s1")])]
    scan = select_tool_and_candidates("scan", reports, storage_name="s1",
                                      owner="alice", privileged=False)
    assert scan["tool"] == "dscan" and scan["candidates"]["primary"] == ["n1"]
    rm = select_tool_and_candidates("rm", reports, storage_name="s1",
                                    owner="alice", privileged=False)
    assert rm["tool"] == "drm"


def test_select_sync_dsync_when_colocated():
    reports = [_report("n1", mounts=[_mount("src"), _mount("dst")])]
    out = select_tool_and_candidates("sync", reports, source_storage="src",
                                     destination_storage="dst", owner="alice",
                                     privileged=False)
    assert out["tool"] == "dsync" and out["candidates"]["primary"] == ["n1"]


def test_select_sync_nsync_when_disjoint():
    reports = [
        _report("n1", mounts=[_mount("src")]),
        _report("n2", mounts=[_mount("dst")]),
    ]
    out = select_tool_and_candidates("sync", reports, source_storage="src",
                                     destination_storage="dst", owner="alice",
                                     privileged=False)
    assert out["tool"] == "nsync"
    assert out["candidates"]["source"] == ["n1"]
    assert out["candidates"]["destination"] == ["n2"]


def test_no_candidates_raise():
    with pytest.raises(PlacementError) as e:
        select_tool_and_candidates("scan", [], storage_name="s1", owner="alice",
                                   privileged=False)
    assert e.value.reason_code == "no_eligible_nodes"
    reports = [_report("n1", mounts=[_mount("src")])]  # dst 없음
    with pytest.raises(PlacementError) as e:
        select_tool_and_candidates("sync", reports, source_storage="src",
                                   destination_storage="dst", owner="alice",
                                   privileged=False)
    assert e.value.reason_code == "no_ready_sync_candidate"


def test_no_eligible_nodes_error_carries_rejections():
    # 플래너 유예(설계 §2.3)가 "신원 대기 노드가 있는가"를 예외에서 직접 읽는다 --
    # rejections 가 안 실리면 신원 지연과 진짜 결격(미마운트)을 가를 수 없다.
    reports = [_report("n1", mounts=[_mount("s1")], identities=("bob",))]
    with pytest.raises(PlacementError) as e:
        select_tool_and_candidates("scan", reports, storage_name="s1",
                                   owner="alice", privileged=False)
    assert e.value.reason_code == "no_eligible_nodes"
    assert e.value.rejections == {"n1": "identity_not_ready_on_node"}


def test_sync_no_candidate_error_carries_nested_rejections():
    # sync 도 유예 대상이다(설계 §2.3 정정 -- 슬라이스 15 실패에 sync 가 포함됐다).
    # rejections 는 {"source": {...}, "destination": {...}} 중첩이고, 플래너는 두 쪽을
    # 합집합으로 본다. 그러니 양쪽 사유가 모두 실려야 한다 -- 한쪽만 실으면 반대쪽에만
    # 신원 대기 노드가 있는 형상에서 유예가 증발한다.
    reports = [_report("n1", mounts=[_mount("src")], identities=("bob",)),
               _report("n2", mounts=[_mount("dst")], identities=("bob",))]
    with pytest.raises(PlacementError) as e:
        select_tool_and_candidates("sync", reports, source_storage="src",
                                   destination_storage="dst", owner="alice",
                                   privileged=False)
    assert e.value.reason_code == "no_ready_sync_candidate"
    assert e.value.rejections == {
        "source": {"n1": "identity_not_ready_on_node", "n2": "missing_target_mount"},
        "destination": {"n1": "missing_target_mount",
                        "n2": "identity_not_ready_on_node"}}


# Task 5: 정책 fan-out 산정
from dms.placement import TOOL_TO_POLICY, resolve_fanout

POLICY = {"max_nodes": 3, "procs_per_node": 8, "queue": "dms-data",
          "default_priority": "mid", "max_priority": "high",
          "execution_timeout_seconds": 3600, "enabled": 1}


def test_tool_to_policy_map():
    assert TOOL_TO_POLICY == {"dscan": "scan", "drm": "rm",
                              "dsync": "dsync", "nsync": "nsync"}


def test_fanout_primary_clamps_to_max():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid")
    assert out["node_count"] == 3 and out["process_count"] == 24
    assert out["queue"] == "dms-data" and out["priority_class"] == "dms-mid"


def test_fanout_uses_all_when_below_max():
    out = resolve_fanout(POLICY, {"primary": ["n1"]}, priority="mid")
    assert out["node_count"] == 1 and out["process_count"] == 8


def test_fanout_nsync_roles():
    out = resolve_fanout(POLICY, {"source": ["n1", "n2", "n3", "n4"],
                                  "destination": ["n5", "n6"]}, priority="low")
    assert out["source_count"] == 3 and out["destination_count"] == 2
    assert out["node_count"] == 5 and out["process_count"] == 40
    assert out["priority_class"] == "dms-low"


def test_priority_clamped_to_policy_max():
    capped = {**POLICY, "max_priority": "mid"}
    out = resolve_fanout(capped, {"primary": ["n1"]}, priority="high")
    assert out["priority_class"] == "dms-mid"


# --- 슬라이스 32: requested_node_count 캡(배치 자식이 아니면 min(정책 기본값, 지정)) ---

def test_fanout_requested_node_count_caps_below_policy():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_node_count=2)
    assert out["node_count"] == 2 and out["process_count"] == 16


def test_fanout_requested_above_policy_policy_wins():
    # 배치 자식이 아니면(allow_batch_limit 기본 False) 지정은 정책 기본값을 넘지 못한다 — 변조된 단건 payload 도 기본값까지
    # (2026-12-15 — 배치 지정 상한은 배치 자식에만, placement 모듈 docstring)
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_node_count=10)
    assert out["node_count"] == 3 and out["process_count"] == 24


def test_fanout_requested_none_keeps_policy_behavior():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_node_count=None)
    assert out["node_count"] == 3 and out["process_count"] == 24


def test_fanout_requested_caps_sync_per_side():
    # sync 는 max_nodes 가 면당 상한 — 지정값도 면당 캡(의미 자리 동일)
    out = resolve_fanout(POLICY, {"source": ["n1", "n2", "n3", "n4"],
                                  "destination": ["n5", "n6"]},
                         priority="low", requested_node_count=1)
    assert out["source_count"] == 1 and out["destination_count"] == 1
    assert out["node_count"] == 2 and out["process_count"] == 16


# --- requested_procs_per_node 캡: requested_node_count 와 같은 규칙의 미러 ---

def test_fanout_requested_procs_per_node_caps_below_policy():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_procs_per_node=4)
    assert out["node_count"] == 3 and out["process_count"] == 12


def test_fanout_requested_procs_above_policy_policy_wins():
    # 배치 자식이 아니면 지정은 정책 기본값을 넘지 못한다(2026-12-15 — 배치 지정 상한이 있어도, 아래 단건 시험)
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_procs_per_node=16)
    assert out["node_count"] == 3 and out["process_count"] == 24


def test_fanout_requested_procs_none_keeps_policy_behavior():
    out = resolve_fanout(POLICY, {"primary": ["n1", "n2", "n3", "n4", "n5"]},
                         priority="mid", requested_procs_per_node=None)
    assert out["node_count"] == 3 and out["process_count"] == 24


def test_fanout_requested_procs_caps_sync_both_sides():
    # sync 도 per_node 는 한 자리(양면 공용) — process_count 산식에 그대로 반영
    out = resolve_fanout(POLICY, {"source": ["n1", "n2", "n3", "n4"],
                                  "destination": ["n5", "n6"]},
                         priority="low", requested_procs_per_node=2)
    assert out["source_count"] == 3 and out["destination_count"] == 2
    assert out["node_count"] == 5 and out["process_count"] == 10


def test_missing_and_disabled_policy():
    with pytest.raises(PlacementError) as e:
        resolve_fanout(None, {"primary": ["n1"]}, priority="mid")
    assert e.value.reason_code == "missing_policy"
    with pytest.raises(PlacementError) as e:
        resolve_fanout({**POLICY, "enabled": 0}, {"primary": ["n1"]}, priority="mid")
    assert e.value.reason_code == "policy_disabled"


# --- 2026-12-15 정책 기본값·배치 지정 상한(placement 모듈 docstring) ---

FIVE = {"primary": ["n1", "n2", "n3", "n4", "n5"]}
# 노드 CPU 상한을 모두 안다(넉넉) -- 기본값 위로 올린 프로세스는 고른 노드의 상한을 모두 알 때만 쓴다(CPU 상한 모름 규칙,
# test_node_cpu_cap 이 고정한다). 이 절은 정책 단계만 본다.
BIG = {"node_cpu_caps": {n: 126 for n in ("n1", "n2", "n3", "n4", "n5", "s1", "s2", "s3", "s4", "s5", "d1", "d2")}}
# 기본값: 노드 3 · 노드당 8, 배치 지정 상한: 노드 4 · 노드당 32
LIMITED = {**POLICY, "tool": "dsync", "override_max_nodes": 4, "override_max_procs_per_node": 32}


def test_unspecified_uses_the_default_even_with_a_batch_limit():
    out = resolve_fanout(LIMITED, FIVE, priority="mid", allow_batch_limit=True)
    assert (out["node_count"], out["procs_per_node"], out["process_count"]) == (3, 8, 24)
    assert out["fanout_limits"] == {
        "policy": "dsync",
        "procs_per_node": {"asked": None, "limit": 8, "kind": "default"},
        "nodes": {"asked": None, "limit": 3, "kind": "default", "per_side": False}}


def test_batch_child_specified_above_default_within_limit_gets_what_it_asked():
    out = resolve_fanout(LIMITED, FIVE, priority="mid", allow_batch_limit=True,
                         requested_node_count=4, requested_procs_per_node=16, **BIG)
    assert (out["node_count"], out["procs_per_node"], out["procs_per_node_requested"]) == (4, 16, 16)
    assert out["process_count"] == 64
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 16, "limit": 32, "kind": "batch"}
    assert out["fanout_limits"]["nodes"] == {"asked": 4, "limit": 4, "kind": "batch", "per_side": False}


def test_batch_child_specified_above_the_limit_is_cut_to_the_limit():
    out = resolve_fanout(LIMITED, FIVE, priority="mid", allow_batch_limit=True,
                         requested_node_count=5, requested_procs_per_node=64, **BIG)
    assert (out["node_count"], out["procs_per_node"]) == (4, 32)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 64, "limit": 32, "kind": "batch"}
    assert out["fanout_limits"]["nodes"]["limit"] == 4


def test_batch_child_below_default_still_reduces():
    # 지정이 기본값보다 작으면 지정 그대로(줄이기는 예전과 같다)
    out = resolve_fanout(LIMITED, FIVE, priority="mid", allow_batch_limit=True,
                         requested_node_count=2, requested_procs_per_node=2)
    assert (out["node_count"], out["procs_per_node"], out["process_count"]) == (2, 2, 4)


def test_non_batch_specified_stays_at_the_default_even_with_a_batch_limit():
    # 단건(또는 변조된 payload): 배치 지정 상한이 있어도 기본값까지 — kind default
    out = resolve_fanout(LIMITED, FIVE, priority="mid",
                         requested_node_count=5, requested_procs_per_node=32)
    assert (out["node_count"], out["procs_per_node"]) == (3, 8)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 32, "limit": 8, "kind": "default"}
    assert out["fanout_limits"]["nodes"] == {"asked": 5, "limit": 3, "kind": "default", "per_side": False}


def test_null_override_means_the_default():
    policy = {**POLICY, "override_max_nodes": None, "override_max_procs_per_node": None}
    out = resolve_fanout(policy, FIVE, priority="mid", allow_batch_limit=True,
                         requested_node_count=5, requested_procs_per_node=32)
    assert (out["node_count"], out["procs_per_node"]) == (3, 8)
    assert out["fanout_limits"]["procs_per_node"] == {"asked": 32, "limit": 8, "kind": "batch"}


def test_override_below_default_folds_to_the_default():
    # 단조: 지정한 배치가 비운 배치보다 덜 받지 않는다(PUT 은 막지만 DB 는 신뢰 경계)
    policy = {**POLICY, "override_max_nodes": 1, "override_max_procs_per_node": 4}
    out = resolve_fanout(policy, FIVE, priority="mid", allow_batch_limit=True,
                         requested_node_count=5, requested_procs_per_node=16)
    assert (out["node_count"], out["procs_per_node"]) == (3, 8)


@pytest.mark.parametrize("field,bad", [
    ("override_max_procs_per_node", 0), ("override_max_procs_per_node", 1025), ("override_max_procs_per_node", "32"),
    ("override_max_procs_per_node", True), ("override_max_procs_per_node", 32.5),
    ("override_max_nodes", -1), ("override_max_nodes", 2147483648), ("override_max_nodes", "4"),
])
def test_tampered_override_rejects_only_when_it_would_be_used(field, bad):
    asked = "requested_procs_per_node" if field == "override_max_procs_per_node" else "requested_node_count"
    policy = {**POLICY, field: bad}
    # 배치 자식이 그 칸을 지정했을 때만 평가 → 변조 증거를 삼키지 않고 거부
    with pytest.raises(PlacementError) as e:
        resolve_fanout(policy, FIVE, priority="mid", allow_batch_limit=True, **{asked: 2})
    assert e.value.reason_code == "invalid_policy"
    # 단건 지정·배치 비지정은 그 칸을 쓰지 않는다 → 변조가 계획을 막지 않는다
    assert resolve_fanout(policy, FIVE, priority="mid", **{asked: 2})["node_count"] in (2, 3)
    assert resolve_fanout(policy, FIVE, priority="mid", allow_batch_limit=True)["process_count"] == 24


def test_batch_limit_applies_per_side_for_nsync():
    # nsync 는 노드 한도가 면당(소스·목적지 각각) — 지금 의미 그대로
    cand = {"source": ["s1", "s2", "s3", "s4", "s5"], "destination": ["d1", "d2"]}
    out = resolve_fanout({**LIMITED, "tool": "nsync"}, cand, priority="mid", allow_batch_limit=True,
                         requested_node_count=5)
    assert (out["source_count"], out["destination_count"], out["node_count"]) == (4, 2, 6)
    assert out["fanout_limits"]["nodes"] == {"asked": 5, "limit": 4, "kind": "batch", "per_side": True}
    assert out["fanout_limits"]["policy"] == "nsync"


def test_fanout_limits_does_not_disturb_the_existing_keys():
    # stepper·dms_node_load·화면이 읽는 기존 키는 뜻 그대로(새 사실은 fanout_limits 하나에만)
    out = resolve_fanout(LIMITED, FIVE, priority="mid", allow_batch_limit=True, requested_procs_per_node=16, **BIG)
    assert {"queue", "priority_class", "node_count", "candidates", "process_count", "procs_per_node",
            "procs_per_node_requested", "node_cpu_caps", "cpu_cap_known", "fanout_limits"} == set(out)
    assert out["procs_per_node_requested"] == 16
