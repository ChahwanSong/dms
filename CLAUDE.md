# CLAUDE.md

Guidance for Claude Code (claude.ai/code) working in this repository.

DMS: 여러 스토리지 백엔드(CephFS/GPFS/WekaFS/DDN Lustre/Pure Storage/NetApp/Dell OneFS/NFS — 등록
라벨일 뿐 직접 경로 해석은 mount_path·managed_root 만 본다. **dms-k8s 예외**: backend_type 은 PV 경로 프리셋 키이기도
하다 — `pv_paths.PRESETS`(gpfs·onefs·nfs), 2026-10-25)와 Kubernetes 클러스터에 걸친
**스토리지 인벤토리**와 **데이터 잡**(scan/sync/rm)을 관리하는 시스템. FastAPI +
PostgreSQL(제어면) + React 포탈 + 노드 에이전트 + Volcano gang-scheduled 잡 러너.

## 어디를 볼 것인가 (문서 지도)

문서는 **성격별로 분리**돼 있다. 질문 종류에 따라 여기서 시작해라:

| 알고 싶은 것 | 문서 |
|---|---|
| **지금 시스템이 어떻게 도는가** (유지보수 진입점) | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) + 코드의 「왜」 주석 |
| **프로덕션 설치** (한 화면 체크리스트 — values·순서) | [`deploy/overlays/prod/README.md`](deploy/overlays/prod/README.md) |
| **어떻게 배포·운영하는가** (프로덕션 런북 — 사이트 중립; 절 번호는 설치기 출력·다른 파일이 가리키는 앵커, 옛 번호는 그 문서 부록 Z) | [`deploy/README.md`](deploy/README.md) |
| **k8s 테스트베드(dmsk8s) 운영 — DMS 쪽** (값·순서·되돌림·한계) | [`deploy/testbed/README.md`](deploy/testbed/README.md) (인프라: testbed IaC 저장소 `~/dms-dev/testbed`) |
| **남은 일** | [`docs/BACKLOG.md`](docs/BACKLOG.md) |
| **무엇을·언제·왜 지었나** (빌드 역사 — 2026-10-21 테스트베드 분리 이후) | [`docs/CHANGELOG.md`](docs/CHANGELOG.md) |
| **옛 변경 이력** (동결 — 2026-09~10-21 · 2026-08 슬라이스) | [`docs/history/changelog-2026-09-to-10-21.md`](docs/history/changelog-2026-09-to-10-21.md) · [`docs/history/changelog-2026-08-slices.md`](docs/history/changelog-2026-08-slices.md) |
| **왜 그렇게 설계했나** (원문 근거, 동결 — 색인·상태는 [`docs/history/README.md`](docs/history/README.md)) | [`docs/history/`](docs/history/) |
| **포탈 프론트 개발** (명령·규약) | [`frontend/README.md`](frontend/README.md) |

**드리프트 규칙**: 현재 동작의 진실은 **코드 + 모듈 docstring**이 정의한다.
`ARCHITECTURE.md`는 얇은 지도(모듈·불변식을 가리킴, 메커니즘 재서술 안 함)이고,
`docs/history/`는 왜 그렇게 됐는지의 근거다. 코드를 바꿀 때 불변식
(`docs/ARCHITECTURE.md`의 「불변식」)이 걸리면 그 문서도 함께 갱신한다 — 나머지는
코드가 스스로 말한다.

## 코드에서 반드시 지키는 규약 (위반하면 시스템이 깨진다)

자세한 건 `ARCHITECTURE.md`에, 여기엔 가장 자주 밟는 것만:

- **DB 가 신뢰 경계다.** `create_job` 은 무검증 INSERT 라, tool·경로가 변조될 수 있다는
  전제로 방어한다(stepper 층1 `unknown_tool`, `_abs` fail-closed, 러너 allowlist).
- **null(모름) ≠ 실패, 0 은 정상값.** truthy 검사(`if x:`)로 이 셋을 뭉개지 마라 —
  카운트·로그·큐에서 특히. `is None` 으로 명시 비교.
