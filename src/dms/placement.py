"""도구 선택 + 후보 노드 산정. 신선한 에이전트 증거(리포트)만으로 판단하는 순수 함수.

노드 CPU 상한(2026-10-16, node_cpu 모듈 docstring): 워커는 노드당 프로세스 수만큼 CPU 코어를 요청한다. 1코어도 못 담는
노드는 후보에서 빠지고(노드별 사유 insufficient_cpu, 0대면 node_cpu_insufficient 거부), resolve_fanout 이 **실제로 고른
노드**(자르기도 여기서 한다 -- 순서는 resolve_fanout docstring)의 상한으로 노드당 프로세스 수를 줄인다.

정책 기본값·배치 지정 상한(2026-12-15, 사용자 결정 「정책을 기본값·상한 둘로」): 정책 행의 max_nodes·procs_per_node 는
**정책 기본값**이다 -- 단건 작업과 노드·프로세스를 비운 배치가 쓴다. override_max_nodes·override_max_procs_per_node 는
**배치 지정 상한**이다 -- 배치 자식(batch_id 가 있는 요청)이 노드·프로세스를 지정했을 때 그 값이 올라갈 수 있는 끝(NULL =
기본값과 같음, 실효값 = batch_limit). 예전엔 지정값이 늘 min(정책, 지정)으로 잘렸고(프로덕션 배치 sr5_500: 지정 32 → 계획 8)
그 사실이 화면 어디에도 없었다 -- 이제 어느 단계에서 줄었는지를 worker_pool.fanout_limits 에 남긴다(resolve_fanout docstring)."""

from .domain import PRIORITIES, PRIORITY_CLASS
from .execution_manifests import MAX_PROCESSES_PER_WORKER, processes_per_node
from .node_cpu import DEFAULT_NODE_CPU_RESERVE_MILLICORES, node_cpu_cap, per_node_limit
from .repositories.node_exclusions import NODE_EXCLUDED, NODE_UNSCHEDULABLE, candidate_nodes, k8s_unschedulable

# 노드별 탈락 사유(rejections -- 화면 계약 아님, node_exclusions.NODE_EXCLUDED 와 같은 급).
INSUFFICIENT_CPU = "insufficient_cpu"

# policies 의 정수 칸은 INTEGER(int4)다(migrations) -- 노드 배치 지정 상한 칸(override_max_nodes)의 위생 상한(PUT 과
# batch_limit 이 같은 수를 쓴다; 기본값 칸 max_nodes 에는 아직 이 상한을 걸지 않았다). 프로세스 칸의 위생 상한은 워커 빌더의
# MAX_PROCESSES_PER_WORKER(1024). routes_policies.PolicyBody(override_max_nodes) 와 프런트 fanoutLimits.NODE_LIMIT_HI 가 같은 값이다.
INT4_MAX = 2147483647


class PlacementError(Exception):
    def __init__(self, reason_code: str, detail: str = "", *, rejections=None):
        self.reason_code = reason_code
        self.detail = detail
        # 노드별 탈락 사유. 플래너의 신원 전파 유예(설계 §2.3)가 "왜 0대인가"를
        # 여기서 읽는다 -- 이것 없이는 신원 지연과 진짜 결격(미마운트·도구 없음)을
        # 가를 수 없다. shape 는 select_tool_and_candidates 의 rejections 와 같다:
        # scan/rm 은 flat {node: reason}, sync 는 {"source"|"destination": {node: reason}}.
        self.rejections = dict(rejections or {})
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)


def _mount_for(report, storage_name):
    for mount in report.get("mounts", []):
        if mount.get("storage_name") == storage_name:
            return mount
    return None


def _tool_ready(report, tool):
    return any(t.get("name") == tool and t.get("status") == "Ready"
               for t in report.get("tools", []))


def _identity_ready(report, owner):
    return any(i.get("username") == owner and i.get("status") == "Ready"
               for i in report.get("identities", []))


