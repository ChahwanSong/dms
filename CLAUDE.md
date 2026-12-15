# CLAUDE.md

Guidance for Claude Code (claude.ai/code) working in this repository.

DMS: 여러 스토리지 백엔드(CephFS/GPFS/WekaFS/DDN Lustre/Pure Storage/NetApp — 등록
라벨일 뿐 런타임은 mount_path 만 본다)와 Kubernetes 클러스터에 걸친
**스토리지 인벤토리**와 **데이터 잡**(scan/sync/rm)을 관리하는 시스템. FastAPI +
PostgreSQL(제어면) + React 포탈 + 노드 에이전트 + Volcano gang-scheduled 잡 러너.

## 어디를 볼 것인가 (문서 지도)

문서는 **성격별로 분리**돼 있다. 질문 종류에 따라 여기서 시작해라:

| 알고 싶은 것 | 문서 |
|---|---|
| **지금 시스템이 어떻게 도는가** (유지보수 진입점) | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) + 코드의 「왜」 주석 |
| **어떻게 배포·운영하는가** | [`deploy/README.md`](deploy/README.md) |
| **남은 일** | [`docs/BACKLOG.md`](docs/BACKLOG.md) |
| **무엇을·언제·왜 지었나** (빌드 역사) | [`docs/CHANGELOG.md`](docs/CHANGELOG.md) |
| **왜 그렇게 설계했나** (원문 근거, 동결) | [`docs/history/`](docs/history/) |

**드리프트 규칙**: 현재 동작의 진실은 **코드 + 모듈 docstring**이 정의한다.
`ARCHITECTURE.md`는 얇은 지도(모듈·불변식을 가리킴, 메커니즘 재서술 안 함)이고,
`docs/history/`는 왜 그렇게 됐는지의 근거다. 코드를 바꿀 때 불변식
(`docs/ARCHITECTURE.md`의 「불변식」)이 걸리면 그 문서도 함께 갱신한다 — 나머지는
코드가 스스로 말한다.

## 브랜치 모델 (2026-10-22 사용자 결정, 2026-10-25 갱신)

이 파일은 **dms-ssc 라인**의 것이다(dms-k8s 는 자기 CLAUDE.md 를 갖는다). **dms-k8s 의 구현·테스트·브랜치 갱신은 그 라인
전용 Claude 세션이 한다** — 이 라인 세션은 dms-k8s 브랜치·그 오버레이·k8s 클러스터 배포를 건드리지 않는다(사용자 2026-10-22).

- **2026-10-25 부터 이 라인은 dms-ssc 에서 직접 개발한다**(사용자: 「이 세션에서는 이제부터 dms-ssc branch 만 구현 업데이트
  하는거야. main 및 dms-k8s 는 코드 업데이트 하지마.」). origin/dms-ssc 기반 작업 브랜치에서 커밋하고 `git push origin
  HEAD:dms-ssc` 만 한다 — main 으로 push·cherry-pick 하지 않는다. 그래서 아래 「main ≡ dms-ssc」(2026-10-22~24 의 흐름)는 더
  성립하지 않는다(main 은 2026-10-22 의 ec81606 에 멈춰 있다). 공용 파일 목록은 dms-k8s 세션이 골라 가져갈 때의 참고로 남긴다.
- **main ≡ dms-ssc(2026-10-22~24).** 공용 개발은 main 에서 하고 `git push origin HEAD:main`, 같은 커밋을 dms-ssc 로
  cherry-pick 해 push 한다(`git push origin HEAD:dms-ssc` — 이 저장소의 **임시 워크트리**에서. ssc 빌드 체크아웃
  `/home/mason/dms-dev/dms-ssc` 안에서 커밋·cherry-pick 하지 마라: 로컬 커밋이 생기면 cron ff(testbed `dms-src-sync.sh`)가
  멈춰 ssc 빌드가 조용히 낡는다). dms-ssc 가 main 보다 **더** 갖는 것은 SSC 사이트 설치기 — `deploy/overlays/ssc/**`·
  `deploy/addons/ingress-nginx/**`·`tests/test_ssc_render_switch.py`·`.gitignore` 의 ssc 렌더 줄·`deploy/overlays/prod/README.md`
  의 노출 모드 안내 — 뿐이다. 그 밖의 차이를 만들지 마라(점검: `git diff origin/main origin/dms-ssc --stat` 이 이 목록만).
  ssc 포탈은 dms-ssc 체크아웃을 빌드하므로 main 에만 push 한 변경은 어느 테스트베드에도 올라가지 않는다(실증 전에 dms-ssc 로
  cherry-pick·push).