- **사유 코드는 양쪽 등록**: `frontend/src/lib/reasonCodes.json` 과 `api.ts`
  REASON_MESSAGES 둘 다(양방향 계약 테스트). AST 추출기는 `reason_code=` **키워드
  리터럴**만 읽는다 — 위치 인자로 넘기면 커버리지 밖.
- **비밀번호는 평문으로 저장·전송·에코하지 않는다.** 저장은 `accounts._hash_password`
  (scrypt), 전송은 프런트 `postWithSealedPassword` ↔ 백엔드 `_password_from`
  (password_enc 봉인, 라이브는 평문 422 거절). 비밀번호를 받는 새 훅·엔드포인트는
  반드시 이 통로를 거친다 — `apiSend` 에 password 를 직접 실으면 그 경로만 평문이
  되고 아무 테스트도 빨간불이 아니다. 봉인 상수는 `password_transport.py` 와
  `passwordTransport.ts` 가 바이트 단위로 같아야 한다(대조 테스트 있음).
- **사내 SSO(OIDC, 2026-11-18 — `api/oidc.py`·`routes_oidc.py`)의 설정은 사이트가 클러스터에 직접 만드는 선택 Secret `dms-oidc` 에만**
  있다 — client secret·사내 IdP 주소를 저장소·base·오버레이·values.env·로그에 넣지 마라(런북 `deploy/README.md` §6-9 는 자리표시자만). id_token
  서명 대신 토큰 끝점 TLS 검증을 믿는 설계라 **TLS 검증을 끄는 옵션을 만들지 마라**(사내 CA 는 `DMS_OIDC_CA_PEM`). SSO 세션은 비밀번호 로그인과
  같은 username + epoch 이고, 특권 목록 이름은 자동 생성하지 않으며 root·admin 은 SSO 로 막는다.
