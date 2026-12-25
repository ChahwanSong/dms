"""controller 숙주: 재시작 가능한 run_once 루프들을 리더 리스 아래에서 반복 실행."""
import sys
import time
from dataclasses import dataclass
from typing import Callable

from .artifact_base import NodeNameResolver, controller_check_once
from .artifact_expiry import INTERVAL_SECONDS as ARTIFACT_EXPIRY_INTERVAL_SECONDS, ArtifactExpirer
from .batch_deleter import (COMPONENT as BATCH_DELETE_COMPONENT, INTERVAL_SECONDS as BATCH_DELETE_INTERVAL_SECONDS,
                            BatchDeleter)
from .batch_orchestrator import BatchOrchestrator
from .batch_round_prune import INTERVAL_SECONDS as BATCH_ROUND_PRUNE_INTERVAL_SECONDS, BatchRoundPruner
from .batch_scheduler import BatchScheduler
from .build_watcher import BuildWatcher
from .config import Settings
from .db import utc_now_iso
from .domain import DataJobState
from .execution import StubExecutionAdapter
from .job_reclaim import INTERVAL_SECONDS as JOB_RECLAIM_INTERVAL_SECONDS, JobReclaimer
from .k8s_inventory import prune_runs_once, run_inventory_once
from .node_forget import forget_absent_nodes_once
from .planner import Planner
from .pod_gc import PodGarbageCollector
from .reconciler import reconcile_storages_once
from .repositories import Repositories
from .request_purger import RequestPurger
from .retention import prune_agent_reports_once, prune_events_once
from .rollout_watcher import RolloutWatcher
from .stepper import JobStepper


@dataclass
class Loop:
    name: str
    interval_seconds: int
    fn: Callable[[], object]


