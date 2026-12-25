import uuid

from ..db import Database, dump_json, iso_plus, load_json, utc_now_iso
from ..domain import DomainValidationError

# 의존 순서다 — dms-agent 가 앞의 둘을 FROM 한다. 이 순서로 빌드하지 않으면 실패한다.
BUILD_IMAGES = ("dms-mpifileutils", "dms", "dms-agent")

_ACTIVE = ("Pending", "Running")
LOG_TEXT_MAX = 64 * 1024


def build_tag(build_id: str) -> str:
    """빌드마다 유일한 **기본** 태그(builds.tag 가 NULL 일 때의 파생값). 매니페스트가
    전부 imagePullPolicy: IfNotPresent 라 같은 태그를 다시 push 하는 것만으로는 클러스터가
    집어오지 않는다(포탈에서 그 태그를 다시 릴리스하면 digest 로 고정해 집어온다 -- 2026-12-12,
    routes_releases). 그래서 커밋 SHA 가 아니라 빌드 고유 id 에서 뽑는다(같은 커밋을
    두 번 빌드하는 건 정상 행위다). 운영자가 태그를 지정하면(예: d73) 그 위험을 알고
    쓰는 것이다 -- 최종 태그는 effective_tag() 가 정한다."""
    return "b" + build_id[:8]


def effective_tag(row) -> str:
    """빌드 행의 최종 이미지 태그: 운영자 지정(tag 컬럼)이 있으면 그것, 없으면 파생.
    러너(파드 env)와 API(_detail 표시)가 **같은 함수**를 쓴다 -- 두 곳이 각자
    계산하면 화면의 태그와 실제 push 태그가 갈라지는 창이 생긴다."""
    return row.get("tag") or build_tag(row["build_id"])


def build_pod_name(build_id: str) -> str:
    return f"dms-build-{build_id[:12]}"[:63]


def build_probe_pod_name(build_id: str) -> str:
    # 슬라이스 21 §2.5: 적합성 프로브 파드. 빌드 파드와 같은 결정적 이름 규칙이라
    # 워처가 프로브 상태를 DB 에 두지 않고도(컬럼 0개) "이 빌드의 프로브"를 매 틱
    # 다시 찾을 수 있다 -- 멱등 create + poll 만으로 상태기계가 성립한다.
    # "pf" 세그먼트는 hex(build_id)와 절대 충돌하지 않아 빌드 파드와 판별 가능하다.
    return f"dms-build-pf-{build_id[:12]}"[:63]


def _row(row):
    if row is None:
        return None
    out = dict(row)
    out["images"] = load_json(out.get("images")) or []
    return out