def eligible_nodes(fresh_reports, storage_name, *, tool, owner, privileged,
                   require_writable, excluded=frozenset(), honor_k8s=True,
                   cpu_reserve_m=DEFAULT_NODE_CPU_RESERVE_MILLICORES, honor_cpu=True):
    ok, reasons = [], {}
    for entry in fresh_reports:
        node = entry["node_name"]
        report = entry.get("report") or {}
        mount = _mount_for(report, storage_name)
        if mount is None or mount.get("status") != "Ready":
            reasons[node] = "missing_target_mount"
            continue
        if require_writable and mount.get("writable") is False:
            reasons[node] = "target_mount_read_only"
            continue
        if not _tool_ready(report, tool):
            reasons[node] = f"missing_tool:{tool}"
            continue
        # 노드 배치 제외(repositories/node_exclusions.py): 도구 검사 **뒤** -- 사유가 "제외만 아니었으면 쓸 수 있었던
        # 노드"를 정확히 뜻한다(거부 사유 nodes_excluded 판정의 근거). 신원 검사 **앞** -- 뒤에 두면 막힌 노드가
        # identity_not_ready_on_node 로 기록돼 planner 의 신원 유예가 쓰지도 않을 노드를 최대 grace 동안 기다린다.
        if node in excluded:
            reasons[node] = NODE_EXCLUDED
            continue
        if honor_k8s and k8s_unschedulable(report):
            reasons[node] = NODE_UNSCHEDULABLE
            continue
        # 노드 CPU 상한(node_cpu): 워커 1개(1코어) + launcher 몫도 못 담는 노드는 그 노드가 낀 gang 이 영원히 서지 않는다.
        # 신원 검사 **앞** -- 막힌 노드와 같은 이유(쓰지도 않을 노드를 신원 유예가 기다리지 않게). 모름(None)은 막지 않는다.
        if honor_cpu:
            cap = node_cpu_cap(report, cpu_reserve_m)
            if cap is not None and cap < 1:
                reasons[node] = INSUFFICIENT_CPU
                continue
        if not privileged and not _identity_ready(report, owner):
            reasons[node] = "identity_not_ready_on_node"
            continue
        ok.append(node)
    return sorted(ok), reasons


_IDENTITY_PENDING = "identity_not_ready_on_node"


def _identity_pending(rejections) -> bool:
    for value in rejections.values():
        if isinstance(value, dict):
            if _IDENTITY_PENDING in value.values():
                return True
        elif value == _IDENTITY_PENDING:
            return True
    return False


def select_tool_and_candidates(operation, fresh_reports, *, storage_name=None,
                               source_storage=None, destination_storage=None,
                               owner, privileged, excluded_nodes=frozenset(),
                               cpu_reserve_m=DEFAULT_NODE_CPU_RESERVE_MILLICORES):
    """excluded_nodes: 관리자 배치 제외 노드 이름(node_exclusions). k8s 스케줄 불가는 보고(k8s_node)에서 읽는다.
    cpu_reserve_m: 노드 CPU 상한의 예비 몫(설정 DMS_NODE_CPU_RESERVE_MILLICORES, node_cpu 모듈 docstring).

    0대인데 **막힘을 무시하면 배치가 서는** 경우에만 nodes_excluded 로 말한다 -- 기존 no_eligible_nodes("실행
    가능한 노드가 없습니다")로는 노드가 멀쩡한데 관리자가 막았다는 사실이 화면에 안 보인다(planner 는 거부할 때
    노드별 사유를 버린다). 막힘을 무시해도 안 되면(미마운트·도구 없음이 진짜 원인) 기존 코드 그대로다(리뷰: sync 의
    한쪽 면이 막혔어도 다른 면이 아예 없으면 원인은 막힘이 아니다). 신원 전파 대기 노드가 있으면 기존 코드를 지켜
    planner 의 신원 유예가 걸리게 한다(planner._GRACE_REASONS). 막힘을 무시해도 안 되고 CPU 상한까지 무시해야 서면
    node_cpu_insufficient 다(2026-10-16 -- 막힘이 먼저인 이유: 관리자가 풀 수 있는 원인을 먼저 말한다).

    반환에 node_cpu_caps({후보 노드: 상한 | None}) -- resolve_fanout 이 고른 노드의 상한으로 노드당 프로세스를 줄인다."""
    ex = frozenset(excluded_nodes)
    common = dict(storage_name=storage_name, source_storage=source_storage,
                  destination_storage=destination_storage, owner=owner, privileged=privileged,
                  cpu_reserve_m=cpu_reserve_m)
    try:
        out = _select(operation, fresh_reports, excluded=ex, honor_k8s=True, honor_cpu=True, **common)
    except PlacementError as exc:
        if exc.reason_code not in ("no_eligible_nodes", "no_ready_sync_candidate") or _identity_pending(exc.rejections):
            raise
        try:
            _select(operation, fresh_reports, excluded=frozenset(), honor_k8s=False, honor_cpu=True, **common)
        except PlacementError:
            pass
        else:
            raise PlacementError("nodes_excluded", storage_name or "", rejections=exc.rejections) from exc
        try:
            _select(operation, fresh_reports, excluded=frozenset(), honor_k8s=False, honor_cpu=False, **common)
        except PlacementError:
            raise exc
        raise PlacementError("node_cpu_insufficient", storage_name or "", rejections=exc.rejections) from exc
    reports = {e["node_name"]: e.get("report") for e in fresh_reports}
    out["node_cpu_caps"] = {n: node_cpu_cap(reports.get(n), cpu_reserve_m)
                            for nodes in out["candidates"].values() for n in nodes}
    return out


