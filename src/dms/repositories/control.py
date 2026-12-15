from ..db import Database, dump_json, iso_plus, load_json, utc_now_iso
from ..domain import DomainValidationError

POLICY_TOOLS = ("scan", "dsync", "nsync", "rm")
DENY_SUBJECT_TYPES = ("requester", "owner", "group")

# upsert_policy 의 배치 지정 상한 두 칸 기본값(2026-12-15): 「저장값 유지」. None(= NULL, 기본값과 같음)과 구별하려고 센티널이다 --
# 기존 호출(시험 _seed_policy 들·내부 호출)은 두 칸을 모르므로 None 기본이면 저장된 상한을 조용히 지운다.
_KEEP = object()
# 정책 배치 지정 상한 칸 -> 그 칸의 기본값 칸.
_OVERRIDE_DEFAULTS = (("override_max_nodes", "max_nodes"), ("override_max_procs_per_node", "procs_per_node"))


class PolicyRaiseForbidden(Exception):
    """배치 지정 상한을 올리는 저장인데 세션 관리자가 아니다(2026-12-15) -- 라우트가 403 admin_session_required 로 바꾼다.
    배치 지정 상한의 유일한 효과는 특권(root) 배치의 실효 자원이고, 배치 실행 설정 변경은 3중 게이트
    (routes_batches._require_batch_privilege)로 막혀 있다 -- 모든 노드 에이전트가 가진 공유 토큰이 「배치만」 키우는 이 칸으로
    기본값 아래 무해하던 배치 저장값(예: 노드당 64)을 깨우지 못하게 한다. 낮추기·비우기·기본값 변경은 토큰도 된다(줄이기 전용
    관례 -- :pause). **완전한 경계가 아니다**(2026-12-15 재검토): 실효 상한이 max(기본값, 상한)이라 토큰이 기본값을 올리면
    배치가 받을 수 있는 값도 함께 오른다 -- 모든 잡에 보이게 걸리는 기존 능력이고(이 변경 전에도 기본값이 곧 상한이었다), 기본값을
    올렸다 내리며 상한 칸을 남기는 두 번의 저장도 실효 상한을 넘지 않으니 통과한다. 기본값 올리기까지 세션 전용으로 막을지는
    BACKLOG(기존 토큰 동작을 바꾸는 결정)."""

    def __init__(self, column: str):
        self.column = column
        super().__init__(column)


def _int_value(v):
    """정책 행의 정수 칸 값 | None(NULL·변조 -- 비정수·bool). PostgreSQL 은 INTEGER 형이 막지만 SQLite 는 무엇이든 담는다."""
    if v is None or not isinstance(v, int) or isinstance(v, bool):
        return None
    return v


def _effective_batch_limit(row, override_col, default_col):
    """저장된 행의 실효 배치 지정 상한 = max(기본값, override ?? 기본값). 변조된 override 는 없는 것으로 친다 -- 올리기 판정이
    더 엄격한 쪽(세션 요구)으로 기운다."""
    default = _int_value(row.get(default_col))
    override = _int_value(row.get(override_col))
    if default is None:
        return override
    if override is None or override <= default:
        return default
    return override


