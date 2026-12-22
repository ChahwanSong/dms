"""nsync Site 쌍별 추가 한도(2026-12-22 사용자 결정).

「관리 -> 정책에서 nsync 의 경우, source 와 destination 스토리지의 Site 가 특정 pair 인 경우 실행 한도를 추가적으로 거는 것도
추가해 줘」. Site 는 스토리지의 위치 이름이다(storages.site -- 정규형은 storages.normalize_site 하나).
- 방향이 있다: (소스 Site -> 목적지 Site). A->B 와 B->A 는 따로 걸고, A->A(같은 Site 의 다른 노드끼리)도 한 쌍이다(sync_pairs 와
  같은 약속).
- 적용 대상은 **nsync 로 도는 sync** 뿐이다(소스·목적지를 서로 다른 노드가 마운트해 두 노드 집합 사이로 데이터가 흐른다). dsync 로
  도는 sync 는 한 노드가 두 스토리지를 함께 마운트하므로 걸리지 않는다. 계획 시점(planner)에 site_limit_for 하나로 찾고, 이미 계획된
  잡은 바뀌지 않는다.
- 뜻은 **추가 한도(절대 상한)** 다: 정책 단계(정책 기본값 / 배치 지정 상한) 뒤 값에 min 으로만 걸린다 -- 단건·배치 자식·비지정 모두에
  걸리고 배치 지정 상한보다 우선한다. 늘리는 일은 없다(정책보다 크면 효과가 없다). 순서의 원문은 placement.resolve_fanout docstring.
- max_nodes 는 **면당**(소스·목적지 각각 -- 정책 nsync 의 max_nodes 와 같은 뜻), procs_per_node 는 노드당 프로세스. NULL = 그 칸은
  한도 없음(0 이 아니다). 두 칸이 다 NULL 인 행은 만들지 않는다(site_limit_empty).
- Site 가 미지정(NULL -- 이 칸 이전에 등록된 스토리지)이면 한도를 찾지 않는다: 모름 = 한도 없음(fail-open, sync 를 거부하지 않는다).
- 키는 Site 이름이지 스토리지가 아니다: 스토리지를 지우거나 Site 를 바꿔도 이 표는 따라 바뀌지 않는다(sync_pairs 의 캐스케이드와 다른
  점) -- 화면이 「이 Site 를 쓰는 스토리지 없음」을 보인다.
"""
from ..db import Database, dump_json, utc_now_iso
from ..domain import DomainValidationError
from .storages import normalize_site


def site_limit_for(repos, source_row, destination_row) -> "dict | None":
    """계획할 nsync 의 두 스토리지 행 -> 걸리는 한도 행 | None(한도 없음). 한쪽이라도 Site 가 미지정(칸 없음·NULL·빈칸)이면 찾지
    않는다(모듈 docstring). 저장된 두 값은 같은 normalize_site 를 거쳤으므로 정확히 같은지로 비교한다."""
    sites = []
    for row in (source_row, destination_row):
        site = None if row is None else row.get("site")
        if not isinstance(site, str) or site.strip() == "":
            return None
        sites.append(site)
    return repos.nsync_site_limits.get(*sites)


class NsyncSiteLimitsRepository:
    def __init__(self, db: Database):
        self._db = db

    def _audit(self, operation, key, before, after, actor):
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                   before_state, after_state, at)
               VALUES ('nsync_site_limit', :op, :key, :actor, :b, :a, :at)""",
            {"op": operation, "key": key, "actor": actor,
             "b": dump_json(before) if before else None,
             "a": dump_json(after) if after else None, "at": utc_now_iso()})

    def list(self):
        return self._db.query("SELECT * FROM nsync_site_limits ORDER BY source_site, destination_site")

    def get(self, source_site, destination_site):
        return self._db.query_one(
            "SELECT * FROM nsync_site_limits WHERE source_site = :s AND destination_site = :d",
            {"s": source_site, "d": destination_site})

    def _lock(self, source_site, destination_site):
        """트랜잭션 안에서 행을 잠가 읽는다(PostgreSQL FOR UPDATE) -- 감사 before 가 이 저장 직전의 값이 되게."""
        lock = " FOR UPDATE" if self._db.dialect == "postgresql" else ""
        return self._db.query_one(
            f"SELECT * FROM nsync_site_limits WHERE source_site = :s AND destination_site = :d{lock}",
            {"s": source_site, "d": destination_site})

    def upsert(self, source_site, destination_site, *, max_nodes, procs_per_node, actor):
        """쌍 한도 저장(두 숫자 칸 전체 치환, None = 그 칸 한도 없음) -> 저장된 행. 숫자 범위는 라우트 본문 모델이 막는다.
        - 없던 쌍이면 두 Site 가 각각 스토리지 하나 이상에서 쓰여야 한다(unknown_site) -- 오타 난 이름의 한도가 저장만 되고 조용히
          안 걸리지 않게. **있던 쌍**의 숫자 수정은 그 Site 를 쓰는 스토리지가 사라졌어도 된다.
        - 쓰기는 ON CONFLICT DO UPDATE 다: 같은 쌍을 동시에 처음 추가하는 둘이 모두 「행 없음」을 읽어도 PK 충돌 500 이 아니라 뒤엣것의
          수정이 된다(created_* 는 먼저 만든 쪽 것이 남는다. 그 경합에서만 뒤엣것의 감사 before 가 비어 있다 -- 앞엣것의 감사 행이 바로
          앞에 있다).
        - 저장된 값과 같으면 아무것도 쓰지 않는다(멱등, 감사 없음 -- sync_pairs.add 관례)."""
        source_site, destination_site = normalize_site(source_site), normalize_site(destination_site)
        if max_nodes is None and procs_per_node is None:
            raise DomainValidationError("site_limit_empty", f"{source_site}->{destination_site}")
        with self._db.transaction():
            before = self._lock(source_site, destination_site)
            if before is None:
                for site in (source_site, destination_site):
                    if self._db.query_one("SELECT 1 AS one FROM storages WHERE site = :s", {"s": site}) is None:
                        raise DomainValidationError("unknown_site", site)
            elif (before["max_nodes"], before["procs_per_node"]) == (max_nodes, procs_per_node):
                return before
            self._db.execute(
                """INSERT INTO nsync_site_limits (source_site, destination_site, max_nodes, procs_per_node,
                       created_at, created_by, updated_at, updated_by)
                   VALUES (:s, :d, :mn, :pp, :now, :actor, :now, :actor)
                   ON CONFLICT (source_site, destination_site) DO UPDATE SET
                       max_nodes = excluded.max_nodes, procs_per_node = excluded.procs_per_node,
                       updated_at = excluded.updated_at, updated_by = excluded.updated_by""",
                {"s": source_site, "d": destination_site, "mn": max_nodes, "pp": procs_per_node,
                 "now": utc_now_iso(), "actor": actor})
            row = self.get(source_site, destination_site)
            self._audit("upsert", f"{source_site}->{destination_site}", before, row, actor)
        return row

    def remove(self, source_site, destination_site, *, actor) -> bool:
        """쌍 한도 삭제 -- 없으면 False. 저장된 행과 같은 정규화를 거친다."""
        source_site, destination_site = normalize_site(source_site), normalize_site(destination_site)
        with self._db.transaction():
            before = self._lock(source_site, destination_site)
            if before is None:
                return False
            self._db.execute(
                "DELETE FROM nsync_site_limits WHERE source_site = :s AND destination_site = :d",
                {"s": source_site, "d": destination_site})
            self._audit("remove", f"{source_site}->{destination_site}", before, None, actor)
        return True
