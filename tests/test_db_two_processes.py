"""한 SQLite 파일을 두 프로세스가 쓸 때(e2e 하네스의 api·controller), 읽고 나서 쓰는 트랜잭션이 「database is locked」 로 죽지 않는다.

그냥 BEGIN 이면 첫 쓰기에서야 쓰기 잠금을 잡고, 그때 다른 연결이 쓰는 중이면 기다리지 않고 바로 실패한다(db.transaction 주석). 하네스에서
api 는 500, 컨트롤러는 리스 획득(루프 try 밖)에서 프로세스 종료로 드러났다 -- 드물게 나는 순서라 여기서는 순서를 고정한다.
"""
import sqlite3
import threading

import pytest

from dms.db import Database
from dms.migrations import migrate
from dms.repositories import Repositories

NOW = "2026-01-01T00:00:00Z"


@pytest.fixture()
def pair(tmp_path):
    url = f"sqlite:///{tmp_path}/shared.db"
    mine, other = Database.connect(url), Database.connect(url)
    migrate(mine)
    yield mine, other
    mine._conn.close()
    other._conn.close()


def _race(mine, other, act):
    """act() 가 mine 의 트랜잭션에서 읽은 직후에 other 가 자기 트랜잭션에서 쓴다. -> (act 의 결과, other 의 결과). 어느 쪽이든 예외는
    그대로 올린다. other 가 못 쓰고 기다리면(고친 동작) 0.5초 뒤 mine 이 이어 간다 -- 그래야 끝난다."""
    read, started, wrote = threading.Event(), threading.Event(), threading.Event()
    theirs, errors = [], []
    run_mine, run_other = mine._run, other._run

    def other_run(sql, params):
        started.set()
        cur = run_other(sql, params)
        if other._txn_depth and sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            wrote.set()
        return cur

    def other_side():
        try:
            theirs.append(Repositories(other).control.try_acquire_lease("loop:other", "ctrl", lease_seconds=30))
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=other_side)

    def mine_run(sql, params):
        cur = run_mine(sql, params)
        if mine._txn_depth and not read.is_set() and sql.lstrip().upper().startswith("SELECT"):
            read.set()
            thread.start()
            assert started.wait(10), "상대가 시작하지 못했다"     # 늦게 시작해 겹치지 않은 것을 통과로 세지 않는다
            wrote.wait(0.5)
        return cur

    mine._run, other._run = mine_run, other_run
    try:
        result = act()
    finally:
        if read.is_set():
            thread.join(10)
    assert read.is_set(), "act 가 트랜잭션 안에서 읽지 않았다 -- 이 시험이 보려는 순서가 아니다"
    if errors:
        raise errors[0]
    return result, theirs


def test_site_limit_put_does_not_lose_to_the_controller(pair):
    mine, other = pair
    mine.execute("INSERT INTO storages (storage_name, mount_path, managed_root, backend_type, site, status, created_at,"
                 " updated_at, updated_by) VALUES ('s', '/m', '/m', 'cephfs', 'hq', 'Ready', :now, :now, 't')", {"now": NOW})
    row, theirs = _race(mine, other, lambda: Repositories(mine).nsync_site_limits.upsert(
        "hq", "hq", max_nodes=2, procs_per_node=None, actor="t"))
    assert row["max_nodes"] == 2 and theirs == [True]


def test_controller_lease_does_not_lose_to_the_api(pair):
    mine, other = pair
    got, theirs = _race(mine, other, lambda: Repositories(mine).control.try_acquire_lease(
        "loop:mine", "ctrl", lease_seconds=30))
    assert got is True and theirs == [True]


def test_commit_that_loses_to_a_long_read_does_not_poison_the_connection(pair):
    """COMMIT 은 다른 프로세스의 읽기가 끝나기를 기다리다 busy 로 실패할 수 있다. 그때 트랜잭션이 열린 채 남으면 뒤의 호출이 모두
    「cannot start a transaction within a transaction」 이고, 쥔 잠금 때문에 상대도 막힌다."""
    mine, other = pair
    mine._conn.execute("PRAGMA busy_timeout = 50")
    other._conn.execute("BEGIN")
    other._conn.execute("SELECT COUNT(*) FROM component_leases").fetchall()     # 읽기 잠금을 쥔 채 멈춘 프로세스
    lease = Repositories(mine).control.try_acquire_lease
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        lease("loop:mine", "ctrl", lease_seconds=30)
    assert mine._conn.in_transaction is False
    other._conn.execute("ROLLBACK")
    assert mine.query("SELECT * FROM component_leases") == []                   # 실패한 저장은 남지 않는다
    assert lease("loop:mine", "ctrl", lease_seconds=30) is True