class ControlRepository:
    def __init__(self, db: Database):
        self._db = db

    def _audit(self, mutation_class, operation, target, before, after, actor):
        self._db.execute(
            """INSERT INTO audit_log (mutation_class, operation, target_key, actor,
                   before_state, after_state, at)
               VALUES (:c, :op, :key, :actor, :b, :a, :at)""",
            {"c": mutation_class, "op": operation, "key": target, "actor": actor,
             "b": dump_json(before) if before is not None else None,
             "a": dump_json(after) if after is not None else None, "at": utc_now_iso()})

    # --- policies ---
    def get_policy(self, tool):
        return self._db.query_one("SELECT * FROM policies WHERE tool = :t", {"t": tool})

    def upsert_policy(self, tool, *, max_nodes, procs_per_node, queue,
                      default_priority, max_priority, preview_timeout_seconds,
                      execution_timeout_seconds, enabled, actor,
                      override_max_nodes=_KEEP, override_max_procs_per_node=_KEEP, allow_raise=True):
        """정책 행 전체 치환(행이 있으면 전 칸 UPDATE, 없으면 INSERT -- 아래 4). 배치 지정 상한 두 칸(2026-12-15)만 예외다 -- _KEEP(키 부재) = 저장값 유지, None =
        NULL(기본값과 같음), 값 = 값. 유지 의미를 라우트가 아니라 여기서, **잠근 행** 위에서 병합한다: 라우트가 읽고 → 병합하고 →
        쓰면 동시 PUT 둘이 서로의 상한을 지우거나(옛 탭이 자기가 읽은 NULL 을 다시 씀) 검증이 낡은 상한으로 판정한다. 그래서
        한 트랜잭션 안에서:
        1. 현재 행을 잠가 읽는다(PostgreSQL FOR UPDATE -- batch_schedules._lock_schedule 관례). 감사 before 도 이 행이다.
        2. 병합·정규화(칸마다, 새 기본값 기준): 명시로 준 값 < 새 기본값 -> DomainValidationError("policy_override_below_default")
           (422), 명시로 준 값 == 새 기본값 -> NULL(같은 뜻 -- 같은 수를 박아 두면 나중에 기본값을 올릴 때 422 함정이 된다),
           유지한 저장값 ≤ 새 기본값(기본값을 올린 저장) -> NULL(422 를 내지 않는다 -- 상한을 모르는 옛 포탈 탭이 기본값을 올려도
           깨지지 않게; 감사 before/after 에 남는다). 범위(1..위생 상한)는 라우트 PolicyBody 가 막는다.
        3. 올리기 게이트: 저장될 상한이 옛 실효 배치 지정 상한(옛 행의 max(기본값, 상한 ?? 기본값), 행이 없었으면 새 기본값)보다
           크고 allow_raise 가 False 면 PolicyRaiseForbidden(라우트 403 admin_session_required -- 예외 docstring).
        4. 쓰기 + 감사. 예전의 DELETE+INSERT 는 전 칸 UPDATE 로 바꿨다(뜻은 같다) -- PostgreSQL 에서 지운 행은 FOR UPDATE 로
           기다리던 쪽에 「행 없음」으로 보여 1 의 잠금이 직렬화를 못 한다.
        새 인자는 전부 선택이다 -- 두 칸을 모르는 기존 호출은 저장된 상한을 유지한다(기본값을 그 위로 올리면 2 의 규칙으로 NULL)."""
        if tool not in POLICY_TOOLS:
            raise DomainValidationError("invalid_policy", f"unknown tool {tool!r}")
        now = utc_now_iso()
        given = {"override_max_nodes": override_max_nodes,
                 "override_max_procs_per_node": override_max_procs_per_node}
        new_defaults = {"max_nodes": max_nodes, "procs_per_node": procs_per_node}
        with self._db.transaction():
            lock = " FOR UPDATE" if self._db.dialect == "postgresql" else ""
            before = self._db.query_one(f"SELECT * FROM policies WHERE tool = :t{lock}", {"t": tool})
            merged = {}
            for col, default_col in _OVERRIDE_DEFAULTS:
                value, default = given[col], new_defaults[default_col]
                if value is _KEEP:
                    stored = None if before is None else _int_value(before.get(col))
                    merged[col] = None if stored is None or stored <= default else stored
                elif value is None or value == default:
                    merged[col] = None
                elif value < default:
                    raise DomainValidationError("policy_override_below_default", f"{col} < {default_col}")
                else:
                    merged[col] = value
                if merged[col] is not None and not allow_raise:
                    old = (default if before is None
                           else _effective_batch_limit(before, col, default_col))
                    if old is None or merged[col] > old:
                        raise PolicyRaiseForbidden(col)
            params = {"t": tool, "mn": max_nodes, "pp": procs_per_node, "q": queue,
                      "dp": default_priority, "mp": max_priority,
                      "pt": preview_timeout_seconds, "et": execution_timeout_seconds,
                      "e": 1 if enabled else 0, "now": now, "actor": actor,
                      "omn": merged["override_max_nodes"], "opp": merged["override_max_procs_per_node"]}
            if before is None:
                self._db.execute(
                    """INSERT INTO policies (tool, max_nodes, procs_per_node, queue,
                           default_priority, max_priority, preview_timeout_seconds,
                           execution_timeout_seconds, enabled, updated_at, updated_by,
                           override_max_nodes, override_max_procs_per_node)
                       VALUES (:t, :mn, :pp, :q, :dp, :mp, :pt, :et, :e, :now, :actor, :omn, :opp)""", params)
            else:
                # 있던 행은 DELETE+INSERT 가 아니라 전 칸 UPDATE 다(뜻은 같은 전체 치환, 2026-12-15): PostgreSQL 에서 FOR UPDATE 로
                # 기다리던 다른 PUT 은 지워진 행을 「없음」으로 읽어(새로 넣은 행은 그 문장의 스냅숏 밖) 상한을 NULL 로 병합했을
                # 것이다 -- UPDATE 면 기다리던 쪽이 갱신된 행을 다시 읽어 잠금이 뜻대로 직렬화된다.
                self._db.execute(
                    """UPDATE policies SET max_nodes = :mn, procs_per_node = :pp, queue = :q,
                           default_priority = :dp, max_priority = :mp, preview_timeout_seconds = :pt,
                           execution_timeout_seconds = :et, enabled = :e, updated_at = :now, updated_by = :actor,
                           override_max_nodes = :omn, override_max_procs_per_node = :opp
                       WHERE tool = :t""", params)
            self._audit("policy", "upsert", tool, before, self.get_policy(tool), actor)

    # --- denylist ---
    def deny(self, subject_type, subject, reason, actor):
        """등재(멱등). 정규화한 대상을 돌려준다(라우트 응답이 저장값과 같게)."""
        if subject_type not in DENY_SUBJECT_TYPES:
            raise DomainValidationError("invalid_denylist_subject_type", subject_type)
        # 앞뒤 공백 제거(2026-11-11): is_denied 는 계정 이름(공백 불가)과 비교하므로 「alice 」로 저장된 규칙은 아무것도 막지
        # 못하는데 표에서는 HTML 이 끝 공백을 접어 「alice」로 보였다(kill-switch 가 조용히 무효). 공백만이면 빈 대상 행이다 -- 거절.
        subject = subject.strip().lower()
        if subject == "":
            raise DomainValidationError("denylist_subject_empty", "blank subject")
        key = f"{subject_type}:{subject}"
        with self._db.transaction():
            existing = self._db.query_one(
                "SELECT reason FROM identity_denylist WHERE subject_type = :t AND subject = :s",
                {"t": subject_type, "s": subject})
            if existing is None:
                self._db.execute(
                    """INSERT INTO identity_denylist (subject_type, subject, reason,
                           created_by, created_at)
                       SELECT :t, :s, :r, :actor, :now
                       WHERE NOT EXISTS (SELECT 1 FROM identity_denylist
                                         WHERE subject_type = :t AND subject = :s)""",
                    {"t": subject_type, "s": subject, "r": reason,
                     "actor": actor, "now": utc_now_iso()})
                self._audit("denylist", "deny", key, None,
                            {"subject_type": subject_type, "subject": subject, "reason": reason}, actor)
            elif existing["reason"] != reason:
                # 이미 등재된 대상을 다른 사유로 다시 넣으면 사유를 바꾼다(2026-11-11 -- PUT 은 대체다). 예전엔 행은 그대로 두고
                # 감사에만 새 사유를 남겨 목록(옛 사유)과 감사 기록이 어긋났다. 감사는 실제로 바뀐 경우에만, 실제 전·후로.
                self._db.execute(
                    "UPDATE identity_denylist SET reason = :r WHERE subject_type = :t AND subject = :s",
                    {"t": subject_type, "s": subject, "r": reason})
                self._audit("denylist", "update", key,
                            {"subject_type": subject_type, "subject": subject, "reason": existing["reason"]},
                            {"subject_type": subject_type, "subject": subject, "reason": reason}, actor)
        return subject

    def allow(self, subject_type, subject, actor):
        subject = subject.lower()
        with self._db.transaction():
            self._db.execute(
                "DELETE FROM identity_denylist WHERE subject_type = :t AND subject = :s",
                {"t": subject_type, "s": subject})
            self._audit("denylist", "allow", f"{subject_type}:{subject}",
                        {"subject_type": subject_type, "subject": subject}, None, actor)

    def is_denied(self, *, requester, owner):
        """이름 규칙(requester·owner)만 본다. group 행은 평가하지 않는다(k8s 신원 모드 -- LDAP 그룹이 없다; 새 group 규칙은
        routes_denylist 가 422 denylist_group_unsupported 로 막고, 모드 전환 전의 행은 목록·삭제로 정리한다)."""
        rows = self._db.query("SELECT subject_type, subject FROM identity_denylist")
        for row in rows:
            subject = row["subject"]
            kind = row["subject_type"]
            # 앞뒤 공백은 지우고 비교한다(2026-11-11): deny 가 strip 하기 전에 저장된 「alice 」 행도 화면에 보이는 대로
            # alice 를 막는다. 공백만인 옛 행은 아무것도 막지 않는다(빈 이름과 맞추지 않는다).
            norm = subject.strip().lower()
            if norm == "":
                continue
            if kind == "requester" and norm == requester.lower():
                return subject
            if kind == "owner" and norm == owner.lower():
                return subject
        return None

    def list_denylist(self):
        return self._db.query(
            """SELECT subject_type, subject, reason FROM identity_denylist
               ORDER BY subject_type, subject""")

    # --- control state ---
    def control_state(self):
        return self._db.query_one("SELECT * FROM control_state WHERE id = 1")

    def set_control_state(self, *, maintenance, drain, reason, actor,
                          build_node_name=None, build_source_path=None,
                          build_http_proxy=None, build_https_proxy=None,
                          build_no_proxy=None, build_host_network=False,
                          build_proxy_ca_path=None):
        # build_source_path·프록시 3종도 build_node_name 과 같은 무조건 UPDATE 다 --
        # 인자를 생략한 호출이 기존 값을 NULL 로 지우는 함정까지 같다(아래
        # set_artifact_base 주석 참고). 라우트가 항상 넘기는 한 잠복 상태이며, 새
        # 호출자는 반드시 현재 값을 읽어 되넘겨야 한다.
        before = self.control_state()
        with self._db.transaction():
            self._db.execute(
                """UPDATE control_state SET maintenance = :m, drain = :d, reason = :r,
                       build_node_name = :bn, build_source_path = :bsp,
                       build_http_proxy = :hp, build_https_proxy = :sp,
                       build_no_proxy = :np, build_host_network = :hn,
                       build_proxy_ca_path = :cap,
                       changed_by = :actor, changed_at = :now WHERE id = 1""",
                {"m": 1 if maintenance else 0, "d": 1 if drain else 0,
                 "r": reason, "bn": build_node_name, "bsp": build_source_path,
                 "hp": build_http_proxy, "sp": build_https_proxy, "np": build_no_proxy,
                 "hn": 1 if build_host_network else 0, "cap": build_proxy_ca_path,
                 "actor": actor, "now": utc_now_iso()})
            self._audit("control_state", "set", "control_state", before,
                        self.control_state(), actor)

    def build_proxy(self) -> dict:
        """빌드 노드 프록시(2026-09-08) -- BuildRunner 가 제출 시점마다 읽는다.
        전부 None 이면 프록시 없음(build_manifests.proxy_env 가 빈 env 를 준다)."""
        row = self.control_state() or {}
        return {"http_proxy": row.get("build_http_proxy"),
                "https_proxy": row.get("build_https_proxy"),
                "no_proxy": row.get("build_no_proxy"),
                # 호스트 네트워크 스위치(2026-09-09) -- build_manifests.host_network_for
                # 가 loopback 프록시 자동 판정과 OR 로 합친다.
                "host_network": bool(row.get("build_host_network")),
                # 사내 프록시 CA 경로(빌드 노드, 2026-09-09) -- 파드 hostPath 마운트 재료.
                "ca_path": row.get("build_proxy_ca_path")}

    def set_job_image(self, image, *, actor):
        """잡 이미지 오버라이드 전용 UPDATE(슬라이스 35). set_control_state 에 얹지
        않는 이유는 set_artifact_base 주석의 그것(무조건 UPDATE 의 NULL 함정 복제
        금지). 포탈 릴리스의 job-image 행이 부른다 -- 다음 잡 제출부터
        resolve_job_image 가 이 값을 읽는다(재시작 불필요)."""
        before = self.control_state()
        with self._db.transaction():
            self._db.execute(
                "UPDATE control_state SET job_image = :img WHERE id = 1",
                {"img": image})
            self._audit("job_image", "set", "job_image", before,
                        {"job_image": image}, actor)

    def set_portal_subtitle(self, subtitle, *, actor):
        """포탈 서브네임 전용 UPDATE(2026-10-02). set_job_image 와 같은 분리 원칙(무조건 UPDATE 의 NULL 함정
        복제 금지, changed_by/at 무접촉). 감사에는 이 값만 싣는다(control_state 전체 행이 아니라)."""
        before = self.control_state() or {}
        with self._db.transaction():
            self._db.execute(
                "UPDATE control_state SET portal_subtitle = :s WHERE id = 1", {"s": subtitle})
            self._audit("portal_settings", "set", "portal_subtitle",
                        {"portal_subtitle": before.get("portal_subtitle")},
                        {"portal_subtitle": subtitle}, actor)

    def set_artifact_base(self, uri, *, actor, forced=False, affected_jobs=0):
        """아티팩트 base 전용 UPDATE(슬라이스 18 설계 §2.1). set_control_state 에
        얹지 않는다: 그 UPDATE 는 build_node_name = :bn 을 **무조건** 쓰므로 인자를
        생략한 호출이 기존 값을 조용히 NULL 로 지운다(현재는 라우트가 항상 넘겨
        잠복해 있을 뿐). 같은 자리에 컬럼을 하나 더 얹으면 그 함정이 그대로
        복제된다 -- 이 컬럼 하나만 만지는 UPDATE 로 분리하면 구조적으로
        불가능해진다. changed_by/changed_at 도 만지지 않는다: 그 둘은 유지보수·
        드레인 변경 표시라, base 변경이 덮으면 컨트롤 상태 화면의 변경 이력이
        오염된다(변경자는 감사 로그가 나른다)."""
        before = self.control_state()
        with self._db.transaction():
            self._db.execute(
                "UPDATE control_state SET artifact_base_uri = :uri WHERE id = 1",
                {"uri": uri})
            # force 통과는 반드시 감사에 남는다(설계 §2.3): affected_jobs 건의
            # 아티팩트·로그 열람이 깨진다는 사실이 추적 가능해야 한다.
            self._audit("artifact_base", "set", "artifact_base", before,
                        {"artifact_base_uri": uri, "forced": forced,
                         "affected_jobs": affected_jobs}, actor)

    def set_artifact_base_check(self, *, uri, ok, reason, now_iso=None, node=None):
        """컨트롤러 관점 검증 결과(설계 §2.4c) 전용 UPDATE. 주기 기록이라 감사를
        남기지 않고(운영자 변경이 아니다), 검증 컬럼(4 + 점검 노드, 2026-11-23) 밖은
        만지지 않는다(set_artifact_base 와 같은 분리 원칙). node None = 모름."""
        self._db.execute(
            """UPDATE control_state SET artifact_base_check_uri = :uri,
                   artifact_base_check_ok = :ok, artifact_base_check_reason = :r,
                   artifact_base_check_at = :at, artifact_base_check_node = :node WHERE id = 1""",
            {"uri": uri, "ok": 1 if ok else 0, "r": reason,
             "at": now_iso or utc_now_iso(), "node": node})

    def artifact_base_history(self, limit: int = 10) -> list[dict]:
        """아티팩트 base 변경 이력(슬라이스 38) -- 감사 로그에서 artifact_base 만.
        control_state_history 와 같은 재사용 원칙(같은 사실을 두 곳에 쓰지 않는다).
        before 는 변경 전 control_state 전체 행(artifact_base_uri 가 NULL 이면
        당시 env 가 유효했다는 뜻), after 는 set_artifact_base 가 남긴
        {artifact_base_uri, forced, affected_jobs} -- 강제 통과의 대가(영향 잡
        수)까지 화면이 그대로 그린다."""
        rows = self._db.query(
            """SELECT actor, before_state, after_state, at FROM audit_log
               WHERE mutation_class = 'artifact_base'
               ORDER BY id DESC LIMIT :n""", {"n": limit})
        return [{"at": r["at"], "actor": r["actor"],
                 "before": load_json(r["before_state"]),
                 "after": load_json(r["after_state"])} for r in rows]

    # --- leases ---
    def try_acquire_lease(self, component, holder, lease_seconds,
                          now_iso: str | None = None) -> bool:
        now = now_iso or utc_now_iso()
        expires = iso_plus(now, lease_seconds)
        with self._db.transaction():
            row = self._db.query_one(
                "SELECT holder, expires_at FROM component_leases WHERE component = :c",
                {"c": component})
            if row is None:
                self._db.execute(
                    """INSERT INTO component_leases (component, holder, expires_at)
                       VALUES (:c, :h, :e)""",
                    {"c": component, "h": holder, "e": expires})
                return True
            if row["holder"] != holder and row["expires_at"] > now:
                return False
            self._db.execute(
                """UPDATE component_leases SET holder = :h, expires_at = :e
                   WHERE component = :c""",
                {"c": component, "h": holder, "e": expires})
            return True

    # --- audit ---
    def audit_entries(self, limit: int = 50, before: "int | None" = None) -> list[dict]:
        """최신순 감사 기록 한 쪽. before 는 키셋 커서(이전 쪽 마지막 행의 id) -- 그보다 오래된
        기록만 준다(2026-09-30 감사 로그 무한 스크롤). offset 이 아닌 이유: 화면을 보는 동안 새
        기록이 위에 쌓이면 offset 쪽 경계가 밀려 중복·누락이 생긴다. id 는 PK 라 범위 조회가 싸다."""
        if before is None:
            return self._db.query(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT :n", {"n": limit})
        return self._db.query(
            "SELECT * FROM audit_log WHERE id < :before ORDER BY id DESC LIMIT :n",
            {"before": before, "n": limit})

    def control_state_history(self, limit: int = 10) -> list[dict]:
        """컨트롤 상태 변경 이력(슬라이스 36) -- 감사 로그에서 control_state 변경만.
        before/after 는 set_control_state 가 남긴 전체 행 스냅샷이라, 화면이 diff
        (유지보수 ON→OFF 등)를 계산할 재료가 전부 들어 있다. 새 테이블이 아니라
        감사 로그 재사용인 이유: 같은 사실을 두 곳에 쓰면 언젠가 갈라진다."""
        rows = self._db.query(
            """SELECT actor, before_state, after_state, at FROM audit_log
               WHERE mutation_class = 'control_state'
               ORDER BY id DESC LIMIT :n""", {"n": limit})
        return [{"at": r["at"], "actor": r["actor"],
                 "before": load_json(r["before_state"]),
                 "after": load_json(r["after_state"])} for r in rows]
