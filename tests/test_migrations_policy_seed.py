from dms.migrations import migrate

EXPECTED = {
    # 모든 도구가 동일: preview 12h(43200) / execution 24h(86400). 데드라인이 실제로
    # 발동하게 된 뒤로는 초안의 1h/30m 이 대규모 작업을 중간에 죽이는 값이라 상향했다 —
    # 운영자가 포탈 /admin/policies 에서 조정한다.
    "scan":  {"max_nodes": 4, "preview_timeout_seconds": 43200, "execution_timeout_seconds": 86400},
    "dsync": {"max_nodes": 8, "preview_timeout_seconds": 43200, "execution_timeout_seconds": 86400},
    "nsync": {"max_nodes": 8, "preview_timeout_seconds": 43200, "execution_timeout_seconds": 86400},
    "rm":    {"max_nodes": 4, "preview_timeout_seconds": 43200, "execution_timeout_seconds": 86400},
}


def test_seeds_four_default_policies(db):
    rows = {r["tool"]: r for r in db.query("SELECT * FROM policies")}
    assert set(rows) == set(EXPECTED)
    for tool, want in EXPECTED.items():
        row = rows[tool]
        for key, value in want.items():
            assert row[key] == value, f"{tool}.{key}"
        assert row["procs_per_node"] == 8
        assert row["queue"] == "dms-data"
        assert row["default_priority"] == "mid"
        assert row["max_priority"] == "high"
        assert row["enabled"] == 1
        assert row["updated_by"] == "migration-seed"
        # 배치 지정 상한(2026-12-15)은 시드가 쓰지 않는다 -- NULL = 기본값과 같음(종전 동작)
        assert row["override_max_nodes"] is None
        assert row["override_max_procs_per_node"] is None


def test_seed_is_idempotent_and_never_overwrites(db):
    db.execute("UPDATE policies SET max_nodes = 99, updated_by = 'ops' WHERE tool = 'scan'")
    migrate(db)
    row = db.query_one("SELECT * FROM policies WHERE tool = 'scan'")
    assert row["max_nodes"] == 99
    assert row["updated_by"] == "ops"
    assert len(db.query("SELECT * FROM policies")) == 4


def test_seed_never_overwrites_an_operator_batch_limit(db):
    # 재배포 migrate 가 운영자가 정한 배치 지정 상한을 지우지 않는다(행이 있으면 시드 INSERT 자체가 없다).
    db.execute("UPDATE policies SET override_max_nodes = 16, override_max_procs_per_node = 32 WHERE tool = 'dsync'")
    migrate(db)
    row = db.query_one("SELECT override_max_nodes, override_max_procs_per_node FROM policies WHERE tool = 'dsync'")
    assert row == {"override_max_nodes": 16, "override_max_procs_per_node": 32}