def _select(operation, fresh_reports, *, storage_name, source_storage, destination_storage,
            owner, privileged, excluded, honor_k8s, honor_cpu, cpu_reserve_m):
    ex = excluded
    cpu = {"cpu_reserve_m": cpu_reserve_m, "honor_cpu": honor_cpu}
    if operation == "scan":
        nodes, rej = eligible_nodes(fresh_reports, storage_name, tool="dscan",
                                    owner=owner, privileged=privileged,
                                    require_writable=False, excluded=ex, honor_k8s=honor_k8s, **cpu)
        if not nodes:
            raise PlacementError("no_eligible_nodes", storage_name, rejections=rej)
        return {"tool": "dscan", "candidates": {"primary": nodes}, "rejections": rej}
    if operation == "rm":
        nodes, rej = eligible_nodes(fresh_reports, storage_name, tool="drm",
                                    owner=owner, privileged=privileged,
                                    require_writable=True, excluded=ex, honor_k8s=honor_k8s, **cpu)
        if not nodes:
            raise PlacementError("no_eligible_nodes", storage_name, rejections=rej)
        return {"tool": "drm", "candidates": {"primary": nodes}, "rejections": rej}
    if operation == "sync":
        src_dsync, rej_s = eligible_nodes(fresh_reports, source_storage, tool="dsync",
                                          owner=owner, privileged=privileged,
                                          require_writable=False, excluded=ex, honor_k8s=honor_k8s, **cpu)
        dst_dsync, rej_d = eligible_nodes(fresh_reports, destination_storage,
                                          tool="dsync", owner=owner,
                                          privileged=privileged, require_writable=True,
                                          excluded=ex, honor_k8s=honor_k8s, **cpu)
        colocated = sorted(set(src_dsync) & set(dst_dsync))
        rejections = {"source": rej_s, "destination": rej_d}
        if colocated:
            return {"tool": "dsync", "candidates": {"primary": colocated},
                    "rejections": rejections}
        src_n, rej_ns = eligible_nodes(fresh_reports, source_storage, tool="nsync",
                                       owner=owner, privileged=privileged,
                                       require_writable=False, excluded=ex, honor_k8s=honor_k8s, **cpu)
        dst_n, rej_nd = eligible_nodes(fresh_reports, destination_storage, tool="nsync",
                                       owner=owner, privileged=privileged,
                                       require_writable=True, excluded=ex, honor_k8s=honor_k8s, **cpu)
        if src_n and dst_n:
            return {"tool": "nsync",
                    "candidates": {"source": src_n, "destination": dst_n},
                    "rejections": rejections}
        # sync 도 유예 대상이다(설계 §2.3 정정 -- 슬라이스 15에서 실제로 거부된
        # 전이가 no_ready_sync_candidate 였다). 중첩 shape 그대로 싣고, 두 쪽의
        # 합집합으로 판정하는 것은 플래너 몫이다.
        raise PlacementError("no_ready_sync_candidate", rejections=rejections)
    raise PlacementError("invalid_operation", operation)


TOOL_TO_POLICY = {"dscan": "scan", "drm": "rm", "dsync": "dsync", "nsync": "nsync"}


def _clamp_priority(requested, policy_max):
    if PRIORITIES.index(requested) <= PRIORITIES.index(policy_max):
        return requested
    return policy_max