def build_loops(settings: Settings, repos: Repositories, *,
                execution_adapter=None, build_runner=None,
                rollout_runner=None, purge_runner=None, node_lister=None) -> list[Loop]:
    adapter = execution_adapter if execution_adapter is not None else StubExecutionAdapter()
    controller_node = NodeNameResolver(rollout_runner, "app.kubernetes.io/name=dms-controller")
    pod_gc = PodGarbageCollector(repos, adapter, after_seconds=settings.pod_gc_after_seconds,
                                 build_runner=build_runner, vcjob_ttl_seconds=settings.vcjob_ttl_seconds)
    job_reclaimers = [JobReclaimer(repos, adapter, kind) for kind in ("vcjob", "pod")]    # 한 번만 만든다 -- 무엇을 봤는지와 백오프를 기억한다

    def _stepper_step():
        JobStepper(repos, adapter, settings=settings).run_once()
        for job_id in repos.data_jobs.expire_previews(now_iso=utc_now_iso()):
            job = repos.data_jobs.get_job(job_id)
            repos.requests.finalize_from_job(
                job["request_id"], DataJobState.PREVIEW_EXPIRED,
                reason_code="preview_expired", actor="stepper")
        # 고아 복구: 잡은 터미널인데 request가 크래시 등으로 비터미널로 남은 경우.
        # finalize_from_job은 idempotent(이미 터미널이면 no-op)라 안전하게 재호출
        # 가능. 슬라이스 24 §2.3: 스윕은 오래된순 200건 상한(리포지토리 몫)이고,
        # 독 행 하나가 나머지 199건을 영구히 굶기지 않도록 행 단위로 격리한다 --
        # 실패 행은 이벤트로 남고 다음 틱에 멱등 재시도된다. 0건 스윕은 정상값이라
        # 아무것도 기록하지 않는다(0 을 실패로 위장하지 않는다).
        for orphan in repos.data_jobs.terminal_jobs_with_live_request():
            try:
                job = repos.data_jobs.get_job(orphan["job_id"])
                # 취소·만료된 잡은 잡의 사유를 물려준다(2026-12-12): 배치 취소·일시중단은 잡을 Cancelled 로 쓴 뒤 k8s 를 오가고 요청을 끝내는데,
                # 그 사이 이 스윕이 orphan_recovery 로 먼저 끝내면 「왜 취소됐나」가 요청에서 사라졌다(일시중단이면 화면이 Stopped 로
                # 그릴 근거다). 만료(2026-12-25)도 같다: preview_expired 여야 중단과 겹친 만료가 재시작에서 빠지지 않는다. 다른 종단은 종전
                # 그대로다.
                own = ((job or {}).get("reason_code") if orphan["state"] in
                       (DataJobState.CANCELLED.value, DataJobState.PREVIEW_EXPIRED.value) else None)
                repos.requests.finalize_from_job(
                    orphan["request_id"], DataJobState(orphan["state"]),
                    reason_code=own if own is not None else "orphan_recovery",
                    summary=(job or {}).get("result_summary"), actor="stepper")
            except Exception as exc:
                repos.observability.record_event(
                    component="stepper", severity="error",
                    event_type="orphan_recovery_failed",
                    message=f"{type(exc).__name__}: {exc}"[:500],
                    request_id=orphan["request_id"])

    def _retention_step():
        # events는 보존일로 지운다(state_transitions 는 시간으로 지우지 않고 요청 삭제 때만 함께 지워진다 --
        # repositories/request_purges.py) -- 같은 성격의 배치 삭제이니 agent_reports 정리와 같은 루프에 묶는다
        # (새 루프를 만들지 않는다).
        prune_agent_reports_once(repos, retention_days=settings.agent_report_retention_days)
        prune_events_once(repos, retention_days=settings.event_retention_days)
        # k8s 동기화 이력(2026-10-25): 보존일보다 오래된 종단 run. 등록된 클러스터는 최근 50건·마지막 성공 run 을 남기고,
        # 지운 클러스터의 run 은 보존일이 지나면 전부(2026-11-11).
        prune_runs_once(repos, retention_days=settings.k8s_sync_run_retention_days)
        # 노드 기록 자동 정리(2026-11-25, node_forget.py -- 기본 꺼짐 DMS_AGENT_NODE_FORGET_SECONDS=0): **맨 끝** -- k8s 조회
        # 실패가 위의 prune 들을 막지 않는다. 오래 보고가 없고 k8s 에 그 Node 가 더는 없을 때만 지운다(모름 = 안 지움).
        # node_lister 가 없으면(기존 호출자·테스트) 후보가 있어도 「모름」으로 끝난다. 새 루프를 만들지 않는다(같은 정리 계열).
        forget_absent_nodes_once(repos, settings, node_lister)

    loops = [
        Loop("planner", settings.planner_interval_seconds,
             lambda: Planner(repos, settings=settings).run_once()),
        Loop("job-stepper", settings.stepper_interval_seconds, _stepper_step),
        Loop("storage-reconciler", settings.reconcile_interval_seconds,
             lambda: reconcile_storages_once(
                 repos, stale_seconds=settings.agent_report_stale_seconds)),
        Loop("retention", settings.retention_interval_seconds, _retention_step),
        # 배치 스케줄러(2026-11-16, batch_scheduler.py): 오케스트레이터 **앞** -- 같은 패스에서 방금 되살린 배치를 오케스트레이터가
        # 바로 굴린다. 간격은 새 설정 키 없이 오케스트레이터와 같다(같은 배치 계열 -- 운영자가 따로 튜닝할 값이 아니다). 별도
        # 루프인 이유: 스케줄러 예외가 오케스트레이터 틱을 막지 않게(run_all_once 의 루프별 격리). DB 전용이라 runner 가 없어도
        # 넣는다. 발사는 스케줄 CAS 라 리스가 겹쳐도 같은 슬롯을 두 번 쏘지 않는다.
        Loop("batch-scheduler", settings.batch_orchestrator_interval_seconds,
             lambda: BatchScheduler(repos, settings=settings).run_once()),
        Loop("batch-orchestrator", settings.batch_orchestrator_interval_seconds,
             lambda: BatchOrchestrator(repos, settings=settings, execution_adapter=adapter).run_once()),
        # 배치 단위 백그라운드 삭제(2026-11-19, batch_deleter.py): API 가 세운 묘비(Deleting + batch_deletions)를 청크로 지운다. **조건
        # 없이** 넣는다 -- 사람이 시작한 삭제라 반드시 끝나야 한다(purge_runner 가 없어도 아웃박스만 쌓이고 파일·파드 정리는 그
        # 루프가 배선될 때 한다). DB 전용 -- 틱 예산 2초 < 리스 max(5*3, 30)=30초.
        Loop(BATCH_DELETE_COMPONENT, BATCH_DELETE_INTERVAL_SECONDS,
             lambda: BatchDeleter(repos, settings=settings).run_once()),
        # 끝난 잡이 남긴 객체(2026-12-25, job_reclaim.py): 잡을 끝내며 한 회수가 실패한 rm·sync 를 다시 지운다. 틱 예산 5초씩.
        # 점검 파드는 따로 돈다 -- 그쪽이 아무리 밀려도 데이터를 쓰는 vcjob 의 회수를 늦추지 않게.
        *(Loop(r.component, JOB_RECLAIM_INTERVAL_SECONDS, r.run_once) for r in job_reclaimers),
        Loop("pod-gc", settings.pod_gc_interval_seconds, pod_gc.run_once),
        # 슬라이스 18(설계 §2.4c): 컨트롤러 관점의 아티팩트 base 검증. 간격은 새
        # 설정 키를 만들지 않고 storage-reconciler 와 같은 값을 쓴다 -- 같은
        # "증거 신선도" 계열이고 운영자가 따로 튜닝할 값이 아니다. 2026-11-23: 점검 노드도
        # 남긴다(env DMS_NODE_NAME → 없으면 자기 파드 조회, 리졸버가 캐시 -- 루프마다 새로 만들지 않는다).
        Loop("artifact-base-check", settings.reconcile_interval_seconds,
             lambda: controller_check_once(repos, settings, node_name=controller_node.get())),
        # k8s 인벤토리(2026-10-25 dms-k8s 설계 §4.5, k8s_inventory.py): 에이전트가 올린 동기화 결과의 적용·기한 만료·지운
        # 클러스터 정리. DB 전용(외부 API 를 부르지 않는다) -- 틱 예산 10초 < 리스 max(10*3, 30)=30초.
        Loop("k8s-inventory", settings.k8s_inventory_interval_seconds,
             lambda: run_inventory_once(repos, settings)),
    ]
    # build_runner가 없으면(stub조차 배선되지 않은 기존 호출자) 루프를 아예 넣지 않는다 --
    # None을 넘겨 매 틱마다 AttributeError로 죽게 두지 않기 위해서다.
    if build_runner is not None:
        loops.append(Loop("build-watcher", settings.build_watcher_interval_seconds,
                          lambda: BuildWatcher(
                              repos, build_runner,
                              timeout_seconds=settings.build_timeout_seconds,
                              # 슬라이스 21 §2.5: 프로브 대기 상한 -- 이게 없으면
                              # Pending 빌드가 프로브 영구 오류 시 갇힌다.
                              preflight_timeout_seconds=(
                                  settings.build_preflight_timeout_seconds),
                          ).run_once()))
    # rollout_runner가 없으면(기존 호출자) 루프를 아예 넣지 않는다 --
    # build-watcher와 같은 하위호환 규칙이다.
    if rollout_runner is not None:
        loops.append(Loop("rollout-watcher", settings.rollout_interval_seconds,
                          lambda: RolloutWatcher(
                              repos, rollout_runner,
                              timeout_seconds=settings.rollout_timeout_seconds
                          ).run_once()))
    # 요청 삭제 정리(2026-10-08, request_purger.py): 삭제한 요청의 남은 파드·결과 파일. purge_runner 가 없으면
    # (기존 호출자) 넣지 않는다 -- build-watcher 와 같은 하위호환 규칙. 틱 예산 20s < 리스 max(15*3, 30)=45s.
    if purge_runner is not None:
        loops.append(Loop("request-purge", settings.request_purge_interval_seconds,
                          lambda: RequestPurger(repos, purge_runner, settings=settings).run_once()))
        # 결과 파일 자동 만료(2026-10-26, artifact_expiry.py): 고르고 표시하고 정리 아웃박스에 맡기기만 한다 -- 실제 정리는
        # 위 request-purge 루프다. 그래서 같은 조건(purge_runner)에서만 넣는다(정리 루프 없이 표시만 찍으면 열람은 410 인데
        # 파일은 영원히 남는다). DB 전용 -- 리스 max(300*3, 30)=900s.
        loops.append(Loop("artifact-expiry", ARTIFACT_EXPIRY_INTERVAL_SECONDS,
                          lambda: ArtifactExpirer(repos, settings=settings).run_once()))
        # 배치 스케줄 회차 보존 정리(2026-11-16, batch_round_prune.py): 스케줄이 있는 배치의 오래된 회차 자식을 고르고 요청 삭제
        # 몸통(_purge_locked, 요약 감사)에 맡기기만 한다 -- 파일·파드 정리는 위 request-purge 루프다. 그래서 같은 조건(purge_runner)
        # 에서만 넣는다(artifact-expiry 와 같은 판단). DB 전용 -- 리스 max(30*3, 30)=90s.
        loops.append(Loop("batch-round-prune", BATCH_ROUND_PRUNE_INTERVAL_SECONDS,
                          lambda: BatchRoundPruner(repos, settings=settings).run_once()))
    return loops