- **공유 토큰은 계정·배포 경로를 못 만진다**(2026-10-07). 모든 노드 에이전트가 가진 Bearer 토큰(role admin,
  auth=token)으로 계정을 다시 만들거나 릴리스로 옛 이미지에 롤백하면 특권 게이트가 통째로 무효가 된다 — 계정 변경(관리자 비밀번호
  재설정·인증 잠금 해제 포함, 2026-11-03)은 `accounts_session_required`, 빌드·릴리스·컨트롤 상태·레지스트리 삭제·artifact base 변경·작업(요청) 삭제·배치 기록 삭제(2026-10-26)·배치 스케줄 삭제(2026-11-16)·
  k8s 연동 변경(호출 노드·주기, 클러스터 등록·주소·토큰·TLS·삭제, StorageClass 매핑 — 2026-10-25, `routes_k8s`)·노드 기록 삭제(
  `DELETE /api/admin/nodes/{name}` — 2026-11-25, `node_forget`)·nsync Site 쌍 한도 저장·삭제(2026-12-22, `routes_nsync_site_limits`)은
  `auth.require_session_admin`(`admin_session_required`). 그런 새 변경 라우트를 만들면 `require_admin` 이 아니라
  이 의존성을 쓴다. 이미 적힌 스토리지 Site 를 다른 값으로 바꾸는 PUT 도 같은 403 이지만 라우트는 `require_admin` 그대로다(2026-12-22,
  `SiteChangeForbidden` — 처음 채우기·생략·같은 값과 그 밖의 스토리지 수정은 토큰도 된다). 특권 목록(env `DMS_PRIVILEGED_REQUESTERS` ∪ 계정 화면 부여, 2026-10-12 — 자격 판정은 `privileged.privileged_names`,
  계정 보호는 `privileged.protected_names`(비활성 부여 계정 포함)를 거친다) 이름 계정은 특권 세션 관리자만
  관리(`guard_privileged_account`). admin 역할만으로
  root 자격을 주지 마라 — 자격 부여는 특권 세션 관리자만(`routes_accounts.set_root_grant`). 배치 sync·rm 자식은 배치
  확인 도장이 있는 미리보기, 또는 **미리보기 생략 배치**(2026-12-08, `batches.skip_preview_by` — 자동 확인의 상위 단계라
  `auto_confirm_by` 와 같은 사람)의 **원자 승인**(`data_jobs.skip_preview_grant`)을 받은 자식만 실행된다(`docs/ARCHITECTURE.md`
  「배치 재검토·확인 게이트」 — 확인 게이트 연산은 `domain.confirm_gated` 하나로 가른다). 생략 판정은 stepper 가 Preflight 성공
  지점에서 요청의 `batch_id` → 배치 행으로만 한다. 근거는 `skip_preview.skip_preview_hold` 한 술어 + batches `FOR SHARE` 아래 한 문장
  CAS(`DataJobsRepository.enter_execution_skipping_preview` — 배치 Running·켠 사람 자격·Materialized 연결·요청당 잡 하나·연산과
  도구 짝)다. payload 플래그로 판정하지 말고, 단건 sync·rm 에 열지 마라. 판정이 거짓이면 미리보기로 물러선다(거부 아님 — 취소면
  Cancelled). 사전 점검(Preflight)·실행 전 재점검(exec_preflight)·경로 겹침 관문은 생략 배치도 그대로 거친다. 켜기는 자동 확인과
  같은 특권 세션 게이트·종단 한정이고, 파괴적 배치(rm·delete sync)는 `acknowledge_skip_preview: true`(감사 행)가 필요하다(rm 은
  `auto_confirm_by` 가 이 사람으로 바뀌면 `acknowledge_irreversible` 도). 끄기는 `:skip-preview-off`(→ 미리보기 후 자동 실행)·
  `:auto-confirm-off`(→ 직접 확인, 생략까지)이고 어느 상태에서나 `require_admin`. 연산 집합은 `domain.skip_previewable` 하나다.
  자동 확인을 켠 배치
  (`batches.auto_confirm_by`, 2026-10-11 — 기본 꺼짐, 켜기는 특권 세션 관리자만)도 orchestrator 가 **같은**
  `BatchesRepository.confirm` 을 부를 뿐이다 — 도장·회차 CAS 를 건너뛰는 지름길을 만들지 말고(예외는 미리보기 생략 배치의 원자
  승인 하나뿐이다 — 근거는 `skip_preview_hold` + 자식 단위 FOR SHARE CAS 이고, 배치 수준의 Previewing → Running 은 orchestrator 의
  동의 절 CAS + 감사 `batch/skip_preview_run` 이다. 이 밖의 지름길을 만들지 마라), 단건 sync·rm 에 자동
  컨펌을 넣지 마라(사용자 결정: 단건은 사람이 승인). rm **배치**는 자동 확인을 켤 수 있다(2026-10-21 사용자 결정 — 같은
  날의 「rm 은 늘 사람 확인」을 뒤집었다): sync 와 같은 게이트에 켤 때 「되돌릴 수 없음」 동의(`acknowledge_irreversible:
  true`, 없으면 422 `batch_rm_auto_confirm_ack_required`, 감사 행에 남는다)가 더 붙는다. 연산 집합은 `domain.auto_confirmable`
  하나(켜는 라우트·PreviewReady 분기·`auto_confirm_hold` 공용 — scan·미지 연산은 자동 확인 없음)다 — 세 곳에 따로 쓰지 마라.
  **배치 일시중단**(2026-12-12, `batch_cancel` 모듈 docstring 「일시중단」): 상태는 배치 `Pausing`·`Paused`, 항목 `Stopped` — 셋 다
  비종단이고 자식이 없다. 배치 상태를 가르는 새 코드는 「비종단 = 굴러간다」로 쓰지 말고 `repositories.batches` 의 `DRIVEN_STATES`·
  `PAUSE_STATES` 를 쓴다. `:pause` 는 줄이기만 하므로 `require_admin`(유지보수 중에도), `:resume` 은 root 실행을 다시 일으키므로
  `:rescan` 과 같은 특권 게이트다. 재시작은 새 회차가 아니고(`batch_rounds` 를 쓰지 않는다) sync·rm 은 Previewing 으로만 간다.
  **배치 스케줄러**(2026-11-16, `batch_scheduler`·`repositories/batch_schedules`·`routes_batch_schedules`)의 회차는 사람의
  `:rescan` 과 같은 `BatchesRepository._rescan_locked` **만** 부른다(sync·rm 은 Previewing 으로만 — 그 뒤는 회차마다 기존
  orchestrator 경로: `BatchesRepository.confirm`, 또는 미리보기 생략 배치면 orchestrator 의 넘김 CAS. 지문은 생략이 켜졌을 때만
  `skip_preview` 키를 담는다) — 스케줄러에 confirm·`auto_confirm_by`·`skip_preview_by` 쓰기·Running 직행 지름길을 넣지 마라.
  무장(생성·수정·켜기)은 배치 생성과 같은 특권 게이트(`_require_batch_privilege` — 공유 토큰은 403)를 거친다. 회차마다 켠 사람과
  배치 요청자의 자격을 `privileged.privileged_admin_problem` 으로 다시 본다. 스케줄 삭제는 `require_session_admin` 이다. 파괴적
  스케줄(rm, delete 를 켠 sync — `batch_scheduler.is_destructive`)은 무장할 때마다 「되돌릴 수 없음」 동의(`acknowledge_irreversible:
  true`)를 받고 배치 지문을 남긴다 — 지문이 바뀌면 자동 일시정지(`docs/ARCHITECTURE.md` 「배치 재검토·확인 게이트」의 「스케줄 회차」).
  스케줄이 있는 배치는 최근 `DMS_BATCH_SCHEDULE_KEEP_ROUNDS`(기본 10 — 같은 날 5 → 10)회차만 남는다(2026-11-16, `batch_round_prune` — 컨트롤러가
  `_purge_locked` 로 지운다, 확인 게이트는 건드리지 않는다). 회차 경계(`batch_rounds`)는 `_rescan_locked` 만 남긴다 — 회차를 새로
  시작하는 경로를 만들면 이 몸통을 거쳐라. 정리는 최신 회차의 경계 자식(닻)을 지우지 않는다(commit_order 재사용).