class BuildsRepository:
    def __init__(self, db: Database):
        self._db = db

    def _audit(self, operation, target, before, after, actor):
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                   before_state, after_state, at)
               VALUES ('build', :op, :key, :actor, :b, :a, :at)""",
            {"op": operation, "key": target, "actor": actor,
             "b": dump_json(before) if before is not None else None,
             "a": dump_json(after) if after is not None else None,
             "at": utc_now_iso()})

    def create(self, *, source_path, images, node_name, actor, tag=None) -> str:
        """로컬 소스 빌드(슬라이스 33). source_path 는 repo_url 컬럼에 담긴다 --
        컬럼 유지 이유는 migrations 의 builds CREATE 주석 참고(NOT NULL 이라 rename
        없이 신구 DB 가 수렴 불가). git_ref 는 상수 'local'(옛 행과의 판별자).
        tag=None 이면 파생 태그(build_tag)가 쓰인다."""
        build_id = uuid.uuid4().hex
        now = utc_now_iso()
        # source_path 를 감사에 남긴다 -- 이게 빠지면 admin이 임의 경로로 이미지를
        # 만들어도(예: 변조된 트리) 감사 기록에 "어느 소스의" 빌드인지가 안 남는다.
        # commit SHA만으로는 소스 위치를 특정할 수 없다.
        after = {"build_id": build_id, "source_path": source_path, "tag": tag,
                 "images": list(images), "node_name": node_name}
        with self._db.transaction():
            # "동시에 활성 빌드 하나만" 불변식의 진짜 가드는 여기다 -- active() 존재
            # 확인과 INSERT를 같은 트랜잭션(=Database._lock을 쥔 같은 구간) 안에서
            # 원자적으로 처리한다. 호출자(라우터)가 트랜잭션 밖에서 미리 active()를
            # 체크하는 건 빠른 거절(fail-fast)일 뿐이다 -- 두 요청이 거의 동시에
            # 각자 create()를 부르면 그 사전 체크만으로는 활성 빌드가 2개 생기는 걸
            # 막지 못한다. Database._lock은 threading.RLock이라 같은 프로세스 안
            # 여러 스레드 사이의 경쟁은 막아주지만, api replicas가 2개 이상으로
            # 늘어나면(프로세스가 여러 개) 프로세스 경계를 못 넘으므로 소용없다 --
            # 지금은 replicas=1이라 이걸로 충분하다.
            if self.active() is not None:
                raise DomainValidationError(
                    "build_in_progress", "an active build already exists")
            # created_at은 초 단위 정밀도라 같은 초에 만들어진 빌드끼리는 정렬이
            # 안 된다(build_id는 uuid4라 순서와 무관) -- requests.commit_order와
            # 같은 방식으로 별도 단조 증가 seq를 둬서 생성 순서를 보장한다.
            row = self._db.query_one("SELECT COALESCE(MAX(seq), 0) AS m FROM builds")
            seq = row["m"] + 1
            self._db.execute(
                """INSERT INTO builds (build_id, seq, repo_url, git_ref, tag, images,
                       node_name, state, created_at)
                   VALUES (:id, :seq, :url, 'local', :tag, :imgs, :node, 'Pending', :now)""",
                {"id": build_id, "seq": seq, "url": source_path, "tag": tag,
                 "imgs": dump_json(list(images)), "node": node_name, "now": now})
            self._audit("create", build_id, None, after, actor)
        return build_id

    def get(self, build_id):
        return _row(self._db.query_one(
            "SELECT * FROM builds WHERE build_id = :id", {"id": build_id}))

    def list(self, limit: int = 50):
        # I2: 목록은 SELECT * 를 쓰지 않는다 -- log_text는 행마다 최대 64KB라
        # limit(기본 50) x 64KB = 최대 3.2MB가 매 폴링(프론트 5초 간격)마다 왕복한다.
        # 로그는 전용 /log 엔드포인트가 따로 있어 목록에서 쓰이지 않는다. seq도
        # 내부 정렬용 컬럼이라 함께 뺀다(정렬 자체는 SELECT 목록에 없어도 동작한다).
        rows = self._db.query(
            """SELECT build_id, repo_url, git_ref, commit_sha, tag, images, node_name,
                      state, reason_code, created_at, finished_at
               FROM builds ORDER BY seq DESC LIMIT :n""",
            {"n": limit})
        return [_row(r) for r in rows]

    def _by_states(self, states, limit=50):
        # IN 절을 :named 로 만들려면 파라미터를 하나씩 풀어야 한다.
        keys = {f"s{i}": s for i, s in enumerate(states)}
        placeholders = ", ".join(f":{k}" for k in keys)
        rows = self._db.query(
            f"""SELECT * FROM builds WHERE state IN ({placeholders})
                ORDER BY seq ASC LIMIT :n""",
            {**keys, "n": limit})
        return [_row(r) for r in rows]

    def active(self):
        rows = self._by_states(_ACTIVE, limit=1)
        return rows[0] if rows else None

    def active_on_node(self, node_name: str) -> bool:
        """그 노드에서 도는(Pending·Running) 빌드가 있나 -- 노드 기록 삭제(2026-11-25, dms.node_forget)의 in_use 근거.
        active() 는 limit 1 이라 쓰지 않는다. 빌드 노드(control_state)를 바꾼 뒤에도 옛 노드의 빌드가 아직 돌 수 있다."""
        return self._db.query_one(
            "SELECT 1 AS x FROM builds WHERE node_name = :n AND state IN ('Pending', 'Running') LIMIT 1",
            {"n": node_name}) is not None

    def pending(self):
        return self._by_states(("Pending",))

    def running(self):
        return self._by_states(("Running",))

    def mark_running(self, build_id) -> None:
        self._db.execute(
            "UPDATE builds SET state = 'Running', log_text = NULL WHERE build_id = :id AND state = 'Pending'",
            {"id": build_id})

    def note_undecided(self, build_id, text) -> None:
        """빌드 파드 create 의 결과를 모른다 -- 까닭을 로그 칸에 적어 둔다(mark_running·finish 가 덮는다). 대기 중인 빌드에 이 칸이 차 있으면 적합성
        확인은 끝났고 제출에서 막힌 것이다(BuildWatcher 의 시한 회수가 사유를 가른다)."""
        self._db.execute("UPDATE builds SET log_text = :t WHERE build_id = :id AND state = 'Pending'", {"t": text[-LOG_TEXT_MAX:], "id": build_id})

    def finish(self, build_id, *, state, reason_code=None, commit_sha=None,
               log_text=None) -> None:
        if log_text is not None and len(log_text) > LOG_TEXT_MAX:
            log_text = log_text[-LOG_TEXT_MAX:]
        self._db.execute(
            """UPDATE builds SET state = :st, reason_code = :rc,
                   commit_sha = COALESCE(:sha, commit_sha),
                   log_text = COALESCE(:log, log_text),
                   finished_at = :now
               WHERE build_id = :id AND state NOT IN ('Succeeded', 'Failed')""",
            {"st": state, "rc": reason_code, "sha": commit_sha, "log": log_text,
             "now": utc_now_iso(), "id": build_id})

    def delete(self, build_id, actor) -> bool:
        """종단 빌드 행을 이력에서 지운다(슬라이스 34). 활성 빌드는 지우지 않는다 --
        라우트가 종단 검사 후에만 부른다(active() 가 읽는 행을 지우면 파드가 도는
        중에 두 번째 빌드가 시작될 수 있다). 여기선 DB 행만 지운다 -- **파드 정리는
        호출자(라우트)가 먼저 끝내야 한다**: pod-gc 는 이 행(terminal_older_than)으로
        파드 이름을 만들므로 행이 사라지면 그 빌드·프로브 파드는 pod-gc 시야 밖으로
        영영 남는다(2026-10-26 BACKLOG 「빌드 삭제 docstring 의 거짓 전제」 -- 예전 문구는
        「파드는 pod-gc 가 따로 수거한다」였다). 없으면 False(멱등 -- 라우트는 이미 404 로 걸렀다)."""
        before = self.get(build_id)
        if before is None:
            return False
        with self._db.transaction():
            self._db.execute("DELETE FROM builds WHERE build_id = :id", {"id": build_id})
            self._audit("delete", build_id, before, None, actor)
        return True

    def terminal_older_than(self, seconds: int, *, limit: int = 200, now_iso=None):
        """pod-gc 대상: 종단이 된 지 seconds 넘은 빌드 중 **아직 치우지 않은 것**(pods_gc_at IS NULL, 2026-10-26)을
        오래된 순(seq)으로 최대 limit 건. 표시가 없던 예전엔 종단 빌드가 limit 을 넘으면 매 틱 같은 앞쪽 묶음만 다시
        지우고 그 뒤 빌드의 파드에 영영 닿지 못했다(data_jobs.terminal_jobs_older_than 의 2026-10-16 고침과 같은 결함).
        pod-gc 는 build_id 만 쓰므로 log_text(행마다 최대 64KB)를 싣지 않는다 -- list() 의 I2 와 같은 이유."""
        now = now_iso or utc_now_iso()
        cutoff = iso_plus(now, -seconds)
        rows = self._db.query(
            """SELECT build_id, seq, state, finished_at, pods_gc_at FROM builds
               WHERE pods_gc_at IS NULL
                 AND state IN ('Succeeded', 'Failed') AND finished_at IS NOT NULL
                 AND finished_at < :cutoff
               ORDER BY seq ASC LIMIT :n""",
            {"cutoff": cutoff, "n": limit})
        return [dict(r) for r in rows]

    def mark_pods_gc(self, build_id, *, now_iso: str | None = None) -> None:
        """pod-gc 가 이 빌드의 빌드·프로브 파드 정리를 마쳤다(다시 보지 않는다). data_jobs.mark_pods_gc 와 같은 계약."""
        self._db.execute("UPDATE builds SET pods_gc_at = :t WHERE build_id = :id",
                         {"t": now_iso or utc_now_iso(), "id": build_id})