def dms_node_load(worker_pools) -> dict:
    """비종단 잡들의 worker_pool -> {노드: DMS 가 그 노드에 예약한(또는 곧 예약할) 코어 수}. resolve_fanout 의 노드 순서
    입력이다(2026-10-16 리뷰 -- 아래 docstring). 노드당 값 = 그 잡의 procs_per_node(워커 CPU 요청과 같은 값), 키가 없거나
    깨졌으면 process_count // 워커 수(execution_manifests.processes_per_node -- 이 기능 전에 계획된 잡). nsync 의 양면에 같은
    노드가 있으면 워커가 둘이라 두 번 센다(node_cpu.per_node_limit 과 같은 규칙). launcher(100m)는 어느 후보에 앉을지
    몰라 세지 않는다.

    worker_pool 은 DB 신뢰 경계 밖이다 -- 모양이 깨진 행(비 dict·후보 없음·process_count 변조·워커당 1024 초과)은 **조용히
    건너뛴다**: 순서를 정하는 어림값일 뿐이라 한 행의 변조가 계획 전체를 막으면 안 된다(배정 자체의 방어는 stepper·빌더)."""
    load: dict = {}
    for wp in worker_pools:
        if not isinstance(wp, dict):
            continue
        cand = wp.get("candidates")
        names = candidate_nodes(cand)
        if not names:
            continue
        ppn = wp.get("procs_per_node")
        if not isinstance(ppn, int) or isinstance(ppn, bool) or not 1 <= ppn <= MAX_PROCESSES_PER_WORKER:
            try:
                ppn = processes_per_node(wp.get("process_count"), cand)
            except (ValueError, TypeError, AttributeError):
                continue
        for n in names:
            load[n] = load.get(n, 0) + ppn
    return load