- **dms-k8s 는 별도 라인이다 — LDAP 없음**(사용자 결정 「dms-k8s 브런치에서는 LDAP 을 사용 안할거야」). main 을
  dms-k8s 로 push·merge·ff 하지 마라 — main 에서 `git push origin HEAD:dms-k8s` 금지. **dms-k8s 라인이 자기 커밋을 push 하기
  전까지는 main 이 그 조상이라 이 push 가 ff 로 통과한다** — 그래서 더 위험하다(k8s 라인의 testbed-k8s 오버레이를 지우고
  k8s 빌드 체크아웃까지 cron 으로 따라간다). 두 라인 사이는 **골라서 하는 cherry-pick** 만이고, dms-k8s 로 무엇을 가져갈지는
  그 라인(그 세션)이 정한다.
- **공용 파일 — 바이트 동일로 두는 것이 목표**: `deploy/k8s/**`(base — ssc 라인을 위해 LDAP 키·env 를 그대로 싣고, dms-k8s 는
  오버레이에서 지운다), `deploy/docker/**`(`registry-setup.sh` 포함),
  `deploy/testbed/dms-shared-fs.yml`, `tests/overlay_render.py`, `tests/test_overlay_render_contract.py`,
  `tests/test_release_manifest_contract.py`. 이 라인에서는 main 에서 고치고 dms-ssc 로
  cherry-pick 한다. dms-k8s 는 그 라인이 골라 가져간다(이 라인이 dms-k8s 에 cherry-pick·push 하지 않는다) — base 에 LDAP
  키·env 를 더하는 커밋은 커밋 메시지에 「dms-k8s 는 오버레이 삭제도 필요」 라고 적어 둔다.