- **새 DB 컬럼은 CREATE TABLE 과 `_ensure_columns` 양쪽**(구형 DB 업그레이드 경로).
  전수 열거 그물(`test_migrations.py`)이 테이블·인덱스 추가·삭제를 잡는다.
- **배치(batch_id)를 가리키는 새 테이블은 배치 삭제 목록에도**(2026-11-16). `repositories/batches.py` 의 `BATCH_DELETE_TABLES`
  (튜플 순서 = 잠금 순서 batch_items → batches → batch_deletions → batch_rounds → batch_schedules → batch_schedule_runs — 스케줄
  발사와 같은 방향, 묘비 `batch_deletions` 는 2026-11-19. DELETE 문 순서로 강제하는 것은 회차 경계 → 스케줄 → 회차 이력)에 넣고 배치 삭제
  세 경로(`BatchesRepository.delete`·`RequestPurgesRepository.delete_batch`·`RequestPurgesRepository.finish_batch_delete` — 백그라운드
  배치 단위 삭제의 마무리) 모두에 같은 트랜잭션의 DELETE 를 넣거나, 이유와 함께
  `BATCH_DELETE_EXEMPT_TABLES` 에. 그물(`test_batch_delete_tables_cover_every_batch_id_column`)은 `batch_id` 이름의 컬럼만 본다.
  아래 요청 삭제 목록과는 별개다 — 요청·잡도 가리키면 둘 다에 넣는다. **배치 단위 삭제의 API 한 트랜잭션은 동기 문턱
  (`DMS_BATCH_DELETE_SYNC_MAX_CHILDREN`, 기본 500) 이하로 묶는다**(2026-11-19 상한 기본 50000 — 큰 배치는 묘비(상태 `Deleting`) +
  컨트롤러 `batch-delete` 청크): 5만을 한 트랜잭션으로 지우는 경로를 되살리지 말고, 묘비가 선 배치를 바꾸는 새 경로는 `_reject_frozen` +
  저장소 원자 가드(409 `batch_deleting`)를 같이 둔다(`docs/ARCHITECTURE.md` 「불변식」).