def _pick_nodes(nodes, count, *, per_node, caps, load, default_per_node=None, set_ties=True):
    """후보에서 count 대를 고른다(2026-10-16 리뷰). 키 = (상한이 요청 노드당 프로세스를 다 못 담으면 1·담거나 모르면 0,
    남은 여유(상한 − DMS 예약 코어)가 노드당 프로세스를 못 담으면 1·담거나 모르면 0, DMS 예약 코어, 이름) -- 결정적이다
    (같은 DB 상태면 같은 선택). 고른 집합은 이름순으로 돌려준다(worker_pool 표현 그대로).
    - 남은 여유를 따로 본다(재검토 지적): 예약 코어는 절대값이라, 크기가 섞인 클러스터에서 작은 노드(상한 3)가 큰 노드
      (상한 126)와 같은 예약을 가지면 이름순으로 번갈아 뽑혀 작은 노드에 줄을 섰다(그 노드는 워커 하나만 담는다).
    - 상한 미달 노드를 뒤로: 상한은 고른 노드의 최솟값이라(hostfile slots 는 전 워커 같은 값) 작은 노드 하나가 잡 전체의
      rank 수를 끌어내린다(이질 클러스터의 작은 인프라 노드). 담을 노드가 충분하면 그 노드를 쓰지 않는다.
    - 예약이 적은 노드부터: 워커가 CPU 를 실제로 요청하고 required nodeAffinity 로 노드가 굳으므로, 이름순 앞 N대 고정이면
      다른 노드가 놀아도 같은 노드 집합에 줄을 선다(Volcano 는 affinity 밖으로 옮기지 못한다).
    - 모름(None)은 0 쪽 -- fail-open 관례(모르는 노드를 벌하지 않는다). **예외(2026-12-15)**: per_node 가 정책 기본값
      (default_per_node)보다 크면 모름을 「못 담음」(short=1, full=1)으로 친다 -- 배치 지정 상한이 기본값 위로 올린 값은
      상한을 아는 노드에서만 쓴다(resolve_fanout 의 CPU 상한 모름 규칙). 예전 키대로면 상한 16 노드 대신 모름 노드를 골라
      지정 32 를 무클램프로 요청했다(비판 재현 -- 모름이 계속되면 gang 이 Pending 에 머문다). default_per_node None(옛 호출자)
      = 예외 없음.
    - 그 예외에서 못 담는 노드끼리는 **실제로 받을 노드당 프로세스**(상한을 알면 그 상한, 모르면 접힐 기본값)가 큰 순, 같으면 상한을
      아는 쪽이 먼저다(2026-12-15 재검토). 그 단계가 없으면 모름 노드와 1코어 노드가 같은 키라 이름·예약으로 갈려, 32 를 지정한
      배치가 지정하지 않은 배치(모름 노드 · 기본값 8)보다 적게(1코어 노드 · 1) 받고, nsync 는 양면이 같은 1코어 노드를 골라
      node_cpu_insufficient 로 거부됐다(비지정이면 계획되는 요청). 상한 16 노드에 예약이 조금 있어도 모름 노드(→ 8)보다 먼저다.
    - 집합 동점 규칙(2026-12-15 dms-ssc 이식 검토, 그 예외에서만): 위 탐욕은 고른 집합의 기대값 최솟값 m(= 잡 전체 노드당
      프로세스 -- 모름은 기본값으로 접히고 CPU 클램프는 아는 상한의 최솟값)을 가장 크게 하지만, 노드 하나씩의 동점만 상한을 아는
      쪽으로 깨서 **집합** 동점에서는 모름 노드를 골랐다. 예: 기본 8 · 배치 지정 상한 16, 노드 2 · 프로세스 12 지정, 후보 a(모름)·
      b(6)·c(6) -> [a, b] 로 「지정 12 → 정책 기본값 8(노드 CPU 상한 모름) → 노드 CPU 상한 6」 -- [b, c] 도 6 이고 상한을 다 안다
      (「→ 노드 CPU 상한 6」 한 단계). 화면과 deploy/README 런북이 운영자를 쓸데없이 모름 노드 a 의 에이전트로 보냈다. 그래서 못 담는
      자리 k 개는 다시 고른다: 못 담는 노드 중 기대값 ≥ m 인 노드 전부에서 (모름 뒤로, 기대값 큰 순, 예약, 이름)으로 k 개. m 보다
      큰 노드는 k 개 미만이라(아니면 탐욕이 그것들을 골랐다) 그 안의 어느 k 개도 최솟값이 정확히 m 이다 -- 실효값은 그대로이고 모름
      노드는 동점에서만 진다(아는 노드만으로 m 이 안 되면 모름 노드를 그대로 쓰고 접는다). 담는 노드(short=0)는 그대로 둔다.
      아는 노드끼리는 탐욕 순서(기대값 큰 순 → 예약 → 이름) 그대로라, 탐욕이 이미 상한을 다 아는 집합을 골랐으면 결과가 같다 --
      기대값을 빼고 예약 순으로만 다시 고르면 동점 깨기가 아는 노드끼리의 선택(m 보다 큰 노드)까지 바꾼다.
      nsync 는 면마다 따로 고르므로 이 규칙도 면마다인데, 양면 후보가 겹치면 resolve_fanout 이 끈다(set_ties=False): 같은 노드가
      양면에 뽑히면 두 워커가 그 상한을 나눠(node_cpu.per_node_limit) 면마다 같은 m 이 잡 전체로는 줄었다(무작위 대조로 확인 --
      예: 소스 a(모름)·b(6)·c(6) 중 2대, 목적지 c 하나 → [b, c]+[c] 면 c 가 6 // 2 = 3, 예전 [a, b]+[c] 는 6). 겹치지 않으면 잡 전체
      값은 면별 m 의 최솟값이라 그대로다."""
    strict = default_per_node is not None and per_node > default_per_node

    def key(n):
        cap = caps.get(n)
        used = load.get(n, 0)
        if cap is None:
            short = full = 1 if strict else 0
        else:
            short = 0 if cap >= per_node else 1
            full = 0 if cap - used >= per_node else 1
        if not strict:
            return (short, full, used, n)
        # 못 담는 노드(short=1)의 기대 노드당 프로세스 -- 고른 집합의 최솟값이 잡 전체 값이라, 큰 순으로 고르면 그 최솟값이 가장 크다.
        expected = per_node if not short else (default_per_node if cap is None else cap)
        return (short, full, -expected, 1 if cap is None else 0, used, n)
    keys = {n: key(n) for n in nodes}
    chosen = sorted(nodes, key=keys.__getitem__)[:count]
    if not strict or not set_ties:
        return sorted(chosen)
    # 집합 동점 규칙(docstring) -- keys[n] = (short, full, -기대값, 모름, 예약, 이름)
    head = [n for n in chosen if keys[n][0] == 0]
    k = len(chosen) - len(head)
    if k == 0:
        return sorted(chosen)
    m = min(-keys[n][2] for n in chosen if keys[n][0] == 1)
    pool = [n for n in nodes if keys[n][0] == 1 and -keys[n][2] >= m]
    tail = sorted(pool, key=lambda n: (keys[n][3], keys[n][2], keys[n][4], n))[:k]
    return sorted(head + tail)