- **브랜치별 파일 — 손으로 옮긴다**(그대로 cherry-pick 하지 마라): `deploy/overlays/prod/*`·`deploy/install.sh`·
  `deploy/verify.sh`·`deploy/preflight-cluster.sh`·`tests/test_prod_render_switch.py`(여기는 LDAP 설치기 — 무 LDAP 설치기는
  dms-k8s 라인 소관), `deploy/overlays/guard-images.sh` 와 `tests/test_guard_images_context.py`(2026-12-13 사용자 결정 — 이미 갈라져
  있다: k8s 에는 hostPath 검사·SSA·설치기 층이, 여기에는 `deploy/overlays/pin-images.sh` 짝이 있다), 테스트베드 오버레이와 그 계약(여기는 `deploy/overlays/testbed` + `tests/test_testbed_overlay.py` 만 —
  각 브랜치는 자기 클러스터 오버레이만 싣고, 이 라인의 테스트가 testbed-k8s 의 재유입을 막는다), dms-ssc 의 SSC 사이트
  설치기(위), 문서(`CLAUDE.md`·`deploy/README.md`·`docs/{ARCHITECTURE,BACKLOG,CHANGELOG}.md` — 각자 자기 라인을 서술한다).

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
- **공유 토큰은 계정·배포 경로를 못 만진다**(2026-10-07). 모든 노드 에이전트가 가진 Bearer 토큰(role admin,
  auth=token)으로 계정을 다시 만들거나 릴리스로 옛 이미지에 롤백하면 특권 게이트가 통째로 무효가 된다 — 계정 변경은
  `accounts_session_required`, 빌드·릴리스·컨트롤 상태·레지스트리 삭제·artifact base 변경·작업(요청) 삭제·노드 기록 삭제
  (`DELETE /api/admin/nodes/{name}` — 2026-11-25, `node_forget`)는 `auth.require_session_admin`(`admin_session_required`).
  그런 새 변경 라우트를 만들면 `require_admin` 이 아니라 이 의존성을 쓴다. 특권 목록(env `DMS_PRIVILEGED_REQUESTERS` ∪
  계정 화면 부여, 2026-10-12 — 자격 판정은 `privileged.privileged_names`,
  계정 보호는 `privileged.protected_names`(비활성 부여 계정 포함)를 거친다) 이름 계정은 특권 세션 관리자만
  관리(`guard_privileged_account`). admin 역할만으로
  root 자격을 주지 마라 — 자격 부여는 특권 세션 관리자만(`routes_accounts.set_root_grant`). 배치 sync·rm 자식은 배치
  확인 도장이 있는 미리보기, 또는 **미리보기 생략 배치**(2026-12-09 dms-k8s 이식, `batches.skip_preview_by` — 자동 확인의
  상위 단계라 `auto_confirm_by` 와 같은 사람)의 **원자 승인**(`DataJobsRepository.enter_execution_skipping_preview` →
  `data_jobs.skip_preview_grant`)을 받은 자식만 실행된다(`docs/ARCHITECTURE.md` 「배치 재검토·확인 게이트」 — 확인 게이트
  연산은 `domain.confirm_gated` 하나로 가른다). 생략 판정은 stepper 가 Preflight 성공 지점(`stepper._skip_preview`)에서 요청의
  `batch_id` → 배치 행으로만 한다. 근거는 한 술어 `skip_preview.skip_preview_hold`(켠 사람 자격·옵션 = `auto_confirm_hold` 상위
  집합 + ssc 고유 둘: 생략 칸이 있으면 **켤 때의 스토리지 경로 바인딩** `batches.skip_preview_binding` 대조 — 다르면
  `auto_confirm_storage_changed` 로 자동 확인까지 보류, **배치 요청자의 지금 자격·세션** `privileged.batch_requester_problem` —
  스케줄 `arm_problem` 과 공용; 배치 자식은 PRIVILEGE_IF_ELIGIBLE 이라 자격 잃은 요청자의 자식은 LDAP 신원으로 조용히
  강등된다) + batches `FOR SHARE` 아래 한 문장 CAS(잡 Preflight·배치 Running·두 칸 = 켠 사람·계정 자격·요청 비종단 + 같은
  배치·Materialized 연결·요청당 잡 하나·연산과 도구 짝)다. payload 플래그로 판정하지 말고, 단건 sync·rm 에 열지 마라. 판정이
  거짓이면 미리보기로 물러선다(거부 아님 — 취소면 Cancelled). 사전 점검(Preflight)·실행 전 재점검(exec_preflight)은 생략
  배치도 그대로 거친다. 승인은 LDAP 를 부르지 않는다(「틱의 첫 LDAP 사용 = 계수되는 제출」 유지 — 승인 뒤 첫 제출 관문은
  Executing 이라 걸리면 Failed). 켜기는 자동 확인과 같은 특권 세션 게이트·종단 한정이고, 파괴적 배치(rm·delete sync)는
  `acknowledge_skip_preview: true`(감사 행)가 필요하다(rm 은 `auto_confirm_by` 가 이 사람으로 바뀌면 `acknowledge_irreversible`
  도). 생략 배치의 항목은 바인딩 밖 스토리지로 바꿀 수 없다(422 `batch_skip_preview_storage_mismatch` — 경로를 다시 묶으려면
  끄고 켠다). 끄기는 `:skip-preview-off`(→ 미리보기 후 자동 실행)·`:auto-confirm-off`(→ 직접 확인, 생략까지)이고 어느
  상태에서나 `require_admin`. 연산 집합은 `domain.skip_previewable` 하나다. 켠 사람의 자격 회수·강등·비활성화는 다음
  판정부터다 — 즉시 멈추려면 브레이크를 쓴다. 자동 확인을 켠 배치
  (`batches.auto_confirm_by`, 2026-10-11 — 기본 꺼짐, 켜기는 특권 세션 관리자만)도 orchestrator 가 **같은**
  `BatchesRepository.confirm` 을 부를 뿐이다 — 도장·회차 CAS 를 건너뛰는 지름길을 만들지 말고(**유일한 예외는 미리보기
  생략 배치의 원자 승인**이다 — 근거는 `skip_preview_hold` + 자식 단위 FOR SHARE CAS 이고, 배치 수준의 Previewing → Running 은
  orchestrator 의 동의 절 CAS `BatchesRepository.enter_running_skipping_preview` + 감사 `batch/skip_preview_run` 이다. 이 밖의
  지름길을 만들지 마라), 단건 sync·rm 에 자동 컨펌을 넣지 마라(사용자 결정: 단건은 사람이 승인). rm **배치**는 자동 확인을 켤 수 있다(2026-10-21 사용자 결정 — 같은
  날의 「rm 은 늘 사람 확인」을 뒤집었다): sync 와 같은 게이트에 켤 때 「되돌릴 수 없음」 동의(`acknowledge_irreversible:
  true`, 없으면 422 `batch_rm_auto_confirm_ack_required`, 감사 행에 남는다)가 더 붙는다. 연산 집합은 `domain.auto_confirmable`
  하나(켜는 라우트·PreviewReady 분기·`auto_confirm_hold` 공용 — scan·미지 연산은 자동 확인 없음)다 — 세 곳에 따로 쓰지 마라.
  **배치 일시중단**(2026-12-12, dms-k8s 29378462 이식 — `batch_cancel` 모듈 docstring 「일시중단」): 상태는 배치 `Pausing`·`Paused`, 항목
  `Stopped` — 셋 다 비종단이다. `Paused` 배치와 `Stopped` 항목에는 살아 있는 자식이 없다(`Pausing` 은 끄는 중이라 남아 있을 수 있다). 배치 상태를 가르는 새 코드는 「비종단 = 굴러간다」로 쓰지 말고 `repositories.batches` 의
  `DRIVEN_STATES`·`PAUSE_STATES` 를 쓴다. `:pause` 는 줄이기만 하므로 `require_admin`(유지보수 중에도), `:resume` 은 실행(root, 요청자가 자격을
  잃었으면 요청자 LDAP 신원)을 다시 일으키므로 `:rescan` 과 같은 특권 게이트다. 재시작은 새 회차가 아니고(`batch_rounds` 를 쓰지 않는다)
  sync·rm 은 Previewing 으로만 간다.