- **요청·잡을 가리키는 새 테이블·컬럼은 요청 삭제 목록에도**(2026-10-08). FK 가 0건이라 빠지면 지운 요청의 행이 조용히
  고아가 된다 — `repositories/request_purges.py` 의 `PURGED_TABLES` + `_purge_locked`(delete_terminal·delete_batch·prune_round_children(2026-11-16 회차 보존 정리)·
  delete_batch_chunk(2026-11-19 백그라운드 배치 삭제) 공용 몸통, 늦게 들어올 수 있으면 `finish` 의 scrub 도)에 DELETE 를 넣거나, 지우지 않는 이유와 함께 `PURGE_EXEMPT_TABLES` 에. 그물
  (`test_request_delete_covers_every_reference_table`)은 `request_id`·`job_id`·`entity_id` 이름의 컬럼만 본다 — 다른 이름으로
  요청·잡 id 를 담으면 그물 밖이다.
- **base 매니페스트는 사이트 중립, 실 태그는 오버레이에**(2026-09-14). `deploy/k8s` 의
  `image:`·`DMS_JOB_IMAGE` 는 자리표시자(`set-by-overlay.invalid/<img>:set-by-overlay`)뿐이고 계약 테스트가
  고정한다 — 여기에 실 레지스트리·태그를 커밋하면 git pull 한 다른 사이트가 그 값을
  배포한다(실사고). 2026-11-06 부터 `20-config.yaml` 의 `DMS_BUILD_REGISTRY`·`DMS_BUILD_BUILDER_IMAGE` 도 자리표시자이고
  특권 목록은 코드 기본과 같은 `root,admin` 이다(사이트 운영자 이름은 prod values 의 `LOCAL_ADMIN` 으로 렌더가 넣는다). 태그 bump 는 테스트베드 오버레이의 `newTag`(+`patch-config.yaml` 의
  `DMS_JOB_IMAGE`), 사이트는 `values.env`. **테스트베드는 둘이다**(2026-10-21, `deploy/testbed/README.md` §1·§2):
  ssc 클러스터(컨텍스트 `dms`, LDAP 사용)의 오버레이 `deploy/overlays/testbed` 는 **dms-ssc 에만** 있다
  (이 브랜치에선 2026-10-26 LDAP 코드 삭제 때 지웠다 — 되살리지 마라); 이 브랜치의 테스트베드 오버레이는
  `deploy/overlays/testbed-k8s` = **k8s 클러스터**(컨텍스트 `dmsk8s`, **LDAP 없음** — 사용자 결정; 레지스트리·태그 계열·공용
  디렉터리 같은 값은 `deploy/testbed/README.md` §2, 주소·태그 이력은 CHANGELOG) 하나고 **dms-k8s 에서만**(2026-10-22 분리 뒤 이 클러스터의 빌드 소스는 dms-k8s 체크아웃)
  bump. 두 클러스터가 같은 네임스페이스(dms)라 **kubectl 은 늘 `--context` 를
  명시**한다(current-context 는 dms; dmsk8s 를 current 로 만들지 마라). 프로덕션도 같다 — 클러스터 여럿이 ns 이름을 같이 쓰면
  컨텍스트가 유일한 구분이다. 적용은 prod·testbed-k8s 모두 설치기 `sh deploy/install.sh --context <ctx> --site <site>`(매 실행
  `deploy/render.sh <site>` 로 `deploy/.rendered/<site>` 를 다시 렌더 → 가드 → S11 `apply -k`; 설정만 바꿨으면 `--only S11`)다 —
  손 apply 는 testbed-k8s 는 커밋된 오버레이(`kubectl --context <ctx> apply -k deploy/overlays/testbed-k8s`), prod 는 렌더
  디렉터리(`deploy/.rendered/prod/app`)로만 한다(prod 오버레이 디렉터리는 `REPLACE_*` 템플릿이라 직접 `apply -k` 하면 그 글자가
  이미지로 들어간다). raw `kubectl apply -f deploy/k8s` 는
  pull 에서 실패하도록 돼 있다(base 이미지는 자리표시자다). apply 전
  `deploy/overlays/guard-images.sh <dir> --context <ctx>` 가 "렌더 이미지 != 라이브" 면 거부하고(exit 3 — 포탈 릴리스 뒤
  오버레이 태그를 안 맞춘 재적용이 되돌리는 사고 방지; 의도한 변경은 `ALLOW_IMAGE_CHANGE=1`). **포탈 릴리스는 digest 로 고정된다**
  (2026-12-12 — `<reg>/<repo>:<tag>@sha256:…`): 태그만 같은 렌더도 exit 3 이고(`ALLOW_UNPIN=1` 로만 열림) 설치기 S11 은 라이브
  고정을 `app-pinned` 래퍼로 유지한다 — 포탈 릴리스 뒤에는 손 apply 가 아니라 S11 을 쓴다. 이미지 글자에서 태그를 읽을 때는
  `image_ref.split_image_ref`·`lib/imageRef.ts` 만 쓴다. 또 오버레이의
  `kube-context` 파일과 다른 컨텍스트면 거부한다(exit 4 — `--context`·`KUBE_CONTEXT` 가 둘 다 없으면 current-context 를 읽는다). base·testbed-k8s·prod 렌더에 LDAP 이 0건이고 에이전트가
  `dms agent`(root, nslcd 없음)로 뜨는 것을 `tests/test_testbed_k8s_overlay.py`·`test_prod_k8s_overlay.py` 가 고정한다 —
  LDAP 키·env 를 다시 더하지 마라. 포탈 빌드는 이미지에 COPY 되는 사본만 스탬프하므로
  (`build_manifests`) 포탈에서 태그를 지정해 빌드·릴리스하면 live == 동봉 매니페스트라
  드리프트 배지가 안 뜨고, 동봉값이 자리표시자·타 레지스트리면 배지는 "모름"(None) 이다.
  **아티팩트 경로도 같다**(2026-11-03 ③): api/controller hostPath·mountPath·`DMS_ARTIFACT_BASE_URI`·allowlist 는 base 에서
  자리표시자(`/set-by-overlay.invalid/dms/artifacts`)이고 오버레이 replacements 가 `DMS_ARTIFACT_BASE_URI`(`file://<SHARED_DIR>/dms/artifacts`
  — prod 는 values.env `SHARED_DIR`, testbed-k8s 는 patch-config) 하나에서 낸다 — hostPath 는 늘 `type: Directory`(DirectoryOrCreate
  금지), guard-images.sh 는 hostPath 변경도 거부(exit 5, `ALLOW_HOSTPATH_CHANGE=1`), S0·확인은 `deploy/shared-dir-init.sh`·
  `deploy/shared-storage-probe.py`, `<SHARED_DIR>/dms` 와 겹치는 스토리지 등록은 422 `storage_overlaps_dms_state`(deploy/README.md §2d).