def run_all_once(loops: list[Loop], repos: Repositories, holder: str) -> dict[str, str]:
    results: dict[str, str] = {}
    for loop in loops:
        # 슬라이스 22 §2.5 규약: 리스 획득은 **의도적으로** per-loop try 밖이다.
        # 여기의 DB 죽음(transaction 의 BEGIN)은 재연결 + 1회 재시도(db.py §2.3)
        # 로 같은 틱에서 복구되고, 재연결조차 실패하는 지속 장애면 예외가 그대로
        # 전파돼 프로세스가 죽는다 -- 컨트롤러엔 HTTP 헬스가 없으므로 이
        # crash-restart 가 api 자기 종료(§2.4)의 동등물이다. try 안으로 옮기는
        # 리팩터링 금지: 옮기면 지속 장애가 "error 결과로 접혀 조용히 도는
        # 정지"가 된다(test_persistent_lease_death_still_crashes_the_controller
        # 가 이 규약의 집행부다).
        acquired = repos.control.try_acquire_lease(
            f"loop:{loop.name}", holder,
            lease_seconds=max(loop.interval_seconds * 3, 30))
        if not acquired:
            results[loop.name] = "skipped_lease"
            continue
        try:
            loop.fn()
            results[loop.name] = "ok"
        except Exception as exc:  # 한 루프의 실패가 다른 루프를 죽이지 않는다
            print(f"loop {loop.name} failed: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            results[loop.name] = f"error:{type(exc).__name__}"
    return results


def run_forever(settings: Settings, repos: Repositories, holder: str,
                *, sleep=time.sleep, execution_adapter=None,
                build_runner=None, rollout_runner=None, purge_runner=None,
                node_lister=None) -> None:
    loops = build_loops(settings, repos,
                        execution_adapter=execution_adapter, build_runner=build_runner,
                        rollout_runner=rollout_runner, purge_runner=purge_runner,
                        node_lister=node_lister)
    next_due = {loop.name: 0.0 for loop in loops}
    while True:
        now = time.monotonic()
        for loop in loops:
            if now < next_due[loop.name]:
                continue
            run_all_once([loop], repos, holder)
            next_due[loop.name] = now + loop.interval_seconds
        sleep(1)