- **새 DB 컬럼은 CREATE TABLE 과 `_ensure_columns` 양쪽**(구형 DB 업그레이드 경로).
  전수 열거 그물(`test_migrations.py`)이 테이블·인덱스 추가·삭제를 잡는다.
- **배치(batch_id)를 가리키는 새 테이블은 배치 삭제 목록에도**(2026-11-16). `repositories/batches.py` 의 `BATCH_DELETE_TABLES`
  (튜플 순서 = 잠금 순서 batch_items → batches → batch_deletions → batch_rounds → batch_schedules → batch_schedule_runs — 스케줄
  발사와 같은 방향, 묘비 `batch_deletions` 는 2026-11-19; 발사만 그 사이에 스토리지 공유 잠금을 쥔다)에 넣고 배치 삭제 세 경로
  (`BatchesRepository.delete`·`RequestPurgesRepository.delete_batch`·`RequestPurgesRepository.finish_batch_delete` — 백그라운드 배치
  단위 삭제의 마무리) 모두에 같은 트랜잭션의 DELETE 를 넣거나, 이유와 함께 `BATCH_DELETE_EXEMPT_TABLES` 에. 그물
  (`test_batch_delete_tables_cover_every_batch_id_column`)은 `batch_id` 이름의 컬럼만 본다. 아래 요청 삭제 목록과는 별개다.
  **배치 단위 삭제의 API 한 트랜잭션은 동기 문턱(`DMS_BATCH_DELETE_SYNC_MAX_CHILDREN`, 기본 500) 이하로 묶는다**(2026-11-19 상한 기본
  50000 — 큰 배치는 묘비(상태 `Deleting`) + 컨트롤러 `batch-delete` 청크): 5만을 한 트랜잭션으로 지우는 경로를 되살리지 말고, 묘비가
  선 배치를 바꾸는 새 경로는 `_reject_frozen` + 저장소 원자 가드(409 `batch_deleting`)를 같이 둔다(`docs/ARCHITECTURE.md` 「불변식」).
- **요청·잡을 가리키는 새 테이블·컬럼은 요청 삭제 목록에도**(2026-10-08). FK 가 0건이라 빠지면 지운 요청의 행이 조용히
  고아가 된다 — `repositories/request_purges.py` 의 `PURGED_TABLES` + `_purge_locked`(delete_terminal·delete_batch 공용 몸통, 늦게 들어올 수 있으면 `finish` 의
  scrub 도)에 DELETE 를 넣거나, 지우지 않는 이유와 함께 `PURGE_EXEMPT_TABLES` 에. 그물
  (`test_request_delete_covers_every_reference_table`)은 `request_id`·`job_id`·`entity_id` 이름의 컬럼만 본다 — 다른 이름으로
  요청·잡 id 를 담으면 그물 밖이다.