- **워크트리 공유 중 커밋은 `git commit -- <경로>`**(pathspec). `git add` 로 인덱스를
  거치면 다른 세션 커밋에 파일이 섞인다(실제 사고 있었음, BACKLOG §5).
- **PYTHONPATH 함정**: venv 의 `dms` 편집설치는 **본 저장소** src 를 가리킨다. 워크트리
  코드를 테스트·실행하려면 `PYTHONPATH=<워크트리>/src` 를 명시해야 한다.
- **런타임은 airgap 이다** (배포 환경은 사내망 — 인터넷 불가. 빌드 타임만 인터넷 가능).
  포탈·백엔드가 런타임에 로드하는 모든 리소스(폰트·아이콘·스크립트·이미지)는 **번들에
  포함**돼야 한다 — CDN `<link>`·외부 fetch 금지. 폰트는 @fontsource 류 셀프호스팅,
  아이콘은 번들되는 라이브러리(lucide-react)나 인라인 SVG. 프론트 빌드 후
  `dist/index.html` 에 외부 URL 참조가 없는지 확인하는 것이 배포 게이트다.
- **제어면(api·controller)은 root 로 돈다 — 파일시스템 권한은 2차 방어가 아니다**
  (2026-09-09; 운영 아티팩트 base 가 root:root 라 uid 0, cap 전부 drop, 이미지 fs
  읽기 전용). 인가는 DB(`_owned_job`/`require_admin`)와 코드 봉쇄뿐이다:
  - artifact base 아래 파일을 여는 코드는 API·컨트롤러 모두 **반드시**
    `artifact_files.open_artifact_fd`(단일 open O_NOFOLLOW|O_NONBLOCK → S_ISREG →
    nlink==1 → 소유자 st_uid∈{0, 요청자 uid} → fd realpath 봉쇄 → 크기 상한)를 거치고
    `owner_uid=job_owner_uid(job)` 를 넘긴다(None 은 fail-closed 404). `open(path)`·
    `os.path.exists`·`os.access`·subprocess 로 사용자 영향권 경로를 만지지 마라.
  - 관리자가 주는 경로는 역할 게이트 + prefix allowlist(`DMS_ARTIFACT_BASE_ALLOWED_PREFIXES`,
    `artifact_base.allowlist_reason`) + realpath 검사 셋 다.
  - uid/gid 부재를 0 으로 기본값 처리하지 않는다 — 부재는 거부(`stepper.identity_problem`,
    `identity_missing_at_step`). uid 0 자체는 privileged 짝이 맞으면 정당. 2026-10-26(LDAP 코드 삭제)부터 **privileged 가
    아닌 신원과 비어 있지 않은 보조 gid 목록도 같은 사유로 거부**한다(정상 producer 가 없고, 그룹 물질화를 지웠으니
    조용히 버리고 돌리면 스냅숏과 다른 권한이다). **단 root 행의 보조 gid 키 부재·None·`[]` 는 통과**(배포 전에 계획된
    잡의 정상 모양) — 부재를 거부로 "강화" 하지 마라, 진행 중 잡이 배포 순간 전부 끊긴다.
  - **dms-k8s 는 k8s 신원 모드 전용 — 모든 잡이 root 이고 근거는 payload `run_as_root` 로만 흐른다**(2026-09-30 →
    2026-10-25 설계 D1~D4 → 2026-10-26 LDAP 코드 삭제, `k8s_access`·`identity` 모듈 docstring): 서버(`routes_requests.submit`)가
    단건에 `run_as_root: true` 를 싣는다(생략 = root, 명시 false = 422 `run_as_root_required`). root 허용은
    `identity.root_allowed`(세션 인증 요청인가 + 특권 허용 스위치) 하나를 제출·계획(`resolve_job_identity` REQUESTED)·컨펌
    세 지점이 쓰고, 권한은 root 자격이 아니라 **k8s RoleBinding 맵핑**(`k8s_access`·`repositories.k8s.access_for` — 일반
    사용자는 PV 주소만, 면제 = `can_run_as_root` 의 관리자 + 특권 목록/부여 + 세션)이 판정한다 — 「모든 잡 root」와
    「맵핑 판정」을 둘로 쪼개는 스위치를 만들지 마라(「root 인데 권한 판정 없음」). 세션 조건은 빼지 마라(공유 토큰 →
    모든 경로 root). 배치 자식(IF_ELIGIBLE)은 특권 목록 판정. planner·stepper 는 `identity.privilege_policy`
    (`run_as_root is True` 또는 배치 자식)만 본다 — 특권 목록에 있다는 것만으로 root 가 되지 않는다. **근거가 없는 행
    (run_as_root 없는 옛 행·목록 밖 생성자의 배치 자식)은 낮추지 않고 `privileged_not_authorized` 로 거부**한다 — 낮출
    비 root 신원(LDAP uid/gid)이 없다. LDAP 리졸버·보조 그룹·노드 신원 프로브는 없고 되살리지 않는다(dms-ssc 라인의 몫).
    설정 안전장치(`DMS_IDENTITY_MODE` 가 k8s 가 아님·`DMS_LDAP_URI` 있음·`DMS_ALLOW_PRIVILEGED_REQUESTERS=false` → 기동
    거부)는 dms-ssc 설정을 잘못 적용한 경우를 막는다 — 지우지 마라. 그룹 denylist 는 평가하지 않는다(그룹 규칙 추가 422
    `denylist_group_unsupported`). 출발점인 2026-09-30 프로덕션 사고(특권 목록이면 어느 화면이든 root → 남의 디렉터리
    소유권을 소스 소유로 덮어씀)는 일반 사용자를 맵핑된 PV 안에 가두고(직접 경로는 면제 관리자만) PV 목적지 결과를 **목적지
    스토리지 기본 소유자**(스토리지 항목의 `default_uid:default_gid`, 기본 0:0 — 제출이 요청에 얼리고 바뀌면
    `storage_owner_changed`)로 맞추는 것(`execution_manifests._auto_chown`)으로 막는다(2026-10-26). 일반 사용자는 늘 이 자동
    규칙이고, 잰 PV 루트 소유자로 맞추는 `pv_owner: "pv_root"` 는 특권 운영자 옵션뿐이다 — 사용자에게 열지 마라.
    **직접 경로** 목적지도 그 스토리지가 PV 를 담으면(pv 늘, both 는 지금 인벤토리의 PV 루트 아래) 같은 기본 소유자로
    맞춘다(2026-10-26 결정 (4) — `k8s_access.direct_dest_owner` 가 payload `dest_owner` 에 얼리고 재확인·배치 자식 컨펌이
    대조); filesystem·PV 밖은 소스 소유 보존 그대로.
  - root 는 매니페스트 **컨테이너 수준**(40-api/41-controller)에만 — Dockerfile `USER
    65532`·migrate 는 유지하고 `test_release_manifest_contract.py` 가 모양을 고정한다.
    "강화" 한답시고 runAsNonRoot/65532 를 넣으면 운영 base 에서 즉시 회귀한다.
  - **「공유 스토리지(base) 접근 불가」는 base 수준 판정으로만 가른다**(2026-11-23 — dms-api 가 CephFS 미마운트 노드에 떠
    모든 잡을 「아티팩트 없음」으로 보인 사고): 아티팩트·리포트를 여는 새 라우트는 실패 경로에서 `api/base_probe.BaseProbe`
    를 물어 down 이면 503 `detail="artifact_base_unavailable"`(리터럴), 아니면 기존 404 — 파일 open 의 errno 로 가르지 마라(존재
    오라클). 판정 표본(`recent_job_ids`)은 「디렉터리가 있어야 하는」 잡만 — dms-k8s 는 결과 파일 만료 잡(`artifacts_expired_at`)을
    뺀다(빼지 않으면 보존일 안에 성공 잡이 없던 멀쩡한 base 가 jobs_missing). base 를 만지는 새 **점검** 코드는
    `artifact_base.BaseCheckRunner` 안에서만(멈춘 마운트). 일시 장애 결과를
    scan_report_digests·ReportReadFailures 같은 캐시에 넣지 마라. API 시작 게이트는 형제 조건(`ApiBaseMonitor.gate_blocking`) —
    무조건 게이트로 「강화」하지 마라(홀로 뜬 파드가 부분 장애를 포탈 전면 장애로 키운다). 불변식 16.
  - 전체 규칙은 `docs/ARCHITECTURE.md` §7 「root 제어면」.

