import pytest
from dms.cli import main
from dms.db import Database


def test_migrate_command(tmp_path, monkeypatch):
    monkeypatch.setenv("DMS_DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    monkeypatch.setenv("DMS_ADMIN_TOKEN", "a")
    monkeypatch.setenv("DMS_SESSION_SECRET", "s")
    assert main(["migrate"]) == 0
    db = Database.connect(f"sqlite:///{tmp_path}/cli.db")
    assert db.query_one("SELECT version FROM schema_migrations")["version"] == "0001-initial"


def test_migrate_fails_closed_on_bad_settings(monkeypatch, capsys):
    monkeypatch.delenv("DMS_DATABASE_URL", raising=False)
    monkeypatch.setenv("DMS_SHARED_TOKEN", "CHANGE_ME")
    monkeypatch.setenv("DMS_ADMIN_TOKEN", "a")
    monkeypatch.setenv("DMS_SESSION_SECRET", "s")
    assert main(["migrate"]) == 2
    err = capsys.readouterr().err
    assert "DMS_DATABASE_URL" in err and "DMS_SHARED_TOKEN" in err


def test_unknown_command(capsys):
    with pytest.raises(SystemExit):
        main(["frobnicate"])


def test_controller_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DMS_DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    monkeypatch.setenv("DMS_ADMIN_TOKEN", "a")
    monkeypatch.setenv("DMS_SESSION_SECRET", "s")
    assert main(["migrate"]) == 0
    assert main(["controller", "--once"]) == 0
    out = capsys.readouterr().out
    assert "storage-reconciler=ok" in out and "retention=ok" in out
    # I4: cli.py가 build_build_runner(settings)로 만든 러너(기본 execution_backend=
    # "stub"이면 StubBuildRunner, None이 아니다)를 build_loops에 실제로 넘기는지 --
    # 이 배선이 빠지면 build-watcher 루프가 아예 등록되지 않아 모든 빌드가 Pending에
    # 영구히 남는데, 이 어서션이 없으면 그 회귀를 잡을 방법이 없었다.
    assert "build-watcher=ok" in out
    # 같은 이유의 배선 가드: cli.py가 build_rollout_runner(settings)를 만들어
    # build_loops에 넘기지 않으면 rollout-watcher 루프가 등록되지 않아 포탈이
    # 만든 릴리스가 영원히 Pending에 남는다.
    assert "rollout-watcher=ok" in out
    # 요청 삭제 정리(2026-10-08): cli.py 가 build_purge_runner 를 build_loops 에 넘기지 않으면 request-purge 루프가
    # 없어 삭제한 요청의 파드·결과 파일이 영원히 남는다.
    assert "request-purge=ok" in out
    # 결과 파일 자동 만료(2026-10-26): purge_runner 가 있을 때만 조립된다 -- 같은 배선이 빠지면 보존 정책이 조용히 꺼진다.
    assert "artifact-expiry=ok" in out
    # 회차 보존 정리(2026-11-16): 같은 purge_runner 조건 -- 배선이 빠지면 스케줄 배치의 자식이 끝없이 쌓인다.
    assert "batch-round-prune=ok" in out
    # 배치 단위 백그라운드 삭제(2026-11-19): 조건 없이 조립 -- 빠지면 묘비(「삭제 중」) 배치가 영원히 끝나지 않는다.
    assert "batch-delete=ok" in out
    # 끝난 잡(성공 제외)의 남은 객체 회수(2026-12-25): 빠지면 잡을 끝내며 한 삭제가 실패한 rm·sync 가 끝까지 돈다.
    assert "job-reclaim=ok" in out and "job-reclaim-pods=ok" in out
    # k8s 인벤토리(2026-10-25): 에이전트가 올린 동기화 결과를 적용하는 루프 -- 빠지면 결과가 received 로 영원히 쌓인다.
    assert "k8s-inventory=ok" in out


def test_agent_once_uses_agent_settings(monkeypatch):
    called = {}

    def fake_run_loop(settings, *, once):
        called["node"] = settings.node_name
        called["once"] = once

    monkeypatch.setenv("DMS_AGENT_API_URL", "http://api")
    monkeypatch.setenv("DMS_AGENT_NODE_NAME", "node-x")
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    monkeypatch.delenv("DMS_DATABASE_URL", raising=False)  # 서버 설정 없이도 동작해야 함
    monkeypatch.setattr("dms.agent.runner.run_loop", fake_run_loop)
    from dms.cli import main as cli_main
    assert cli_main(["agent", "--once"]) == 0
    assert called == {"node": "node-x", "once": True}


def test_agent_fails_closed_on_bad_settings(monkeypatch, capsys):
    monkeypatch.delenv("DMS_AGENT_API_URL", raising=False)
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    from dms.cli import main as cli_main
    assert cli_main(["agent", "--once"]) == 2
    assert "DMS_AGENT_API_URL" in capsys.readouterr().err


def test_controller_once_wires_the_reconnect_event_hook(tmp_path, monkeypatch):
    # 슬라이스 22 §2.6: api(create_app)와 같은 훅이 controller 경로에도 배선되는지.
    # main() 이 만드는 Database 는 밖에서 못 잡으므로 wiring 함수 호출 자체를
    # 스파이한다 -- cli 는 wire_reconnect_event 를 .wiring 모듈에서 호출 시점에
    # 읽기 때문에 monkeypatch 가 통한다.
    monkeypatch.setenv("DMS_DATABASE_URL", f"sqlite:///{tmp_path}/c.db")
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    monkeypatch.setenv("DMS_ADMIN_TOKEN", "a")
    monkeypatch.setenv("DMS_SESSION_SECRET", "s")
    assert main(["migrate"]) == 0
    import dms.wiring as wiring
    real = wiring.wire_reconnect_event
    wired = []
    monkeypatch.setattr(wiring, "wire_reconnect_event",
                        lambda db, repos: wired.append(real(db, repos)))
    assert main(["controller", "--once"]) == 0
    assert len(wired) == 1


def test_api_passes_keep_alive_to_uvicorn(tmp_path, monkeypatch):
    # 2026-11-16 입구 교체: uvicorn timeout_keep_alive = settings.api_keep_alive_seconds(기본 120 > Traefik 기본
    # idleConnTimeout 90s). 배선이 빠지면 uvicorn 기본 5초로 돌아가 본문 있는 POST 가 간헐 502 -- 아무 테스트도 안 깨진다.
    monkeypatch.setenv("DMS_DATABASE_URL", f"sqlite:///{tmp_path}/api.db")
    monkeypatch.setenv("DMS_SHARED_TOKEN", "t")
    monkeypatch.setenv("DMS_ADMIN_TOKEN", "a")
    monkeypatch.setenv("DMS_SESSION_SECRET", "s")
    monkeypatch.delenv("DMS_API_KEEP_ALIVE_SECONDS", raising=False)
    assert main(["migrate"]) == 0
    import uvicorn
    from dms.api.base_monitor import ApiBaseMonitor
    calls = []
    started = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    # 2026-11-23: `dms api` 만 API 자체 artifact base 점검 모니터를 시작한다(create_app(start_base_monitor=True)) --
    # 배선이 빠지면 시작 게이트·API 점검 기록이 조용히 사라진다. 실 스레드는 띄우지 않는다.
    monkeypatch.setattr(ApiBaseMonitor, "start", lambda self, **kw: started.append(self))
    assert main(["api"]) == 0
    assert calls[-1] == {"host": "0.0.0.0", "port": 8080, "timeout_keep_alive": 120}
    assert len(started) == 1
    monkeypatch.setenv("DMS_API_KEEP_ALIVE_SECONDS", "150")
    assert main(["api"]) == 0
    assert calls[-1]["timeout_keep_alive"] == 150