- **base 매니페스트는 사이트 중립, 실 태그는 오버레이에**(2026-09-14). `deploy/k8s` 의
  `image:`·`DMS_JOB_IMAGE` 는 자리표시자(`set-by-overlay.invalid/<img>:set-by-overlay`)뿐이고 계약 테스트가
  고정한다 — 여기에 실 레지스트리·태그를 커밋하면 git pull 한 다른 사이트가 그 값을
  배포한다(실사고). 태그 bump 는 테스트베드 오버레이의 `newTag`(+`patch-config.yaml` 의
  `DMS_JOB_IMAGE`), 사이트는 `values.env`. **이 브랜치의 테스트베드는 ssc 클러스터 하나다**(2026-10-22 브랜치 분리,
  deploy/README.md 맨 위): `deploy/overlays/testbed`(컨텍스트 `dms`, pkg-01:5000, 태그 `dN`, LDAP 사용, 빌드 소스 =
  dms-ssc 체크아웃) — bump 는 dms-ssc 에서 직접 커밋한다(2026-10-25~; 그 전엔 main 커밋 → cherry-pick). 같은 호스트의 k8s 클러스터(컨텍스트
  `dmsk8s`, pkg-01:5001)는 **dms-k8s 브랜치 소관**이라 그 오버레이가 여기 없다 — 이 브랜치 매니페스트를 raw 든
  오버레이든 거기에 적용하지 마라. 두 클러스터가 같은 네임스페이스(dms)라 **kubectl 은 늘 `--context` 를
  명시**한다(current-context 는 dms; dmsk8s 를 current 로 만들지 마라). 적용은
  항상 오버레이로(`kubectl --context <ctx> apply -k <아래 pin-images.sh 가 낸 디렉터리>`) — raw `kubectl apply -f deploy/k8s` 는
  pull 에서 실패하도록 돼 있다. apply 전
  `deploy/overlays/guard-images.sh <dir> --context <ctx>` 가 "렌더 이미지 != 라이브" 면 거부하고(exit 3 — 포탈 릴리스 뒤
  오버레이 태그를 안 맞춘 재적용이 되돌리는 사고 방지; 의도한 변경은 `ALLOW_IMAGE_CHANGE=1`). **포탈 릴리스는 digest 로 고정된다**
  (2026-12-12 — `<reg>/<repo>:<tag>@sha256:…`): 태그만 같은 렌더도 exit 3 이다(`ALLOW_UNPIN=1` 로만 열림). 손 apply 는 늘
  `D=$(sh deploy/overlays/pin-images.sh deploy/overlays/<site> --context <ctx>)` → 가드 `"$D"` → `apply -k "$D"` 순서로 해 라이브 고정을
  유지한다(prod·ssc 설치기는 스스로 부른다). 오버레이·values 에는 태그만 적는다. 이미지 글자에서 태그를 읽을 때는
  `image_ref.split_image_ref`·`lib/imageRef.ts` 만 쓴다(마지막 콜론 뒤는 digest 의 hex 다). 가드는 또 오버레이의
  `kube-context` 파일과 다른 컨텍스트면 거부한다(exit 4). 포탈 빌드는 이미지에 COPY 되는 사본만 스탬프하므로
  (`build_manifests`) 포탈에서 태그를 지정해 빌드·릴리스하면 live == 동봉 매니페스트라
  드리프트 배지가 안 뜨고, 동봉값이 자리표시자·타 레지스트리면 배지는 "모름"(None) 이다.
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
    `identity_missing_at_step`). uid 0 자체는 privileged 짝이 맞으면 정당. **예외: 보조 gid 키 부재 = `[]`**
    (2026-10-08 — 배포 전에 계획된 잡의 정상 모양이고 더 좁은 권한이다, ARCHITECTURE §7-9). 부재를 거부로
    "강화" 하지 마라 — 진행 중 잡이 배포 순간 전부 끊긴다.
  - **잡의 root 여부는 제출 시점에 확정돼 payload `run_as_root` 로만 흐른다**(2026-09-30):
    planner·stepper 는 `identity.privilege_policy`(`run_as_root is True` 또는 배치 자식)만
    본다 — 특권 목록에 있다는 것만으로 root 가 되지 않는다. 서버(`routes_requests.submit`)는
    **명시 `run_as_root: true` 만** root(자격 필요, 없으면 403), 생략·false 는 비 root 다.
    "관리자 기본 root" 는 **포탈**(SubmitJob `rootEffective`)이 정해 관리자에겐 확정값을 항상
    명시로 싣는다: 자격 있는 관리자는 기본 root, 단 **다른 실행 신원**(owner_username)을
    지정하면 기본은 그 사용자의 LDAP uid/gid. "관리자 + 실행 신원 = 일반 사용자" 가 무조건
    root 로 돌아 남의 디렉터리 소유권을 소스 소유로 덮어쓴 프로덕션 사고가 이 규칙의 이유다 —
    그 경로를 기본 root 로 되돌리지 말고, 서버의 생략 기본값을 root 로 바꾸지 마라(옛 포탈
    탭·me 판정 불일치가 화면에 없던 root 로 돈다).
  - root 는 매니페스트 **컨테이너 수준**(40-api/41-controller)에만 — Dockerfile `USER
    65532`·migrate 는 유지하고 `test_release_manifest_contract.py` 가 모양을 고정한다.
    "강화" 한답시고 runAsNonRoot/65532 를 넣으면 운영 base 에서 즉시 회귀한다.
  - **「공유 스토리지(base) 접근 불가」는 base 수준 판정으로만 가른다**(2026-11-23 — dms-api 가 CephFS 미마운트 노드에 떠
    모든 잡을 「아티팩트 없음」으로 보인 사고): 아티팩트·리포트를 여는 새 라우트는 실패 경로에서 `api/base_probe.BaseProbe`
    를 물어 down 이면 503 `detail="artifact_base_unavailable"`(리터럴), 아니면 기존 404 — 파일 open 의 errno 로 가르지 마라(존재
    오라클). base 를 만지는 새 **점검** 코드는 `artifact_base.BaseCheckRunner` 안에서만(멈춘 마운트). 일시 장애 결과를
    scan_report_digests·ReportReadFailures 같은 캐시에 넣지 마라. API 시작 게이트는 형제 조건(`ApiBaseMonitor.gate_blocking`) —
    무조건 게이트로 「강화」하지 마라(홀로 뜬 파드가 부분 장애를 포탈 전면 장애로 키운다). 불변식 16.
  - 전체 규칙은 `docs/ARCHITECTURE.md` §7 「root 제어면」.