## legacy (제거됨 — git 히스토리에서 열람)

이전 DMS 구현 전체를 보존하던 `legacy/` 는 2026-08-30 사용자 지시로 트리에서
제거했다(새 구현이 완결돼 참조 종료). 과거 설계·운영 제약이 필요하면 git
히스토리(`git show f6cce77:legacy/...`)와 `docs/history/` 를 본다. legacy 코드를
새 구현으로 복사·import 하지 않는 원칙은 그대로다.

## 테스트·검증

- 백엔드: `PYTHONPATH=<워크트리>/src <venv>/bin/python -m pytest tests -q` (~11분, 7770+ passed · 32 skipped — 2026-12-25 답 없이 끊긴 실행·앞선 작업 대기(d77) 기준)
- 프론트: `cd frontend && npx vitest run` (2873+ passed, 154 파일 — 2026-12-25 d77 기준) · `npx tsc -b`
- e2e(실 브라우저): `cd frontend && npm run test:e2e` (58 passed, 24 spec — 빌드 포함, 2026-12-25 기준 — 실패하면 서버 로그가 `/tmp/dms-e2e-*` 에 남는다) — **CI 없음, 수기 게이트**(이미지 빌드 전 게이트는
  `deploy/README.md` §8 「이미지 빌드 전 게이트」)
- 배포 문서·스크립트 계약: 절 번호·출력 문구를 바꾸면 `tests/test_ingress_contract.py`·`test_install_stages.py`·`test_addons_render.py` 등이
  본다 — 번호를 옮기면 가리키는 곳(설치기 출력·주석·다른 문서)을 같은 커밋에서 고치고 `deploy/README.md` 부록 Z 에 대응을 남긴다.