def batch_limit(default, override, hi):
    """정책 기본값(default)·배치 지정 상한(override, 정책 행의 override_* 칸)·위생 상한(hi) -> 배치가 지정한 값이 올라갈 수
    있는 끝(실효 배치 지정 상한, 2026-12-15). 화면 「정책 상한」이 이 값이다.
    - override None = 기본값과 같음(NULL -- 따로 정하지 않음).
    - override 가 int 가 아니거나(bool 은 Python 에서 int 의 하위형이라 따로 막는다) 1 미만이거나 hi 초과 = **변조**(PUT 은
      ge=1·le=hi 로 막는다 -- DB 가 신뢰 경계라 무검증 쓰기를 전제한다) -> PlacementError("invalid_policy"). 조용히 기본값으로
      접지 않는다(planner invalid_node_count 관례 -- 변조 증거를 삼키지 않는다). 상한 없는 변조값(10**6)이 상한이 되면 CPU 상한을
      모르는 동안 계획된 잡이 사전 점검까지 돈 뒤 빌더 ValueError 로 불투명하게 끝났을 것이다.
    - override < 기본값 = 기본값(단조): 지정한 배치가 비운 배치보다 덜 받는 역전을 막는다(PUT 은 그런 값을 422 로 막는다 --
      ControlRepository.upsert_policy).
    hi: 노드 = INT4_MAX, 프로세스 = MAX_PROCESSES_PER_WORKER. 프런트 lib/fanoutLimits.batchLimit 이 미러이고, 공용 사례
    frontend/src/lib/fanoutLimitCases.json 을 tests/test_fanout_limit_contract.py 와 fanoutLimits.test.ts 가 함께 읽는다.
    기본값 칸 자체의 변조 검증은 아직 없다(BACKLOG)."""
    if override is None:
        return default
    if not isinstance(override, int) or isinstance(override, bool) or not 1 <= override <= hi:
        raise PlacementError("invalid_policy", "override out of range")
    return override if override > default else default


def _fanout_step(default, asked, override, hi, *, allow_batch_limit):
    """노드·프로세스 한 칸의 정책 단계 -> (한도, 출처 kind, 정책 단계 뒤 값 | None(지정 없음)). resolve_fanout docstring 의
    세 갈래. batch_limit 은 배치 자식이 지정했을 때만 평가한다 -- 변조된 override 가 단건·비지정 계획까지 막지 않게."""
    if asked is None:
        return default, "default", None
    if allow_batch_limit:
        limit = batch_limit(default, override, hi)
        return limit, "batch", min(asked, limit)
    return default, "default", min(asked, default)