## legacy (제거됨 — git 히스토리에서 열람)

이전 DMS 구현 전체를 보존하던 `legacy/` 는 2026-08-30 사용자 지시로 트리에서
제거했다(새 구현이 완결돼 참조 종료). 과거 설계·운영 제약이 필요하면 git
히스토리(`git show f6cce77:legacy/...`)와 `docs/history/` 를 본다. legacy 코드를
새 구현으로 복사·import 하지 않는 원칙은 그대로다.

## 테스트·검증

- 백엔드: `PYTHONPATH=<워크트리>/src <venv>/bin/python -m pytest tests -q` (~7분 — 디스크 TMPDIR 이 테스트베드 VM IO 와 겹치면 수십 분이라 tmpfs basetemp 를 새로 만들고 끝나면 지운다(~1.1G), 5384+ passed·52 skipped — 2026-12-15 정책 기본값·배치 지정 상한 이식(d214) 기준)
- 백엔드 PG 갈래(경합·교착 시험 `test_pg_*` 는 sqlite 에서 건너뛴다): 일회용 PostgreSQL 에 `DMS_TEST_DB=postgresql DMS_TEST_PG_URL=…` 로
  `test_batch_pause·test_batch_cancel_race·test_repo_batches·test_api_batch_cancel` (161 passed, 건너뜀 0 — 2026-12-13 기준) + 정책 갈래
  `test_api_policies·test_repo_control·test_migrations_policy_seed·test_planner·test_node_cpu_cap·test_placement·test_fanout_limit_contract·test_controller_planner·test_migrations`
  (열셋 합계 508 passed·실패 6 — 6건은 `test_migrations.py` 의 sqlite 전용 시험이라 PG 에서 늘 실패한다(전부터), 그 밖의 실패가 결함 — 2026-12-15 기준). 공용 venv 에 psycopg 가 없다 —
  임시 디렉터리에 `pip install --target` 하고 PYTHONPATH 에 더한다. 컨테이너는 `docker rm -f -v`(볼륨까지)
- 프론트: `cd frontend && npx vitest run` (2230+ passed, 118 파일 — 2026-12-15 정책 기본값·배치 지정 상한 이식 기준) · `npx tsc -b`
- e2e(실 브라우저): `cd frontend && npm run test:e2e` (40 passed, ~5분 — 2026-12-15 기준) — **CI 없음, 수기 게이트**
