import argparse
import os
import socket
import sys

from .config import AgentSettings, Settings, SettingsError


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="dms")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database schema")
    sub.add_parser("api", help="run the API server")
    controller = sub.add_parser("controller", help="run controller loops")
    controller.add_argument("--once", action="store_true")
    agent = sub.add_parser("agent", help="run the node agent")
    agent.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "agent":
        try:
            agent_settings = AgentSettings.from_env(os.environ)
        except SettingsError as e:
            for problem in e.problems:
                print(f"settings error: {problem}", file=sys.stderr)
            return 2
        from .agent import runner
        runner.run_loop(agent_settings, once=args.once)
        return 0

    try:
        settings = Settings.from_env(os.environ)
    except SettingsError as e:
        for problem in e.problems:
            print(f"settings error: {problem}", file=sys.stderr)
        return 2

    from .db import Database
    db = Database.connect(settings.database_url)

    if args.command == "migrate":
        from .migrations import migrate
        migrate(db)
        print("migrated")
        return 0

    if args.command == "api":
        import uvicorn
        from .api.app import create_app
        # start_base_monitor: API 자체 artifact base 점검·시작 게이트(api/base_monitor.py)는 실 서버에서만 돈다 --
        # 테스트의 create_app 은 미시작(test_cli 가 이 배선을 고정한다).
        uvicorn.run(create_app(settings, db, start_base_monitor=True), host=settings.api_host,
                    port=settings.api_port)
        return 0

    if args.command == "controller":
        from .controller import build_loops, run_all_once, run_forever
        from .repositories import Repositories
        from . import wiring
        from .wiring import (build_build_runner, build_execution_adapter,
                             build_identity_resolver, build_purge_runner,
                             build_rollout_runner)
        repos = Repositories(db)
        # 슬라이스 22 §2.6: 컨트롤러도 재연결 흔적을 남긴다(api 와 같은 훅).
        # 모듈 속성으로 호출한다 -- 테스트가 monkeypatch 로 배선을 스파이할 수
        # 있어야 하고, from-import 로 묶으면 그 시점에 이름이 고정돼 안 통한다.
        wiring.wire_reconnect_event(db, repos)
        # 리스 holder 는 파드마다 달라야 한다(2026-12-07, stepper claim 기아 수정과 함께). 이미지 ENTRYPOINT·매니페스트
        # command 가 exec 형식이라 모든 컨트롤러 파드가 PID 1 이다 -- 예전 controller-{pid} 는 어느 파드나 controller-1 이라
        # (같은 holder 는 control.py 의 리스 갱신을 늘 통과한다), 롤아웃이 겹치는 동안(maxSurge 1) 두 파드가 같은 holder 로
        # 리스를 함께 통과해 같은 루프(stepper 의 제출 포함)를 동시에 돌았다. k8s 파드의 hostname 은 파드 이름이다(컨트롤러는
        # hostNetwork 가 아니다). 같은 파드 안의 컨테이너 재시작은 hostname·PID 1 이 그대로라 자기 리스를 곧바로 되찾는다
        # (프로세스마다 난수를 붙이면 재시작마다 리스 만료까지 쉰다). 대가: 파드가 새로 만들어질 때마다(롤아웃·rollout restart·
        # delete pod·축출) 새 파드는 각 루프에서 옛 파드의 마지막 리스(controller.run_all_once 의 max(interval×3, 30)s)가 만료될
        # 때까지 skipped_lease 이고, 다시 시도하는 것도 그 루프 간격마다다(run_forever 의 next_due). 옛 PID 1 파드는 SIGTERM 을
        # 무시해 유예 30s 동안 옛 코드로 계속 돈다 -- 실제 공백은 SIGKILL 뒤 최대 「리스 + 간격」: 기본값으로 리스 30s 루프
        # (간격 ≤ 10s -- planner·stepper·batch-*·rollout-watcher) 약 35~40s, request-purge·build-watcher 약 1분, reconciler·
        # artifact-base-check·batch-round-prune 약 2분, pod-gc 약 40분, retention 약 4시간(같은 holder 였던 예전에는 0 -- 대신
        # 겹치는 동안 두 파드가 같은 루프를 돌았다). 데이터 영향은 없다(정리·갱신이 늦을 뿐). deploy/README.md §12e-3, 줄이는 방안은
        # BACKLOG 「stepper claim 순환 후속」. 모듈 속성 호출이라 시험이 monkeypatch 로 바꿀 수 있다(from-import 금지).
        holder = f"controller-{socket.gethostname()}-{os.getpid()}"
        identity_resolver = build_identity_resolver(settings)
        execution_adapter = build_execution_adapter(settings, repos)
        build_runner = build_build_runner(settings, repos)
        rollout_runner = build_rollout_runner(settings)
        # 요청 삭제 정리(2026-10-08): 이 배선이 빠지면 request-purge 루프가 등록되지 않아 삭제한 요청의 파드·
        # 결과 파일이 영원히 남는다(test_cli 가 request-purge=ok 로 고정).
        purge_runner = build_purge_runner(settings, repos)
        # 노드 기록 자동 정리(2026-11-25, node_forget.py)의 k8s Node 목록 -- api 의 no_proxy 힌트와 같은 조회(스텁 백엔드는
        # 빈 목록 = 「모름」이라 아무것도 지우지 않는다). 모듈 속성 호출(위 wire_reconnect_event 와 같은 스파이 관례).
        node_lister = wiring.build_node_lister(settings)
        if args.once:
            loops = build_loops(settings, repos, identity_resolver=identity_resolver,
                                execution_adapter=execution_adapter,
                                build_runner=build_runner,
                                rollout_runner=rollout_runner,
                                purge_runner=purge_runner,
                                node_lister=node_lister)
            results = run_all_once(loops, repos, holder)
            print(" ".join(f"{k}={v}" for k, v in results.items()))
            return 0
        run_forever(settings, repos, holder, identity_resolver=identity_resolver,
                    execution_adapter=execution_adapter, build_runner=build_runner,
                    rollout_runner=rollout_runner, purge_runner=purge_runner,
                    node_lister=node_lister)
        return 0

    return 2