def resolve_fanout(policy, candidates, *, priority, requested_node_count=None,
                   requested_procs_per_node=None, node_cpu_caps=None, node_load=None,
                   allow_batch_limit=False):
    """정책·지정 -> 큐·우선순위·노드 수·프로세스 수 + **실제로 쓸 노드**(candidates).

    정책 단계(2026-12-15 -- 정책 기본값·배치 지정 상한, 모듈 docstring). 노드·프로세스 각각:
    - 지정 없음(None) -> 한도 = 정책 기본값(노드 = min(후보, max_nodes), 프로세스 = procs_per_node). kind "default".
    - 지정 있음 + 배치 자식(allow_batch_limit=True -- planner 가 bool(req.get("batch_id")) 로 넘긴다) -> 한도 =
      batch_limit(기본값, override, 위생 상한), 적용 = min(지정, 한도). kind "batch".
    - 지정 있음 + 배치 자식 아님 -> 한도 = 기본값, 적용 = min(지정, 기본값). kind "default". 단건 RequestBody 에는 칸이 없어
      이 갈래는 변조·시험 경로다 -- 단건은 언제나 정책 기본값을 넘지 않는다(정책 화면 문구 「단건 작업은 기본값」의 근거).
    노드 한도는 nsync 면 **면당**(소스·목적지 각각)이다. 노드 수는 언제나 min(len(후보), 한도)라 후보 수를 넘지 않는다(반친화
    required 의 전제 -- execution_manifests._worker_affinity).

    CPU 상한 모름 규칙(2026-12-15, 프로세스만): 정책 단계 뒤 per_node 가 기본값보다 크면 (a) _pick_nodes 가 상한 모름 노드를
    「못 담음」으로 쳐서 뒤로 미루고(잡 전체 값이 같은 집합 동점에서는 상한을 아는 노드가 이긴다 -- 양면 후보가 겹치는 nsync 는
    빼고, _pick_nodes docstring 「집합 동점 규칙」), (b) 고른 노드 중 하나라도 상한이 None 이면 per_node 를 기본값으로 접는다(kind
    "cpu_unknown"). 집합은 다시 고르지 않는다 -- 줄이기만이라 「상한을 본 집합 == 굳힌 집합」이 유지된다. 이유: 모름은
    fail-open(클램프 안 함)인데, 그 상한이 예전엔 감사된 기본값이었고 이제는 배치 지정 상한(≤1024)이라 모름 노드에 기본값보다
    큰 코어를 요청하면 gang 이 Pending 에 머문다. per_node ≤ 기본값이면 지금과 같다(모름 = 담음 쪽). 노드 수에는 이 규칙이 없다
    (노드가 늘어도 워커당 코어는 per_node).

    자르기를 여기서 하는 이유(2026-10-16): 노드당 프로세스의 CPU 상한은 실제로 고른 노드들의 최솟값이어야 한다(슬롯은
    전 워커가 같은 값 -- hostfile slots). planner 가 따로 자르면 상한을 본 노드 집합과 굳힌 노드 집합이 갈라질 수 있다.
    고르는 순서는 _pick_nodes(상한 충족 → 남은 여유 충족 → DMS 예약 코어 적은 순 → 이름) -- 예전의 이름순 앞 N대 고정은 워커 CPU 요청과
    겹쳐 노드가 놀아도 같은 노드에 줄을 세웠다(2026-10-16 리뷰). nsync 는 면마다 따로 고른다.
    node_cpu_caps: {노드: 상한 | None}(select_tool_and_candidates). None·키 부재 = 모름 = 클램프 안 함(fail-open) --
    worker_pool 에 cpu_cap_known=False 로 남는다. node_load: {노드: DMS 예약 코어}(dms_node_load) -- None·키 부재 = 0.

    반환은 worker_pool 에 그대로 실린다(화면 jobTool.toolSummary·fanoutNotes): procs_per_node(실제), procs_per_node_requested
    (정책 단계·CPU 모름 접기 뒤, CPU 클램프 전 -- stepper._clamp_to_node_cpu 가 이 뜻으로 다시 쓴다), node_cpu_caps(고른 노드만),
    cpu_cap_known, 그리고 fanout_limits(2026-12-15 -- 줄어든 단계의 기록, 키 하나로 묶는다: 기존 procs_per_node_requested 와
    한 글자 차이 키를 만들지 않으려고):
      {"policy": 정책 행 tool(TOOL_TO_POLICY 이름),
       "procs_per_node": {"asked": 지정 | None, "limit": 그 단계에서 쓴 정책 수, "kind": "default"|"batch"|"cpu_unknown"},
       "nodes": {"asked": 지정 | None, "limit": 정책 수, "kind": "default"|"batch", "per_side": nsync 여부}}
    cpu_unknown 의 limit 은 접은 값 = 정책 기본값이다. dms_node_load·stepper 는 이 키를 보지 않는다(stepper 재클램프는
    {**wp} 로 보존). kind 어휘는 포탈 jobTool 이 단계 줄을 그리는 열쇠라 공용 사례 frontend/src/lib/fanoutLimitCases.json 의
    "kinds" 에 면별로 있다 -- 이 함수가 실제로 내는 kind 가 그 목록과 정확히 같은지 tests/test_fanout_limit_contract.py 가 본다
    (2026-12-15 dms-ssc 이식 검토: 서버 이름만 바뀌면 포탈이 그 줄을 조용히 생략했다)."""
    if policy is None:
        raise PlacementError("missing_policy")
    if not policy.get("enabled"):
        raise PlacementError("policy_disabled")
    default_nodes = policy["max_nodes"]
    default_per_node = policy["procs_per_node"]
    # 정책 단계 -- 지정(요청 payload)은 한도 안에서만 적용된다. None(미지정)은 정책 기본값 -- null≠0. 정책 dict 는 .get() 으로
    # 읽는다(배포 전 행·시험 픽스처에는 새 칸이 없다 = NULL = 기본값과 같음).
    node_limit, node_kind, node_after = _fanout_step(
        default_nodes, requested_node_count, policy.get("override_max_nodes"), INT4_MAX,
        allow_batch_limit=allow_batch_limit)
    max_nodes = node_limit if node_after is None else node_after
    ppn_limit, ppn_kind, ppn_after = _fanout_step(
        default_per_node, requested_procs_per_node, policy.get("override_max_procs_per_node"),
        MAX_PROCESSES_PER_WORKER, allow_batch_limit=allow_batch_limit)
    per_node = ppn_limit if ppn_after is None else ppn_after
    clamped = _clamp_priority(priority, policy["max_priority"])
    common = {"queue": policy["queue"], "priority_class": PRIORITY_CLASS[clamped]}
    all_caps = node_cpu_caps or {}
    pick = {"per_node": per_node, "caps": all_caps, "load": node_load or {},
            "default_per_node": default_per_node}
    if "primary" in candidates:
        node_count = min(len(candidates["primary"]), max_nodes)
        chosen = {"primary": _pick_nodes(candidates["primary"], node_count, **pick)}
        counts = {"node_count": node_count}
    else:
        source_count = min(len(candidates["source"]), max_nodes)
        destination_count = min(len(candidates["destination"]), max_nodes)
        # 집합 동점 규칙은 양면 후보가 겹치지 않을 때만(_pick_nodes docstring) -- 겹치면 아는 노드를 고르다 양면이 같은 노드를
        # 뽑아 그 상한을 나눌 수 있다(잡 전체 값이 준다). 그때는 예전 탐욕 그대로다. 겹침은 드물다: 두 면을 다 담는 노드가 dsync
        # 도 준비돼 있으면 _select 가 dsync 를 고르므로, nsync 후보가 겹치는 것은 dsync 도구만 준비 안 된 그런 노드가 있을 때뿐이다.
        pick["set_ties"] = not set(candidates["source"]) & set(candidates["destination"])
        chosen = {"source": _pick_nodes(candidates["source"], source_count, **pick),
                  "destination": _pick_nodes(candidates["destination"], destination_count, **pick)}
        counts = {"source_count": source_count, "destination_count": destination_count,
                  "node_count": source_count + destination_count}
    # 상한을 보는 집합 == 굳히는 집합(chosen) -- 이 아래는 chosen 만 본다.
    workers = [n for nodes in chosen.values() for n in nodes]
    caps = {n: all_caps.get(n) for n in workers}
    # CPU 상한 모름 규칙(docstring): 기본값 위로 올린 값은 고른 노드의 상한을 모두 알 때만 -- 하나라도 모르면 기본값으로 접는다.
    if per_node > default_per_node and any(c is None for c in caps.values()):
        per_node = default_per_node
        ppn_limit, ppn_kind = default_per_node, "cpu_unknown"
    requested_per_node = per_node
    limit = per_node_limit(workers, caps)
    if limit is not None:
        # eligible_nodes 가 상한 < 1 노드를 이미 뺐으니 여기 0 은 한 노드에 워커가 둘(nsync 양면)인데 1코어뿐인 경우다.
        if limit < 1:
            raise PlacementError("node_cpu_insufficient")
        per_node = min(per_node, limit)
    fanout_limits = {
        "policy": policy.get("tool"),
        "procs_per_node": {"asked": requested_procs_per_node, "limit": ppn_limit, "kind": ppn_kind},
        "nodes": {"asked": requested_node_count, "limit": node_limit, "kind": node_kind,
                  "per_side": "primary" not in candidates},
    }
    return {**common, **counts, "candidates": chosen,
            "process_count": counts["node_count"] * per_node,
            "procs_per_node": per_node, "procs_per_node_requested": requested_per_node,
            "node_cpu_caps": caps, "cpu_cap_known": all(c is not None for c in caps.values()),
            "fanout_limits": fanout_limits}
