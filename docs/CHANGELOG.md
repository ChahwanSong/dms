# DMS 변경 이력 (슬라이스별 빌드 기록)

DMS 를 clean-slate 로 지은 과정의 **완료 기록**이다. 각 슬라이스가 무엇을 만들었고
어떤 실증을 통과했는지, 그리고 구현 중 잡은 플랜 결함·교훈을 담는다.

- **지금 시스템이 어떻게 동작하는가**는 여기가 아니라 [`ARCHITECTURE.md`](ARCHITECTURE.md)
  와 코드의 「왜」 주석을 봐라. 이 파일은 "무엇을·언제·왜 그렇게 지었나"의 역사다.
- **왜 그렇게 설계했나**의 원문 근거는 동결된 설계문서 [`docs/history/specs/`](history/specs/)에
  있다(슬라이스별 design). 구현 플랜(TDD 스크립트)은 일회성이라 트리에서 지웠고 git
  이력에만 남는다.
- **남은 일**은 [`BACKLOG.md`](BACKLOG.md).

## 빠른 인덱스

배포 태그는 제어면 `dms:dNN` 기준이다(에이전트·잡 러너는 바뀐 슬라이스에서만 함께 오른다).

| # | 슬라이스 | 태그 | 한 줄 |
|---|---|---|---|
| — | **Phase 1~3**(기반) | d23~ | core backend · agent/controller · planner · stepper · live-adapters · job-lifecycle |
| 1~2 | 포탈 thin slice · 배치 | | 포탈 골격, 요청/배치 제출 |
| 3 | 스토리지 관리 | | 스토리지 CRUD·리컨실 |
| 4 | 운영 콘솔 | | ops 화면 |
| 5 | 잡 관측성 | | 잡 상태·아티팩트 뷰(실행 로그는 슬라이스 25 까지 409) |
| 6 | 제출 표면 | | scan/sync/rm 제출 폼 |
| 7 | 취소·타임아웃 | | 잡 취소·정책 타임아웃 |
| 8 | 사용자 스캔 경로 | | user scan paths |
| 9 | 관리자 계정·노드 | | 계정·노드 관리 |
| 10 | 운영 강화 | | pod GC·리텐션 |
| 11 | 포탈 이미지 빌드 | | 포탈 주도 빌드(테스트베드에선 구조적 제약 — §21 에서 되살림) |
| 12 | 포탈 위생 | | 이벤트 리텐션 등 |
| 13 | 포탈 롤아웃 | | 포탈 주도 롤아웃 |
| 14 | 모니터링 대시보드 | | 노드 메트릭·Sparkline |
| 15 | 러너 카운트 | d27 | 네 도구(dscan·dsync·nsync·drm) 카운트 파서 |
| 16 | 배포 안전망 | d26 | 매니페스트 드리프트 배지·migrate 락 |
| 17 | 큐 가시성 | d28 | 대기 이력·커버링 인덱스 |
| 18 | 아티팩트 경로 설정 | d29 | DB 가 env 를 이기는 artifact base |
| 19 | 계정 위생 | d30/d31 | 토큰 actor 제한·fail-closed 신원 |
| 20 | Volcano 대기 이력 | d32 | sched_wait 계측 |
| 21 | 포탈 빌드 되살리기 | d33 | 빌드 노드 적합성 프리플라이트 |
| 22 | DB 커넥션 재연결 | d34 | 죽은 커넥션 재연결·readyz 자기종료·connect_timeout |
| 23 | 포탈 e2e | (무관) | Playwright E1~E6, 기하·세션·SPA fallback·풀스택 부팅 |
| 24 | 파괴적 fail-open 봉인 | d35 | 미지 도구 3층 fail-closed·`/` 스토리지 거부·고아 스윕 격리 |
| 25 | 실행 단계 진단 | d36 | vcjob 로그 개방 + 실패 종단 시 `diag_logs` 박제 |
| 26 | 포탈 기능 잔여 | d37 | 아티팩트 다운로드(fd 재사용)·FAST-FOLLOW·고급 sync 옵션 |
| 27 | DB 정합성 | d38 | 死物 `runs` 제거(최초 파괴적 마이그레이션)·finalize 원자화 |
| 28 | 운영·보안 | d39 | 레지스트리 fail-open 비침묵화·LDAP fail-closed 플래그 |
| 29 | 포탈 위생 | d40 | 로그아웃 URL·poll_failed 문구·denylist 인코딩 |
| 30 | 테스트 부채 마감 | d41 | 전수 열거 그물·이중 경로 그물·planner 원자화 |

> 아래 상세 기록은 **작성된 순서**(연대기와 다를 수 있음)로 쌓여 있다. 확정 연대는
> 태그 순서 d26→d41 다. 각 항목은 실증 결과·구현 중 잡은 플랜 결함·교훈을 담는다.

---

## 슬라이스별 상세 기록

### ✅ 설치기 이미지 push 단계 + 신규 사이트 "레지스트리 연결 불가" 오진 수정 — **완료**(2026-09-09, d126)

사용자 보고: 초기 구축 시 install(-ssc).sh 에 push 단계가 없어 레지스트리에 이미지가
없고, 포탈이 "레지스트리 연결 불가"를 보였다. 요청: 설치기에 push 를 넣되(반입과
별개로 자동), 실패해도 파드 구동엔 영향 없다는 것을 WARN 으로 구분해 알릴 것.

- `deploy/install.sh`(prod)·`deploy/overlays/ssc/install.sh`(dms-ssc) 1b 단계
  `push_images`: 이 호스트의 podman/docker 에 있는 dms·dms-agent·dms-mpifileutils·
  buildah 를 values.env 의 REGISTRY/태그로 push. 로컬 이미지 없음·push 실패·
  podman/docker 없음은 전부 **WARN**(설치 계속) — 노드에 반입된 이미지면 파드 구동은
  무관하고 포탈 레지스트리/릴리스/빌드(FROM pull)만 영향이라는 문구를 붙인다.
  끝에 레지스트리 시점의 리포별 태그를 조회해 OK/WARN 으로 보여준다(정보).
  `REGISTRY_TLS_VERIFY=false`(values.env) 면 podman push `--tls-verify=false`.
  `--dry-run` 은 push 대상만 나열.
- 오진 수정: `registry.fetch_repo_tags` 가 404(리포 없음, v2 NAME_UNKNOWN)를
  "연결 불가"(None)로 접던 것을 빈 목록(`[]`)으로 — 신규 사이트의 릴리스 화면
  `registry_ok=false` 오류·레지스트리 화면 "조회 실패"가 사라지고 "태그 없음"으로
  정직하게 보인다. 연결 실패·5xx 는 여전히 None. 문구도 "주소·네트워크 확인 /
  신규 사이트는 빈 목록" 으로 구체화.

### ✅ 컨트롤 상태 no_proxy 힌트(사이트 실제 값) — **완료·실증**(2026-09-09, d126)

사용자 요청: 컨트롤 상태 화면의 no_proxy 힌트로 레지스트리 주소·주소:포트·localhost·
127.0.0.1·.svc·.cluster.local·워커 노드 주소를 포탈에 보여 달라.

- `GET /api/admin/control-state/proxy-hints`(admin): `DMS_BUILD_REGISTRY` 에서
  host/host:port, 고정 항목(localhost·127.0.0.1·.svc·.cluster.local), 워커 노드
  InternalIP(control-plane 라벨 제외, IP 모르는 노드 생략). 노드 조회는 fail-soft
  (`nodes_known=false`). `auto_added` 로 서버가 저장 시 자동으로 보태는 항목도 함께.
- 노드 IP 출처: 에이전트 보고에는 IP 가 없어 API 가 k8s Node 를 읽는다 —
  `KubernetesClient.list_node_addresses`(순수 파서 `node_addresses_from`) +
  **RBAC ClusterRole `dms-api-nodes-readonly`(nodes get/list)** 추가. 기배포 사이트는
  `10-rbac.yaml` 재적용(오버레이 apply) 필요 — 없으면 힌트가 노드 IP 만 생략한다.
- 화면: 프록시 제외 입력 아래 "권장 값: …" + 「권장 값 채우기」 버튼 + 워커 노드 수.
- 실증(테스트베드 d126): RBAC 적용 후 `kubectl auth can-i list nodes --as=
  system:serviceaccount:dms:dms-api` = yes; `GET /api/admin/control-state/proxy-hints`
  = registry pkg-01:5000 / host pkg-01, nodes = dms-w1~w5(10.10.10.11~15, dms-cp1
  제외), suggested = pkg-01,pkg-01:5000,localhost,127.0.0.1,.svc,.cluster.local,
  10.10.10.11~15. 실 Chrome: 컨트롤 상태 화면 힌트 문구 동일 + 「권장 값 채우기」로
  입력이 그 목록으로 채워짐(캡처 d126-no-proxy-hint.png).

### ✅ 겹치는 nsync 에도 집합 동점 규칙 — 조합 넷의 잡 전체 값 비교(dms-k8s d67 이식) — **d216 출하**(2026-12-16, dms-ssc)

출처: d215 는 dms-k8s d66 의 ② 를 옮기며 nsync 양면 후보가 겹치면 집합 동점 규칙을 통째로 끄는 가드를 함께 가져왔고, 그 자리를 BACKLOG 💡 「양면 후보가 겹치는
nsync 의 집합 동점」으로 남겼다. dms-k8s 는 같은 날 사용자 결정 「nsync에 규칙 적용해」로 그 💡 를 37519960(k8s d67)에서 풀었고, 사용자가 ssc 에도 옮기라고 했다
(2026-12-16 「K8s d67을 ssc에도 이식해줘」). k8s d67 의 「dms-ssc 에 넘길 것」: 겹침 가드 대신 조합 비교(`_pick_nsync`·`_fit_chosen`, `_pick_nodes` docstring 의
「T 는 G 의 아는 노드를 모두 담는다」 성질)와 시험 일곱을 가져간다 — 가드만 있으면 겹치는 nsync 에서 「노드 CPU 상한 모름」 단계가 헛되이 남는다.

- **바꾼 것**(`src/dms/placement.py` — k8s 37519960 의 hunk 를 그대로 적용, `_pick_nodes` 부터 파일 끝까지 k8s 와 바이트 동일 — ssc 와 k8s 의 차이는 그 위의 LDAP
  신원 코드뿐이다):
  - d215 의 겹침 가드(`pick["set_ties"] = not set(source) & set(destination)`)를 지웠다. nsync 는 겹침과 상관없이 면마다 규칙을 쓴 선택 T(`set_ties=True`)와 끈 선택
    G(예전 탐욕)를 구하고, 조합 (T, T)·(T, G)·(G, T)·(G, G) 마다 「고른 뒤」 계산(`_fit_chosen` — CPU 상한 모름 접기 → `node_cpu.per_node_limit` 클램프 → limit < 1
    이면 `node_cpu_insufficient`)을 돌려 (잡 전체 노드당 프로세스 큰 것 → 상한 모름 **워커** 수 적은 것 → 규칙을 더 쓴 것)으로 고른다. 오류 난 조합은 빼고, 모두
    오류면 (G, G) 의 오류. T == G 인 면은 한 번만 센다 — 기본값 이하(strict 아님)는 조합이 하나라 예전 그대로다. primary 도 `_fit_chosen` 을 한 번 부른다(리팩터).
  - (G, G) 가 늘 후보라 잡 전체 값·거부는 규칙을 끈 탐욕보다 나빠지지 않고, 실제로는 같다(T 는 그 면 G 의 아는 노드를 모두 담는다 — k8s 의 증명·무작위 대조).
    바뀌는 것은 기본값 위 지정 + 양면 후보가 겹치는 nsync 의 노드 선택뿐이고, 바뀌면 늘 모름 워커가 준다. primary·서로소 nsync 는 d215 와 반환이 같다.
  - 반환 모양·키·의미(candidates·process_count·procs_per_node·procs_per_node_requested·node_cpu_caps·cpu_cap_known·`fanout_limits`)는 그대로 — 포탈·stepper
    재클램프·planner 이벤트·ssc 6b 신원 유예(목표 = min(지정, `fanout_limits.nodes.limit`) — 노드 단계는 이 변경과 무관)·kinds 계약이 그대로 읽는다.
  - 남는 한계(면을 넘어 다시 고르지 않아 모름 노드가 남는 두 모양)는 `_pick_nsync` docstring 「한계」·BACKLOG 📝·deploy/README §12h-3·§12h-4 에.
- **시험**(`tests/test_node_cpu_cap.py` 「④c 집합 동점 규칙」 절): k8s 의 일곱(d66 반례를 「규칙을 끈 쪽이 이김」으로 바꾼 것 하나 + 규칙이 이기는 겹침·한 면만 규칙·
  모름 워커 기준·전부 오류면 탐욕의 거부·남는 한계 두 모양·1536 격자 전수 대조)을 그대로 옮겼다. ssc 에만 있던 목적지 쪽 거울 시험(d215 검토가 찾은 빈칸)은
  가드 시험에서 조합 비교 시험으로 바꿔 남겼다(`test_nsync_shared_candidates_skip_the_rule_on_the_destination_side_too` — 목적지에서 규칙 선택이 소스와 c 를 나눠
  3 이 되면 규칙을 끈 목적지가 이긴다).
- **문서**: ARCHITECTURE 「고르는 순서」, deploy/README §12h-3(노드당 프로세스 상한 문단)·§12h-4(줄어든 값 읽기), BACKLOG(💡 해소, d215 ② 해소 항목의 「예외」,
  📝 「기본 탐욕은 nsync 양면 겹침을 보지 않는다」에 조합 비교 뒤의 남는 맹점).
- **검토**: 리뷰어 셋(이식 충실도·ssc 상호작용·변이) + 검증자 둘(상호작용은 지적 0). 코드 결함 없음.
  - 이식 충실도: `_pick_nodes` 부터 파일 끝이 k8s 37519960 과 바이트 동일(sha256 일치), 빠진 hunk 없음, LDAP 차이 보존, k8s 검토가 찾은 문서 드리프트 셋의
    ssc 짝(ARCHITECTURE 「고르는 순서」·README §12h-3·§12h-4) 모두 반영.
  - ssc 상호작용: `resolve_fanout` 을 부르는 곳은 planner 하나 — 6b 목표(`fanout_limits.nodes.limit`)·`_record_*_event`·`_account_load`, stepper 재클램프
    (`candidate_nodes` 중복 보존 → 같은 나누기 규칙), 워커 반친화·launcher 합집합, confirm 의 blocked_nodes 모두 그대로. 무작위 대조 210만 사례(primary·서로소·
    겹침 × strict·비 strict, caps 0·키 부재·후보 밖 키, 변조 override 포함): 새 ssc == k8s 37519960 전부(repr·오류 같음), d215 대비 primary·서로소·비 strict·
    오류 전부 같고, 겹치는 strict 성공 723,677 중 선택이 바뀐 21,943 은 모두 값·process_count·노드 수 같고 모름 워커 감소(8,205 는 상한을 다 아는 조합이 됨) —
    면별 모름 증가·`cpu_cap_known` 참 → 거짓 0.
  - 변이 69(k8s 의 20 포함): 빨강 58 + 동치 10(증명·무작위 69만 차이 0) + **시험 빈칸 1**. 이식 충실도 쪽 변이에서 **빈칸 1** 더. 둘 다 k8s 에도 있는 빈칸이라
    시험을 더하고 변이마다 빨강을 확인했다: (가) 1536 격자는 모양 여섯이 모두 소스가 큰 쪽이라 「목적지는 늘 규칙 선택」 변이에 초록이었다(맞바꾼 모양에서는
    불변식 위반 71) → 격자에 양면을 맞바꾼 모양을 더함(3072 사례), (나) 모름 워커 수가 caps **키 부재**를 모름으로 세는지 지키는 시험이 없었다(명시 None 만
    모름으로 세는 변이 초록) → `…rule_on_one_side_only…` 끝에 키 부재 경우. 문구: 거울 시험 주석(양면을 「함께」 본다·k8s 태그 한정), README 「(d216)」 위치.
  - 주의: `placement._pick_nodes`·`_pick_nsync` docstring 과 k8s 에서 그대로 옮긴 시험 주석의 「d66」·「d67」은 **dms-k8s 태그**다(ssc d215·d216 에 해당 — ssc
    자기 d66·d67 은 2026-08 릴리스). 바이트 동일을 지키려고 고치지 않았다.
- **시험 결과**: 백엔드 5404 passed·52 skipped(d215 보다 6 — 새 시험 여섯), PG 열세 파일 528 passed·실패 6(늘 같은 sqlite
  전용 `test_migrations`; `test_execution_manifests` 를 더한 열넷도 593 passed·같은 실패 6), tsc 0·vitest 2244(118 파일, 포탈 변화 없음 — d215 와 같음), e2e 40(4.3분).
- **dms-k8s 에 넘길 것**: 위 시험 빈칸 (가) 1536 격자에 양면을 맞바꾼 모양·(나) 키 부재 모름 워커 — 코드는 같고(`_pick_nodes` 부터 바이트 동일) 시험만 없다.
  ssc 의 시험 블록은 이제 k8s 와 셋만 다르다(목적지 거울 시험 하나 + 이 둘).
- **롤아웃**: dms 이미지만(api·controller — 계획은 controller 의 planner), 에이전트·잡 이미지 d210 그대로, 스키마·설정·포탈 코드 변화 없음. 이미 계획된 잡은
  다시 고르지 않는다(stepper 재클램프는 굳힌 candidates 로 줄이기만 한다).
- **출하**(2026-12-16): b5a98283 → 포탈 빌드 `dms` d216(빌드 노드 dms-w1, Succeeded) → 포탈 릴리스 dms-api·dms-controller 함께 `Applied`(40초) — 라이브
  `pkg-01:5000/dms:d216@sha256:e92ddea2…`, 에이전트·잡 이미지 d210 그대로. migrate 두 파드 `migrated`, 재시작 0.
- **실증**(테스트베드 ssc, `--context dms`): nsync 조합 비교 자체는 테스트베드에서 탈 수 없다 — 모든 워커가 두 스토리지를 다 담고 dsync 가 준비돼 있어
  `_select` 가 늘 dsync 를 고르고(겹치는 nsync 가 드문 이유 그대로), 워커 CPU 상한도 모두 안다(1). 그 몫은 단위 시험·무작위 대조다. 라이브는 이번 리팩터
  (`_fit_chosen` 을 primary 도 지난다)의 회귀만 본다: dsync 를 잠시 기본 노드 1 · 배치 지정 상한 노드 2 · 프로세스 4 로 두고(공유 토큰 올리기 403
  `admin_session_required`·세션 저장 200) 노드 2 · 프로세스 8 지정 sync 배치 A → d215 와 같다 — dms-w1·dms-w2, `fanout_limits` nodes {2, 2, batch}·procs
  {8, 4, batch}, 4 → 노드 CPU 상한 1, `procs_per_node_requested` 4, 미리보기 vcjob 워커 2·`DMS_JR_PROCESS_COUNT=2`, 이벤트 정책 → CPU 차례, 미리보기 완료
  (PreviewReady) / B(지정 없음) → dms-w3, kind default. 정리: 취소 → 조용한 60초 뒤 배치 단위 삭제(자식 요청·잡까지), 픽스처 삭제, dsync 바꾼 세 칸만 원래
  값(노드 8·상한 null·null)으로 되돌려 GET 대조 일치(네 정책 모두 바뀐 칸 0), vcjob·잡 파드 0, api·controller 로그 Traceback·step_error 0.

### ✅ 정책 기본값·배치 지정 상한 후속 — 노드 집합 동점·kind 어휘 계약·nsync 접근 이름·시험 보강(dms-k8s d66 이식) — **d215 출하**(2026-12-15, dms-ssc)

출처: dms-ssc 가 d214 이식 검토에서 「dms-k8s 에도 해당」으로 보고한 넷을 dms-k8s 가 2b9a444b(k8s d66)로 고치고 되돌려 보냈다(사용자 전달 2026-12-15 —
「② 를 가져갈 때는 겹침 차단과 그 시험, 상한을 아는 노드끼리의 순서 시험을 함께」, 「ssc 의 옛 서버 시험(607a32f2)은 노드당 프로세스 칸만 본다」,
「① 의 서버 쪽 시험과 ③ 의 이름 변경은 그대로 옮길 수 있다」). k8s 파일을 덮지 않고 hunk 마다 손으로 옮겼다.

- **① kind 어휘를 공용 사례 안으로**: `frontend/src/lib/fanoutLimitCases.json` 에 면별 `kinds`(프로세스 `default`·`batch`·`cpu_unknown`, 노드 `default`·`batch`).
  pytest(`tests/test_fanout_limit_contract.py`)는 `resolve_fanout` 을 갈래 격자(288 조합)로 돌려 면마다 **실제로 나온 kind 집합 == 목록**, planner
  `_record_policy_clamp_event` 가 목록의 kind 마다 다른 원인 문구를 내는지 본다. vitest(`jobTool.test.ts` 「kind 어휘」)는 목록의 kind 마다 프로세스·노드(단면)·
  노드(nsync 면당) 단계 줄이 limit 을 말하는지, 목록 밖 kind 는 줄을 지어내지 않는지 본다. 서버 이름만 바뀌면 포탈이 단계 줄을 조용히 생략하던 구멍이다.
- **② 집합 동점 규칙**(`placement._pick_nodes` — 지정 노드당 프로세스가 정책 기본값을 넘을 때만): 못 담는 자리는 기대값 ≥ m(고른 집합의 기대값 최솟값 = 잡
  전체 값)인 못 담는 노드에서 (모름 뒤로, 기대값 큰 순, 예약, 이름)으로 다시 고른다 — 실효값은 그대로이고 모름 노드는 동점에서만 진다. 예: 기본 8 · 상한 16,
  노드 2 · 프로세스 12 지정, a(모름)·b(6)·c(6) → 예전 [a, b](「지정 12 → 정책 기본값 8(노드 CPU 상한 모름) → 노드 CPU 상한 6」) → 이제 [b, c](「지정 12 → 노드
  CPU 상한 6」). **겹침 가드**: nsync 양면 후보가 겹치면 규칙을 끈다(`set_ties=False`) — 같은 노드를 양면이 뽑으면 상한을 나눠 잡 전체 값이 준다(예: 소스
  a(모름)·b(6)·c(6) 중 2대, 목적지 c → [b, c]+[c] 는 6 // 2 = 3). `_pick_nodes`·`resolve_fanout` 은 k8s 2b9a444b 와 바이트 동일. 겹침 가드 시험·아는 노드끼리 순서
  시험을 포함한 다섯 시험을 함께 옮겼다(`tests/test_node_cpu_cap.py`).
- **③ nsync 정책 창의 접근 이름**(`PolicyDialog`): 배치 지정 상한 노드 칸 = 「배치 지정 상한: 」 + 보이는 라벨(dsync 「…: 노드」, nsync 「…: 노드(면당)」) — 예전
  「배치 지정 상한: 최대 노드」는 nsync 의 보이는 라벨을 담지 않았다(WCAG 2.5.3). vitest 찾기 넷을 고치고 dsync·nsync 접근 이름 시험을 더했다. ssc e2e 17 은 노드 칸을
  찾지 않는다.
- **④ 시험 보강(ssc 에 이미 있던 것은 덮지 않고 강화)**: 옛 서버 시험(`PoliciesList.test.tsx`)에 노드 칸 경우를 더해 세 경우(키 없음 / null·노드당 프로세스 /
  null·노드) — 607a32f2 는 노드당 프로세스 칸만 쳐서 노드 칸 값 비교를 빼도 초록이었다. 행 없는 올리기 게이트에 노드 칸 갈래, strict 경계 시험에 kind 단언,
  「지정 = 한도면 이벤트 없음」을 노드·프로세스·둘 다로, PG 경합 시험의 시작 상한을 명시 None + 단언. k8s 의 「계획 뒤 이벤트 차례(정책 → CPU)」 시험은 ssc 의
  세 이벤트 차례 시험(보조 그룹 → 정책 → CPU)이 이미 덮어 옮기지 않았다.
- **ssc 고유와의 관계**: 6b 신원 유예 목표 = min(지정, `fanout_limits.nodes.limit`)는 고른 노드와 무관해 그대로다. 고르기가 쓰는 후보는 이미 신원(LDAP·특권)으로 거른 집합이라 새 노드가
  들어오지 않는다. 옛·새 `placement` 무작위 대조 125만 사례(일반 50만 + 동점 유도 75만, primary·nsync 서로소·겹침): 실효 노드당 프로세스·process_count 의
  하락·상승 0, `PlacementError` 차이 0, `fanout_limits.nodes`·노드 수 차이 0, 면별 모름 노드 증가 0, `cpu_cap_known` true → false 0, 비 strict·겹치는 nsync 의
  선택 변화 0 — 바뀐 선택 12,487건은 모두 strict·서로소에서 모름 노드가 아는 노드로 바뀐 것이다. 겹침 가드를 뺀 변형은 동점 유도 25만에서 실효값 하락 340·
  오류 차이 91 이라 ssc 에도 가드가 필요하다.
- **검토(적대 검토 워크플로)**: 리뷰어 넷(ssc 상호작용·백엔드 변이·포탈 변이·이식 충실도) + 검증자 셋. 변이 83개 중
  살아남은 것은 동치 변이 넷(검증 — 결과 같음)과 **시험 빈칸 셋** — 셋 다 k8s 2b9a444b 에도 있는 빈칸이라 시험을 더하고 변이마다 빨강을 확인했다:
  (가) 겹침 가드를 목적지 고르기에서만 빼도 초록이었다(기존 시험은 목적지 후보가 하나) → `test_set_tie_rule_is_off_when_the_destination_side_shares_candidates`,
  (나) 담는 노드(head)를 상한 충족(short) 대신 남은 여유(full)로 가르는 변이가 초록이었다(바쁜 담는 노드가 빠져 후보가 node_count 보다 적어진다) →
  `test_set_tie_rule_keeps_a_fitting_node_even_when_it_is_busy`, (다) 배치 지정 상한 **노드당 프로세스** 칸의 보이는 라벨만 바꿔도 초록이었다(접근 이름으로만
  찾는다) → `PoliciesList.test.tsx` 「배치 지정 상한 칸마다 접근 이름 = 「배치 지정 상한: 」 + 보이는 라벨」(dsync·nsync). PolicyDialog 주석의 낡은 「시험·e2e 접점」
  (e2e 는 기본값 칸을 찾지 않는다)을 고쳤다. 반박된 지적: 시험 절 번호 「④c」(파일 안 절 체계)·「deploy/README 런북」(k8s 와 바이트 동일한 중립 표현).
- **문서**: ARCHITECTURE(고르는 순서의 집합 동점 규칙·`kinds`), deploy/README §12h-3·§12h-4(상한을 아는 노드 우선, 「노드 CPU 상한 모름」 단계가 뜨는 조건),
  BACKLOG(세 항목 해소 + k8s 와 같은 남은 둘 — 겹치는 nsync 의 집합 동점 결정, 기본 탐욕의 nsync 양면 겹침 맹점).
- **시험**: 백엔드 5398 passed·52 skipped(d214 보다 14), PG 열세 파일 522 passed·실패 6(늘 같은 sqlite 전용
  `test_migrations`, PG 경합 시험은 PG 에서 실제로 돈다), tsc 0, vitest 2244(118 파일, +14), e2e 40(4.3분).
- **dms-k8s 에 넘길 것**: 위 시험 빈칸 (가)·(나)·(다) — 코드는 같고(`_pick_nodes`·`resolve_fanout` 바이트 동일, PolicyDialog 같은 모양) 시험만 없다.
- **출하**(2026-12-15): 0f46af60 → 포탈 빌드 `dms` d215(빌드 노드 dms-w1, Succeeded) → 포탈 릴리스 dms-api·dms-controller 함께 `Applied`(40초) — 라이브
  `pkg-01:5000/dms:d215@sha256:6f35f752…`, 에이전트·잡 이미지 d210 그대로. migrate 두 파드 `migrated`, 재시작 0.
- **실증**(테스트베드 ssc, `--context dms`): ③ 실 브라우저 1440·375 — 정책 → dsync 편집 창의 배치 지정 상한 노드 칸이 접근 이름 「배치 지정 상한: 노드」(보이는
  라벨 「노드」), nsync 는 「배치 지정 상한: 노드(면당)」(보이는 라벨 「노드(면당)」)로 정확히 찾히고, 옛 「배치 지정 상한: 최대 …」 칸 0, 노드당 프로세스 칸 그대로,
  가로 넘침 0·콘솔 오류 0(저장하지 않았다). ② 회귀(기본값 위 지정 — 새 규칙이 도는 경로): dsync 를 잠시 기본 노드 1 · 상한 노드 2 · 프로세스 4 로 두고(공유 토큰
  올리기 403 `admin_session_required`·세션 저장 200 다시 확인) 노드 2 · 프로세스 8 지정 sync 배치 A → d214 와 같다 — dms-w1·dms-w2, `fanout_limits` nodes
  {2, 2, batch}·procs {8, 4, batch}, 4 → 노드 CPU 상한 1, 미리보기 vcjob 워커 2·`DMS_JR_PROCESS_COUNT=2`, 이벤트 정책 → CPU 차례 / B(지정 없음) → dms-w3, kind
  default. 테스트베드 워커는 CPU 상한을 모두 알아(1) 모름 노드 동점 자체는 라이브로 만들 수 없다 — 단위 시험·무작위 대조 몫. ①·④ 는 시험만 바뀌었다.
  정리: 취소 → 조용한 60초 뒤 배치 단위 삭제(자식 요청·잡까지), 픽스처 삭제, dsync 바꾼 세 칸만 원래 값(노드 8·상한 null·null)으로 되돌려 GET 대조 일치(네 정책
  모두 바뀐 칸 0), vcjob·잡 파드 0, api·controller 로그 Traceback·step_error 0.

### ✅ 정책 기본값·배치 지정 상한 분리 + 줄어든 단계 표시(지정 → 정책 상한 → 노드 CPU 상한)(dms-k8s 이식) — **d214 출하**(2026-12-15, dms-ssc)

dms-k8s 의 740eb78f(그 라인의 2026-12-15 구현, d65 실증)를 ssc 코드에 손 이식했다 — dms-k8s 세션이 33404eb3 사본에 만든 시험 이식 패치(52파일)를 받아
검토하고 고쳐 넣었다(k8s 판으로 파일을 덮지 않음). 사용자 증상은 이 라인(프로덕션 dms-ssc)에서 났다.

사용자(2026-12-15): 「포탈의 배치에서 설정변경을 했는데, 적용되지않는것 같아서 너가 검증좀 해봐.」

- **검증 결과**(프로덕션): 배치 sr5_500 — 배치 행·자식 payload 는 노드 1 · 노드당 프로세스 32 인데 계획·vcjob·hostfile·`-np` 는 8 이었다. 값은 전달됐다.
  `placement.resolve_fanout` 이 노드당 프로세스를 min(정책 `procs_per_node`, 지정)으로 정해(dsync 시드 8) 정책이 상한이라 잘렸고, 그 사실이 화면 어디에도
  보이지 않았다(배치 설정은 32, 실행된 작업은 8). dms-k8s 도 같은 코드였다.
- **사용자 결정**(2026-12-15): 「정책을 기본값·상한 둘로」 — 도구 정책에 기본값과 배치용 상한을 따로 둔다. 단건은 기본값, 배치는 상한까지 올릴 수 있고, 어느 쪽이든
  화면에 줄어든 단계와 실제 적용값을 보인다.
- **용어**(화면·문서·주석 공통 넷): 정책 기본값(기존 칸 `max_nodes`·`procs_per_node`) · 배치 지정 상한(새 칸) · 정책 상한(지정값이 실제로 잘리는 정책 수) · 지정(배치가
  넣은 값). 새 칸의 보이는 라벨·문구에 「최대」를 쓰지 않는다(기존 「최대 노드」·「최대 우선순위」와 겹친다).
- **규칙**(서버가 진실, 포탈은 미러 — 공용 사례 `frontend/src/lib/fanoutLimitCases.json` 을 pytest·vitest 가 함께 읽는다): 단건 = 정책 기본값, 배치 자식(planner 의
  `batch_id`) = min(지정, max(기본값, 배치 지정 상한)). 변조된 상한은 `invalid_policy` 로 거부하되 상한을 볼 일이 없는 계획(단건·지정 없음)은 막지 않고, 기본값보다
  작은 상한은 기본값으로 접는다. nsync 노드 한도는 지금처럼 면당이다. 기본값을 넘는 노드당 프로세스는 고른 노드의 CPU 상한을 모두 알 때만 — `_pick_nodes` 가 상한을
  아는 노드를 먼저 고르고(못 담는 노드끼리는 실제로 받을 값이 큰 순), 그래도 모르는 노드가 끼면 기본값으로 접는다(kind `cpu_unknown` — 1024 까지 모름으로 열면 영구
  Pending gang 이 큐 예약을 쥔다). planner 는 payload 노드당 프로세스 > 1024 도 `invalid_procs_per_node` 로 거부한다.
- **스키마·API**: `policies.override_max_nodes`·`override_max_procs_per_node`(INTEGER, NULL = 기본값과 같음 — CREATE + `_ensure_columns`, 시드 없음, 마이그레이션 그물
  `_V1_COLUMNS` 에 policies 편입, 쌍 수 54 → 56). PUT 은 이 두 칸만 키 부재 = 유지다(라우트는 `model_fields_set` 의 키만 넘긴다) — 병합·정규화는
  `ControlRepository.upsert_policy` 가 잠근 행 위에서 한다(PostgreSQL `FOR UPDATE` + 있는 행은 전 칸 UPDATE — 예전 DELETE+INSERT 는 지운 행이 기다리던 쪽에
  「없음」으로 보여 직렬화가 안 됐다). 보낸 상한 < 기본값은 422 `policy_override_below_default`, 보낸 상한 = 기본값이거나 유지된 상한이 올린 기본값 이하가 되면
  NULL 로 저장(422 아님). 범위 노드 1..2147483647 · 프로세스 1..1024. 상한 칸 올리기는 세션 관리자만(403 `admin_session_required`) — 배치 실행 설정은 특권 3중
  게이트인데 모든 노드 에이전트가 가진 공유 토큰이 정책 화면에서 「배치만」 키우는 새 손잡이를 쥐지 못하게. 기본값 변경은 지금처럼 토큰도 되고 실효 상한
  max(기본값, 상한)을 함께 올리므로 **완전한 경계는 아니다**(기본값을 올렸다 내리며 상한 칸을 남기는 두 번의 PUT 도 통과 — 문서는 그 범위로 썼고, 기본값 올리기까지
  막을지는 BACKLOG 🔒).
- **기록**: worker_pool `fanout_limits`(노드·프로세스 단계마다 지정 · 쓴 정책 수 · 출처 kind default/batch/cpu_unknown — 기존 키는 뜻 그대로,
  `procs_per_node_requested` = 정책 단계·접기 뒤 CPU 클램프 전)와 planner 이벤트 `fanout_clamped_to_policy`(info — 정책 한도가 실제로 결정한 경우만, 후보가 모자라
  준 노드는 정책 탓이 아니다).
- **화면**: 실행 도구 줄(작업 카드·배치 항목·요청 상세) 아래에 줄어든 단계를 한 줄씩(「프로세스: 지정 32 → 정책 상한 16 → 노드 CPU 상한 8」, 옛 행은 라벨 없이).
  배치 생성·실행 설정 창의 입력 범위 1..64 → 1..1024, 정책 상한을 넘는 값에는 늘 보이는 경고(「노드당 프로세스 32 는 정책 상한 16 까지만 적용됩니다」), 거짓이 된
  「정책보다 줄이기만 가능」 문장 삭제. 배치 상세 「실행 설정」에는 「지금 정책으로는 …」 한 줄. 정책 창은 「기본값」·「배치 지정 상한」 두 묶음(빈칸 = 기본값과 같음 —
  저장 응답이 보낸 값과 다르면 「서버가 아직 배치 지정 상한을 모르는 버전입니다(배포 중)」라고 말하며 닫지 않는다), 정책 목록 지표 「노드(기본 / 배치 지정 상한)」 —
  상한이 없어도 「8 / 8」로 생략하지 않는다(이번 사고의 침묵).
- **문서**: deploy/README 새 절 §12h(정하기·저장 규칙, 세션·토큰 경계와 그 한계, 큐 용량 — nsync 는 2배, 줄어든 값 읽기, 롤아웃·되돌리기) + §6 정책 시드 주석 + §9 7)
  되돌리기 한 줄. ARCHITECTURE §5(control.py 행·upsert 함정)·§6(불변식 「노드·프로세스 한도」, podAntiAffinity 공식, 노드 CPU 상한의 이벤트·고르는 순서·모름 규칙)·
  §7(배치 실행 설정, 공유 토큰 경계)·e2e 행 16 → 17.
- **ssc 에서 다르게 한 것**(dms-k8s 740eb78f 대비 — 시험 이식 트리가 이미 한 것 + 이번 검토에서 고친 것):
  - **6b 신원 전파 유예의 목표**(ssc 전용 — k8s 에는 6b 가 없다): `planner.py` 의 목표를 min(지정, 정책 `max_nodes`) → min(지정,
    `fanout_limits.nodes.limit`)으로. 단건·지정 없는 요청은 한도가 기본값이라 그대로고, 배치 자식은 배치 지정 상한까지 기다린다 — 바꾸지 않으면 기본값 위로 노드를
    지정한 LDAP 신원 배치 자식이 전파 중 기본값 대수로 굳는다(6b 가 막으려던 바로 그 사고). 시험 `test_identity_grace_target_uses_the_batch_limit_for_batch_children`
    (옛 식으로 되돌리면 이것만 빨갛다 — 변이 확인). root 자식은 신원 대기가 없어 해당 없다. README §12h-3 에 한 줄.
  - **이벤트 차례**: 계획 성공 뒤 보조 그룹 이벤트(ssc) → `fanout_clamped_to_policy` → `procs_clamped_to_node_cpu` — `test_post_plan_events_keep_the_ssc_order` 로 고정(검토 추가).
  - **가져오지 않은 것**: k8s 2026-11-11 의 정책 큐 이름 검증(`_QUEUE_RE`)과 기존 칸(`max_nodes`·타임아웃)의 int4 상한. 새 칸 `override_max_nodes` 의 위생 상한에
    필요한 `placement.INT4_MAX` 하나만(라우트 `le=INT4_MAX`, 포탈 미러 `fanoutLimits.NODE_LIMIT_HI`). 기존 칸의 2147483647 초과가 PG 에서 500 이 되는 문제는 ssc 에
    남는다(BACKLOG 📝). k8s 커밋이 고친 시험 중 ssc 에 없는 셋(BatchDetail.pages·BatchDetail.schedule — 그 라인 2026-11-16 a5cc398f, BatchTiming — d64)은 손대지 않았다.
  - **시험의 신원 모델**: test_planner 의 새 절은 ssc 모양(요청자 alice `StubIdentityResolver`, `_seed_report_cpu` 에 신원 Ready, 단건 `_single_scan`) — k8s 는 특권
    관리자 + `run_as_root`.
  - **포탈**: BatchCreate 노드·프로세스 칸은 ssc 의 `type=number` 그대로(`max` 만 1024 — k8s 는 11-11 에 text+inputMode). PolicyDialog 의 큐는 trim 하지 않는 ssc 동작
    그대로, `overrideIntError` 는 `requiredIntError` 를 직접 부른다. PoliciesList 우선순위 지표는 ssc 문구(nsync 「dsync 따름」 없음), optionRules 는 fanout 절만
    (priorityClampNote·priorityCapText 없음), BatchDetail 의 `requester_problem`·스토리지 바인딩 그대로, api.ts `admin_session_required` 목록은 ssc 항목 + 「정책 배치 지정
    상한 올리기」(ssc 에는 「배치 기록 삭제」가 없다 — `DeleteRequestsDialog.test.tsx` 정규식 함께).
  - **e2e**: ssc 번호 `frontend/e2e/17-batch-fanout-limits.spec.ts`(E18, 데이터 접두 `e18-`), 원복 사유의 spec 목록은 ssc 번호(04·05·06·09·13·14).
  - **이번 검토에서 고친 것**(적대 검토 일곱 + 반박 검증 셋 — 변이 39개 중 동등 변이 하나 밖에 넷이 살아남아 시험으로 막았다):
    문서 세 곳(`PolicyRaiseForbidden` docstring·ARCHITECTURE 공유 토큰 경계·README §12h-2)이 「상한의 효과는 특권(root) 배치뿐」이라는 k8s 가정을 그대로 옮겼다 —
    ssc 배치 자식은 PRIVILEGE_IF_ELIGIBLE 라 요청자가 자격을 잃으면 LDAP 신원으로 돌고 그때도 상한이 걸린다(문장 수정). 시험 다섯을 더했다: 두 연결 PostgreSQL 경합
    `test_pg_a_keep_save_waits_for_a_concurrent_raise_and_keeps_it`(PROMPT §5 — FOR UPDATE 를 빼거나 DELETE+INSERT 로 되돌리면 빨갛다), strict 경계(지정 = 기본값이면
    모름 노드는 여전히 담음 쪽 — `>` 를 `>=` 로 바꾸면 지정 없는 모든 잡의 노드 선택이 바뀌는데 초록이었다), 이벤트 경계(지정 = 한도면 이벤트 없음), 이벤트 차례,
    정책 행이 없을 때의 토큰 올리기 게이트. 포탈 「배포 중」 판정에 롤링 배포의 실제 모양(마이그레이션 뒤 옛 api 응답에 두 키가 **null** 로 실린다 — 값 비교만 잡는다)
    시험을 더하고 틀린 주석을 고쳤다. README §12h-5 에 롤아웃 중 동시 저장 500(기존과 같음) 한 줄. 반박된 것: nsync 양면 공용 노드의 strict 순위 역전(배포 구성에선
    dsync·nsync 가 늘 함께 Ready 라 생기지 않는다), 경고 글자색(기존 「조정 예고」 관례), e2e 잔여 배치(실행마다 새 임시 DB).
- **롤아웃·롤백**(deploy/README §12h-5): dms 이미지만 바뀐다(api·controller·포탈 — 에이전트·잡 이미지 그대로). 마이그레이션은 자동이다(칸 둘 ALTER, 기존 행 NULL —
  동작 그대로). 상한은 dms-api·dms-controller 롤아웃이 **둘 다** 끝난 뒤 정한다: 옛 api 는 저장할 때 두 칸을 NULL 로 다시 쓰고, 옛 controller 는 상한을 보지 않는다
  (그 사이 계획된 항목은 배치를 취소하고 다시 실행해야 바뀐다). 이 기능 전 이미지(d213)로 되돌리면 상한은 쓰이지 않고(예전 동작), 되돌린 동안 정책을 한 번이라도
  저장하면 두 칸이 지워진다(지워지기 전 값은 그 저장의 감사 행 before 에 남는다) — 다시 올린 뒤 정책 화면에서 다시 정한다.
- **운영에서 32 로 돌리려면**(§12h-1): 출하 뒤 운영 관리자가 포탈에 로그인한 세션으로 정책 → dsync(필요하면 nsync) → 「배치 지정 상한」 노드당 프로세스 32 저장 —
  dms-api·dms-controller 롤아웃이 둘 다 끝난 뒤. 그 뒤 배치를 다시 실행해야 바뀐다(이미 계획된 자식은 8 그대로). 32 가 다 쓰이려면 고른 노드의 CPU 상한도 32
  이상이어야 하고, 상한을 모르는 노드가 끼면 기본값으로 접힌다(줄 끝 「정책 기본값 8(노드 CPU 상한 모름)」).
- **시험**: 백엔드 5384 passed·52 skipped(손대지 않은 33404eb3 보다 92건 많다 — 이식 87 + 검토 5), PG 열세 파일(정책 갈래 아홉 + CLAUDE.md 의 넷)
  508 passed·실패 6(전부 `test_migrations.py` 의 sqlite 전용 시험 — 33404eb3 에서도 같은 6건), tsc 0, vitest 2230(118 파일), e2e 40(최종 트리 4.3분 — 새 17-batch-fanout-limits 3건
  포함).
- **출하**(2026-12-15): 607a32f2 → 포탈 빌드 `dms` d214(빌드 노드 dms-w1, Succeeded) → 포탈 릴리스 dms-api·dms-controller 함께 `Applied`(50초) —
  라이브 `pkg-01:5000/dms:d214@sha256:a24695eb…`, 에이전트·잡 이미지 d210 그대로. migrate 두 파드 `migrated`, 재시작 0.
- **실증**(테스트베드 ssc, `--context dms`): ① 릴리스 뒤 정책 넷 모두 `override_max_nodes`·`override_max_procs_per_node` 키가 null 로 실린다 ② 공유 토큰으로
  상한을 올리면 403 `admin_session_required`(행 그대로), 세션 관리자 저장 200(dsync 기본 노드 1·프로세스 2, 상한 노드 2·프로세스 4) ③ sync 배치 둘(cephfs-dms,
  목적지 다름): A(노드 2·프로세스 8 지정) → node_count 2(w1·w2), `fanout_limits` nodes {2, 2, batch}·procs {8, 4, batch}, 노드당 4 → 노드 CPU 상한 1, vcjob 워커
  2·`DMS_JR_PROCESS_COUNT=2`, 이벤트 「노드당 프로세스 8 → 4 (dsync 정책 배치 지정 상한)」·「4 → 1 (노드 CPU 상한)」 / B(지정 없음) → 노드 1, kind default, 정책
  이벤트 없음. 두 자식 모두 root(uid 0) — LDAP 신원 자식의 6b 유예는 라이브로 타지 않았다(단위 시험 몫) ④ 1440·375: 정책 카드 「1 / 2」·「2 / 4」와 편집 창 두 칸,
  배치 상세 실행 설정 「지금 정책으로는 dsync 로 돌면 4, nsync 로 돌면 2 까지만 적용됩니다(정책 상한)」, 항목·요청 상세 도구 줄 「프로세스: 지정 8 → 정책 상한 4 →
  노드 CPU 상한 1」, 배치 생성(sync) ④ 32 → 「노드당 프로세스 32 는 dsync 로 돌면 4, nsync 로 돌면 2 까지만 적용됩니다(정책 상한)」·⑤ 검토 행 같은 문장(생성은 막지
  않는다 — 만들지 않았다), 가로 넘침 없음·콘솔 오류 0 ⑤ 정리: 취소 → 조용한 60초 뒤 배치 단위 삭제(자식 요청·잡까지), 픽스처 삭제, 정책은 바꾼 dsync 세 칸만
  원래 값(노드 8·상한 null·null)으로 되돌려 GET 대조 일치, vcjob·잡 파드 0 ⑥ api·controller 로그 Traceback·step_error 0, 재시작 0.

### ✅ dms-api 메모리 상한 1Gi → 16Gi(요청 256Mi → 512Mi) — 프로덕션 OOM (2026-12-14, dms-ssc)

프로덕션 dms-api 가 1Gi 상한에서 OOM 으로 죽었다(사용자 보고) — base `deploy/k8s/40-api.yaml` 의 값만 올렸다(처음 4Gi, 같은 날 사용자 지시로 16Gi. 코드·이미지 변경 없음,
컨트롤러는 1Gi 그대로). 노드의 남은 메모리가 상한보다 작으면 상한보다 노드 메모리 부족이 먼저 온다. 무엇이 메모리를 썼는지는 아직 모른다(테스트베드는 평소 약 130MiB 라 재현되지 않는다). 포탈 릴리스는 이미지만 바꾸므로 이 값은 **매니페스트를
apply 해야** 들어간다(사이트 설치기 또는 §4/§5 손 apply — api 파드가 한 번 다시 뜬다).

### ✅ 배치 일시중단·재시작 + 같은 태그 재배포(dms-k8s 이식) — **d213 출하·실증**(2026-12-13, dms-ssc)

dms-k8s 의 세 커밋(29378462 두 기능 · 0300573d·c7e546f0 재검토 후속 — 그 라인의 d61~d63)을 ssc 코드에 손 이식했다 — 시험 이식 패치
(`handoff/pause1212-ssc/materials`)를 받아 검토하고 고쳐 넣었다(k8s 판으로 파일을 덮지 않음). 사용자 결정 셋: ① 운영 설치기(`deploy/overlays/ssc/**`)
도 digest 를 안다(「넣어」 — 저장소에만, 운영 클러스터·values.env 는 그대로) ② 자동 실행만 켠 배치의 요청자 자격 상실 보류는 지금대로 두고 BACKLOG
③ `guard-images.sh` 와 그 시험은 공용 목록에서 브랜치별 목록으로 옮긴다(CLAUDE.md).

- **배치 일시중단**(`batch_cancel` docstring 「일시중단」): `Previewing`·`PreviewReady`·`Running` → `:pause` → `Pausing` → 끈 자식의 파드·vcjob 이 클러스터에서
  사라진 것을 확인한 뒤 `Paused` → `:resume`. 항목은 `Stopped`(셋 다 비종단), 자식 사유 `stopped_by_batch_pause`. 중단은 `require_admin`, 재시작은 `:rescan` 과
  같은 특권 게이트. 재시작은 새 회차가 아니고 sync·rm 은 미리보기부터 다시 한다. 새 DB 칸은 없다.
- **같은 태그 재배포**: 포탈 릴리스가 워크로드·잡 이미지를 `<태그>@sha256:…` 로 고정한다(`releases.digest`·새 칸 `releases.redeploy`). `same_tag` 거절은
  없앴다. 손 apply 는 `pin-images.sh` 래퍼로 고정을 유지하고, 가드는 고정을 푸는 apply 를 exit 3 으로 막는다(`ALLOW_UNPIN=1` 로만 연다).
- **패치와 다르게 한 것**(검토 — 워크플로 9 에이전트, 23 건 중 must_fix 0): ① 클러스터 조회가 실패하면 남은 잡 전부를 상한 안에서 지운다(`clear_leftovers` —
  빈 목록으로 접어 취소 뒤 잡이 남았다) ② 한 객체의 삭제 실패가 같은 잡의 나머지 삭제를 막지 않는다 ③ 재실행 두 길이 잠근 행에서 일시중단을 보면 쓰지
  않고 409(거짓 200 + 실패 사유 소실) ④ 이미지 삭제: 사용 중 태그의 digest 를 못 읽으면 502, 무엇이 쓰이는지 못 읽으면 503 `registry_usage_unknown`
  (보호가 장애 순간에 열렸다) ⑤ 만료된 미리보기와 겹친 중단이 항목을 실패로 세지 않는다 ⑥ 깨진 배치 하나가 다른 배치를 `Pausing` 에 가두지 않는다
  (`sweep_cancelled` 를 `finally` 로) ⑦ 포탈: 사이트 스위치로 특권이 꺼진 경우의 스케줄 문구, 일시중단·재시작의 옛 거부 문장 ⑧ 시험: `test_pin_images` 가 실
  docker·podman 을 부르지 않게(공용 레지스트리에 push 할 수 있었다), PG 시험에 URL 이 없으면 조용히 sqlite 로 돌지 않고 실패. ①~⑥ 은 dms-k8s 도 같은 모양
  — 보고만 했다.
- **시험**: 백엔드 5310 passed·51 skipped, PG 네 파일 161 passed(건너뜀 0), tsc 0, vitest 2178(115 파일), e2e 37. 검토 중 PostgreSQL 경합 퍼즈에서 교착·갇힌
  배치·틀린 집계 0.
- **출하**: 코드 ed992acd → 포탈 빌드 `dms`(fcd141c7, digest `9bb8ac21…`) → 릴리스 #215 dms-api·#216 dms-controller(40초 Applied, 옛 api 가 냈으므로 digest 고정
  없음 — 예상대로). 후속 b4ed7f0e 를 **같은 d213** 으로 다시 빌드(90a1ba84, `a1744ab8…`)해 #217·#218 로 재배포. 에이전트·잡 이미지는 d210 그대로이고 에이전트만
  같은 태그로 재배포해 고정했다(#219). 첫 digest `9bb8ac21…` 는 레지스트리에 태그 없이 남는다.
- **실증 — 일시중단**(cephfs-dms 의 전용 디렉터리, 가짜 데이터 3.1GB): sync 4건을 복사 파드가 도는 중에 한 번, 목적지에 159MB 를 쓴 순간에 또 한 번 멈춤 → 각각
  7.3초·0.9초에 `Paused`, 파드·vcjob 0, 12초 동안 목적지 크기 불변 → 재시작 → 미리보기 → 다시 확인 → 4건 성공, 원본과 체크섬·소유·권한·시각 동일. 중단 중 재실행·확인·
  중단·전체 재실행은 모두 409. scan 은 재시작하면 확인 없이 곧바로 `Running`. 중단 → 취소 = 남은 항목 전부 Cancelled(그 배치의 전체 재실행도 됨), 중단 → 남은 항목
  삭제 = `Completed`. 화면 버튼만으로 중단·재시작(1440·375, 콘솔 오류 0).
- **실증 — 자격을 잃은 요청자**: DMS 계정이 없던 LDAP 사용자로 임시 관리자를 만들어 root 자격을 주고 배치를 돌리다 중단 → 자격 회수 → 재시작 창의 주황 줄과
  `requester_problem=not_privileged` → 새 자식 셋의 실행 uid 가 0 에서 그 LDAP uid(10005)로, 3건 성공. 계정은 지웠다.
- **실증 — 재배포**: 워커에서 digest pull 확인 뒤 api·controller 36초. 이력에 「재배포」와 digest, 라이브 `d213@sha256:a1744ab8…`, 새 파드에 새 코드. dms-w1 에는 옛 내용의
  d213 이 캐시돼 있었다(태그만 다시 썼다면 옛 이미지로 떴을 조건 — 새 파드는 w2·w3 에 떴고, w1 은 digest pull 로 새 내용을 받는 것까지 확인). 원래 오버레이의 가드 exit 3,
  래퍼는 0, 손 apply 로 바뀐 것은 새 migrate Job 과 ConfigMap `DMS_JOB_IMAGE` d194 → d210 뿐이고 api·controller·agent 파드는 다시 뜨지 않았다. 에이전트 재배포(111초) 직후
  마운트가 비었다가 약 60초 뒤 세 노드 모두 돌아왔다.
- **로그**: 재배포 뒤 파드 재시작 0, API 로그 Traceback·deadlock 0(5xx 는 기동 직후 `/readyz` 503 한 번), 실증 전체 동안 `step_error` 이벤트 0(컨트롤러는 stdout 에 쓰지 않아 이벤트로 본다). 첫 릴리스 때 옛 파드의 `db_reconnected` 1건은
  새 칸이 생겨 캐시된 계획이 무효가 된 것(`db.py` 가 아는 경우).
- **실증하지 않은 것**: 고정한 이미지를 노드가 받지 못할 때의 `ALLOW_UNPIN` 절차, 옛 digest 에 새 태그 붙이기(skopeo), d212 로 되돌리기, 잡 이미지의 같은 태그
  재배포, 운영 설치기(시험만).

### ✅ 모양이 틀린 summary 가 잡·배치를 멈추지 않게 — summary 신뢰 경계·BIGINT 상한·깊은 중첩·미리보기 files 합 상한(dms-k8s 이식) — **d212 출하·실증**(2026-12-10, dms-ssc)

d210 이식 끝에 이 라인이 dms-k8s 로 **보고만** 한 두 건(⑤ 옛 항목 JOIN 이 data_jobs 를 통째로 훑는다·`summary_failure_reason` 의 해시 불가 rc
TypeError)을 dms-k8s 가 고치면서(579f0d55·bdc1e5e5, d60 실증) 적대 검토 두 번이 같은 계열의 기존 결함 넷을 더 찾아 같은 커밋에서 막았다. ⑤(A —
d5d316c3)와 rc 가드(B — 5da1b9d1)는 ssc 에 이미 있었으므로 **나머지 넷(C·D·E·F) + 문서·시험 보강**을 ssc 코드에 손 이식했다(k8s 판으로 파일을
덮지 않음). 새 사용자 결정·새 사유 코드·새 DB 열은 없다(`summary_unstorable` 은 이벤트 종류).

- **신뢰(ssc 사실 — k8s 보다 무겁다)**: k8s 는 summary.json 이 root 전용 base 에 root 러너가 쓰는 파일이라 넷이 「변조·러너 회귀 방어」였다. ssc 는
  러너가 phase 디렉터리를 잡 실행 신원에게 넘기고(`dms_job_runner.runner` 6b `chown -R uid:gid`) 컨트롤러 리더도 소유자 uid ∈ {0, 잡 실행 uid}를
  받는다(`wiring.build_summary_reader` → `artifact_files.inode_allowed`) — 실행 신원으로 그 경로에 닿는 손은 summary.json·dscan-report.json 을 바꿀 수
  있다. 부모 디렉터리 잠금(`deploy/README.md` §2b-3 의 750·700, 테스트베드 770)은 배포 규칙이라 코드는 믿지 않는다(docstring 도 그렇게 썼다).
- **C summary 신뢰 경계**(`stepper._summary_store_problem`·`_summary_too_deep`·`JobStepper._read_summary`): 짝 없는 서로게이트(`\udcff` JSON
  이스케이프 — 파일 바이트는 ASCII 라 엄격 UTF-8 관문을 지난다)는 DB 쓰기에서 UnicodeEncodeError, NaN·Infinity·재귀 한도(~1000 단) 근처의 깊은
  중첩은 DB(TEXT)엔 들어가지만 포탈 API 가 응답을 못 만들어 500 이다. 이런 summary 는 모름(None)으로 접고 `summary_unstorable`(payload ref·error)
  경고를 남긴다 — 깊이는 러너 3단 대비 여유를 둔 32 단을 넘으면 접는다(`TooDeep`, 스택으로 센다). 세 읽기 지점(`_surface_failed_artifact`·
  `_poll_execution` 성공·`_poll_preview` 성공)이 모두 거친다. None 의 뜻은 자리마다 지금의 「summary 없음」(실행 성공 = summary_unavailable,
  미리보기 성공 = empty_preview 거부, 실패 = summary 사유 폴백 없음 — 마커가 있으면 마커, 없으면 넘어온 사유). 예전엔 서로게이트가 성공·실패·시간초과·미리보기 **모두**
  종단 전이 전에 던져 잡이 run_once 의 step_error 루프에 매 스윕 꼈다(재시도 상한 없음 — 비종단이라 요청 삭제도 막힌다).
- **D BIGINT 상한**(`data_jobs._COUNT_MAX = 2**63-1` — `_as_count`): 넘는 files·bytes 는 typed 칸에 모름(NULL — 0 이 아니다), JSON 사본은 그대로.
  예전엔 PG 22003·sqlite OverflowError 로 같은 step_error 루프. 러너는 sync·rm 수치는 int64 로 자르지만 **dscan 은 자르지 않는다**
  (`parse_scan_counts` 의 total_entries, `_scan_total_bytes` 의 히스토그램 bytes 합) — ssc 에선 실행 신원이 쓰는 dscan-report.json 만으로도
  닿고, 이론상 **변조 없이도** 겉보기 크기 합이 8 EiB 를 넘는 희소 파일이면 넘을 수 있다(러너는 버킷 bytes 를 상한 없이 합친다 — `parsers`;
  dscan 이 st_size 를 uint64 버킷으로 더한다는 것은 포크 소스 기준, 이 저장소 밖).
- **E 어댑터 깊은 중첩**(`execution_volcano.read_summary`): 1 MiB 상한 안의 `"[" * 20만` 은 json.loads 가 RecursionError — except 밖이라 성공
  분기에서 같은 루프였다. 이제 모름.
- **F 미리보기 files 합 상한**(`batch_orchestrator.preview_files` 가 `data_jobs._as_count` 를 쓴다): 4300 자리 files 둘의 합(4301 자리)이 confirm
  감사 행 dump_json 에서 ValueError → 자동 확인은 orchestrator 틱마다 던져 run_once 가 배치별로 감싸지 않으니 그 뒤의 확인 대기(PreviewReady)
  배치들(created_at 순 — 활성 배치는 먼저 돈다)과 `sweep_cancelled` 가 그 틱에 돌지 않았고(미리보기 만료·배치 취소·자동 확인 끄기까지), 사람의
  확인은 500 이었다. 러너의 미리보기 수는 모두 int64 로 잘리므로 F 는 summary.json 변조 방어다.
- **사용자가 닿는가(ssc, 검토 재확인)**: ① 그릴 수 없는 summary 를 브라우저로 싣는 응답은 둘 — `GET /api/user/requests/{id}/jobs`(`routes_jobs.list_jobs`
  — 요청자 본인 또는 그 요청을 연 관리자, result_summary·preview_summary)와 `GET /api/admin/batches/{id}` 의 view 없음·`all`·`items`(`list_items_detail`
  — preview_summary, 관리자). 관리자 전체 목록(요청·배치·사용량·metrics)·`view=summary`·`reasons`·`payloads`·`:confirm` 응답에는 없다. ② dscan
  리포트 경로(위 D). ③ 배치 자식은 `identity.privilege_policy` 가 IF_ELIGIBLE — 자격이 있으면 root(쓸 수 있는 uid 0), 요청자가 자격을 잃으면 거부가 아니라
  배치 생성자 자신의 LDAP 신원으로 강등된다(owner_username ≠ 요청자면 planner 가 `privileged_not_authorized` 로 거부) — 그 uid 가 쓸 수 있는 것은
  자기 잡의 summary 뿐이다. 정상 배포에선 요청자 셸이 base 부모를 지나지 못한다(§2b-3).
- **이미 있던 것**: A ⑤ 스칼라 서브쿼리(d5d316c3, 문장 k8s 와 바이트 동일)·B rc int 가드(5da1b9d1). k8s 의 docstring 보강으로 `reason_overview` 에
  k8s 실측(④ 는 EXISTS 유지 — 스칼라 판정이 PG 16·17 에서 늘 더 느림, 옛 ⑤ JOIN 은 generic plan 에서도 Hash, jit 문턱)을 더하고 시험 둘(④ EXISTS·⑤
  스칼라 SQL 모양 고정 + 잡 없는 옛 항목을 최신 자리에 둔 수 의미)을 옮겼다. B 쪽 보강 시험(미리보기 실패의 odd rc·matrix 루프·step_error 0)도.
- **문서**: ARCHITECTURE 「파일 이름은 바이트다」에 summary 신뢰 경계 한 문장(ssc 판은 「§7 「root 제어면」 3·4」 반 문장과 「러너가 자르지 않는
  dscan 값 포함」 괄호를 더하고, 깊은 중첩은 「재귀 한도 근처에서 API 가 못 그린다 — 32 단은 방어값」으로 — k8s 판의 「32 단 넘는 중첩은 API 가
  못 그린다」는 실측(jsonable_encoder 990 단까지 됨)과 달라 고쳐 옮겼다, k8s 에 보고; k8s 에서 그 뒤에 이어지는 dscan invalid_name_entries 문장은
  ssc 에 원래 없다). BACKLOG: orchestrator 배치 단위 격리, 접힌 summary 이벤트 어긋남 둘(k8s 같은 코드 — 그 라인에 보고),
  dscan 리포트 소비자 상한 없는 정수(API 500), 러너의 dscan-report.json 읽기 봉쇄 밖, 이식 전 저장 행.
- **시험**: 여섯 파일(`test_stepper_summary_reason_1209`·`test_execution_volcano`·`test_batch_auto_confirm`·`test_batch_reason_evidence`·
  `test_batch_confirm_gate`·`test_events_outside_transaction`)이 수정 전 src(0ee3b8e6)에서 **29 실패**(k8s 판을 ssc 로 옮긴 21 — 서로게이트 ×
  실행 셋·미리보기 셋, 그릴 수 없는 summary × 실행·미리보기 넷씩, BIGINT 실행 넷, 깊은 JSON 어댑터, preview_files·orchestrator 틱, 경계 함수 — +
  검토 보강 8: 실패·시간초과의 그릴 수 없는 summary 넷, BIGINT 시간초과 둘, 사람 확인 라우트 BIGINT, 트랜잭션 밖 `summary_unstorable` 이벤트), 수정
  뒤 273 passed·2 skipped(PG 전용). 회귀 가드 둘(BIGINT 경계값 2**63-1 은 승격, 미리보기 BIGINT 는 사본 그대로 ConfirmPending)은 수정 전에도 통과가
  맞다. 변이 8 모두 죽음(검토 보강 전 측정): 접기 끔 15·상한 무력화 6·RecursionError 안 잡음 1·preview_files 옛 검사 1·B 가드 제거 7·⑤ JOIN 2·
  깊이 검사 끔 3·실패 경로 미배선 4. 역순 실행 통과(순서 무관). 전수 **5131 passed·41 skipped**(tmpfs basetemp — 디스크 TMPDIR 은 VM IO 와 겹쳐
  30분에 30%라 끊고 다시 돌렸다), e2e **35 passed**(3.8분 — 하네스의 v2 summary 가 바뀐 세 읽기 지점을 실제로 돈다). 프런트 무변경이라 vitest·tsc 생략.
- **출하(d212)**: 코드 bb5b0311·문서 53a4a8d0 push → cron `SYNCED 0ee3b8e -> 53a4a8d` 뒤 포탈 빌드 **`dms` 하나**(빌드 f40fcc87, commit
  53a4a8d0, Succeeded) → 릴리스 dms-api(#213, 20초 Applied) → 옛 파드 사라짐 확인 → dms-controller(#214, 20초 Applied) → 옛 파드 삭제 + 30초.
  dms-agent·잡 이미지(`DMS_JOB_IMAGE`)는 d210 그대로. 새 DB 열·base 매니페스트 변경 없음 → `apply -k` 안 함(오버레이는 dms newTag 만 d212).
- **실증(d212)**: 순수 함수 점검(`handoff/fix60-ssc/materials/probe-ssc.py`, 읽기 전용) — 릴리스 **전** d211 컨트롤러·API: rc `[1]`·dict·1.0·True·None →
  None, 1·255 → `tool_aborted`(B 는 이미 있음), `boundary: not in image`. 릴리스 **뒤** d212 컨트롤러·API 둘 다: rc 같음 + `store_problem` valid·big-int →
  None, surrogate → `UnicodeEncodeError`, nan·1e999 → `ValueError`, depth40 → `TooDeep`, `_as_count` 2**63-1 → 그대로·2**63·-1·True → None,
  `preview_files huge x2 + 5 -> 5 2`. 컨트롤러·API 로그(15분) Traceback·step_error 0, 재시작 0, 릴리스 뒤 events 0건(유휴 — `step_error`·
  `summary_unstorable` 없음), 컨트롤러 base 점검 06:11:34Z ok(새 파드). 라이브에 나쁜 summary·큰 preview files 를 심는 재현과 선택 종단 간 실증은
  하지 않았다(단위 시험 + 파드 점검이 k8s d60 실증과 같은 수준 — `/cephfs/dms`·base 권한 무변경).

### ✅ 7434e1c5 나머지 넷 + 로그인 복귀 + 배치 항목 행 줄바꿈 — 없는 /api JSON 404·405·보호 화면 /me 5xx 제자리 재시도·세션 만료 /me 폭주 차단·표 칸 nowrap·점검 파드 고정 시한 10분(dms-k8s 이식) — **d211 출하·실증**(2026-12-10, dms-ssc)

d210 실증 뒤 남겨 둔 dms-k8s 7434e1c5 의 결함 넷(#1·#2·#3·#5 — #4 vcjob 시한은 62ebad69 로 이미 이식)을 사용자 결정 「권고대로. #2 도 수행.」대로
ssc 코드에 **손 이식**했다(k8s 판으로 파일을 덮지 않음). 「#2 도 수행」 = 권고에서 빼 두었던 73d29c1e 의 **로그인 뒤 원래 화면으로 복귀**도 함께.
#3 을 정할 때 같이 보기로 한 배치 상세 항목 행 말줄임은 73d29c1e 의 B75 를 **(b)안**(줄바꿈 레이아웃만 — 'sync · '·'scan · ' 접두 유지)으로.
네 결함 모두 d210 라이브에서 먼저 재현했다(조사 4 + 독립 검증 4).

- **#1 없는 /api 경로**: GET 이 200 index.html 이라 포탈 `request()` 가 SyntaxError 원문을 냈고, POST 전용 `/api/auth/login`·PUT·DELETE 전용 라우트의
  GET 도 405 대신 index.html 이었다. `api/app._SpaFallbackRoute`(catch-all 의 `matches()` 가 `/api`·`/api/*` 를 Match.NONE — `/apiary` 등은 SPA) +
  `FastAPI(redirect_slashes=False)`(짝 — 없으면 매치에서 빠진 끝 슬래시 /api 가 TLS 엣지 뒤에서 `http://` 307, SSC 비표준 포트면 깨짐). 회귀 8개
  (`tests/test_api_spa.py` — k8s 7개를 ssc 라우트로 + 정적 디렉터리 없는 앱의 끝 슬래시), FastAPI 0.141.1(저장소 venv)·0.166.0(라이브 이미지 판) 두 판 통과.
  ARCHITECTURE 의 틀린 불변식(「/api 가 먼저 매칭된다는 순서가 전제」)과 「라우터 26개」(28)를 바로잡았다.
- **#2 보호 화면 세션 확인**: RequireRole 이 /me 의 **어떤** 실패든 /login 으로 보내 5xx 한 번(포탈 릴리스 롤아웃 틈 — dms-api 1개)에 딥링크가 안내 없는
  로그인 폼으로, 작성 중 화면이 탭 복귀 재조회 503 한 번에 작성 상태를 잃었다. 이제 401 만 /login(`state.from`), 5xx·네트워크는 제자리 「세션 확인에
  실패했습니다」 + 다시 시도(`SessionCheckFailed` — Home 과 같이, 재시도 중 같은 버튼·포커스 유지), useMe 만 5xx·네트워크 2회 재시도(0.5·1초), 대기
  판정 `isPending`(숨은 탭 일시정지). **세션 만료 /me 폭주**: AuthContext 의 401 무효화가 진행 중 me 를 취소·재조회하는 루프였고, ssc 라이브 독립
  검증은 그것이 폴링 401 마다 병렬 사슬로 **늘어남**을 보였다(모든 GET 을 401 로 흉내 — /jobs 15초에 35→177/s, 대시보드 12초에 96→398/s). k8s 의
  `cancelRefetch: false` 가 취소 자체를 없애 끊는다(vitest 재현: 수정 전 폴링 401 12회 → /me 526회·동시 12, 수정 뒤 동시 1). 로그인 복귀:
  `navigation.loginReturnPath`(내부 경로만 — `//`·`/\`·절대 URL·/login 계열은 「/」, **ssc 는 제어 문자도 거른다** — URL 파서가 탭·개행을 지워
  「/\t/evil」이 프로토콜 상대가 된다), 성공 뒤 replace 이동, Home 의 401 은 from 없이 /login. useMe 재시도 술어는 73d29c1e 의 status 0 보정
  (network_error=ApiError(0) 도 네트워크)을 미리 반영했다 — ssc 의 /me 는 지금 status 0 을 만들지 않아 동작은 7434e1c5 와 같고, 나중에 그 변환을
  가져와도 재시도가 꺼지지 않게 하려는 것. 73d29c1e 의 나머지 로그인 수정(B01 등)은 가져오지 않았다(BACKLOG).
- **#3 표 칸 nowrap**: 라이브 d210 에서 노드 표는 창 폭 1240 미만(768·1024 데스크톱 포함), 감사 로그는 1000 미만에서 꺾였다 — 「배치 제외」 네 줄,
  「상세」 두 줄, 리포트 시각 네 줄, 감사 시각 네 줄, 「펼치기」 세 줄. NodePlacement(다시 포함·배치 제외)·NodesList(노드명·상세·마지막 리포트 시각)·
  AuditLog(시각·펼치기)·DenylistList(해제)·ReleasesPage(이력 시각)에 `whitespace-nowrap`. vitest 클래스 계약 + e2e 03 의 375 점검에 /admin/nodes·
  /admin/denylist(64자 단일 토큰 규칙을 심고 지움)·/admin/audit 의 칸 줄 수(`assertCellsOneLine`)와 전제 단언 `assertTableOverflows`(표가 넘쳐야
  nowrap 회귀를 문다 — 정적 변이 탐침에서 nowrap 을 빼면 세 화면 모두 붉음). **B75 (b)안**: 390 에서 항목 요약 칸이 9.2px/546px 라 「s」 한 글자만
  보였다 — sm 미만 행 flex-wrap·요약 break-all·수정/삭제 다음 줄, sm 이상은 종전 한 줄 truncate. `summarizeItem` 출력은 그대로(재실행 미실행 목록과
  시험이 기댄다). 640~1240 의 말줄임은 남는다(BACKLOG).
- **#5 점검 파드 고정 시한**: preflight·exec_preflight 파드에 정책 `preview_timeout_seconds` 가 걸려 — 시드 12h, `deploy/README.md` §6 옛 예시대로면 null =
  시한 없음 — 멈춘 마운트 위의 점검이 잡을 12시간~무기한 붙잡았다(짧게 잡으면 반대로 점검을 죽여 「실패한 검사를 고쳐라」). 이제 고정
  `stepper.PREFLIGHT_DEADLINE_SECONDS = 600`(설정 키 없음 — 라이브 점검 체류 232표본 p99 10s·최대 411s, 274 MB 잡 이미지 받기를 덮는다), 넘기면
  TimedOut `preflight_timed_out`·`execution_recheck_timed_out`(사유 양쪽 등록, 요청은 Rejected → **Failed** — 사용자 승인, 「실패분 재실행」 대상은 같다).
  **ssc 문구**는 원인에 「잡 이미지 받기(레지스트리)」를 더했다(시한은 파드 startTime 부터라 레지스트리 장애·잘못된 `DMS_JOB_IMAGE` 도 같은 사유 —
  k8s 판으로 덮이지 않게 `requestOutcome.test` 가 고정). 결과 배너·단계 모델·stateHelp·정책 화면 캡션(scan 칸 유지 + 「scan 은 쓰지 않음·사전 점검은
  10분」), `deploy/README.md` §6 시드 예시에 `preview_timeout_seconds` 43200, `migrations.py` 시드 주석 정정. 진행 중 잡: 이미 뜬 점검 파드는 옛 시한
  그대로이고 새 컨트롤러는 그 파드가 시한으로 죽으면 TimedOut 으로 분류할 뿐 — 마이그레이션 없음.
- **릴리스**: dms 이미지만(api → controller). 에이전트·잡 이미지는 d210 그대로.
- **시험**: 백엔드 5072 → **5095 passed·41 skipped**(전수 76분, 디스크 TMPDIR — 벽시계 흔들림 1건 `test_request_purger` 은 파일 재실행 62 passed,
  BACKLOG), vitest 2075/111 → **2104/112 파일**, tsc -b 0, e2e **35 passed**. 트랙마다 수정 전 붉음 먼저 → 독립 리뷰(변이로 시험 구멍을 찾아 메움) →
  세 관점 교차 리뷰(백엔드 파급·프런트 인증·문서)가 Home 의 「오류 + 직전 데이터」 패널·재실패 alert 재낭독·문서 머리 줄 누락을 더 잡았다.
  커밋: 599b57a9(#1) → 8fb1ae30(#2 + 로그인 복귀) → 7ac7f021(#3 + B75) → 89b556b4(#5) → f11a82a1(문서).
- **라이브 실증(d211, 2026-12-10 KST 10:52~10:58, 컨텍스트 dms)** — 빌드 f11a82a Succeeded(dms 하나), 릴리스 api → controller(각 20초, 30초 대기),
  에이전트·잡 이미지 d210 그대로(릴리스 화면의 그 둘 「동봉」 칸은 「모름」 — 이번 이미지가 dms 만 스탬프해서다, 드리프트 아님):
  - #1 curl(인증 없음): `/api/<없음>`·`/api`·`/api/`·`/api/auth/me/` → 404 JSON `{"detail":"Not Found"}`(Location 없음), GET `/api/auth/login` → 405
    Allow POST, GET `/api/admin/storages/x` → 405 Allow PUT, `/api/auth/me` 401·`/readyz` 200 JSON·`/apiary`·`/admin/dashboard` 200 HTML 그대로
    (d210 은 앞의 여섯이 모두 200 index.html).
  - #2 실 브라우저: /me 를 브라우저 안에서 503 HTML 로 흉내 낸 배치 상세 딥링크(`?q=d211#items`) — URL 그대로·「세션 확인에 실패했습니다」·/me 3회
    (1 + 재시도 2)·로그인 폼 없음, 503 을 풀고 「다시 시도」 → 그 배치 상세가 같은 URL 로. 세션 없는 새 컨텍스트로 같은 딥링크 → /login → 로그인
    POST 1회 → 원래 경로+쿼리+해시로 복귀. 세션 만료 흉내(모든 GET 401): /jobs 15초·대시보드 12초 모두 /me **1회**·동시 1 → /login(d210 은 35→177/s·
    96→398/s 로 늘었다).
  - #3 폭 측정(390·1024): 노드(노드명·배치 제외·상세·리포트 시각)·감사(시각·펼치기)·denylist(해제)·릴리스(이력 시각) 칸 모두 1줄·nowrap(d210 390 은
    2~4줄). 390 배치 상세 항목 요약 칸 136.7px·보이는 비율 1.0(d210 9.2px·0.016), 수정·삭제 다음 줄. 1024 의 sync 항목은 0.745(640~1240 말줄임 —
    BACKLOG). 문서 가로 넘침 0·콘솔 오류 0.
  - #5 root 단건 sync(실증 디렉터리 `/cephfs/managed/proof-d211-20261210` 의 작은 파일 하나, 사람 컨펌 = API): Succeeded, kubectl 로 읽은 파드 시한 —
    preflight **600**·exec_preflight **600**, 미리보기 vcjob task 파드 43200·실행 86400(정책 그대로). 시한 초과 분류는 단위 시험이 덮는다.
  - 정리: 실증 요청 삭제(조용한 창 60초 뒤), 실증 디렉터리 삭제. 사용자 관리 값(스토리지·sync 쌍·계정 역할/비활성/root 부여·유지보수·스케줄·기존
    배치 21개) 전후 대조 SAME. 오버레이 `deploy/overlays/testbed` 의 dms 를 d211 로(dms-agent·DMS_JOB_IMAGE 는 d210) — `guard-images.sh` 「이미지
    변경 없음」.

### ✅ 배치 사유 분석·실패 사유 요약 — dsync 쓰기 중단 ENOSPC·summary 사유 폴백·「실패·거부·취소 사유」 카드·항목 실패 근거·포크 c9fa2d9 지연 쓰기 오류·vcjob 시한(dms-k8s 이식) — **d210 출하·실증**(2026-12-10, dms-ssc)

원래 사고는 dms-ssc 프로덕션 배치 「gpu1 전체 sync」(1316 항목, Failed 237)다 — 실패 사유가 대부분 뭉뚱그려진 `tool_aborted`·`execution_failed`
였다. dms-k8s 가 실 배치의 사유·로그를 다시 분석해 고친 세 묶음(① 배치 사유 분석 6149d550·eaf19640·e43cf72b, ② 배치 상세 「실패·거부·취소 사유」
요약·시각화 8086db57·3f039ceb·68d61a2a·b12f1ce8·fcd9f3dc, ③ 포크 지연 쓰기 오류 4df7afc6·레코드 잇기·근거 상한 없이 b9eaae5a·a00442f9·「실패·거부」
77486025 + 포탈 f1b32219·0572cf01·4874f230)과 선행 결함 7434e1c5 #4(vcjob 시한)를 ssc 코드에 **손 이식**했다(k8s 판으로 파일을 덮지 않음 — ssc 는
LDAP 신원·잡마다 root/사용자·결과 파일 만료 없음·배치 상세 화면 상태가 URL 이 아니다). 이식 지시는 `~/dms-dev/handoff/reason1209-ssc/PROMPT.md`.
커밋: 62ebad69(P0 vcjob 시한) → 5da1b9d1(P1 ① 러너·제어면·포탈 사유 + ③ 러너) → d5d316c3(P2+P4 백엔드 — 사유 요약 API·항목 근거, (a)안 한
커밋) → ca921ac9(P2 포탈 사유 카드) → 6bc1f92c(P3 포크 고정값 c9fa2d9 + 고정값 시험) → fd1dfaeb(P4 포탈 「실패·거부」·지연 쓰기 표본) →
3bdc945c(P5 문서). 테스트베드 **d210**(세 이미지 dms·dms-agent·dms-mpifileutils).

- **무엇이 바뀌나**: dsync 가 데이터 쓰기 ENOSPC·EDQUOT 로 MPI 중단하면 `destination_full`(EROFS 는 `destination_read_only`, 그 밖 `tool_aborted`) —
  오류 줄 없이 중단 레코드로만 끝나던 경우다. 결과 카드·배너는 중단 원인(연산·errno·위치)을 말한다. 속성만 공간 부족이면
  `destination_full_attributes`, 미리보기 뒤 소스 링크가 사라지면 `preview_source_link_unreadable`(새 사유 둘 — 양쪽 등록). 실행 마커가 없을 때
  stepper 가 summary 의 사유로 물러선다(`execution_manifests.summary_failure_reason` — detail_version 2·rc 1/255·TOOL_FAILURE_REASONS·단계 대조).
  끝난 vcjob 의 task 파드 `DeadlineExceeded` 는 시간초과(TimedOut)로. 배치 상세에 「실패·거부·취소 사유」 카드(상태 타일·분할 막대·상태별 사유 순위
  막대·실패 근거 errno·연산·도구·표로 보기, 막대를 누르면 항목 목록이 상태 + 사유로 걸림), 서버 `?view=reasons`·항목 `reason` 거르기·`filters`
  메아리, Failed 로 끝난 항목마다 `batch_items.failure_evidence`(사유 요약이 잡 31만 건을 다시 읽지 않게). 포크 c9fa2d9 는 목적지 fd 의
  fsync·close 실패를 그 파일의 복사 실패로 세고 0 바이트로 비운다 — 러너 카운터 `write_back_failed`·`write_back_truncated`, 포탈은 「비웠으니 다시
  실행하면 다시 복사합니다」/「비우기도 실패」/모름 세 갈래. 상세 머리·스케줄 회차 기록의 `failed_count` 이름은 「실패·거부」.
- **ssc 차이**(dms-k8s 와 다르게 한 것):
  - P0 은 #4 만(`_task_pod_deadline_exceeded` + 실 클라이언트 `list_pod_briefs` 의 status.reason). #5(점검 파드 고정 시한)는 범위 밖.
  - ssc `parse_execution_reason(entries)` 는 `operation=` 없이 그대로 — k8s 호출 키워드를 옮기면 모든 실패가 TypeError(step_error 루프)다.
  - `summary_failure_reason` 의 rc 는 int 만(바꿔 쓴 summary 의 해시 불가 값이 TypeError 루프가 되지 않게 — dms-k8s 엔 남아 있다, 보고만).
    신뢰 docstring 은 ssc 사실로(phase 디렉터리는 실행 신원 소유·리더는 소유자 uid ∈ {0, 실행 신원} — 최악은 그 신원 자기 잡의 화이트리스트 문구).
  - 항목 `reason` 거르기는 **두 갈래 모두**(검색어 없는 SQL `item_seq_page`, 검색어 갈래 `list_item_heads` + `_item_matches`)에 max_length 512, 응답에
    `filters {q,status,reason}` 메아리 — 포탈 `pageOf` 는 메아리의 reason 이 보낸 값과 같을 때만 사유 거른 쪽을 믿는다(롤링 창의 옛 파드).
  - 배치 상세의 쪽·검색·상태가 컴포넌트 상태라 사유 거르기도 `useState`(k8s 의 `?status=&reason=` 주소 연결 없음) — 대신 `reasonPickable`(512자
    초과·빈 코드·글자 그대로 「-」는 누를 수 없는 행), 포커스는 항목 머리로.
  - 배치 목록의 「진행」 열은 그대로(ssc 목록은 그 수를 「실패」라 부르지 않는다 — k8s B80 미이식).
  - `tests/test_job_image_pin.py` 신설 — ssc 엔 MPIFILEUTILS_REF 를 읽는 시험이 없어 옛 커밋으로 되돌려도 빨개지지 않았다(누적 거부 집합·40자 SHA).
  - 비 root(LDAP) 잡의 남의 소유 기존 항목 utime·chmod EPERM 만이면 사유 없음 → `execution_failed`(지금 동작 유지, 경고 문구는 「같은 계정으로 다시
    실행해도 맞춰지지 않습니다」 — k8s 문구는 ssc 에서 거짓), EPERM + EDQUOT 은 `destination_full_attributes`. lchown EPERM 은 포크가 보고하지 않는다.
  - (a)/(b) 중 **(a)**: ②판 `batch_reasons`·`reason_overview` 를 먼저 커밋하고 ③판으로 다시 쓰는 대신 P2+P4 백엔드를 한 커밋으로.
  - `reason_overview` ⑤(근거 없는 옛 항목의 상한 행)를 **PG16 EXPLAIN 으로 고쳤다**: k8s 모양 `JOIN data_jobs d ON d.job_id = (스칼라 서브쿼리)` 는
    Hash Join 으로 data_jobs 를 통째로 Seq Scan(잡 31만 157 ms·임시 파일 ~80 MB/조회) → LIMIT 서브쿼리 안 최신 잡 id + PK 스칼라 탐침(모양을 시험이
    고정; 옛 항목 45000 에서 341 → 233 ms, 새 항목만인 5만 배치는 71 ms·data_jobs 안 읽음). dms-k8s ⑤ 도 같은 모양이다(보고만).
- **스키마·운영**: `batch_items.failure_evidence TEXT` 는 CREATE 와 `_ensure_columns` 양쪽(ALTER 짝 52 → 53), **채워 넣기 없음** — 옛 Failed 항목은
  legacy 경로(자식 최신 잡 summary, 상한 5000)가 읽는다. 옛 이미지는 이 칸을 모르고 무시한다. **릴리스 순서는 제어면(api·controller) → 잡 이미지**
  (새 포크의 fsync·close 줄을 옛 제어면이 모른다; 러너는 옛 포크에서 카운터가 0 이라 먼저 나가도 해가 없다 — 에이전트 → api → controller → job-image).
- **시험**: 백엔드 4779+ → **5072 passed·41 skipped**(전수 74분, 디스크 TMPDIR), vitest 2009/109 파일 → **2075/111**, tsc -b 0, e2e **35 passed**.
  트랙마다 수정 전 붉음 먼저·변이 리뷰 생존자를 시험으로 죽임(커밋 본문). PG16 일회용 클러스터에서 두 방언 시험·트랙 파일 148 passed.
- **라이브 실증(d210, 2026-12-10 KST 05:24~05:53, 컨텍스트 dms)** — 빌드 3bdc945c Succeeded(세 이미지), 릴리스 에이전트 → api(migrate 가 칸 추가 확인)
  → controller(30초 대기) → job-image, 드리프트 없음, 사전 점검 PASS. 데이터는 `/cephfs/managed/proof-reason-20261209`(쿼터 8 MB 디렉터리 셋):
  - L1a root 단건 sync(40 MiB → 쿼터 8 MB): Failed `destination_full`, `abort {op: write, errnos: [122], site: mfu_io.c:1055}`, rc 255, CephFS 라
    `write_back_failed`·`write_back_truncated` 0. 요청 상세가 「쓰는 도중 도구가 멈췄습니다(MPI 중단) — 쓰던 파일은 덜 쓰인 채…」를 말한다.
  - L1b LDAP alice(10001:10000, 보조 gid 10010, 비 root) 단건: 같은 판정.
  - L2 혼합 배치(성공·쿼터 실패·소스 없음·취소 둘): API 13 PASS — `?view=reasons` status_counts 1/1/1/2, `failed_detail` 이 항목 근거에서(jobs_total 1·
    legacy 0·errno 122), DB 근거는 Failed 항목에만(나머지 NULL), 응답 행에 `failure_evidence` 없음, reason 거르기 두 갈래·`-`·메아리·513자 422.
    화면 1440·390: 머리 「성공 1/실패·거부 2/전체 5」, 카드 타일·막대·실패 근거(쿼터 초과 EDQUOT · errno 122, 쓰기 중 중단 1), 막대 누름 → 주소 그대로·
    포커스 「항목」 머리·사유 칩·「검색 결과 1개」·항목 1 만, 다시 누름 풀림, 칩 ✕, 표로 보기, 가로 넘침 0, 콘솔 오류 0.
  - ③ NFS 지연 쓰기(사용자 승인 임시 NFS — 호스트 16 MiB loop ext4 를 ssc 워커 셋에만 export, 실증 디렉터리 안에 마운트): L3a 단건 24 MiB → Failed
    `destination_full`, fsync errno 28 표본, `write_back_failed 1`·`write_back_truncated 1`, 서버의 `big.bin` 0 바이트, 요청 상세 「쓰기 마무리(fsync) ·
    데이터가 스토리지에 다 쓰이지 않았습니다 — 이 파일을 0 바이트로 비웠으니 다시 실행하면 다시 복사합니다 · 공간 부족 (errno 28)」. L4 배치(성공·
    지연 쓰기 실패 둘·거부): 근거 errnos {28: 2}·ops {fsync: 2}, 이름에 개행이 든 파일의 표본 경로가 `nl\nname.bin` 으로 이어짐, 카드 「공간 부족 ENOSPC ·
    errno 28」「실패한 연산 쓰기 마무리(fsync) 2」. 파일시스템을 64 MiB 로 키운 뒤 L3b 재실행 Succeeded — 비운 파일을 다시 복사해 sha256 이 소스와 같다.
  - 실증 중 본 것(BACKLOG): 다중 노드 NFS 목적지에서 미리보기가 캐시한 부정 조회 때문에 실행 직후 다른 노드 rank 가 ENOENT(L3a — `lookupcache=positive`
    로 다시 붙인 뒤 L4·L3b 는 깨끗). 스케줄 회차 기록의 「실패·거부」 이름은 테스트베드에 스케줄이 없어 vitest 로만 확인했다.
  - 정리: 실증 배치 2·단건 4 단위 삭제, 임시 NFS(워커 마운트 셋·export 파일·loop·이미지) 전부 되돌림, 픽스처 삭제. 사용자 관리 값(스토리지·sync 쌍·
    계정 역할/비활성/root 부여·유지보수·스케줄·기존 배치 21개) 전후 대조 SAME. 오버레이 `deploy/overlays/testbed` 를 d210(dms·dms-agent·DMS_JOB_IMAGE)
    으로 맞춤 — `guard-images.sh` 「이미지 변경 없음」.

### ✅ 배치 미리보기 생략 — 「미리보기 후 자동 실행」 아래 「미리보기도 건너뛰기」·sync·rm 자식은 사전 점검 뒤 바로 실행·stepper 원자 승인(dms-k8s 이식) — **d209 출하·실증**(2026-12-09, dms-ssc)

요청(dms-k8s 사용자, 2026-12-08 — 그 라인 포탈): 「포탈 배치작업에서 sync 나 rm 처럼 preview 및 사전작업 진행하는 작업들에서, 지금은 포탈에서
배치 생성할 때 "미리보기 후 자동 실행" 기능이 있는데, 미리보기도 skip 하는 기능 추가해 줘.」 — 그 라인에서 구현·실증(d54·d55, 마지막 기록
fd58379c)한 최종 동작을
ssc 코드로 **손 이식**했다(ssc 는 LDAP 신원·D1/D2 2패스·잡마다 root/사용자 신원·PRIVILEGE_IF_ELIGIBLE 배치 자식이 있고 RoleBinding 재확인이 없다 —
k8s 코드를 그대로 붙이지 않았다). 이식 대상: 기능 3fb89486(B1 모델·라우트)·91472de0(B2 실행 경로)·4c01c308(B3 스케줄 지문)·afda35e6(P1 포탈),
리뷰 후속 55f72f3e·40c2b83d·94a989fc, nit dddb2903·838315de·75fa64fc(기록 12cbf80a), 문서 be68eede 는 ssc 문구로 다시 썼다. 제외: k8s 오버레이
둘(bb7ff259·e78ea726). 이식 설계 최종판(비판 18건 반영 — 결정 D-1~D-18)은 이 세션 산출물 `~/.claude/jobs/b182a2ed/tmp/skip/port-design.md`. 커밋
9687d4c2(기능)·af372edf(문서), 테스트베드 **d209**(dms 이미지만 — 에이전트·잡 이미지 d207 그대로). b94042f4(stepper claim 순환)도 같은 빌드로
처음 나갔다(아래 항목).

- **의미**(k8s 와 같음): 옵트인한 배치의 sync·rm 자식만 바뀐다 — 사전 점검(Preflight — 사용자가 말한 「사전작업」)은 그대로 하고 PreviewRunning·
  ConfirmPending 을 건너뛰어 Executing 으로 간다. Executing 의 exec_preflight(경로 봉쇄 재점검·D1·노드) → 실행·TOCTOU 그물은 그대로다. 단건
  sync·rm 은 바뀌지 않는다(사용자 결정 「단건은 사람이 승인」). 실행 확인 방식은 직접 확인 / 미리보기 후 자동 실행 / 미리보기 없이 실행 셋이고
  생략은 자동 확인의 상위 단계다 — 새 열 `batches.skip_preview_by`(켠 사람, NULL = 꺼짐, 불변식 「NULL 아니면 `auto_confirm_by` 와 같은 사람」),
  연산 집합 `domain.skip_previewable`(⊆ `auto_confirmable`).
- **설계**: 판정은 한 술어 `skip_preview.skip_preview_hold`(새 모듈), 실행 근거는 stepper 결정점(`_skip_preview` — Preflight 성공 지점)의 저장소
  원자 승인 `DataJobsRepository.enter_execution_skipping_preview`(batches `FOR SHARE` → 잡 FOR UPDATE → 한 문장 CAS → Executing + 새 칸
  `data_jobs.skip_preview_grant` `{batch_id, by, at, round_seq, env_listed}` + 전이 1행). 어긋나면 미리보기로 물러선다(거부 아님 — 취소와 겹친 0
  행은 Cancelled). 배치는 orchestrator 가 Previewing → Running 으로 넘긴다(`BatchesRepository.enter_running_skipping_preview` — 동의 절 CAS + 감사
  `batch/skip_preview_run`(actor `system:skip-preview`), 같은 회차 연속 0 행 3번이면 그 회차는 미리보기 경로). Running 분기는 생략이 유효할 때만
  Queued 를 바로 만들고, 진행 중 항목 추가·수정·재실행은 Running 을 유지하며 같은 트랜잭션에 `batch/skip_preview_items_queued` 를 남긴다. 켜기는
  생성·종단 배치의 실행 설정(특권 3중 게이트 — 공유 토큰 403), 파괴적 배치는 동의 `acknowledge_skip_preview`(rm 은 자동 실행을 넘겨받을 때
  `acknowledge_irreversible` 도), 실행 설정 쓰기는 읽은 소유·옵션을 잠근 행과 대조(`expect` → 409 `batch_settings_changed`). 끄기는
  `:skip-preview-off`(신규)·`:auto-confirm-off`(이제 생략까지), 어느 상태에서나 `require_admin`, 묘비는 409 `batch_deleting`. 스케줄러 코드는 그대로
  (`_rescan_locked` → Previewing 만)이고 지문 `batch_fingerprint` 에 생략이 켜졌을 **때만** `skip_preview` 키(골든 해시 `9b8b4057…`·`192f980a…`
  그대로 — 배포 직후 기존 파괴적 스케줄이 멈추지 않는다). 이벤트 `batch_skip_preview_started`·`batch_skip_preview_held`(회차마다 한 번)·
  `batch_skip_preview_transition_lost`·`batch_child_skip_preview_fallback`(잡마다 10분 감속), 자동 확인 이벤트 문구는 「round N (preview pass M)」
  (`_round_label`).
- **ssc 차이**(dms-k8s 와 다르게 한 것):
  - ① **컨펌 관문 재확인 없음** — k8s 결정점의 `k8s_access.recheck_request`(→ `batch_child_recheck_rejected`)는 옮기지 않았다. ssc `_confirm_child`
    에도 재확인이 없어 동치는 「hold ⊇ `auto_confirm_hold` + CAS 동의 절」이다(패리티 시험). 새 사유 코드 없음.
  - ② **LDAP** — 승인은 LDAP 를 부르지 않고 승인한 틱에 exec_preflight 를 잇지 않는다(「틱의 첫 LDAP 사용 = 계수되는 제출」 유지). 생략 자식의
    재확인 지점은 preflight·exec_preflight·execution 셋이고 D2 streak 는 잡 단위로 이어진다. 승인 뒤 첫 제출 관문(`_build_spec` fail-closed 전부)은
    Executing 이라 Failed 다(미리보기 경로는 Rejected) — 대칭 규칙이라 바꾸지 않았다. 물러섬 이벤트는 D2 보류와 겹쳐 매 틱 쌓이지 않게 감속한다.
  - ③ **배치 요청자 자격 단계**(ssc 고유 강화, D-14) — ssc 배치 자식은 PRIVILEGE_IF_ELIGIBLE 이라 요청자가 자격을 잃으면 거부가 아니라 LDAP
    신원으로 조용히 강등된다. 가장 무인인 생략 경로에서 강등 자식이 미리보기 없이 깊은 권한 오류를 실제 쓰기 도중에 만나지 않게
    `skip_preview_hold` 마지막 단계로 「요청자가 지금 자격 있는 활성 관리자 + 세션 배치」를 본다(아니면 `skip_preview_requester_not_privileged` →
    미리보기 → 켠 사람의 자동 확인). 술어는 `privileged.batch_requester_problem` 로 뽑아 스케줄 `arm_problem` 6단계와 공용(동작 불변 리팩터).
    `auto_confirm_hold` 는 이 단계를 보지 않는다.
  - ④ **스토리지 경로 바인딩**(ssc 고유 강화, D-13) — ssc BACKLOG 🔒 「자동 확인 동의가 스토리지 경로에 묶이지 않는다」를 생략은 미리보기 관측까지
    없앤 채 물려받으므로 생략 배치에 한해 막았다: 켜는 순간 `batches.skip_preview_binding`(`{이름: [mount_path, managed_root]}`)을 찍고(스토리지
    행 없음 422 `storage_missing`, 빈 배치 422 `empty_batch`), `auto_confirm_hold` 의 새 마지막 단계가 **생략 칸이 있을 때만** 지금 경로와 대조해
    다르면 `auto_confirm_storage_changed`(생략 hold 가 물려받아 자동 확인도 보류 → 사람 「배치 확인」), 생략 배치 항목의 바인딩 밖 스토리지는 422
    `batch_skip_preview_storage_mismatch`. 생략 칸을 지우는 모든 곳이 바인딩도 지운다. 자동 확인만 켠 배치는 불변(🔒 항목 그대로 — NULL 회귀
    없음).
  - ⑤ **승인 CAS 요청 절**(D-15) — 요청이 비종단이고 `requests.batch_id` 가 그 배치일 때만 승인한다(미리보기 경로 `_child_state` 와 같은 결).
  - ⑥ **rm 미리보기 종류 묶기 상실 수용**(D-6) — 생략 rm 자식에는 `expect_target_kind` 가 없어 `target_changed_since_preview` 거부가 없다. 동의
    문구·시험·BACKLOG 로 고정.
  - ⑦ 스케줄 목록 요약은 `skip_preview`(bool)만 싣는다(ssc 요약은 `auto_confirm_by` 를 노출하지 않는다 — k8s 는 이름도).
  - ⑧ 포탈 — 위저드 ④·실행 설정 창 동의 아래 ssc 문장 둘(rm 종류 대조 없음·경로 바인딩), 상세 배너의 ssc 보류 사유 둘(요청자 보류면 「(root)」
    단정을 빼고, 같은 사유면 한 문장), 작업 상세 단계 그림의 D2 보류 표시 자리 둘(`confirmT ?? grantT` — k8s 는 한 곳), e2e 는 k8s 두 시나리오
    (sync·rm)를 `15-batch-skip-preview.spec.ts` 로(ssc e2e 컨트롤러 픽스처가 k8s 와 바이트 동일).
  - 구현이 설계에 더한 것: 생략 켜기의 빈 배치 422 `empty_batch`, 항목 편집의 바인딩 검사를 스토리지 동질성 검사보다 먼저(화면이 「생략을 끄고 다시
    켜라」를 말하게), **바인딩 찍기 경합**(라우트가 항목을 읽은 뒤 커밋된 교체로 바인딩 밖 항목이 남는 창 — 바인딩을 찍는 쓰기가 항목 → 배치를
    잠그고 스토리지 ⊆ 바인딩을 다시 봐 409 `batch_settings_changed`, 수정 전 빨강 시험).
- **사유 코드**(서버 리터럴 + `reasonCodes.json` + `api.ts` REASON_MESSAGES): `batch_skip_preview_requires_auto_confirm`·`skip_preview_sync_rm_only`·
  `batch_skip_preview_ack_required`·`skip_preview_without_auto_confirm`·`skip_preview_off`(내부 갈래 — 키워드 리터럴이라 등록)·`batch_settings_changed`
  + ssc 고유 `skip_preview_requester_not_privileged`·`auto_confirm_storage_changed`·`batch_skip_preview_storage_mismatch`.
  `batch_schedule_batch_changed` 문구 열거에 「실행 확인 방식(자동 실행·미리보기 생략)」. `batch_child_recheck_rejected`·`execution_not_authorized` 는
  등록하지 않았다(① · BACKLOG B5).
- **스키마**: 세 열(`batches.skip_preview_by`·`skip_preview_binding`, `data_jobs.skip_preview_grant`)을 CREATE 와 `_ensure_columns` 양쪽에(ALTER 49 →
  52), `skip_preview_grant` 는 `_JSON_COLUMNS`·`_ROW_COLUMNS_SANS_DIAG` 에(깨지면 claim 이 `claim_row_unreadable` 로 격리 — §12e). 새 테이블이 없어
  배치·요청 삭제 목록은 그대로다(행째 지워진다).
- **시험**(수정 전 실패 먼저 — 기준 사본 b94042f4): 새 백엔드 3파일 138건 — `test_api_batch_skip_preview.py` 44(k8s B1·55f72f3e 의 라우트·동의·
  브레이크·상세 GET·스케줄 요약·낡은 칸·겹친 쓰기·묘비 + ssc 바인딩 T-B1~B6·요청자 진리표 T-I4·`batch_requester_problem` ≡ `arm_problem`·바인딩
  찍기 경합), `test_batch_skip_preview.py` 43(넘김·Running 분기·보류·회차 경고·CAS 경합·3번 물러섬·대기열 감사 라우트 4종),
  `test_stepper_skip_preview.py` 51(승인·물러섬·취소 경합·LDAP T-L1~L6·신원 불변·요청자 강등 T-I2·켠 사람 강등·confirm 동의 절 패리티 T-C1·재확인
  함수 없음·요청 종단 T-Q1·승인 뒤 Failed T-F1·rm 종류 묶기 없음 T-G1·claim 순환 공존·깨진 grant·PG FOR SHARE 경합(sqlite skip)) + 기존 파일 확장
  (migrations 52·구형 DB·domain ⊆·특권 게이트·queue_pipeline 엣지·자동 확인 문구·스케줄러 골든 해시·회차 Previewing 만·지문 일시정지 셋·스케줄
  요약 골든·묘비 브레이크·상세 키 순서·state help 키). 기준 사본에서: 모델·라우트 새 파일은 수집 실패(`SKIP_PREVIEW_OPERATIONS` 없음) + 기존
  파일에 더한 9건 빨강, 실행 경로 4파일 93 failed, 스케줄 지문 6 failed. 변이 8종(요청 절·물러섬 감속·Running 유지·PreviewRunning 되돌림·유일 잡 절·넘김 차단·추가 감사·env/부여 절) 모두 빨강. 일회용 PostgreSQL 16 에서 실행 경로 두 파일 94 passed(FOR SHARE 경합 포함). 프런트: 신규
  `BatchDetail.skipPreview.test.tsx`(ssc 보류 둘·바인딩 422·409 포함) + BatchCreate·batchGates·useBatches(술어 진리표 — ssc 새 사유 둘)·스케줄 창·
  목록·stageModel(ssc D2 보류 자리 둘)·JobStages·stateHelp, e2e 신규 `15-batch-skip-preview.spec.ts`(sync 생략이 PreviewReady 없이 Completed + 작업
  상세 「사전 점검(미리보기 생략)」, rm 은 두 422·동의 전 막힘 → 실제 삭제) + `layoutBatch` ④ 생략 상태 재측정.
- 검증: 백엔드 전체 4779 passed·39 skipped(b94042f4 기준 4630·38). 통합 단계 실측 — 새·확장 시험 17파일(새 3 + 확장 12 + 사유 코드·diag 패리티) 550 passed·2 skipped(PG
  전용), 관련 기존 38파일(배치 API·취소·확인 게이트·orchestrator·회차 정리·컨트롤러·저장소·요청 삭제·스토리지·stepper 전부) 771 passed·6 skipped.
  기준 사본(b94042f4)에서 같은 15파일: 109 failed + 모델·라우트 새 파일 44건 수집 실패, 남은 387 passed 는 기존 시험과 가드 둘(PG skip·재확인 함수
  없음). 변이 31종 모두 빨강(스크래치 사본 — 승인 CAS 의 유일 잡·연산↔도구·켠 사람 자격·요청 절, hold 의 바인딩·요청자 단계, 승인 틱
  exec_preflight, 3번 물러섬, 지문 골든, 공유 토큰 켜기(생성·PATCH), rm 넘겨받기 동의, 대기열 감사(전체·via 셋), 브레이크·PATCH 의 바인딩
  지우기 셋, stepper·orchestrator 넘김·Running 의 hold 무시, 항목 범위(추가·교체), 바인딩 찍기 재확인, `expect` 대조, `storage_missing`, 승인 0 행
  뒤 취소 재확인, 파괴적 동의, 생성 바인딩, PG FOR SHARE). 일회용 PostgreSQL 16: 새 3파일 전체 + 기존 PG 전용 동시성 시험(회차 정리·묘비 경합)
  145 passed, 확장 6파일(자동 확인·실행 설정·스케줄 틱·특권·묘비·queue_pipeline) 221 passed, FOR SHARE 를 뺀 변이는 경합 시험이 빨강(브레이크를
  기다리지 않고 옛 스냅숏으로 승인). 프런트: vitest 109파일 2009, `tsc -b`·`tsc -p tsconfig.e2e.json`, build:image(dist 외부 URL 0), e2e 35
  passed(새 `15-batch-skip-preview` 두 시나리오 포함). 리뷰 반영(포탈): 끝난 배치의 생략 칸만 남은 낡은 행은 「미리보기 없이 곧바로」
  경고·항목 추가·CSV 교체 문구 대신 효력 없음 안내 + 「미리보기 생략 끄기」(실행 설정 창은 그 칸을 끌 수 없다), 요청자 자격 보류의 항목 추가
  창은 「(root)」 단정 없이 — 새 시험 1건 + 확장 1건(수정 전 둘 다 빨강).
- **문서**: CLAUDE.md(확인 게이트 문장 — 「도장 있는 미리보기, 또는 생략 배치의 원자 승인」·ssc 판정 근거·지름길 금지의 유일한 예외를 제자리에서),
  ARCHITECTURE(§2 흐름도, §4 모듈 표 stepper·batch_orchestrator·새 `skip_preview.py` 행·claim 순환 updated_at 목록·보조 그룹 재확인의 생략 자식
  문장, §5 repositories 행·잠금 순서(승인만 batches FOR SHARE → data_jobs, 동시 상대 = API 프로세스), §7 실행 설정 `expect`·「배치 재검토·확인
  게이트」 머리(예외 둘)·자동 확인 끄기·새 하위 항목 「미리보기 생략」(불변식 (a)~(h))·재검토 예외·실행·스케줄러·root 제어면 17), BACKLOG
  「배치 미리보기 생략 후속 — 2026-12-09」 + 🔒 경로 바인딩 교차 참조 + 미리보기 TTL 단서, `deploy/README.md` 새 §12f 「배치 미리보기 생략 운영」·
  보조 그룹 재확인 지점·§12e 확인 게이트 단서 둘·JSON 칸 목록·§9 롤백 한 줄, frontend/README 규약 한 줄(거울 술어).
- **운영 주의**: 새 열 셋은 `_ensure_columns` 로 붙고 NULL = 꺼짐이라 기배포 배치는 종전과 같다(지문 키도 켜졌을 때만). **롤링 배포 중(옛 API 파드가
  남아 있는 동안)에는 생략을 켜지 않는다.** **이 기능이 든 이미지에서 옛 태그로 되돌리기 전에는 생략 배치를 모두 끈다**(상세 「미리보기 생략
  끄기」 또는 `UPDATE batches SET skip_preview_by = NULL, skip_preview_binding = NULL WHERE skip_preview_by IS NOT NULL`) — 옛 코드의 자동 확인 끄기는
  `auto_confirm_by` 만 지우고 옛 PATCH 는 `auto_confirm_by` 만 써서, 옛 파드에서 끄고 다시 켜면 두 칸이 다시 같아져 롤포워드 뒤 새 동의·감사 없이
  생략이 되살아난다(바인딩도 옛 파드가 건드리지 않아 남는다). 되돌린 옛 코드는 생략 배치를 「미리보기 후 자동 실행」으로 돌린다. 켠 사람의 자격
  회수는 다음 판정부터다(즉시는 브레이크). 경로를 바꾼 생략 배치는 보류돼 사람 확인을 기다린다 — 새 경로를 받아들이면 생략을 끄고 다시 켠다.
  절차는 `deploy/README.md` §12f.
- **라이브 실증(d209, 2026-12-09 KST 11:34~12:12, 컨텍스트 dms)** — 빌드 af372edf Succeeded, 릴리스 api → controller(옛 파드 소멸 확인 뒤 시작),
  사전 점검 PASS. 실증 배치는 이름 접두 `skip-preview-20261209-`, 데이터는 표지 있는 `/cephfs/managed/proof-skip-preview-20261209`:
  - L1 sync 2항목(포탈 위저드 1440): ④ 부모를 켜야 자식 토글이 나타나고 비파괴라 동의 상자 없음·ssc 바인딩/보류 문장, ⑤ 빨간 경고 1·
    「미리보기 없이 — 사전 점검 뒤 곧바로 실행(root)」. 두 자식 Pending → Preflight → Executing → Succeeded(PreviewRunning·ConfirmPending 0,
    Preflight → Executing actor stepper), grant `{by: mason, round_seq: 0, env_listed: true}`, 도장 없음, uid 0, phase_refs = preflight·
    exec_preflight·execution, 배치 PreviewReady 0·preview_round 0, 감사 auto_confirm_on·skip_preview_on(after 에 바인딩)·skip_preview_run
    (`system:skip-preview`) 각 1·confirm 0, 이벤트 batch_skip_preview_started 1, dst1·dst2 복사됨.
  - L2 rm: 동의 누락 422 다섯(irreversible 만 → `batch_skip_preview_ack_required`, skip 동의만 → `batch_rm_auto_confirm_ack_required`, 자동
    확인 없이 → `batch_skip_preview_requires_auto_confirm`, scan → `auto_confirm_sync_only`, `"yes"` → StrictBool) + 배치 0. 위저드(1440): 동의
    전 「다음」 비활성, 누르면 동의 상자로 포커스(nudge·inView), rm 종류 문장. 두 drm 자식 생략 경로로 Succeeded, 실행 vcjob env 에
    `DMS_JR_RM_ROOT` 만 있고 **`DMS_JR_RM_EXPECT_KIND` 없음**(D-6 그대로), del1·del2 삭제·keep 남음, 동의 감사 둘 true.
  - L3 브레이크(포탈 1440): 항목 0 Executing 순간 「미리보기 생략 끄기」 → 200, `skip_preview_by` null·`auto_confirm_by` mason. 항목 0 은 생략
    경로, 1·2 는 PreviewRunning → ConfirmPending → 자동 확인 → Succeeded(도장 있음), 배치 Running → Previewing → PreviewReady → Completed,
    감사 skip_preview_off 1·skip_preview_run 1·confirm 1.
  - L4 켠 사람 ≠ 요청자: 임시 관리자 skipproof(봉인 통로 생성·root 부여) 가 종단 배치(요청자 mason)의 생략을 넘겨받고(바인딩 찍힘) → 부여 회수 →
    재실행: Previewing·PreviewReady 의 hold 둘 다 `auto_confirm_not_privileged`, 넘김 0·grant 0, 자식 미리보기 경로, mason 이 포탈 「배치
    확인」 1번 → Completed(root). 이벤트 「round 1: skip-preview held」·「round 1 (preview pass 2): auto-confirm held」.
  - L4b(ssc) 요청자 자격 상실: LDAP 사용자 yr9.choi(10005, DMS 계정 없던 이름)를 임시 관리자로 만들어 배치 요청자로 두고 mason 이 생략을 켬 →
    yr9.choi 부여 회수 → 재실행: hold `skip_preview_requester_not_privileged`(자동 확인은 보류 없음), 넘김 0, 자식 미리보기 → 자동 확인
    (`system:auto-confirm`) → **계획 때 얼린 LDAP 신원 uid 10005(비 root)로 Succeeded**, 배너 「배치 요청자(실행 신원)가 지금 root 자격이 없어…」.
  - L5 단건 sync·rm(root): 둘 다 PreviewRunning → ConfirmPending 에서 45초 이상 멈춤·grant 없음 → 취소.
  - L6 스케줄 지문: 무장한 rm 스케줄의 배치에 자동 확인·생략을 켜자 발사 시각에 `batch_schedule_batch_changed` 로 멈춤(배치 Cancelled 그대로,
    넘김·확인 0).
  - L8 진행 중 항목 추가: 202·배치 Running 유지, 감사 `batch/skip_preview_items_queued{via: add, seqs: [2]}`, 새 항목도 생략 경로, skip_preview_run 1.
  - L10(ssc) 경로 바인딩: 임시 스토리지 proof-skip-bind 로 생략 회차 0 → 공유 토큰으로 managed_root 를 bindB 로 PUT(200 — 종단 배치는 활성 배치
    가드 밖) → 재실행: hold 둘 다 `auto_confirm_storage_changed`, PreviewReady 에 머묾(넘김·확인 0), 바인딩 bindA 그대로. 취소 뒤 다른 스토리지
    교체 422 `batch_skip_preview_storage_mismatch`, 같은 이름 200.
  - L7 화면 1440·390(위저드 sync·rm, 상세·실행 설정 창·스케줄·배치 목록·작업 상세 「사전 점검(미리보기 생략)」) 가로 넘침 없음, 콘솔 오류 0,
    airgap(index.html·번들 외부 URL 0).
  - L9 claim 순환 공존: 새 리스 holder `controller-dms-controller-565b948765-9xl22-1`(파드 이름 + pid), `claim_row_unreadable`·
    `stepper_rotation_failed`·`step_error` 0, 컨트롤러 Traceback 0, 승인 9·물러섬 0·넘김 실패 0. 리스가 긴 루프(pod-gc·retention)는 옛 holder
    `controller-1` 의 리스 만료까지 공백(§12e 문서화된 holder 변경 공백).
  - 정리: 실증 배치 8·단건 3(L5 스크립트 결함으로 생긴 중복 제출 1건은 Conflict 종단) 단위 삭제, 임시 계정 skipproof·yr9.choi 와 임시 스토리지
    삭제, 픽스처 디렉터리 삭제. 사전·사후 대조 SAME(스토리지·sync 허용 쌍·계정 역할/비활성/root 부여·유지보수·스케줄·기존 배치), 생략 배치 0.
  - 실증 중 본 nit(BACKLOG): 끝난 배치의 재실행 안내가 켠 사람의 지금 자격을 보지 않고 「미리보기 없이 곧바로 실행(root)」이라 말한다(상세 GET 은
    진행 중 상태에서만 hold 를 계산 — 실제 재실행은 보류돼 미리보기를 거친다, k8s 와 같음).

### ✅ stepper claim 기아(선두 차단) 수정 — 포화 틱 순환·동률 키 job_id·claim 수화 격리·리스 holder 파드 고유화 — **구현**(2026-12-07, dms-ssc) · **d209 출하**(2026-12-09)

운영 사고(2026-12-07, dms-ssc): 배치 sync 자식이 몇 시간째 Pending 이었다. 같은 결함의 dms-k8s 이식은 그 라인 6ea892f4·fd187067(같은
날 구현·라이브 실증)이고, 이 항목은 ssc 코드(LDAP 예산·2패스·리스 holder 가 다르다) 기준 설계 최종판으로 옮긴 것이다. 테스트베드에는
위 「배치 미리보기 생략」과 같은 **d209** 로 처음 나갔다 — 그 실증의 L9 관찰: 새 holder `controller-<파드 이름>-<pid>`, claim 진단 이벤트·
Traceback 0, 리스가 긴 루프는 옛 holder `controller-1` 리스 만료까지 공백(§12e). 포화(steppable > 10) 부하 실증은 하지 않았다.

- **증상**: 배치 sync 12건 + scan 14건(Pending 26)이 몇 시간째 Pending — vcjob·PodGroup·파드 0, Pending 잡의 `updated_at` = 생성 시각
  그대로(한 번도 집히지 않음), Pending→* 전이 0, 로그에 예외·느린 틱 경고 없음. 같은 시각 scan Running 10건(updated_at 이 Pending 보다 모두
  앞섬)이 돌았고 Running→Succeeded 는 틱당 1건씩 이어졌다(줄 밖에 숨어 있던 **이미 끝난** 잡이 한 자리씩 드러나는 모양).
- **근본 원인**: `data_jobs.claim_steppable` 은 비종단 다섯 상태를 `ORDER BY updated_at LIMIT 10` 으로 집는데(동률 키 없음), 상태 그대로인
  폴링(파드·vcjob PENDING/RUNNING)·step_error·「다음 틱 재시도」는 `updated_at` 을 쓰지 않는다. 오래 도는 잡이 10건 이상이면 그 10건이 매 틱
  앞자리를 다시 차지한다 → ① **제출 기아**(뒤의 Pending·막 확인된 Executing·Preflight 후속 제출 — 대기가 앞쪽 잡의 수행 시간에 묶여
  무기한), ② **완료 감지 지연**(11번째 이후 폴링 잡 — 숨은 채 vcjob TTL 24h 를 넘기면 GC 뒤 `execution_failed` 거짓 실패; 감지 안 된 완료가
  배치 슬롯을 쥐어 새 자식도 멈춘다), ③ **독 행**(매 틱 step_error 행은 한 자리 영구 점유, JSON 이 깨진 행은 claim 의 `_hydrate` 가 예외를
  던져 **stepper 전체**가 매 틱 멈춘다). 기존 D2 보류 touch·요약 확정 지연 touch 는 증상별 처방이라 일반 폴링을 덮지 못했다. 같은 근에서
  **리스 holder `controller-{pid}`** 가 모든 컨트롤러 파드에서 `controller-1`(exec 형식 ENTRYPOINT·command → PID 1)이라, 롤아웃이 겹치는
  동안(maxSurge 1) 두 파드가 같은 holder 로 리스를 함께 통과해 같은 루프를 동시에 돌았다. 다른 컴포넌트(batch_orchestrator·planner·
  고아 스윕·batch_scheduler·request_purges·pod_gc·제출 게이트)는 이번 원인이 아니다(planner LIMIT 50·고아 스윕 LIMIT 200 의 잠재 위험은
  BACKLOG).
- **택한 설계**: ① **포화 틱 claim 순환** — `run_once` 가 claim 직후(스텝 전) 집힌 행 + 수화 불가 행 = 10 이면 그 잡 전부를
  `DataJobsRepository.rotate_claimed` 한 문장으로 `updated_at = now`(steppable 상태·`updated_at < now` 조건부, 전이·사유 코드 없음, PG 는 하위
  질의 `ORDER BY job_id FOR UPDATE SKIP LOCKED` — 잠금을 기다리지 않는다) → steppable 잡(ConfirmPending 제외) N 건이면 모두 ⌈N/10⌉(+1 동률)
  틱 안에 한 번 스텝된다(DB 영속 라운드로빈, 스키마 변경 없음). 비포화 틱(N < 10)은 쓰기 0 — 동작·쓰기·updated_at 의미가 종전과 같다.
  ② **동률 키 job_id**(1초 해상도 — 순환된 행끼리는 늘 같은 초). ③ **claim 행 단위 수화 격리** — 깨진 JSON 행은 건너뛰고
  `claim_row_unreadable`(그 요청에, 같은 잡 10분 감속)로 보고하고 포화 판정·순환에 넣는다(`active_worker_pools` 선례). 순환 실패는 스텝을 막지
  않고 `stepper_rotation_failed`(10분 감속), 진단 기록(`claim_row_unreadable`·`stepper_rotation_failed`·1패스와 2패스의 `step_error`)의 실패도 try 로 격리
  (dms-k8s fd187067 리뷰 후속과 같다 — 진단 실패가 그 틱의 나머지 스텝·2패스를 끊으면 포화 틱엔 한 스윕을 통째로 잃는다). 느린 틱 stderr 줄에
  `claimed=`·`saturated=` 를 더했다. ④ **리스 holder = `controller-<hostname>-<pid>`**(k8s hostname = 파드 이름 — 같은 파드 재시작은 리스를
  곧바로 되찾는다). **그대로 둔 것**: 2패스·D1·D2(제출 LDAP 는 1패스, 큐 대기 LDAP 는 2패스 — 「틱의 첫 LDAP 사용 = 계수되는 제출 시도」
  유지; claim 집합 안에서는 여전히 폴링 잡이 제출 잡보다 앞에 올 수 있어 2패스가 필요하다), D2 보류 touch·요약 지연 touch(비포화 틱의 순서
  장치이자 결정 지점 표기 — 주석만), 확인 게이트(confirm_gated·배치 도장·회차 CAS·자동 확인·단건 사람 확인), per_node_limit·재클램프·drain
  (drain 이 claim·순환보다 먼저), limit 10, 스키마·사유 코드·프런트.
- **기각한 대안**: (a) 제출/폴링 분리 claim — 「제출 대상」을 상태로 가를 수 없고(Preflight 성공 감지 = 같은 스텝의 제출, Executing 에 제출·
  폴링 혼재) 폴링 쪽 r > k 의 완료 감지가 여전히 무기한. (b) 상태별 쿼터 — 상태 **안**에서는 가장 오래된 몇 건만 반복(Running 25건이면 감지가
  지금보다 나빠진다). (c) `polled_at` 컬럼 — 의미는 깨끗하지만 스키마 변경(CREATE TABLE + `_ensure_columns` + `_ROW_COLUMNS_SANS_DIAG` + 인덱스)이
  필요하고, 포화 조건 순환의 의미 변화는 포화 구간에 한정되고 소비자 감사로 깨지는 곳이 0이다. (d) 프로세스 메모리 커서 — 재시작·리스 이동에
  리셋되고 시험 사이에 샌다(상한도 1틱 나쁘다). (e) limit 상향 — 어떤 유한 L 이든 장기 잡이 L 건이면 같은 사고이고 틱 시간이 L 에 선형
  (L=20 이면 느린 apiserver 에서 25 + 9 = 34s > 실효 리스 29s → 리스 탈취·동시 실행). 그 밖에 일괄 LIST 폴링·레인 분리는 규모 대책으로
  BACKLOG. 무조건 순환(설계 v1)은 비포화에서도 쓰기·의미 변화만 낳아 포화 조건으로 좁혔다.
- **N 별 상한**(포화일 때 — 비포화 N < 10 이면 모든 잡이 매 틱 5s):

  | steppable N | 스윕 ⌈N/10⌉ 틱 | 픽업·완료 감지 상한(+1 동률) | 앞쪽 10건 폴링 간격(전 → 후) |
  |---|---|---|---|
  | 9 | 1(비포화) | 5s | 5s → 5s |
  | 16 | 2 | ≤ 15s | 5s → 10s |
  | 25 | 3 | ≤ 20s | 5s → 15s |
  | **36(이번 운영: Running 10 + Pending 26)** | **4** | **≤ 25s** | **5s → 20s** |
  | 64(배치 max_concurrency 상한 하나) | 7 | ≤ 40s | 5s → 35s |
  | 300 | 30 | ≤ 155s | 5s → 150s |
  | 2000 | 200 | ≤ 1005s(≈17분) | 5s → 1000s |

  수정 전에는 앞쪽 10건만 5s 마다, 나머지는 **무기한**(운영: 수 시간~21시간)이었다. 앞쪽 10건 기준으로는 후퇴지만 L 스텝/틱 예산 아래 균등
  공정성의 최적이 스윕 간격이다. 전이마다 큐 뒤로 가므로 파이프라인 한 단계(sync 미리보기 3방문·실행 3방문·scan 3방문)는 방문마다 최대 한
  스윕을 더한다. sched_wait·실행시간 측정 오차도 「틱 ±2회」에서 「방문 ±2회」가 됐다(`metrics.py` 주석). vcjob TTL 24h 는 N=2000 의
  스윕(≈17분)보다 훨씬 길어 거짓 실패가 생기지 않는다.
- **틱 시간 영향**: 한 틱 최대 스텝 수(10)와 스텝 하나의 모양이 그대로라 **최악 포락선은 같다**. 더하는 것은 포화 틱의 UPDATE 1문장(PG16
  실측 0.40~0.52ms, 종단 200k + 비종단 36)과 claim 동률 키(0.10 → 0.11ms)뿐이다. 정직하게 적으면: 문서화된 「LDAP 예산 B + 3T = 25s < 리스
  30s」는 비 LDAP 일을 0 으로 본 식이고, 실효 리스는 초 절사로 ≈29s, 느린 apiserver 의 제출 10건 틱이면 25 + 10 × 0.45 = 29.5s > 29s 다 —
  **이 구멍은 수정 전부터 있었다**(Pending 10건이 맨 앞인 틱은 늘 가능). 그래서 limit 10 은 역사적 값으로 두고 올리지 않는다. 분포는 바뀐다:
  기아 상태의 틱은 폴링뿐이라 쌌고(≈0.1s), 풀리는 동안은 제출이 섞인 틱이 연달아 온다(평시 0.6~1.1s, 느림 최대 4.5s — 「원래 했어야 할 일」).
  이번 경로(배치 자식·root)는 LDAP 를 쓰지 않는다. 큐 대기 잡의 2패스 재확인은 「앞 10자리면 매 틱」에서 「스윕마다 한 번」으로 줄어 LDAP
  부하가 준다. 순환 쓰기는 포화 구간 최대 2행/s(인덱스 셋이라 HOT 아님), 비포화 0. 컨트롤러 단일 커넥션 RLock 점유도 그 문장 하나, API 는
  별도 커넥션이라 영향 없음.
- **updated_at 진단 의미 변화**: 비종단 steppable 잡의 `updated_at` 은 비포화 구간(N < 10)에서 종전대로 「마지막 변화」, 포화 구간(N ≥ 10)
  에서 「마지막 변화 또는 마지막 claim」이다(종단 잡은 종단 시각 그대로). 상태 진입 시각은 `state_transitions`(`metrics._ENTERED_AT`). 「Pending
  의 updated_at = 생성 시각이고 step_error 없음 → 한 번도 안 집힘」은 두 구간 모두에서 맞고, 「폴링 잡 updated_at 이 오래됨 = 안 닿음」은 포화
  구간에서만 맞는다 — 새 진단식: N ≥ 10 인데 `now − updated_at` > (⌈N/10⌉ + 1) × 6s + 10s 인 steppable 잡이 있으면 stepper 가 닿지 못하는
  것이다(실효 틱 5~6초 — 패스마다 1초 쉼·초 절사; 포화가 한 스윕 넘게 이어지고 컨트롤러 인계 뒤 ⌈N/10⌉ + 1 틱 지난 뒤에만 —
  `deploy/README.md` §12e-1). 단서: 순환은 컨트롤러 시계를 찍어 상한이 쓰는 프로세스 사이 시계 스큐만큼 늘고, now 보다 미래인 updated_at 은
  포화 동안 집히지 않는다(수정 전도 같음 — BACKLOG).
- **시험**: 새 `tests/test_stepper_claim_rotation.py`(기아 재현 — Running 10·25 + 늦은 scan·sync Pending, 뒤쪽 완료 감지 25-20·12-11, step_error
  독 행, 포화 틱 순환 계약(전이 없음), 비포화 쓰기 0 가드, 깨진 행 건너뜀·보고·순환, 깨진 행 둘의 잡별 감속, 순환 실패 감속, 진단 기록 실패가 틱·2패스를 끊지 않음, 순환이
  닿은 제출이 그 틱의 첫 LDAP 사용(D2 의미 보존)), `tests/test_repo_data_jobs_stepper.py`(동률 키, `rotate_claimed` 조건 — 종단·ConfirmPending·
  미래 시각·없는 id·빈 목록 SQL 0, PG·sqlite SQL 모양, 깨진 행 보고), `tests/test_cli.py`(holder 파드 고유 — pod-a 통과·pod-b skipped_lease·
  같은 파드 재시작 즉시 재획득). 기존 touch 시험 넷(D2 보류 셋·요약 지연 하나)은 잡 1~2건(비포화)이라 순환 없이 touch 를 계속 고정한다.
  `tests/test_repo_diag_logs.py` 는 주석만(순서를 정하는 쓰기 목록).
- 검증: 새 시험 29건(claim 순환 23·저장소 5·cli 1). 대상 6파일(claim 순환·저장소 stepper·cli·diag_logs·보조 그룹·요약 지연) 124건을
  수정 전 src(5f8a39ce)에서 돌리면 **27 실패**(새 시험 중 가드 2건 `unsaturated_tick_writes_nothing`·`drain_skips_claim_and_rotation` 만
  통과 — 기아 재현·순환 계약·깨진 행(잡별 감속 포함)·순환 실패·진단 격리·느린 틱 줄·LDAP 2패스 맞물림·동률 키·SQL 모양·holder 가 모두 빨강), 수정 뒤
  **124 passed**. 변이 14종(포화 순환 제거·매 틱 무조건 순환·동률 키 제거·순환 SKIP LOCKED 제거·수화 격리 제거·`updated_at < now` 제거·
  state 가드 제거·수화 불가 행을 포화/순환에서 뺌·step_error 기록 try 제거·D2 touch 제거·요약 지연 touch 제거·holder `controller-{pid}`·
  순환을 스텝 뒤로·`claim_row_unreadable` 감속 키에서 job_id 제거 — 리뷰가 찾은 생존 변이, `unreadable_rows_are_throttled_per_job` 을
  더해 잡았다) + 덤(`_rotate`·`_note_unreadable` 기록 try 제거, 2패스 step_error 기록 try 제거 — `queued_recheck_step_error_event_failure_does_not_abort_the_pass`) 모두 시험 1건 이상 빨강 — 살아남은 변이 0. 흔들림: claim 순환·저장소·
  보조 그룹·요약 지연·배치 orchestrator(scan·sync) 124건 3회 연속 통과(잡별 감속 시험 추가 전). 실 PostgreSQL 16.15 일회용 클러스터(저장소 `migrate`, psycopg
  3.3.6): 36건(Running 10 + Pending 26, 그중 13건 같은 초)의 claim 이 (updated_at, job_id) 순, claim+순환 4회(⌈36/10⌉)에 36건 전부,
  다른 커넥션이 `FOR UPDATE` 로 쥔 행은 건너뛰고 나머지 9행을 0.4ms 에 밀었다(같은 상황의 평범한 UPDATE 는 statement_timeout 1s 로
  끊김), 다른 커넥션이 취소한 행·ConfirmPending 행은 그대로(8행), JSON 이 깨진 행은 `unreadable` 로 보고하고 순환 대상에는 든다(10행).
  백엔드 전체 4630 passed, 38 skipped(실패 0).
- **문서**: ARCHITECTURE §4 새 불변식 「stepper claim 순환」(틱 시간 정직 계산·updated_at 의 뜻·미는 쓰기 목록)·흐름도(+ sync/rm 실행 단계도
  Executing 유지 — Running 은 scan 전용, 드리프트)·리스 규약에 holder 모양·모듈 표·보조 그룹 2패스 괄호·repositories 목록·결합점,
  `deploy/README.md` 새 §12e 「stepper 큐 진단·컨트롤러 롤아웃」, BACKLOG 「stepper claim 순환 후속 — 2026-12-07」 + 요약 지연 claim 자리 항목
  해소 표기, `metrics.py`·`stepper.py`·`data_jobs.py`·`cli.py` 주석.
- **운영 주의**: ① **컨트롤러 롤아웃** — holder 가 첫 롤아웃부터 옛 파드(`controller-1`)와 새 파드(`controller-<파드>-1`) 사이에 달라, 새
  파드는 루프마다 옛 파드의 마지막 리스(`max(간격×3, 30)`s)가 만료될 때까지 `skipped_lease` 이고 재시도는 그 루프 간격마다다. 옛 PID 1
  파드는 SIGTERM 을 무시해 유예 30s 를 (옛 코드로) 더 돈 뒤 SIGKILL — 그 뒤 **루프별 공백은 최대 「리스 + 간격」**: 기본값으로 리스 30s
  루프(planner·stepper·batch-*·rollout-watcher) 약 35~40초(새 코드 인계는 SIGTERM 뒤 약 60초), request-purge·build-watcher 약 1분,
  reconciler·artifact-base-check·batch-round-prune 약 2분, **pod-gc 약 40분, retention 약 4시간**(같은 holder 였던 예전에는 0). 데이터
  영향 없음 — 릴리스 직후 pod-gc·retention 이 안 도는 것은 정상이다. 같은 공백은 컨트롤러 파드를 새로 만드는 모든 경우(rollout restart·
  delete pod·축출)에 생긴다(`deploy/README.md` §12e-3, 줄이는 방안은 BACKLOG). 대신 겹치는 동안 두 컨트롤러가 같은 루프를 함께 도는
  일이 없어진다. drain 절차는 필수가 아니다. ② **릴리스 후 첫 틱들**(운영 스냅숏 N 36, stepper 인계(SIGTERM 뒤 약 60초) 뒤): 1틱 Running 10건이 집혀 큐 뒤로(숨은
  완료 감지 시작), 2틱 가장 오래된 Pending 10건(scan)이 preflight 제출, 3틱 나머지 scan 4 + sync 6(같은 초 → job_id 순), 4틱 sync 6 + 순환된
  Running 4 — **Pending 26건 전부가 약 4틱(≈20초) 안에** 제출된다. ③ **Pending 26 폭주 부하**: preflight 파드 create 틱당 ≤ 10, 15~20초에
  26건(nsync 면 잡당 2파드) — preflight 파드는 CPU 요청이 없다. 그 뒤 실행·미리보기 vcjob 이 워커 CPU 요청과 함께 제출되고 `per_node_limit`
  은 정적 allocatable 기준이라 실제 경합은 Volcano gang 큐가 받는다(PodGroup Pending 이 일시적으로 느는 것은 정상). 배치는 자기
  `max_concurrency` 만큼만, 미리보기 뒤엔 사람 확인(또는 켜 둔 자동 확인). 배치 자식은 root 라 LDAP 0. ④ 숨어 있던 완료의 vcjob 이 TTL 로
  이미 지워졌다면 `execution_failed` 로 기록된다(새 피해가 아니라 이미 난 피해가 드러남 — 릴리스 전 Running 잡의 vcjob 존재 대조로 셀 수
  있다). ⑤ 관측점: 큐 현황 「픽업」 단계가 약 20초 안에 빠짐, `Pending→Preflight`(actor stepper) 전이, 이벤트 `stepper_rotation_failed`·
  `claim_row_unreadable` 0(뒤가 나면 취소·삭제가 아니라 SQL 로 그 JSON 칸을 먼저 고친다 — 취소 라우트도 같은 수화라 500, 요청 삭제는 비종단
  거부), 느린 틱 줄은 평소 0. ⑥ 스키마 변경이 없어 옛 이미지로 되돌려도 DB 는 안전하다(기아만 돌아온다).

### ✅ 마운트 현황 — 「어디에도 안 붙은 열」 흔적 넓히기(한 노드 장애가 퍼지지 않게)·writable 없는 정상 칸 = 정상·아티팩트 경로 읽기 전용은 늘 문제 — **완료·실증**(2026-11-27, d208, dms-ssc)

dms-k8s 세션이 d207 이식 리뷰에서 찾은 퍼짐(사용자 경유 전달)과 두 라인 의미 차이 둘을 dms-k8s 210cd166 에 맞췄다(f1b4f25).
d207 은 「경로 없음」을 문제로 세지 않는 흔적을 신선한 정상·읽기 전용으로만 세서, 그 스토리지를 붙인 노드가 하나뿐일 때 그 노드의
고장·리포트 지연이 다른 모든 노드의 「경로 없음」을 문제로 만들었다.

- 흔적(attached) = 정상·읽기 전용 또는 사유가 host_root_missing 이 아닌 없음(마운트 아님·전파 안 됨·읽기 불가·끊긴 마운트·미지),
  에이전트 보고가 있는 모든 노드(지연 노드는 마지막 판정). mount_path 오타(모든 노드가 경로 없음)는 그대로 문제.
- writable 키가 없는 Ready(옛 에이전트) = 정상(placement 와 같음 — 모름 ≠ 실패), 아티팩트 경로도 같다.
- 아티팩트 경로 읽기 전용은 늘 문제(잡이 거기에 쓴다 — 동료 조건은 모든 노드 읽기 전용 장애를 숨겼다).
- 알려진 한계(BACKLOG): 새로 등록한 한 노드 스토리지는 그 노드가 점검 전인 한 보고 주기 동안 다른 노드의 경로 없음이 문제로 보일 수 있다.
- **라이브 실증**(임시 스토리지 `proof208` = 어느 노드에도 없는 경로 + 공유 토큰 가짜 노드 보고 2개, 끝난 뒤 스토리지·노드 기록 삭제·토큰 파일 삭제):
  | 상황 | d207(전) | d208(후) |
  |---|---|---|
  | 모든 노드 경로 없음(오타 열) | 실제 노드 3대 모두 문제 | (같음 — 오타 검출 유지) |
  | 가짜 노드 1대만 붙임·고장(마운트 아님) | 문제 노드 4대(실제 3대로 퍼짐), 문제 칸 6 | 문제 칸 3(proof208 은 고장 노드만), dms-w3 문제 없음 |
  | 붙인 두 노드 모두 리포트 지연 | — | 실제 노드 3대 경로 없음 문제 아님(지연 노드 마지막 판정이 흔적) |
  | writable 키 없는 Ready | — | 칸 「마운트됨」·writable=None, 설명 「쓰기 가능 여부 미보고 — 배치처럼 쓸 수 있는 것으로 봄」 |
  | 아티팩트 경로 읽기 전용 | — | 문제, 설명 「모든 노드에서 쓸 수 있어야 해 문제」 |
  | 화면 | — | 1440·375 가로 넘침 0·콘솔 오류 0 |
- 검증: 백엔드 전체 4601 passed·38 skipped(새 회귀 9건은 옛 코드에서 실패 확인), vitest 1956, tsc -b·tsc e2e, build:image(dist 외부 URL 0), e2e 33.

### ✅ 에이전트 아티팩트 경로 덮는 마운트 보고(로컬 디렉터리 판정) + 마운트 현황 판정 기준·표 다듬기 — **완료·실증**(2026-11-27, d207, dms-ssc)

사용자 요청(「Dms-k8s 에서 최근 적용한 것들을 dms-ssc 에 동일하게」)의 마지막 묶음 — dms-k8s d14ee402·7a172d1d·b8d4395f 를 dms-ssc 의
자체 마운트 현황에 아이디어로 이식(e2976ba). 이로써 다섯 묶음(d204~d207) 이식이 끝났다.

- 에이전트: probe_artifact_base 가 host_root 모드에서 base 를 덮는 마운트 mount_point·fstype(host_root 안에서 심링크를 풀어) 보고.
- 서버: 덮는 마운트가 "/" → base missing `artifact_base_local_dir`(2026-11-23 사고 모양을 노드 화면에서 직접). 칸 "absent"(경로도 호스트
  마운트도 없음 = 제공 안 함 — 문제 아님, 단 어느 신선 노드에도 마운트가 없는 열이면 문제), 죽은·stale 마운트는 missing 유지, readonly
  는 같은 열에 쓰기 가능 노드가 있을 때만 문제, 칸·base problem 플래그가 요약의 유일한 근거. k8s 의 엄격 과반 differs 는 생략(BACKLOG).
- 포탈: 서버 플래그 우선(옛 서버면 같은 규칙으로 표·요약 재계산), absent 표시·범례, 스토리지 열 고정 폭·이름 두 줄·경로 끝, 고정 머리·
  노드 열, 초점 가능한 표 영역·Home/End, ?only=problems·?cols=problems·?q= URL 상태.
- 리뷰(적대 2렌즈) 확정 6건 반영 — 중요 1건: 죽은·stale 마운트(호스트 mountinfo 엔 있는데 stat 실패)가 absent 로 숨던 것(dms-k8s
  classify_cell 에도 같은 구멍 — 그 라인 참고용).
- **라이브 실증**(d207 — dms-mpifileutils·dms·dms-agent 같은 태그, 릴리스 agent → api → controller, 잡 이미지도 d207 로 맞춤):
  | 항목 | 결과 |
  |---|---|
  | 새 에이전트 보고 | 세 노드 모두 아티팩트 경로를 덮는 마운트 `/cephfs (ceph)` |
  | 판정 기준 | dms-w3 cephfs-third(경로 없음) → 「경로 없음(제공 안 함)」·문제 아님, dms-w1·w2 cephfs-secondary(마운트 아님) → 문제 — 문제 칸 3 → 2 |
  | URL 필터 | `?only=problems` 2행, `?cols=problems` 문제 열(cephfs-secondary)+아티팩트 경로, `?q=third` cephfs-third 만 |
  | 화면 | 1440·375 가로 넘침 0·콘솔 오류 0, 열 고정 폭·이름 두 줄·경로 끝(「…hfs-secondary」) |
- 검증: 백엔드 전체 4591 passed·38 skipped, vitest 1951, tsc -b·tsc e2e, build:image(dist 외부 URL 0), e2e 33.

### ✅ 단계별 등록 — 단일 작업 4단계·배치 생성 5단계 상단 스테퍼 위저드 — **완료·실증**(2026-11-27, d206, dms-ssc)

사용자 요청(「Dms-k8s 에서 최근 적용한 것들을 dms-ssc 에 동일하게」)의 셋째 묶음 — dms-k8s ed7fe322·fe87a767·219e8870·798480ab·
46caffe3·7bfa2be3·5b7263a1·b1eddc3c·d7a228f2 위저드 몫 이식(b56100c). 이식 도중 호스트 재부팅으로 세션이 끊겨 워크플로를 이어서 돌렸다.

- 공용 기반(Wizard·wizardParts·destructive 버튼·HELP_SUMMARY·nudge) + 단일 작업 ① 작업 종류(관리자 실행 신원·root) → ② 대상(sync
  허용 쌍 게이트) → ③ 옵션 → ④ 검토·제출, 배치 생성 작업 종류 → 스토리지(카드) → 항목(클라이언트 CSV) → 옵션·실행 제어 → 이름·검토.
  submitGates·batchGates 는 옛 게이트와 잎 전수 조합이 같음을 시험. 제출 바디 조립은 글자 그대로(옛 바디 toEqual 전부 유지), 관리자
  run_as_root 명시·다른 실행 신원이면 그 사용자 권한(rootEffective) 그대로. k8s 전용 PV 기능·서버 CSV 스토리지 열은 안 옮김.
- 리뷰(적대 3렌즈): 불변식 위반 0, nit 5건 반영(배치 스토리지 조회 실패 문구·항목 행/충돌 토글 포커스 표지·배치 runAs 문구).
- **라이브 실증**(d206, 실 화면 단계별 제출):
  | 항목 | 결과 |
  |---|---|
  | 단일 작업 scan(1440) | 작업 종류 → 스캔 대상 → 옵션·실행 설정 → 검토·제출 → 제출 → 상세 이동, 서버 바디 `run_as_root: true` 명시·`owner_username: null`·옵션 기본값, Succeeded |
  | 배치 생성 scan(1440) | 작업 종류 → 스토리지 → 항목 → 옵션·실행 제어 → 이름·검토 → 「배치 생성」, 이름·옵션 그대로 → Completed |
  | 375 | 두 화면 검토 단계까지 가로 넘침 0·콘솔 오류 0(제출 안 함) |
- 검증: vitest 1937, tsc -b·tsc e2e, build:image(dist 외부 URL 0), e2e 33(03·04·07·10·11·12 단계 흐름), 백엔드 전체 4576 passed·38 skipped.

### ✅ sync 진행률 — 러너 출력 스트리밍·progress.json·출력 상한 + 진행 API + 요청 상세 진행 칸 — **완료·실증**(2026-11-27, d205, dms-ssc)

사용자 요청(「Dms-k8s 에서 최근 적용한 것들을 dms-ssc 에 동일하게」)의 둘째 묶음 — dms-k8s 93158201·f405873b·abd43c8c·ded1a791·
92f7a9f1·후속(d7a228f2 진행률 몫·f9218f07·e5e5bbbc·f9e4443a·071ec168) 이식(07519d5).

- 러너: stream.py·progress.py 는 dms-k8s 최종본, runner.py 손 병합 — stdout.log·stderr.log·progress.json 은 dirfd + O_EXCL|O_NOFOLLOW
  (임시 파일 rename), 로그 상한 넘침 모드. dms-ssc 고유 rm target_kind(6c·6d, parse_lost 경로 포함) 유지, dms-k8s contain.py·7b 제외,
  dsync 가짜 최종 블록 방어 함께. 진행률은 dsync·nsync 만, 스트리밍·상한은 네 도구 모두.
- API GET /api/user/jobs/{id}/progress(open_artifact_fd·BaseProbe·200 available:false·no-store), 계약 progressContract.json(410 제외).
- 포탈: 요청 상세 진행 중 dsync·nsync 행 진행 칸(5초, 헛걸음 3회부터 15초, 마지막 스냅숏 유지, 종단 뒤 칩 3·10·30초 재조회).
- 리뷰: 3렌즈(러너 동작 대조·러너 보안·API/포탈) — 러너 결함 0, nit 2건 반영.
- **라이브 실증**(d205 — dms + dms-mpifileutils 같은 태그 빌드, api·controller·job-image 릴리스; 첫 빌드는 호스트 재부팅에 끊겨
  `build_failed` → 같은 태그로 재빌드 성공, 끊긴 빌드 파드가 메모리 상한 2Gi 로 떠 있던 것으로 d204 빌드 상한 변경도 확인. 일회용
  /cephfs/managed·/cephfs-third·/cephfs-secondary 의 proof205, 끝나고 지움):
  | 항목 | 결과 |
  |---|---|
  | dsync(같은 스토리지, 3,041 항목·54MB) | 미리보기 진행 workers → done(탐색 3,041) / 실행 workers → start → copy → done 100% → Succeeded(복사 3,041·54,231,040B), 요청 상세에 「진행 · 데이터 복사 — 소스 탐색 3,041 항목」(375 넘침 0·콘솔 오류 0) |
  | nsync(cephfs-third → cephfs-secondary 비동거) | 미리보기 workers → start → scan → done(배치 100%, planned copy 3010·mkdir 31) / 실행 배치 4/4 100% → Succeeded(done copy 3010) |
  | 실행 중 취소(20,041 항목) | 진행이 보인 순간 취소 → Cancelled(cancelled_by_user), vcjob·파드 남지 않음 |
  | rm(디렉터리) | 미리보기·결과 target_kind "dir"(3,041 삭제) — dms-ssc 고유 값 유지 |
  | scan | Succeeded(3,041·54MB) |
  | 아티팩트 | 실행 phase 에 progress.json 추가, stdout.log 꼬리 dsync 완료 블록 정상 |
- 검증: 백엔드 전체 4576 passed·38 skipped(러너 403), vitest 1845, tsc, build:image(dist 외부 URL 0), e2e 33.

### ✅ 포탈 이미지 빌드 OOM 방지·본문 열 1440 가운데·사이드바 aria-current 하나·base 점검 다듬기 — **완료·실증**(2026-11-27, d204, dms-ssc)

사용자 요청: 「Dms-k8s 에서 최근 적용한 것들을 dms-ssc 에 동일하게」 → 조사(다섯 묶음) 뒤 「권하는 순서로 모두 작업 시작해」. 첫 묶음 =
dms-k8s 7c067d85·7953c78d(빌드)·08cba773(본문 열)·d1b806e2 중 사이드바 aria-current·e25a2dfb(base 점검 다듬기) 이식(acf62a9).

- 빌드: 이미지 빌드는 `npm run build:image`(앱 코드만 타입 검사) + 힙 1024MB 고정, 빌드 파드 메모리 상한 2Gi(dms-k8s 와 같게 — ssc
  테스트베드 워커 allocatable ≈1.32Gi 보다 커서 그 노드에선 「빌드가 먼저 혼자 죽는」 1차 방어가 약함, 실사용 ≈650MB; README·BACKLOG).
- 본문 열: 1680 초과 창에서 main 최대 1440·사이드바 오른쪽 가운데. 사이드바: 현재 화면 표시(aria-current)를 최장 일치 하나에만.
- base 점검: 엇갈림 상자가 같은 노드 정상 파드가 있으면 파드 hostPath·마운트 전파를 짚음(컨트롤러가 다른 노드면 「다른 API 파드」,
  노드 모르는 실패 파드가 섞이면 단정 안 함 — 리뷰 nit), 대시보드 「게이트 대기」(metrics/infra `api_pods_failing_waiting`), 마운트
  현황 「점검 실패」 칸 설명에 실패 역할.
- e2e 하네스: sqlite 잠금 대기 5 → 30초(api·controller 가 한 sqlite 파일 — 부하 중 컨트롤러가 리스 획득에서 `database is locked` 로
  죽던 것; 운영 PostgreSQL 무관).
- **라이브 실증**(d204 — 이 빌드 자체가 새 `build:image` 경로로 성공):
  | 창 폭 | main x · 폭 | h1 x(대시보드·전체 작업·단일 작업·마운트 현황) |
  |---|---|---|
  | 1280 | 240 · 1040(그대로) | 260 하나 |
  | 1680 | 240 · 1440 | 260 하나 |
  | 1920 | 360 · 1440(좌우 120/120) | 380 하나 |
  | 2560 | 680 · 1440(좌우 440/440) | 700 하나 |
  | 375 | 0 · 375 | 20 하나 |
  네 화면 모두 사이드바 aria-current 정확히 하나(`/jobs/new` = 단일 작업만), 가로 넘침 0·콘솔 오류 0, metrics/infra
  `api_pods_failing_waiting` 0.
- 검증: 백엔드 전체 4261 passed·38 skipped, vitest 1758, tsc -b·tsc e2e, build:image(dist 외부 URL 0), e2e 33.

### ✅ stale 노드 기록 삭제(API·버튼·선택 자동 정리·새 이름 힌트) + 노드 상세 관리 디렉토리 열 + 빌드·릴리스·컨트롤 상태·아티팩트 경로 → 관리 메뉴 — **완료·실증**(2026-11-25, d203, dms-ssc)

사용자 요청: 「아래 내용이 dms-k8s 세션에서 구현되있는데, 참고해서 이 dms-ssc 에서도 구현해 줘」 — ① 노드 상세 마운트 표에 관리
디렉토리 열 ② 빌드·릴리스·컨트롤 상태·아티팩트 경로를 운영 → 관리 메뉴 ③ OA 프로덕션 이슈(호스트 이름 변경 뒤 옛 노드 이름이
「리포트 지연」으로 영원히 남고 지울 길이 없음). dms-k8s 20950c48·65760717(그 라인 d44·d45)을 이식했다(2bdeb59).

- 이식 워크플로: 백엔드·포탈 병렬 → 3렌즈 리뷰 + 반박 검증(확정 4건 전부 문서 — README 의 prod·ssc 사이트 켜는 법·공용 주석 문구).
- dms-k8s 와 다른 점: dms-ssc 엔 k8s 연동 호출 노드가 없어 `node_in_use` 근거 = `build_node`·`active_build`·`active_jobs`. 자동 정리를
  켜는 절차는 사이트별(testbed `apply -k` / prod `deploy/install.sh` / ssc 사이트 `ssc/install.sh` — prod·ssc 오버레이는 틀),
  deploy/README §12c. 공용 20-config 의 새 키 주석은 두 라인 모두에 맞는 문구로.
- list_nodes 호출자 감사: 계산에 stale 행이 섞이는 곳 0(바꾼 곳 없음).
- **라이브 실증**(d203, 가짜 에이전트 보고 `proof-old-n203`·`proof-new-n203` — 마운트 없음이라 배치 후보 아님, 끝나고 둘 다 지움):
  | 항목 | 결과 |
  |---|---|
  | 거절 | fresh 노드 409 `node_fresh`, 공유 토큰 403 `admin_session_required`, 없는 노드 404 `node_not_found` |
  | 새 이름 힌트 | 옛 이름(stale)과 같은 machine_key 의 새 이름(fresh) 보고 → 옛 행 「새 이름: proof-new-n203」 |
  | 버튼 삭제 | 「리포트 지연」 행의 「기록 삭제」 → 확인 창(되돌릴 수 없음·같은 이름 재보고 시 새로 생김·새 이름 힌트) → 「proof-old-n203 기록을 지웠습니다(보고 이력 1건)」, 감사 `agent_node/delete` actor mason |
  | 관리 디렉토리 열 | dms-w1 상세 마운트 표 「관리 디렉토리」 /cephfs/managed 등(375 는 표 안 가로 스크롤, 문서 넘침 0) |
  | 메뉴 | 운영 = 대시보드·사용량 분석, 관리 끝에 빌드·릴리스·컨트롤 상태·아티팩트 경로(1440·375) |
  | `apply -k`(d203) | ClusterRoleBinding `dms-controller-nodes-readonly` 생성, DMS_AGENT_NODE_FORGET_SECONDS "0"(꺼짐) — 재롤아웃 없음 |
- 빌드 노드 디스크: 첫 d203 빌드가 `build_node_disk_low`(여유 18G < 필요 17.7G 경계) — dms-w1 의 옛 dN(d190 미만) 이미지 캐시를 지워
  23G 로 만든 뒤 성공(레지스트리 원본은 그대로).
- 검증: 백엔드 전체 4256 passed·38 skipped, vitest 1752, tsc, e2e 32, dist 외부 URL 0.
- 남은 것: 새 이름 힌트의 machine_key 는 에이전트 이미지를 새로 내야 실린다(테스트베드 에이전트 d192 그대로 — 실증은 가짜 보고로).

### ✅ API 파드 자체 artifact base 점검·시작 게이트·「공유 스토리지 접근 불가」 503 사유·관리 화면 분리 + 마운트 현황 — **완료·실증**(2026-11-23, d201·d202, dms-ssc)

계기: 2026-11-23 프로덕션 사고 — dms-api 가 CephFS 미마운트 노드(/mgmt_storage = 로컬 빈 디렉터리)에 떠 아티팩트·scan 리포트를 못
읽었는데 open_artifact_fd 가 모든 OSError 를 artifact_not_found 로 뭉개 포탈엔 「실행 아티팩트 없음」·「리포트를 읽지 못해」만, 컨트롤러
점검(다른 노드)은 정상. 인프라는 조치됨 — 사용자 요청은 코드 방어 4가지(API 자체 점검 기록·노출 / 시작 시 실패면 Ready 안 됨, 런타임은
경고만 / base 불가 별도 사유 코드·포탈 표시·일시 장애 영구 저장 금지 / 관리 화면 컨트롤러·API 분리) + 추가 요청 「스토리지 하위 마운트
현황 메뉴 — 노드 × 스토리지 표」(4add57b·68dcbcd).

- 설계: 이해 워크플로(3) → 설계 v1 → **3렌즈 적대 리뷰**(가용성·보안·포탈)가 블로커 둘을 잡아 v2: ① 심는 센티넬 파일 폐기(낡음·
  나쁜 노드 오심기·재설정 버튼이 사고 재현) → **최근 성공 잡 디렉터리를 자연 센티넬로**(DB 가 고른 최대 5건 중 하나도 없으면
  `artifact_base_jobs_missing`, 실 실행 백엔드·마지막 base 변경 뒤 잡만) ② 무조건 시작 게이트 → **건강한 형제 파드가 서비스 중일 때만**
  막음(replicas 1 의 서지 없는 재시작·새 설치·공유 스토리지 전체 장애에서 부분 장애가 포탈 전면 장애가 되지 않게). FS 점검은 프로세스
  단일 single-flight 10초 runner.
- 구현: 백엔드·포탈 병렬 → **5렌즈 리뷰 + 반박 검증**(확정 12건 전부 수정: 지연 잡이 claim 큐 앞자리를 굶김(touch), Ready≠건강 형제,
  스레드 생성 실패 고착, 다 캐시인 응답의 거짓 사유, force 변경 직후 오판, 문서 과장, 비활성 덮개 스토리지, 문제 칸 이중 셈 등).
- 동작: 아티팩트 목록·열람·다운로드·scan-stats·scan-path-stats 는 base 수준 판정이 실패일 때만 503 `artifact_base_unavailable`(파일별
  errno 로 가르지 않음), 사용량은 `unreadable_reason` + 남은 리포트 안 엶 + 실패를 캐시·실패 기억에 안 넣음, stepper 요약 확정은 base
  불가인 동안 min(20분, TTL/2) 지연, 관리 API(checks.api 새 모양·api_pods·health·:recheck·컨트롤러 노드), 새 `/api/admin/mounts`,
  포탈 두 패널·파드 카드·엇갈림 상자·대시보드 경고·「마운트 현황」 화면. 40-api.yaml strategy 1/0 명시·`DMS_NODE_NAME`(41 도).
- **라이브 실증**(d201 → d202, 사고 재현은 dms-api 볼륨만 잠시 바꾸고 `rollout undo --to-revision` 으로 원복):
  | 항목 | 결과 |
  |---|---|
  | 정상 릴리스 | 새 파드 게이트 통과(40초), API 점검 dms-w1 · ceph · 최근 작업 기록 5/5, 컨트롤러 점검 노드 표시(매니페스트 전엔 자기 파드 조회 폴백) |
  | A: /cephfs → emptyDir(사고 그대로 — base 없음) | 새 파드 0/1 유지·옛 파드 1/1 서비스, 옛 파드의 관리 화면에 새 파드 「Ready 대기 중 · 경로가 존재하지 않습니다 · ext4 로컬 디스크로 보임」, 새 파드 직접: readyz 503 starting · 아티팩트 목록 **503 artifact_base_unavailable**(예전 200 빈 목록) · health ok:false |
  | B: emptyDir + 빈 base 디렉터리(예전 쓰기 왕복이 「정상」이던 경우) | 새 파드 0/1 유지, 사유 **artifact_base_jobs_missing**(최근 작업 기록 0/5), 아티팩트 목록 503 |
  | 원복 + `apply -k`(d202) | 리비전 206(hostPath)로 되돌림, apply 로 strategy 1/0·DMS_NODE_NAME 반영(guard-images 이미지 변경 없음, dms-migrate Job 불변 오류는 기존 one-shot), 에이전트 재시작 없음 |
  | 화면 | 아티팩트 경로·마운트 현황 1440·375 가로 넘침 0·콘솔 오류 0. d201 화면에서 본 모순 둘(머리 배지 「모두 정상」·base 칸 초록 「정상」 아래 실패)을 d202 에서 수정 |
- 검증: 백엔드 전체 4192 passed·38 skipped, vitest 1727, tsc, e2e 32, dist 외부 URL 0.
- 남은 것(BACKLOG): 에이전트 artifact_base 에 fstype(노드 표가 빈 로컬 디렉터리를 「있음」으로 볼 수 있음 — 화면 각주), preview
  `empty_preview` 경로의 같은 지연, 릴리스 실패 사유에 게이트 사유 결합.

### ✅ 배치 단위 삭제 상한 기본 1000 → 50000 — 큰 배치는 묘비 + 컨트롤러 청크 삭제, 삭제 화면 상한 표시·「삭제 불가」 — **완료·실증**(2026-11-19, d200, dms-ssc)

사용자 요청: 「배치 단위 삭제 상한 기본 50000개로 올려줘. Dms-k8s 에서 똑같은 작업을 수행중이니 거기서 완료되면 여기서도 따라서
구현해줘.」 — dms-k8s 의 14ee820c·cc52a7e3·06427f15(그 라인 d35·d36 실증)와 이 라인이 앞서 건너뛴 9166b8e2 의 삭제 상한 부분을
이식했다(bd6f861). 처음에 이 세션이 자체 설계로 시작했던 구현은 사용자 지시로 중단(파일 수정 전)하고 dms-k8s 완료를 기다렸다.

- 근거(dms-k8s 실측): 한 트랜잭션으로 5만 = PG 21–23초(테스트베드 왕복 환산 36–43초) 동안 API 단일 커넥션 RLock — readiness 연속 실패.
- 상한 `DMS_BATCH_DELETE_MAX_CHILDREN`(기본 50000, 1–50000), 항목 10000(`batch_delete_too_many_items`), 호출당 합 100000
  (`batch_delete_call_budget`). 자식 ≤ `DMS_BATCH_DELETE_SYNC_MAX_CHILDREN`(기본 500, 0 = 늘 백그라운드)은 지금 그대로 한 트랜잭션.
- 그 위: API 는 사전 판정 + 짧은 묘비(배치 `Deleting`·`batch_deletions`·스케줄·회차 경계·회차 이력 삭제·감사 `delete_start`)만 하고
  `deleting_batches` 로 응답, 컨트롤러 `batch-delete` 루프가 100개 청크(감사 `delete_chunk`)로 지우고 마무리(감사 `delete`). 묘비 배치를
  바꾸는 경로는 409 `batch_deleting`. 삭제 미리보기 `POST /api/admin/requests:delete-preview`(정확한 수·판정·상한), 정리 아웃박스 레인
  돌림차례. 포탈: 작업 목록 툴바 상한 줄 → 넘으면 「삭제 불가 — …」, 확인 창 문제 상자, 배치 상세 「삭제 중」 진행.
- 이 라인에 맞춘 것: 잠금 순서(batch_deletions 는 batches 바로 뒤), 공용 base 20-config 에 dms-k8s 와 바이트 같은 두 줄(값 = 이 라인
  기본), 스케줄러는 Deleting 을 건너뜀(일시정지 아님), 배치 기록 삭제는 묘비에 져 409. **이식 리뷰 반영**: 이 라인의 스토리지 사용 중
  가드가 Deleting 배치를 세지 않음(세면 큰 배치 삭제 동안 경로 변경·삭제·재등록이 근거 없이 막혔다), 선택·실패분 재실행 묘비 원자
  가드, :auto-confirm-off 409, 미리보기 일시 실패 문구·이미 삭제 중 배치 셈 분리, 삭제 중 카드 유지보수·드레인 안내.
- 로컬 실측(자식 5만, tests/perf_cap50k.py): 사전 판정 최장 문장 PG 123ms·묘비 60ms·readyz 최대 대기 113ms, 컨트롤러 전체 11.5초
  (청크 최대 71ms) — dms-k8s 와 같은 수준.
- **라이브 실증**(d200, 일회용 `/cephfs/managed/proof200`, 정리):
  | 항목 | 결과 |
  |---|---|
  | 미리보기 상한 | 작업 50,000 · 항목 10,000 · 호출당 100,000 · 동기 500 · 목록 세기 5,000 |
  | 동기 경로(1자식, 기본 문턱) | 0.04초 `deleted_batches`, 감사 `batch/delete` |
  | 백그라운드 경로(2자식, 문턱을 env 로 잠시 0) | 0.03초 `deleting_batches` → 배치 `Deleting 0/2` → 4.1초 뒤 404, 감사 delete_start → delete_chunk → delete |
  | 원복 | 문턱 500·env 깨끗 확인 |
  | 작업 목록 툴바 | 「한 번에 작업 200개·배치 10개 · 배치당 작업 50,000개·항목 10,000개 · 합계 작업 100,000개」(1440·375 넘침 0) |
- 검증: 백엔드 전체 4083 passed·38 skipped(bd6f861), 관련 파일 PG 16 459 passed, vitest 1683, tsc·tsc e2e, e2e 32, dist 외부 URL 0.

### ✅ 스케줄 배치 최근 10회차만 보존(오래된 회차 자식 자동 정리) — **완료·실증**(2026-11-17, d199, dms-ssc)

사용자 요청: 「배치 회차가 계속 누적되는걸 원하지 않아 최근 10회차만 누적되도록 구현해줘. Dms-k8s 구현 참고해.」 — dms-k8s 의
9166b8e2·0ec5f33b(그 라인 기본 처음 5 → 0b5e7357 부터 10)를 이식했다(4269c90). 이식 워크플로: 백엔드·프런트 병렬 → 정리 안전성 검토
(지우면 안 되는 것을 지우게 만드는 공격 — 모두 막힘, PG 16 동시성 테스트 6개 추가)·계약/포탈 검토(API 모양 일치, 하드코딩 K 제거).

- 회차 경계 `batch_rounds`(floor_order = 회차 시작 순간 그 배치 자식의 MAX(commit_order)) — `_rescan_locked` 가 상태 CAS 를 이긴
  경우에만 같은 트랜잭션에서(사람 :rescan·스케줄 발사 공용, 실패분·선택 재실행·항목 추가는 그 회차에 속한다).
- 컨트롤러 루프 `batch-round-prune`(30초): **스케줄 행이 있는 배치**(켜짐·꺼짐 무관)에서 최근 `DMS_BATCH_SCHEDULE_KEEP_ROUNDS`(기본
  10, 1–100)회차보다 오래된 자식 요청·잡을 `_purge_locked` 로(결과 파일은 request-purge 루프). 안 지움: 비종단·비종단 잡·조용한 창·
  항목이 가리키는 요청·보존 회차·최신 회차 닻. 배포 전 자식은 가장 오래된 회차 하나(기록 회차 K 개부터). 청크 ≤ 100·대기 ≥ 100 이면
  쉼·청크마다 감사 ('batch','prune_rounds'). 스케줄 행 pruned_at·pruned_total.
- 포탈: 스케줄 화면 「정리」 열·보존 안내, 추가 창 정리 예측·「항목 × K > 상한」 경고(상한 = 이 라인 1000), 배치 상세 「최근 K회차만
  보존」, 삭제 문구(배치·스케줄·작업 목록 배치 단위), 사용량 도움말. base 공용 매니페스트엔 키 없음(기본 10 은 config.py).
- **라이브 실증**(d199, 보존 수를 api·controller env 로 잠시 2 로 낮춰서 — 끝나고 원복, 기본 10 확인):
  | 단계 | 남은 자식 | pruned_total |
  |---|---|---|
  | 첫 실행(회차 기록 전) | 1(`5de091a1`) | null |
  | :rescan 1 | 2(첫 실행 + 1회차) | null(기록 1 < K) |
  | :rescan 2 | 2 — 첫 실행 정리 | 1 |
  | :rescan 3 | 2 — 1회차(`c1b0d21c`) 정리 | 2 |
  정리는 회차 종단 + 조용한 창(60초) 뒤 30초 안. 감사 `batch/prune_rounds`(actor `system:batch-scheduler`, before = 지운 자식·잡·회차
  경계). 화면: 스케줄 「정리 누적 2건 · 마지막 …」, 보존 안내·배치 상세가 서버 K(2) 를 말함, 1440·375 가로 넘침 0.
- 검증: 백엔드 전체 4019 passed·37 skipped(4269c90 — 늘어난 skip 6 은 PG 전용 동시성 테스트), 회차 보존 테스트 PG 16 에서 46 passed,
  vitest 1657, tsc·tsc e2e, e2e 31, dist 외부 URL 0.
- 남는 것: 배치 단위 삭제 상한은 1000 그대로(dms-k8s 는 5000 으로 올림 — 요청 범위 밖) — 항목 101개 이상 스케줄 배치는 10회차면 상한을
  넘어 배치 단위 삭제가 막힌다(화면 경고만). 배치 단위 삭제의 자식 수 CAS 가 정리로 근사가 됨(BACKLOG).

### ✅ 사용량 전체 목록·최신 scan 차트 · 배치 목록 대상 스토리지 열 · 큰 배치 상세 서버 쪽 조회·검색 · 배치 스케줄러 — **완료·실증**(2026-11-16, d197(+d198 안내 문구), dms-ssc)

사용자 요청(2026-11-16): ① 사용량 분석 스토리지 탭이 상위 100개만 — 전체 목록을 버벅이지 않게, 그리고 배치 항목 펼침의 데이터
온도·파일 크기 분포를 사용량에서도 최신 scan 기준으로(「다르게 보일 이유가 없을거같은데?」) ② 배치 목록 「작업」 오른쪽에
「대상 스토리지」 열 ③ 수백 항목 이상 배치 상세가 느려지고 「응답 없음」 — 해결 + 사용량처럼 검색 ④ **배치 스케줄러**(작업 메뉴).
스케줄러 결정(AskUserQuestion): 회차 = 같은 배치 「전체 재실행」, 비종단이면 그 회차 건너뛰고 기록(밀린 회차를 이어서·몰아서
돌리지 않음 — 「그대로 진행해」), 연산 scan·sync·rm(sync·rm 은 회차마다 기존 확인 게이트, rm 은 「되돌릴 수 없음」 동의), 주기 =
KST 프리셋(매일·매주 요일·매월 N일(없는 달은 말일)·N시간마다). 진행: 이해 워크플로 2(지도 7 + 로컬 풀스택 실측) → 설계 문서 →
스크래치 워크트리 3갈래 병렬 구현 + 갈래별 검토 → 통합 → 교차 리뷰(4관점 + 적대 검증 + PG 16 실검증, 14건 수정) → 자동 보안 리뷰·
적대 재검토 2회(아래 보안 강화).

- **실측 근거**(로컬 풀스택 sqlite+stub): 배치 상세의 비용은 서버 SQL·JSON 파싱이 아니라 **전 항목 행 마운트·레이아웃**(메모 없음,
  펼침·체크·2.5s 폴링마다 N행 재렌더) — 3000항목·6배 느린 PC 에서 클릭당 ~350ms, 1만 항목 로드 TBT 9.9초. 사용량 「한 번에 전부」는
  1500행 8MB.
- **사용량**: `scan-targets` 에 선택 `offset`(있으면 `{rows,total,offset,limit,window_limit,windowed}`, 없으면 지금 배열 그대로 —
  롤링 중 옛 탭), `count_scan_targets`(같은 필터). 공용 `Pager`, 쪽 상태(검색·정렬 바뀌면 1쪽, 옛 파드 배열은 total 모름). 공용
  `ScanHistograms`(배치 ItemScanStats 의 온도·크기 BarChart — 배치 화면 DOM 동일) → TargetDetail 「데이터 온도」(최신 scan
  히스토그램, 축 토글 하나를 추이와 공유)·「파일 크기 분포」, 스토리지 합계 크기 분포도 같은 차트. `SizeDistribution` 삭제.
- **배치 목록**: `list()` 가 첫 항목 payload 에서 storage/source_storage/destination_storage(깨진 payload → None), 「작업」 오른쪽 열
  (sync 「src → dst」, 모름 「—」), 스케줄 있으면 「반복」/「반복 꺼짐」 표식.
- **배치 상세**: 같은 경로 + `view`(없음·all = 지금 응답 그대로 — 옛 탭이 항목 없는 응답으로 「0개」 확인하면 root 삭제 맹목 승인,
  summary = 집계·첫 payload·스토리지·executing·direct_tools·schedule, items = q·status 거르기 → 그 쪽 seq 만 상세 조인, payloads =
  CSV·rm 중복 검사). 포탈: summary 폴링 + 쪽 100(검색·상태 칩·Pager), `React.memo` 행, 쪽 단위 Set 선택, 확인 창은 열 때 view=all
  한 응답의 회차 고정, 켜진 스케줄이 있으면 종단에서도 폴링(다음 회차 앞뒤 2분은 2.5초).
- **배치 스케줄러**: 테이블 `batch_schedules`·`batch_schedule_runs`, 순수 시간 규칙 `batch_scheduler`(KST 고정 UTC+9, 유예
  min(1h, 주기/2), 밀린 회차는 missed 한 번), 컨트롤러 Loop `batch-scheduler`, 발사 = 한 트랜잭션(항목→배치→스토리지(공유)→스케줄
  잠금, 잠근 행으로 재판정, `_rescan_locked` 종단 CAS, 스케줄 CAS + 켠 사람·배치 요청자 자격 EXISTS + 유지보수·drain NOT EXISTS,
  이력 200·감사 `system:batch-scheduler`). `:rescan` 라우트도 같은 몸통(읽기·쓰기 경합 수정), 배치 기록 삭제는 잠근 행이 종단일
  때만(회차·:rescan 과의 경합), 배치 삭제 두 경로가 스케줄·이력을 감사 행과 함께 지움. 판정: 유지보수·drain skip → 사이트 특권 꺼짐
  skip → 켠 사람 자격·배치 요청자 자격(잃으면 자동 일시정지) → 연산·옵션 → 빈 배치 → 스토리지 → 파괴적 지문 → 비종단 skip(상태별
  사유) → fired. 확인 경로(confirm·auto_confirm_by)는 건드리지 않는다. 포탈: 작업 > 「배치 스케줄러」(목록·추가/수정 창(다음 5회는
  서버 :preview)·기록 창·사용 토글(파괴적이면 동의 창)), 배치 상세 「반복 실행: … · 다음 …」/「스케줄 추가」, 삭제·취소 안내.
- **보안 강화(리뷰가 찾은 것)**:
  - 파괴적 지문에 항목 스토리지의 `[mount_path, managed_root]` — 그다음 자동 보안 리뷰가 비파괴(자동 확인 sync 등)도 같은
    위험이라 지적 → **모든 스케줄**이 무장 때 `storage_binding` 저장, 다르면 `batch_schedule_storage_changed` 일시정지.
  - 적대 재검토 1: 바인딩은 발사 순간만 보는데 경로는 그 뒤에 다시 읽힌다 — `storage_in_use` 가드가 활성 **요청**만 봐서 발사 직후·
    자식 묶음 사이에 공유 토큰 PUT 이 통과(자동 확인 배치면 사람 없이 root — 스케줄 없는 수동 재실행에도 있던 구멍). 가드에 **활성
    배치** 추가 + 원자화(스토리지 갱신·삭제는 행 FOR UPDATE 안에서 판정, 배치 되살리기는 항목 스토리지 FOR SHARE 뒤 판정). PG 두
    커넥션 경합 180회 위반 0(잠금을 끈 대조군은 위반 발생).
  - 적대 재검토 2: 지웠다가 같은 이름으로 다시 만들기(None == None 바인딩) — 없는 스토리지로는 무장 422·회차 일시정지
    (`storage_missing`), 스토리지 생성에도 사용 중 가드. 그 밖: 깨진 JSON 배치 독 행 일시정지, 오류 이벤트 10분 쿨다운.
- **배포**: d195(aaac995)·d196(14cb674)은 빌드만 하고 **릴리스하지 않음**(보안 수정 전 상태). d197(8516568) = dms-api·
  dms-controller(잡 이미지 d194, 에이전트 d192 그대로 — 러너·에이전트 무변경), 새 테이블은 initContainer 마이그레이션.
- **라이브 실증**(일회용 `/cephfs/managed/proof195`, 정리·배치 단위 삭제):
  | 항목 | 결과 |
  |---|---|
  | 배치 목록 | 「작업」 다음 「대상 스토리지」(scan `cephfs-dms`, sync 소스·목적지), `schedule: null` |
  | 400항목 scan 배치(2 성공·398 취소) | 폴링 응답 164KB(전체) → summary 822B·쪽 41KB, 첫 행 ~0.13초, 100행·「1 / 4쪽」, 검색 d39 → 10, 칩 성공 → 2, long task 0(1440·375) |
  | 사용량 쪽 나누기 | limit 4: 4·4·1, 끝 넘은 쪽 빈 목록 total 9, 지표 정렬, offset 없는 호출은 배열 그대로 |
  | 사용량 상세 | 「데이터 온도」 최신 scan 히스토그램 + 「파일 크기 분포」(배치와 같은 모양), 추이 유지, 가로 넘침 0 |
  | scan 스케줄(매일 15:03) | 06:03:03Z fired → 배치 재실행 Completed, 다음 = 내일, 이력·감사 행 |
  | rm 스케줄 | 동의 없이 422 `batch_schedule_ack_required`; 동의 후 06:04:03Z fired → Previewing → **PreviewReady 에서 멈춤**(희생 파일 무손상) |
  | 건너뛰기 | 확인 대기 중 06:06 회차 → skipped `batch_schedule_awaiting_confirm`, 스케줄은 켜진 채 다음 = 내일 |
  | 스토리지 가드 | 활성 rm 배치가 쓰는 `cephfs-dms` 경로 변경 → 409 `storage_in_use`(값 그대로) |
  | 배치 단위 삭제 | 배치·자식·스케줄 삭제 + `batch_schedule/delete` 감사(deleted_with_batch, run_count) |
- **검증**: 백엔드 3961 passed·31 skipped(최종 8516568 전체), vitest 1642, tsc·tsc e2e, e2e 30(최종 f95a426 — 07·11·12 확인 창
  view=all·E15 스케줄러 포함), dist 외부 URL 0, PG 16: 새 SQL 이 닿는 테스트 10파일 통과(실패 3건은 sqlite_master·PRAGMA 테스트
  전용 가정), 경합(같은 슬롯 이중 발사·발사 대 삭제·끄기·경로 변경) 위반·교착 0.
- 남는 것(BACKLOG): 자동 확인 동의가 스토리지 경로에 묶이지 않음(우선), 스토리지 경로 API 가 공유 토큰에 열림, 잠금 없는 다른
  되살리기 경로, 스케줄 자식 요청 누적 대비, 지표 정렬 쪽마다 창 재계산.

### ✅ rm 대상 끝 성분 링크는 링크만 삭제 + 종류 표시·미리보기 종류 묶기 + 경로 봉쇄 개행 구멍 — **완료·실증**(2026-10-28, d194, dms-ssc)

사용자 결정: 검토 보고 뒤 「1,2,3 모두 구현해. 개행 구멍 수정도 같이 진행해.」 — 10-27 의 「Rm도 똑같이 dms에서 거부」(d191)를 뒤집어
dms-k8s 와 같이 **rm 대상 자신이 링크면 drm 이 링크만 지운다**. 근거: 포크 7a3189c drm 은 대상을 lstat 하고 끝 `/` 를 뗀다 — 링크→디렉터리·
파일·끊긴 링크·`link/`, `--lite`·`--stat`, root·비 root 로 실측(가리키는 데이터 무손상, 미리보기 `Type=LNK` 1개). 변경 검토(적대적 3관점)와
구현 리뷰(3관점)를 거쳤다.

- **봉쇄 순서**(`_RM_CONTAINMENT_CHECK`·`runner.rm_target_redirected`): ① 대상 전체 문자열(끝 `/` `/.` `/..`, `//` `/./` `/../`) ② managed_root
  자신 ③ **부모** 봉쇄. ①이 빠지면 변조 행 `…/x/..` 를 drm 이 접어 managed_root 를 지운다(검토에서 실측). 중간 성분 링크는 그대로 거부.
- **종류 표시**: 러너가 drm 직전 lstat 한 `target_kind`(link·dir·file·other·missing)를 미리보기·실행 summary 에 — 포탈 컨펌·미리보기·결과·
  KPI·배치 확인이 「심볼릭 링크 · 링크만 삭제(링크가 가리키는 곳은 지우지 않음)」를 말한다(배치에선 「이 항목은」으로 범위를 좁힌다 — 다른
  항목이 그곳을 지울 수 있다).
- **미리보기 종류 묶기**: stepper 가 실행 spec 에만 미리보기 `target_kind` 를 싣고(env `DMS_JR_RM_EXPECT_KIND`) 러너가 다르면 mpirun 없이
  `target_changed_since_preview`(새 사유, 도구 시작 전 거부) — 링크로 확인한 요청이 그 사이 디렉터리가 된 이름의 트리를, 「지울 것이
  없음」으로 확인한 요청이 그 사이 생긴 트리를 지우지 않게.
- **개행 구멍**(검토 중 발견·재현 — d191 부터 라이브에 있던 것): `_PATH_CONTAINED_FN` 의 `$(dirname)`·`$(realpath)` 가 끝 개행을 지워
  ① 이름이 개행으로 끝나는 링크 성분 아래 새 sync 목적지 ② 이웃 실제 디렉터리 「b\n」 을 가리키는 링크 「b」 가 셸 봉쇄를 통과했다(sync 는
  세 검사가 전부 셸 — root sync 가 남의 디렉터리에 쓸 수 있었다). `${q%/*}` + realpath 끝 표식으로 고치고, preflight 의 부모 계산도
  `${…%/*}`, `domain.validate_relative_path` 는 제어 문자(C0·DEL)를 `unsafe_path` 로 거부(두 겹, 포탈 즉답도).
- **배포(d194)**: 포탈 빌드 c438667(dms-mpifileutils·dms) → 릴리스 dms-api·dms-controller·job-image 한 묶음(러너와 제어면 같은 릴리스 —
  옛 러너는 끝 링크를 거부해 문구가 어긋난다), 오버레이 252e50c. 에이전트는 d192 그대로.
- **라이브 실증**(일회용 데이터 — victim 4444:4444 700, 정리·요청 purge):
  | 케이스 | 결과 |
  |---|---|
  | L1 root rm, 대상 = 디렉터리 링크 | Succeeded 삭제 1(target_kind link) — 링크만 사라지고 victim 4항목 무손상 |
  | L2 끊긴 링크 · L3 파일 링크 | Succeeded 1 — 링크만, 파일 무손상 |
  | L4 중간 성분 링크(`l4/mid/sub`) | preflight `target_path_redirected` Rejected, 링크 그대로 |
  | L5 미리보기(링크) 뒤 확인 전 실제 디렉터리로 교체 → 확인 | 실행 `target_changed_since_preview` Failed, 교체된 디렉터리 무손상 |
  | L6 실제 디렉터리 rm | Succeeded 4(target_kind dir) — 회귀 없음 |
  | L7 alice(비 root) 자기 링크 | Succeeded 1 — 링크만 |
  | 제어 문자 경로(sync 목적지 `…\n/…`·rm `…\n`·scan `…\t`) | 422 `unsafe_path` |
  실 Chrome 1440·375: 미리보기 「심볼릭 링크 · 링크만 삭제」 + 주의 문구, 결과 KPI, 거부 사유 문구 — 가로 넘침 0, 콘솔 오류 0.
- 검증: 백엔드 3745 passed · 프런트 vitest 1520 · tsc · e2e 28 · dist 외부 URL 0.
- 남는 것(BACKLOG): 등록된 스토리지 루트(또는 그 조상)를 rm 대상으로 거부 · 미리보기 묶기는 종류까지(디렉터리 내용 교체는 묶지 않음) ·
  dms-k8s 셸의 같은 개행 구멍(인계 문서 추가분).

### ✅ 실패 사유를 도구 출력에서 정확히 · summary v2 · 통계 정확화 · 포탈 결과/확인/배치/도움말 — **완료·실증**(2026-10-28, d192·d193, dms-ssc)

사용자 요청: 「지적된 내용들 전부 고쳐줘. 실패사유는 최대한 정확하게 포탈에 표시해서 사용자가 이해할수있도록. 통계 등도 구현 업데이트 된
내용 반영해서 정확하게 할것. 포탈은 수정 시 UI 개선작업도 같이」 — 포탈 괴리 감사(확인 32 + 비평 3)와 구현의 적대적 리뷰(확인 40)를 반영.

- **포크 7a3189c**(같은 브랜치, 하네스 117/117): drm·dsync `--delete` 가 지우지 못한 항목이 있으면 rc≠0 + 「Removed N」 = 지운 수 +
  `Remove failed for F of T items` · dsync 목적지 부모 쓰기 불가 rc 1 · dsync 소스 특수 파일은 메타 시도 없이 경고 한 줄 · nsync
  `Completed actions:`(실제 반영 종류별 수) · dsync `--contents --open-noatime` 비교 EPERM 폴백.
- **러너 summary v2**(`parsers.parse_tool_detail`, ARCHITECTURE 「summary.json」): 핵심 3키 + 도구별 상세(계획/반영·실패 by_op·표본 ≤10·
  타입 교체·특수 파일·정지 원인·스캔 오류…). 요약 줄 정규식은 MFU 시각 접두사에 고정·마지막 매치, dsync 는 최종 블록 Items 만(중단이면
  모름). files 뜻: nsync 실행 = 실제 반영 합, dsync 실행 = 만든 항목 − 실패 복사, drm 실행 = 지운 수.
- **도구 결과 사유**(러너 → `DMS_EXEC_REASON` → stepper 승격): `sync_items_failed`·`sync_type_change_refused`(비어 있지 않은 디렉터리 +
  삭제 꺼짐 증거가 있을 때만)·`sync_stopped_max_errors`·`destination_full`·`destination_read_only`(sync 만)·`source_scan_incomplete`(nsync 소스
  쪽 + 삭제 실제로 꺼짐)·`rm_items_failed`·`tool_aborted`(stderr 만)·`preview_scan_incomplete`(nsync 미리보기). launcher 로그에 도구 출력
  꼬리(10 KiB)를 덧붙여 「실행 로그」에서 원인이 보인다.
- **통계**: `sync_items_total`·`sync_bytes_total`·`rm_items_total`(실패·중단된 실행의 부분 처리 포함, v2 행만), 분해 표 실패 = Failed·TimedOut ·
  거부 · 취소·만료, 실패 사유에서 취소 제외, 미리보기 실패 수는 files_count 로 승격하지 않음. 배치 확인 감사 행 `files_by_tool`(잡 행 도구).
- **옵션**: direct + bufsize 는 4096·2^k ≤ 4 MiB(422 `direct_bufsize_misaligned`, 모든 제출·배치 경로 + 포탈 즉답).
- **포탈**: `lib/toolSummary` 하나로 결과(도구별 라벨 타일 + 「실패 항목」 연산별 칩·표본·errno 이유)·컨펌(nsync 종류별 변경 예정·경고)·
  배치 확인(도구별 합)·배너(도구 시작 전 거부는 「데이터는 바뀌지 않았습니다」, 반영 수 명시)·도움말(delete·quiet·contents·소유권 set-ID·
  direct·max-errors·경로 심링크·「지정 경로」·atime)·대시보드(연산별 처리량, 성공/실패/거부/취소·만료).
- **배포**: d192 = 포탈 빌드 4a27b6e(mpifileutils·dms·dms-agent) → 릴리스 에이전트 → api·controller·job-image, 오버레이 a52d3b1. d193 = 실화면
  반영(d83446f, dms 만): 타입 교체 경고 겹침 문구 · dsync 실패 파일이 빈 파일로 남는다는 안내 · 분해 표 열 잘림.
- **라이브 실증**(일회용 데이터, alice = 10001:10000 — 정리·요청 purge 완료):
  | 케이스 | 결과 |
  |---|---|
  | N1 nsync(alice) 읽을 수 없는 소스 파일 3 | Failed `sync_items_failed` · 반영 복사 5·속성 1(계획 9) · 실패 항목 복사 3(권한 없음 errno 13) |
  | N2 nsync(root) 목적지 비어 있지 않은 디렉터리 ← 소스 파일, 삭제 꺼짐 | 미리보기 경고(교체 시도·비어 있지 않으면 실패) → 실행 Failed `sync_type_change_refused`(replace-dir errno 39) |
  | N3 nsync(root) delete + 링크 + FIFO | Succeeded · 반영 복사 3·디렉토리 1·링크 1·속성 1·삭제 3 · 특수 파일 1 건너뜀 |
  | N4 nsync(alice) 읽을 수 없는 하위 디렉터리 | 미리보기 Failed `preview_scan_incomplete`(스캔 1) |
  | Q1 nsync(alice) quiet | Failed `execution_failed` + summary quiet·수 모름(의도) |
  | R1 rm(alice) root 소유 하위 | Failed `rm_items_failed` · 지움 4 · 못 지움 5(errno 13·39) |
  | D1 dsync(root) 타입 교체 거부 | Failed `sync_type_change_refused` |
  | D2 dsync(alice) 읽을 수 없는 파일 2 | Failed `sync_items_failed` · 복사 3·실패 2(실패 파일은 목적지에 0 B 로 남음 → d193 안내, BACKLOG) |
  | O1 direct + bufsize 8 MiB·1000000 / 1 MiB | 422 `direct_bufsize_misaligned` / 수락 |
  통계(24h): sync 반영 19(= 6 + 9 + 1 + 3)·57 B, rm 4, 실패 사유 상위가 새 코드로. 실 Chrome 1440·375 가로 넘침 0, 콘솔 오류 0.
- 남는 것(BACKLOG): dsync 미리보기 변경 계획 · dsync 실패 파일 잔여 · dsync·drm 경로 이스케이프 · dsync walk 오류 수 · 포크 루트 고정(B).

### ✅ sync·rm 경로 봉쇄 — managed_root 아래 어느 성분이든(끝 포함) 심링크면 세 시점에서 거부 — **완료·실증**(2026-10-27, d191, dms-ssc)

사용자 결정: 「경로의 모든 단계를 보고 한번 아니라 여러번 보고 거부해서 이슈를 해결해줘」 + 「Rm도 똑같이 dms에서 거부하도록 해줘」
(포크 보고 ④ 의 실질 해결 A — 루트 심링크로 root sync 가 남의 디렉터리에 쓰고 소유를 바꾸거나(C12), 소스 링크 + delete 가 목적지를
지우던(C13) 문제).

- **규칙 하나**(`execution_manifests._PATH_CONTAINED_FN`): 경로의 실제 위치 == realpath(managed_root) + 글자 그대로의 상대경로. 끝
  성분 포함, 아직 없는 끝부분(새 목적지)은 있는 가장 깊은 상위로, managed_root 자신·그 위 링크는 허용. 러너용 Python 미러
  `runner.path_redirected`, 실 dash 로 두 판정 대조(`tests/test_sync_containment_sh.py` 신설, `test_rm_containment_sh` 갱신).
- **세 시점**: ① 미리보기 preflight ② 실행 직전 exec_preflight(같은 스크립트, sync 는 각 쪽 첫 검사) ③ 도구가 경로를 열기 직전 — sync
  는 워커 셸(sshd 앞, 역할별 env), rm 은 러너(drm 직전). 사유 `source_path_redirected`·`destination_path_redirected`(신설)·
  `target_path_redirected`. stepper 가 경로를 조합한 같은 managed_root 를 `source_root`·`destination_root` 로 싣고, 없으면 빌더가
  거부(fail-closed). **rm 은 대상 자신이 링크여도 거부**(예전엔 drm 이 링크만 지운다고 허용).
- **배포(d191)**: 포탈 빌드 4a13415 → 릴리스 에이전트 → api·controller·잡 이미지(러너), 오버레이 28cb1ff.
- **라이브 실증(일회용 데이터, victim = 4444:4444 700 — 전부 무손상, 요청 purge)**:
  | 케이스 | 결과 |
  |---|---|
  | P1b root nsync, 목적지 경로 = victim 링크(C12 모양) | 미리보기 preflight 에서 `destination_path_redirected` Rejected |
  | P2 root nsync, 소스 경로 = 링크 + `delete:true`(C13 모양) | `source_path_redirected` Rejected, 목적지 3파일 그대로 |
  | P3 목적지 중간 성분이 링크(`mid → victim`, 목적지 `mid/sub`) | `destination_path_redirected` Rejected |
  | P4 dsync(cephfs-dms → third) 목적지 링크 | `destination_path_redirected` Rejected |
  | P5 정상(새 목적지) | Succeeded — 회귀 없음 |
  | P6 확인 대기 중 목적지를 victim 링크로 교체 → 확인 | 실행 직전 exec_preflight 가 `destination_path_redirected` Rejected(②) |
  | P7 확인 뒤 exec_preflight 통과 5.5초 뒤 교체 | 실행 vcjob **워커 셸**이 `destination_path_redirected` Failed(③), victim 무손상 |
  | R1 root rm, 대상 자신 = victim 링크 | `target_path_redirected` Rejected(새 동작), 링크·victim 그대로 |
  | R2 정상 rm | Succeeded |
  덤: 릴리스 직후 첫 케이스(P1)는 종료 중이던 옛 컨트롤러가 봉쇄 없는 preflight 를 만들어 통과시켰지만, 새 컨트롤러의 미리보기 워커
  셸(③)이 잡았다(Failed `destination_path_redirected`) — 다층 검사의 효과; 새 컨트롤러로 다시 돌린 P1b 는 preflight 에서 거부.
- 남는 것: 마지막 검사와 도구가 경로를 여는 사이 몇 초(BACKLOG ④ B — 포크 루트 고정).

### ✅ sync `open_noatime` 실효 + `direct` 는 nsync 더미 — **완료·실증**(2026-10-27, d190, dms-ssc)

사용자 결정: 「DMS sync 옵션에서 open_noatime 효과있게 해주고 O_direct 는 nsync에서 의미없게 해도 돼 (더미 옵션)」.

- **원인**: mpifileutils 빌드가 `-std=gnu99` 만이라 nsync.c 에 `_GNU_SOURCE` 가 없어 `O_NOATIME`·`O_DIRECT`·`O_PATH` 가 정의되지
  않았다 — nsync 의 `--open-noatime`·`--direct` 는 아무 일도 안 했다(로컬: 원본 atime 이 2001 → 오늘로 바뀜). dsync 는 공통 복사
  코드에 `_GNU_SOURCE` 가 있어 동작했지만, 비 root 가 남의 파일을 읽으면 O_NOATIME 이 EPERM 이라 「Failed to open input file」.
- **포크**(브랜치 `nsync-fixes-d189`, 핀 461bb73): db1e33c nsync 가 `_GNU_SOURCE` 를 정의 — 소스 읽기(복사·`--contents`)를 O_NOATIME
  으로 열고, 실행 신원 소유가 아닌 파일은 EPERM 뒤 O_NOATIME 없이 다시 열어 복사(끝에 그 수 한 줄), 목적지 쓰기엔 쓰지 않음.
  `--direct` 는 받기만 한다(정렬 I/O 미구현, 안내 한 줄). O_PATH 가 실제 값이 되어 경로 걷기에 조상 읽기 권한이 필요 없어졌다.
  43ba468 dsync(공통 `mfu_flist_copy.c`)도 같은 EPERM 대체. 하네스 92/92(T35~T37 신설, 이전 바이너리에서 실패).
- **DMS**(d7ec11e): 관리자 폼이 root 를 끈 실행(다른 실행 신원 등)에도 `open_noatime` 을 체크박스 그대로 싣고(잠금·「root 실행에서만」
  안내 제거, 요청 상세의 EPERM 주의 줄 제거), `direct` 체크박스(단건·배치)에 「dsync 로 실행될 때만, nsync 면 무시」 안내. 사용자 폼은
  이 옵션을 여전히 보이지 않는다(2026-08-22 「사용자 요청은 기본 OFF」 유지). 프런트 1401 통과.
- **배포(d190)**: 포탈 빌드 d7ec11e → 릴리스 에이전트 → api·controller·잡 이미지, 오버레이 146e9f8(가드 「이미지 변경 없음」),
  라이브 번들에 새 안내 문구 있음·옛 문구 0.
- **라이브 실증(6 케이스, 일회용 데이터 정리·요청 purge)**: nsync root `open_noatime` → `Options: … open-noatime=1`(N1, 대조 N0 은 0);
  **nsync alice `open_noatime`(alice 소유 3 + root 소유 0644 2) → `--open-noatime: 2 source file(s) not owned by this run were read
  without O_NOATIME`, 5개 전부 alice 소유로 복사, Succeeded**(N2 — 커널이 남의 파일에서 O_NOATIME 을 거부했다는 증거 = 플래그가 실제로
  전달됨); nsync `direct:true` → `--direct has no effect in nsync`, md5 일치(DX, 12345 B·1 MiB+1 B); dsync root(D1)·**dsync alice 의 root 소유
  파일 섞인 `open_noatime` → Copied 5 of 5, 열기 실패 없음**(D2). 테스트베드 CephFS 는 노드에서 `cat` 해도 atime 이 바뀌지 않아(같은
  노드 ext4 는 바뀜) atime 값 비교로는 판별 불가 — atime 보존 자체는 로컬 시험(T35·T37)으로 확인.

### ✅ mpifileutils 포크 결함 수정 ae781bd → c4dbf20(포크 브랜치 nsync-fixes-d189) + 재실증 — **완료·실증**(2026-10-27, d189, dms-ssc)

사용자 요청: 「남은 문제들 중 4번 빼고 나머지 모두 먼저 해결하고 실증까지 원해 … 다 끝낸후 4번을 다시 실증하고 문제 및 해결방법 다시
정리해줘」(d188 보고의 ①~⑧ 중 ④ 목적지 루트 심링크 제외; 2번은 근본 해결 A안, 3번은 rank 배리어, 6번은 추가 옵션 없이 max errors —
기본값은 실패 기록을 메모리·디스크 각 32 MiB 로 유지하는 값). 포크 작업은 nsync.c·dsync.c 안에서 끝냈다.

- **포크**(`chahwansong/mpifileutils` 브랜치 `nsync-fixes-d189` — main 이 아니다): f53e458 dsync · c4dbf20 nsync + `nsync.md` §13.
  - nsync: 비어 있지 않은 디렉터리는 `--delete` 없이 교체하지 않음(실패 1건으로 보고·대체 안 함) · 배치 ≥2 이면 첫 배치 전 타입 교체 선처리
    (블룸 필터로 탐침, 소스 메타를 실어 조기 중단에도 소스 메타 디렉터리) · 타입 교체 REMOVE 뒤 목적지 rank 배리어 · `--batch-files 0` ·
    항목별 실패 기록(경로 이스케이프, 경로순 목록) + `--max-errors`(기본 65,000 = 32 MiB ÷ 512 B 기록, 배치 안은 rank 별 몫·실행 실패만) ·
    스캔·소스 읽기·목적지 쓰기를 루트 fd 아래 심링크 없이(`openat2`, 없으면 O_NOFOLLOW 걷기) · 목적지 FIFO 무한 대기·실패 COPY 의 기존
    사본 삭제·root 쓰기 중 setuid 창 수정 · 소스 FIFO/소켓/장치 건너뜀 · 복사 루프 선형화(작은 파일 4만 개 67.8 s → 1.6 s).
  - dsync: 지울 수 없던 타입 교체 항목과 그 하위를 복사·`--link-dest` 에서 뺌(디렉터리 0644 사고, 남은 심링크 너머 복사) · 새 목적지의
    「Failed to stat」 줄 제거.
  - 검증: 개발 컨테이너 하네스 85/85(반복 3회), 새 회귀 시험은 이전 바이너리에서 실패. 수정본을 독립 리뷰 2회(1차 9건·2차 3건 반영).
- **배포(d189)**: dms-ssc 2dceca8(핀) → ssc 포탈 빌드 `dms-mpifileutils`·`dms`·`dms-agent` d189 → 릴리스 에이전트 → api·controller·잡
  이미지(live == 동봉), 오버레이 f4b7ed2(가드 「이미지 변경 없음」).
- **라이브 실증(일회용 데이터 17 케이스, root 16 + alice 1)**:
  | 결과 | 케이스 |
  |---|---|
  | 해결(①) | 디렉터리 → 파일, `--delete` 없음: `failed replace-dir \`d\`: Directory not empty` 1건·rc 1, 목적지 전용 6항목·디렉터리 755 보존(C8) / `delete:true` 면 교체(C8d) |
  | 해결(②) | 심링크·파일 → 디렉터리 `batch_files 1`(203 배치): 선처리 `probed 1, replaced 1` 뒤 Succeeded, 200 파일, 목적지 밖 0(C4·C7) |
  | 해결(③) | 목적지 rank 2, 배치 1·203: 둘 다 Succeeded 200/200, 밖 0(C10·C10b) |
  | 해결(④⑤) | `batch_files 0` 미리보기·실행 Succeeded(C6), 실패 항목 목록(C8 위) |
  | 해결(⑦⑧) | dsync 디렉터리 → 파일 실패 뒤 디렉터리 755 유지 + 「Type change not applied」(D3), 새 목적지 「Destination does not exist yet」·`Failed to stat` 없음(D2) |
  | 새 동작 | 소스 FIFO 는 건너뜀·rc 0(F1), 목적지의 같은 이름 일반 파일은 `delete:true` 여도 남음(F1d) |
  | 회귀 없음 | 새 목적지 md5 일치(C1), `chown 0:0` setuid 제거·2775 유지(C9·D2), dsync 심링크 → 디렉터리(D1) |
  | **④ 그대로(범위 밖)** | root sync 목적지 루트 심링크 → victim 에 32개 쓰고 0:0 755(C12); **소스 루트가 심링크 + `delete:true` → 목적지 5개 전부 삭제**(C13, 미리보기 「7 files」); alice 는 DMS preflight `destination_not_writable` 로 거부(C12b) |
  ④와 그 해결 방안은 BACKLOG 와 보고(https://claude.ai/artifact/T5G9BDAcE943V3b8bCuf2d, 비공개 — 공유는 소유자). 실증 데이터 정리·
  요청 17건 purge.

### ✅ mpifileutils 고정 커밋 5958e4e → ae781bd(포크 main HEAD) + 케이스 실증 — **완료·실증**(2026-10-26, d188, dms-ssc)

사용자 요청: 「가장 최신 push 버전으로 mpifileutils 빌드 및 릴리즈하고 케이스 실증을 통해 어떤 문제가 잇는지 자세하게 설명 및
정리해줘. 너의 답변을 다른 에이전트에게 들고가서 구현 업데이트 및 이슈해결을 요청할거야.」 5958e4e 다음 네 커밋: 8cd72f3(nsync 메타데이터
최종 성분 심링크 TOCTOU) · 2a10a18(없는 목적지 루트 생성) · 3c041e0(dsync/nsync `--chown` 이 setuid/setgid 제거) · ae781bd(dscan 요약
`total_bytes`·`invalid_name_entries`).

- **배포(d188)**: dms-ssc 1e1dedb 를 ssc 포탈이 `dms-mpifileutils`·`dms`·`dms-agent` d188 로 빌드 → 릴리스 에이전트 → api·controller·잡
  이미지(전부 live == 동봉), 오버레이 e0e5a7b(가드 「이미지 변경 없음」).
- **d187 의 라이브 결함 실측(기준선)**: 새 목적지로의 nsync 가 전부 Failed(`Cannot open destination root … ENOENT`, exec=36 — DMS preflight 는
  목적지 부재를 허용하므로 정상 경우); `chown 0:0` sync 가 uid 4242 의 4755 파일을 **4755 root:root(setuid-root)** 로 복사.
- **실증(root, 일회용 데이터 21 케이스 — nsync third→secondary src 2/dst 1, secondary→third src 1/dst 2, dsync cephfs-dms→third 2 rank, dscan)**:
  | 결과 | 케이스 |
  |---|---|
  | 해결 | 새 목적지 기본·`batch_files 1`·재실행 멱등(C1·C2·C3), setuid/setgid 제거·디렉터리 2775 유지(nsync C9·dsync D2), 심링크 → 파일 교체에서 목적지 밖 파일 무손상(C5), dscan `total_bytes` 1075745949(손 계산·히스토그램 합 일치)·`invalid_name_entries` 4(S1) |
  | 정상 | dsync 심링크 → 디렉터리 `batch_files 1`(D1 — 전역 삭제 단계가 복사보다 먼저) |
  | **남은 결함** | nsync 디렉터리 → 파일 교체가 `--delete` 없이 목적지 전용 7항목을 재귀 삭제하고 계획은 「skipped-dst-only=7」(C8); 심링크·파일 → 디렉터리가 배치 ≥2 면 결정적 실패(C4·C7 `Stopping after batch 1/203`); 목적지 rank 2 면 배치 1개여도 경합 실패(C10 199/200 — 재실행 C10b 로 수렴); `--batch-files 0` 미리보기 실패(C6); 목적지 루트 심링크를 따라가 다른 사용자 디렉터리에 쓰고 그 디렉터리를 0:0 755 로(C12, DMS 봉쇄 부재와 공동); dsync 디렉터리 → 파일 실패 뒤 디렉터리 모드 644(D3) |
  남은 결함은 BACKLOG(포크 7 + DMS 4)로, 원인 코드 행·수정 제안·수용 기준·재현 픽스처는 포크 이슈 보고
  (https://claude.ai/artifact/85MidcfKYB5zqqiPFHyhwR, 비공개 — 공유는 소유자). 실증 데이터·요청 정리.

### ✅ mpifileutils 고정 커밋 1b93d54 → 5958e4e(포크 main HEAD) — **완료·실증**(2026-10-26, d187, dms-ssc)

사용자 요청: 「Mpifileutils 태그 최신걸로 업데이트해서 푸시해줘.」 포크(chahwansong/mpifileutils)에는 태그가 없어 커밋 SHA 로 고정한다
(`deploy/docker/Dockerfile.mpifileutils` `MPIFILEUTILS_REF` — 포탈 빌드는 이 값을 넘기지 않아 늘 Dockerfile 기본값). 5958e4e 는
1b93d54 의 바로 다음 한 커밋이다: nsync 가 목적지 루트 아래 심링크를 따라가지 않는다(목적지 변경을 전부 루트 dirfd + 구성요소마다
O_NOFOLLOW — 타입이 바뀐 항목의 지우기·만들기·복사가 다른 rank·배치로 갈려 남은 심링크를 타고 목적지 밖에 쓰던 경합, 포크 실측
`--batch-files 1` 에서 200 중 130). `nsync.c` 만 바뀌고 옵션·출력(DMS 파서가 읽는 Planned actions 등)은 같다 — dscan·dsync·drm
은 그대로.

- **배포(d187)**: 사용자 「포탈에서 이미지 빌드 및 배포해줘」 + 「릴리즈 및 nsync 심링크 실증까지 해줘」. ssc 포탈이 dms-ssc 98cdf61 을
  `dms-mpifileutils`·`dms`·`dms-agent` 같은 태그 d187 로 빌드(dms-w1, :5000) → 릴리스 에이전트 → api·controller·잡 이미지(전부
  live == 동봉 매니페스트). 오버레이 `testbed` dms·dms-agent·`DMS_JOB_IMAGE` = d187(dms-ssc).
- **실증(ssc, root nsync cephfs-third(dms-w1·w2) → cephfs-secondary(dms-w3), 같은 모양의 일회용 데이터)**: 소스 `d/`(파일 200) +
  `top.txt`, 목적지 `d` = 목적지 **밖** 빈 디렉터리를 가리키는 심링크(타입이 바뀐 항목 — 포크 커밋이 겨눈 경우).
  | 잡 이미지 | 옵션 | 결과 | 목적지 `d` | 목적지 **밖**에 쓰인 파일 |
  |---|---|---|---|---|
  | d183(1b93d54, 옛) | `batch_files: 1` | **Succeeded**(204) | 디렉터리, 파일 161 | **39** — 성공으로 보고되며 데이터가 엉뚱한 곳에 |
  | d187(5958e4e) | `batch_files: 1` | **Failed** `execution_failed`(rc 1) | 심링크 그대로, 아무것도 안 씀 | **0** |
  | d187(5958e4e) | 기본(`batch_files` 1,000,000) | **Succeeded**(204) | 진짜 디렉터리, 파일 200 + `top.txt` | **0** |
  새 nsync 는 남은 심링크 아래로의 생성을 O_NOFOLLOW 로 거부한다(첫 배치의 `d/` 자식 복사 2건 → `exec=2` 오류). 그런데 nsync 는
  배치에 오류가 나면 「Stopping after batch 1/203 due to errors」로 **전체를 멈춰** 작은 배치에선 타입 변경(심링크 → 디렉터리)을
  끝내지 못한다(밖에 쓰지는 않는다 — 안전하지만 수렴하지 않음, BACKLOG). 한 배치 안에서는 지우기 → 만들기 → 복사 순서가 지켜져
  DMS 기본 옵션에서는 바르게 바뀐다. 실증 데이터·요청 정리.

### ✅ 전체 작업 검색(배치 이름·경로·ID·요청자, 부분 일치·낱말 OR) + 열 폭 재조정 — **완료·실증**(2026-10-25, d186, dms-ssc)

사용자 요청: 「포탈의 전체 작업에서 지금 요청자 아이디로만 필터를 걸수 있는데 배치 이름, 대상 (경로) 등으로도 검색 및 필터링 할수
있게 해줘. 일부 단어라도 포함하거나 매치되면 그것도 보여주도록 해줘 (exact match 완화). 그리고 배치 column 이 너무 좁은데 요청ID
칸 줄이고 생성/갱신 칸을 텍스트에 맞게 조절해서 배치 칸을 조금 키워줘.」 + 「이 세션에서는 이제부터 dms-ssc branch 만 구현 업데이트
하는거야. main 및 dms-k8s 는 코드 업데이트 하지마.」 — 이 항목부터 dms-ssc 에만 있다(main 은 ec81606 에 멈춤).

- **API** `GET /api/user/requests?q=`(최대 200자): 공백으로 나눈 낱말 중 **하나라도**(「일부 단어라도」 — OR) 대소문자 무시 부분
  일치하면 보인다 — 대상(화면 대상 열과 같은 「스토리지:상대경로」 = resource_key 의 `data.<op>:` 접두·scan 지문 꼬리를 뗀 몸통),
  배치 이름(batches 하위 질의 — 배치 기록이 지워진 묶음은 이름이 없다), 관리자 전체 목록이면 요청자, 4자 이상 hex 낱말이면 요청·배치
  id **앞부분**(중간 일치는 hex 잡음). `/`로 시작하는 낱말은 그 사람이 볼 수 있는 스토리지의 managed_root 기준 「스토리지:상대경로」로
  바꾼다(셸·화면에서 복사한 전체 경로가 그대로 맞는다; 어느 뿌리에도 속하지 않으면 원래 낱말 — 배치 이름용). 낱말 상한 4
  (`MAX_SEARCH_TERMS`), LIKE 패턴은 `\ % _` 를 이스케이프한 파라미터(`db.like_contains` — data_jobs 와 공용, 동작 불변), payload
  JSON 은 보지 않는다(키·옵션이 다 맞는다). 관리자 `requester` 는 부분 일치(새 `requester_like`), **비관리자는 종전대로
  `requester_id = 본인` 정확 일치**로 강제되고 검색은 그 위에 AND(alice 가 alice2·j_kim 이 jxkim 을 보지 않는다). `?batch=` 는
  정확 일치 그대로(배치 상세 링크·배치 단위 삭제·plan 테스트), 검색이 없으면 SQL 이 종전과 바이트 같다.
- **성능**(합성 32만 행 PG16, 리뷰 반영 후): 흔한 낱말 1~4ms(commit_order 역방향 스캔이 일찍 멈춤), 드문 낱말 4개(최악) 0.35초 —
  행마다 검색 문자열을 한 번만 만든다(PG `LOWER(…) LIKE ANY(ARRAY[…])`, sqlite 는 펜스 하위 질의). DB 연결 하나·RLock 이라 그동안
  API 가 멈추므로 화면은 검색·요청자 필터 중엔 폴링 10초(아니면 3초), 입력은 300ms 디바운스(한글 조합 중엔 1초 — 「배치」를 치다
  「뱇」에서 묻지 않게, 그래도 멈추면 Enter 없이 확정; compositionend 를 빠뜨려도 조합 아닌 입력·blur 로 풀림).
- **포탈**: 검색 칸 하나(모두에게 — 관리자 「요청자·배치 이름·경로·ID 검색」, 사용자 「경로·요청 ID 검색」, 도움말 title), 관리자
  요청자 칸 유지(부분 일치·디바운스), 확정된 값이 바뀔 때만 선택·결과를 비움, 빈 결과 「‘x’에 맞는 작업이 없습니다」 + 「검색
  지우기」, 늘 있는 라이브 리전(「‘x’ 검색 결과 N건(이상)」), 칸 높이 40px 로 select 와 맞춤. **열 폭**: 요청 열 `w-px`(내용만큼)·
  관리자 요청 id `max-w-[5rem]`(6.5rem — 10자+…; 비관리자 10rem 그대로), 생성·갱신 `w-px`(글자 폭에 맞춤), 배치 6rem → **8rem**
  (머리 `calc(8.5rem+1px)` 예약 — 배치 행 유무·화면 폭과 무관), 배치 이름 줄바꿈 기준 11/10 → 14/13 단위.
- **테스트**: pytest 신규 `test_api_request_search.py`(sqlite + 임시 PG16 양쪽 — 대소문자·이스케이프·SUBSTR 가드 동등성, 격리,
  절대경로, 상한, 커서, 변조 키), vitest(디바운스·trim·IME·라이브 리전·선택/disarm·폴링 주기·폭 클래스), e2e E14(흉내 응답으로
  기하·디바운스, **실 서버**로 배치 이름 소문자 부분 일치·낱말 OR·id 앞부분·검색 지우기) + E7 배치 열 136.5–137.5px. 변이마다 빨간불
  확인. 전체: 백엔드 3522 · vitest 1402 · e2e 28 통과, `dist/index.html` 외부 URL 0.
- 리뷰(적대적 3 + 검증 2)로 고친 것: mount_path 기준 절대경로 펼침 제거(저장 경로는 managed_root 기준 — 엉뚱한 디렉터리를 잡았다),
  낱말 8개 최악 2.1초 → 행마다 1회·상한 4, 비관리자 목록에서 요청자 칸 제외(자기 id 일부로 찾으면 전부 나오던 것), 펼쳐진 절대경로의
  원래 낱말이 상한 자리를 먹던 것, IME 표식 걸림·「배치」 미확정, 라이브 리전, id 앞부분 안내, 칸 높이·안내 글 잘림.
- **실증(d186 — dms-ssc 856216e 를 dms-w1 이 빌드, api·controller 릴리스, 에이전트 d179·잡 이미지 d183 그대로)**: 실 API — `온도`
  9건(배치 「8월 데이터 온도 실증」), `cancelbtn` 1, `CANCELBTN` 1, `/cephfs/managed/dms_test` 102(→ `cephfs-dms:dms_test`),
  `604460ac` 1(id 앞부분), `온도 cancelbtn` 10(= 9 + 1, OR), 요청자 `coc` 23(cocoa.song), 없는 낱말 0. 실 Chrome — 1280 열 폭 요청
  106→82·배치 105→137·생성 139·갱신 132px, 문서·표 넘침 0; 375 문서 넘침 0·대상 128px; 검색 결과·라이브 리전 문구·「검색 지우기」
  → 50건 복귀, 콘솔 오류 0. 오버레이 `testbed` dms d186(dms-ssc).
- 참고: dms-k8s 라인(별도 세션)은 같은 요청을 다르게 구현했다(칸별 파라미터·낱말 AND — origin/dms-k8s 1b0febe). 두 라인의 검색 의미가
  다르다(이 라인은 낱말 OR) — 맞출지는 사용자 결정.

### ✅ 브랜치 분리 — main ≡ dms-ssc(ssc 라인), dms-k8s 는 별도 무 LDAP 라인 — **완료**(2026-10-22)

사용자 결정(2026-10-22): main 과 dms-ssc 는 같은 소스다 — 공용 개발은 main 에서 하고 같은 커밋을 dms-ssc 로 cherry-pick 하며,
dms-ssc 는 SSC 사이트 설치기(`deploy/overlays/ssc`·`deploy/addons/ingress-nginx`·`tests/test_ssc_render_switch.py`)만 더 갖는다.
dms-k8s 는 별도 개발 라인이다(LDAP 없음 — 「dms-k8s 브런치에서는 LDAP 을 사용 안할거야」). 그 전까지 dms-k8s 는 main 의
미러였다(같이 push). 이제 main 을 dms-k8s 로 push·merge 하지 않고, dms-k8s 의 구현·테스트·브랜치 갱신은 **그 라인 전용 Claude
세션**이 한다(사용자: 「이 세션에서는 dms-ssc만 다룰거야」) — 무엇을 골라 가져갈지도 그 라인이 정한다.
- **main ≡ dms-ssc 복구**: main 의 보안 수정 f56467d(`deploy/overlays/prod/render.sh` live 태그 해석 eval 제거 — command-injection
  지적, 2026-10-06)가 dms-ssc 에 빠져 있었다(리뷰가 찾음) — dms-ssc 로 cherry-pick. 이후 `git diff origin/main origin/dms-ssc --stat`
  은 SSC 사이트 설치기 목록(CLAUDE.md 「브랜치 모델」)만.
- **라인 전용 계약** `tests/test_testbed_overlay.py`(main·dms-ssc 만): 이 브랜치의 오버레이 ⊆ {testbed, prod, ssc}(testbed-k8s 재유입
  빨간불), testbed 의 kube-context = dms, ssc 오버레이 렌더가 LDAP URI·nslcd 엔트리포인트를 유지하고 :5001 이미지가 없음(무 LDAP
  라인에서 골라 온 커밋이 벗기면 빨간불 — 지운 `test_testbed_k8s_overlay.py` 에 있던 검사를 이 라인으로). 변이 2종 빨간불 확인.

- **공용 계약 정리(M1 — 공용 파일 커밋: main·dms-ssc 는 이 라인이 싣고, dms-k8s 는 그 라인이 골라 가져간다)**: `tests/overlay_render.py`(렌더 헬퍼 — `kubectl kustomize` 로컬 렌더·문서/
  ConfigMap/이미지 파서·`kube-context` 해석·`present_overlays`), `tests/test_overlay_render_contract.py`(그 브랜치에 **있는**
  오버레이 전부가 자리표시자 이미지 없이 렌더 — `test_testbed_k8s_overlay.py` 에서 옮김), `test_guard_images_context` 의 고정
  컨텍스트 표 `_PINS`(있는 오버레이만 대조·표에 없는 새 오버레이는 실패·테스트베드 오버레이 최소 하나), base `20-config`·
  `40-api`·`kustomization.yaml`·`guard-images.sh`·`test_release_manifest_contract` 메시지의 주석 중립화(2026-09-14 이전의
  「테스트베드는 개별 파일 apply」 서술 정정 포함). 공용 파일 목록은 CLAUDE.md 「브랜치 모델」.
- **이 라인에서 걷어낸 것**: `deploy/overlays/testbed-k8s`(k8s 클러스터 오버레이)와 `tests/test_testbed_k8s_overlay.py` →
  dms-k8s 에만 남는다. 각 브랜치는 자기 클러스터의 테스트베드 오버레이만 싣는다 — main·dms-ssc 체크아웃에는 dmsk8s 를 겨눌
  오버레이가 없고, 잘못된 방향의 bump cherry-pick 은 modify/delete 충돌로 드러난다. 오버레이는 이미지에 COPY 되지 않아
  (`Dockerfile.dms` 는 `deploy/k8s` 만) 빌드에는 영향이 없다.
- **ssc 오버레이 `testbed` → dms `d185`**: dms-ssc 2003f81 과 같은 변경(ssc 클러스터가 이날부터 돌리는 태그)을 main 에도 —
  dms-ssc 로 cherry-pick 할 때 그 hunk 는 no-op 이다. 이후 bump 는 main 에서 커밋해 dms-ssc 로 cherry-pick 한다. 머리말을 새
  모델로(이 오버레이 = ssc 클러스터, k8s 클러스터 오버레이는 이 브랜치에 없음).
- 문서: CLAUDE.md 새 절 「브랜치 모델」(main ≡ dms-ssc push 흐름, main 에서 `HEAD:dms-k8s` push 금지·선택 cherry-pick, 공용
  파일 목록·동등성 `git diff` 점검, 브랜치별 파일 = prod 설치기·`install.sh`·`verify.sh`·`preflight-cluster.sh`·테스트베드
  오버레이·문서) + 「base 매니페스트는 사이트 중립」 의 테스트베드 문장(이 브랜치 = ssc 클러스터 하나, dmsk8s 에 적용 금지).
  deploy/README: 맨 위 표를 ssc 한 칸 + dmsk8s 클러스터 안내로, §0·§2·§3·§3b·§4/5·§6·§7 의 k8s 명령·문장 제거, §8 빌드 소스
  표 ssc 행만(호스트의 main 체크아웃은 어느 클러스터의 빌드 소스도 아니다), §9-4 bump 규칙, §10 CA 참조, §13 은 번호만 남기고
  dms-k8s 판 안내 4줄, 「Unresolved values」 의 k8s 비밀번호 줄. ARCHITECTURE: 오버레이 목록(testbed|prod, +ssc 는 dms-ssc),
  가드 불변식에 「각 브랜치는 자기 클러스터 오버레이만 — 브랜치 ↔ 클러스터 짝이 구조적」, testbed-k8s LDAP 삭제 불변식은
  dms-k8s 로(base 공용이라 LDAP 키·env 를 더하는 커밋은 그쪽 오버레이에도 삭제가 필요하다는 한 줄만). BACKLOG: k8s 후속 절 →
  안내(prod 설치기 LDAP 필수 항목은 이 라인에선 해당 없음 — 무 LDAP 설치기는 dms-k8s 라인 소관, 「LDAP 끔」 스위치·점검
  스크립트 `--context`·`kN` 태그 제안은 그 라인 BACKLOG, nslcd 제거는 공용 `deploy/docker` 라 사용자 결정 필요), 「포탈 빌드는
  origin 에 push 된 커밋만(`--depth 1 --branch`)」 낡은 서술 정정(슬라이스 33~ 빌드 노드 체크아웃).
- 테스트: 이 브랜치에서 `test_overlay_render_contract`(testbed·prod 렌더, kubectl 실렌더)·`test_guard_images_context`·
  `test_release_manifest_contract`·`test_prod_render_switch` 54 통과. 변이 확인 — testbed `kube-context` 를 dmsk8s 로 →
  `_PINS` 대조 빨간불, testbed `images.name` 오타 → 자리표시자 렌더 계약·images.name 매핑 계약 빨간불, 표에 없는 오버레이
  디렉터리 추가 → `_PINS`·렌더 계약 빨간불(원복 후 초록). `kubectl kustomize deploy/overlays/testbed` = dms d185·agent
  d179·잡 이미지 d183.

### ✅ nsync 미리보기·실행 파드가 반대편 스토리지를 마운트하던 문제 — **완료·실증**(2026-10-22, k1 · ssc d185)

k8s 테스트베드 실증 중 발견: nsync 미리보기 vcjob 의 destination-worker(k8s-w2)가 `hostPath type check failed: /cephfs-third
is not a directory` 로 ContainerCreating 에 묶였다(사용자 취소로 정리). `_build_nsync_job` 이 런처·source-worker·
destination-worker **모두에** 소스와 목적지 스토리지를 hostPath(type Directory)로 붙였다 — nsync 는 정의상 두 스토리지를 함께
마운트한 노드가 없을 때 고르는 도구라 반대편 경로는 그 노드에 없다. preflight 는 같은 이유로 이미 역할별 마운트였다(코드 안의
불일치). 옛 ssc 테스트베드는 반대편 노드에 남은 **빈 마운트포인트 디렉터리**(dms-w1·w2 의 8월자 빈 `/cephfs-secondary` 등)가
이걸 가렸다 — 테스트베드 분리로 dms-w3 의 `/cephfs-third` 가 사라져 ssc 도 같은 상태가 됐다(d185 로 복구, 아래).

- `execution_volcano._volumes(role=…)` 하나가 정한다: nsync vcjob 은 런처 = 아티팩트 base 만(`role="launcher"`), source-worker =
  소스 스토리지, destination-worker = 목적지 스토리지(+ 각 아티팩트 base). `build_volcano_job(role_volumes=…)` — nsync 에 없으면
  ValueError(→ submit_failed, 예전 모양으로 조용히 돌아가지 않는다). primary(dsync·scan·rm)는 그대로.
- 근거: 러너가 nsync 에 `--role-mode map` 을 싣는다 — 고정 커밋 nsync.c 를 읽어 map 모드에선 rank 가 자기 역할 경로만 만진다는
  것을 확인(auto 모드는 역할 판정에서 모든 rank 가 양쪽을 `access()`). 런처는 nsync 에서 데이터 경로를 만지지 않는다(런처의
  데이터 접근은 drm 봉쇄 재확인뿐 — primary). ARCHITECTURE 불변식에 기록.
- 테스트: task 별 hostPath·volumeMounts 집합(미리보기·실행), dsync 는 모든 task 양쪽, `role_volumes` 누락 4형태 fail-closed.
  런처가 양쪽을 마운트한다고 고정하던 `test_volumes_sync_two_storages` 교체. 백엔드 3498 통과.
- 실증(k1, dmsk8s): 실행 vcjob 의 task 별 hostPath = launcher `/cephfs/dms/artifacts` · source-worker `/cephfs-third` + base ·
  destination-worker `/cephfs-secondary` + base. nsync(root, cephfs-third → cephfs-secondary) 미리보기 files 6·bytes 38 → 확인 →
  Succeeded 6·38, 목적지 트리·md5 원본과 동일.
- 실증(ssc d185 — dms-ssc 체크아웃을 dms-w1 이 빌드, api·controller 만 릴리스, 에이전트 d179·잡 이미지 d183 그대로): nsync(root,
  cephfs-third(dms-w1·w2) → cephfs-secondary(dms-w3)) 미리보기 vcjob task 별 hostPath 가 k1 과 같은 모양 → 미리보기 files 6·
  bytes 41 → Succeeded 6·41, 목적지 트리·md5 동일. **주의**: 릴리스가 Applied 를 보고한 직후 낸 첫 시도는 아직 종료 중이던 옛
  d184 컨트롤러가 집어 옛 모양(전 task 양쪽)으로 vcjob 을 만들어 FailedMount — 취소 후 재시도에서 통과(롤링 업데이트 동안
  두 컨트롤러가 겹친다; 롤아웃 뒤 ~30초 두고 실증한다).

### ✅ 테스트베드 분리 — k8s 테스트베드(LDAP 없음) 배포 자산·가드 컨텍스트 대조 — **완료·실증**(2026-10-21~22, k0 → k1)

사용자 요청: 「dms-k8s 브런치에 대한 테스트베드가 추가로 필요해. 지금 w4,w5 워커노드를 없애고, dms-k8s 용 VM 테스트베드를 추가로
구성하고 싶어 … 레지스트리 VM 은 dms-ssc 와 공유해도 될거같아. 테스트베드 다시 리부팅됬을때 재구축 가능해지도록 스크립트 및 파일들,
문서들 전부 업데이트해줘.」 + 「참고로, dms-k8s 브런치에서는 LDAP 을 사용 안할거야. 이점은 확실히해둬.」 VM·CephFS·레지스트리·DB·
호스트 네트워크는 testbed 저장소 몫이고, 이 저장소는 DMS 층만 바꿨다(이미지 입력 src·frontend·deploy/k8s·deploy/docker 무변경 —
재빌드 불필요).

- **신규 오버레이 `deploy/overlays/testbed-k8s`**(k8s-cp1 + k8s-w1·w2, 컨텍스트 `dmsk8s`): 이미지 `pkg-01:5001/dms`·`dms-agent`
  `k0`, 잡 이미지 `pkg-01:5001/dms-mpifileutils:k0`, `DMS_BUILD_REGISTRY=pkg-01:5001`(빌더 `buildah:stable` 만 :5000 공용),
  공인 풀 `10.20.20.101/32`, ingress tls `dms-k8s.local`, 특권 목록 root,admin,mason·허용 true·보조 그룹 false 명시. **LDAP 없음**:
  ConfigMap 의 LDAP 키 7개 null 삭제(빈 값·"false" 가 아니라 삭제 — base 값은 같은 망의 ssc 용 slapd 를 가리킨다), 에이전트
  `command: ["dms"] args: ["agent"]`(nslcd 엔트리포인트 우회) + LDAP env 6개 `$patch: delete`, 시크릿 4키. 결과 = root 잡만
  동작, 비 root 는 `ldap_not_configured` fail-closed. api/controller Deployment 는 패치하지 않는다(securityContext 계약).
  태그 관례 `kN`(k0 = :5000 의 d184·d179·d183 시드 복사), bump 는 main(→ dms-k8s)에서만 — ssc 오버레이 `testbed` 는
  dms-ssc 쪽 소관(빌드 소스 전환 뒤).
- **가드 컨텍스트 대조**(`deploy/overlays/guard-images.sh`): 두 클러스터가 같은 ns(dms)라 엉뚱한 클러스터 apply 가 새 사고
  유형이다. `--context <ctx>`(또는 `KUBE_CONTEXT`) 지원 + 오버레이의 `kube-context` 파일(testbed = dms, testbed-k8s = dmsk8s)과
  겨눈 컨텍스트(없으면 현재 컨텍스트)가 다르면 **exit 4**. kubeconfig 에 없는 컨텍스트는 exit 2(라이브 조회 실패가 "첫 설치"로
  보여 통과하던 틈). 라이브 조회는 그 컨텍스트로 고정하고, 통과 메시지가 `kubectl --context <ctx> apply -k <dir>` 을 찍는다.
  `kube-context` 가 없는 오버레이(prod·ssc 사이트, install.sh)는 종전 그대로 — 단 셸에 남은 `KUBE_CONTEXT` 가 현재 컨텍스트와
  다르면 exit 4(install.sh 는 현재 컨텍스트로 apply 하므로 가드가 다른 클러스터의 라이브를 보고 통과시키면 안 된다; 명시
  `--context` 는 존중).
- **`deploy/testbed/dms-shared-fs.yml`**: 대상 그룹을 `-e dms_cluster=<접두>`(기본 dms)로 — `dmsk8s` 면 k8s-w1 이 `/k8s` 하위
  트리(=/cephfs) 안에 같은 레이아웃을 만든다. LDAP 없는 클러스터에는 LDAP uid/gid 소유 픽스처를 만들지 않고 root 소유분만
  `/cephfs/managed/e2e` 에(`dms_fs_ldap_fixtures`, 기본은 dms 일 때만 켬). `--list-hosts`·로컬 변수 평가로 두 클러스터 확인.
- **`deploy/docker/registry-setup.sh`**: `registry` 단계는 라이브와 다른 레지스트리(podman·이름 볼륨·삭제 꺼짐)를 만들던 것을
  거부(exit 2)하고 testbed 저장소의 `registry_server` 롤(`make registry`, docker registry:2·삭제 켬, :5000/:5001)로 안내.
  `nodes` 단계(CRI-O 신뢰)는 **컨텍스트 필수**(`--context dms|dmsk8s`, 기본 컨텍스트 하드코딩 제거) + 컨텍스트별 레지스트리
  목록(dmsk8s = 5000+5001) + `SSH_OPTS`.
- 문서: deploy/README(맨 위 「테스트베드는 둘이다」 표, §0 레지스트리, §2 플레이북 두 클러스터, §3·§3b·§4/5 `--context`·
  k8s 시크릿 4키, §8 클러스터별 build_source_path, §9-4 오버레이별 bump 브랜치, §10 CA·릴레이 영속 위치, **신규 §13 k8s 테스트베드
  런북**(LDAP 없음이 뜻하는 것·배포 게이트 `grep -ci ldap == 0`)), ARCHITECTURE(오버레이 목록·가드 exit 4·testbed-k8s LDAP 삭제
  불변식), CLAUDE.md(태그 bump 규칙: 오버레이 ↔ 클러스터 ↔ 브랜치, `--context` 상시), BACKLOG(overlays/prod 의 LDAP 필수 vs 무
  LDAP dms-k8s — 사용자 결정 대기, "LDAP 끔" 명시 스위치, 태그 제안 kN 미인식, 점검 스크립트 컨텍스트, 레지스트리 경로 접두 미지원).
- 테스트: 신규 `tests/test_testbed_k8s_overlay.py`(정적: base 의 LDAP 키·에이전트 LDAP env 가 전부 삭제되는지 — base 에 키가 생기면
  빨간불; 렌더(`kubectl kustomize`, kubeconfig 무관): 'ldap' 0건·에이전트 `dms agent`·시크릿 참조 SHARED_TOKEN 뿐·이미지 전부
  :5001·빌드 레지스트리·VIP·호스트·ssc 오버레이는 LDAP 유지·모든 오버레이가 자리표시자 없이 렌더) — LDAP null 한 줄·명령
  오버라이드를 지우는 변이에 빨간불 확인. 신규 `tests/test_guard_images_context.py`(가짜 kubectl 로 실 스크립트: 교차 apply
  exit 4·현재 컨텍스트 대조·KUBE_CONTEXT·인자 우선·빈 kube-context exit 2·없는 컨텍스트 exit 2·이미지 변경 exit 3 유지·고정 없는
  오버레이 종전 동작·저장소 고정값) — 대조를 끄거나 `--context` 고정을 빼는 변이에 빨간불 확인.
- **라이브 적용(2026-10-21~22)**: testbed 저장소 순서(그 저장소 ARCHITECTURE §19.2)대로 — w4·w5 드레인·삭제, k8s-cp1·k8s-w1·
  k8s-w2 신설, pkg-01 공유(:5001 레지스트리·`dmsdb_k8s`·CephFS `/k8s`), 두 클러스터 `READ_ONLY=1 make validate-<c>` PASS=105.
  DMS(dmsk8s): k0 시드 → `dms-shared-fs.yml -e dms_cluster=dmsk8s` → 시크릿 4키 → 가드(`--context dms` 는 exit 4, `dmsk8s`
  통과) → apply → 무 LDAP 게이트(ConfigMap·api/controller env 의 ldap 0, 에이전트 `dms agent`, nslcd 없음) → 관리자·시드
  (스토리지·정책·sync 쌍 9, 빌드 노드 k8s-w1·소스 main 체크아웃). ssc 의 빌드 소스는 `/home/mason/dms-dev/dms-ssc` 로 전환.
- **실증(dmsk8s)**: root scan(dscan 5파일 16 MiB)·dsync(미리보기 5 → 16 MiB)·rm(미리보기 walk 5 → 5) Succeeded, 비 root scan →
  `ldap_not_configured` 거부(의도). nsync 는 FailedMount 로 멈춰 DMS 결함을 찾았다(아래 항목) — 고친 **k1**(첫 포탈 빌드:
  k8s-w1 이 main 체크아웃 928b3c9 를 빌드해 :5001 에 dms·dms-agent·dms-mpifileutils push, 릴리스 에이전트 → api·controller·잡
  이미지, live == 동봉 매니페스트로 드리프트 배지 없음)에서 nsync 미리보기 6 → Succeeded 6항목·38 B, 목적지 md5 원본과 동일.
  오버레이 `testbed-k8s` newTag·`DMS_JOB_IMAGE` = k1 로 bump 후 가드 통과·재적용(재롤아웃 없음). 실증 데이터·요청 정리.
- **재부팅 리허설**: hostnet 유닛 stop/start(포탈 불통 → 복구), k8s-w1(2회)·k8s-w2 재부팅 — 첫 재부팅에서 CephFS 가 **두 겹**
  마운트되는 testbed 부팅 가드 경합을 찾아 고쳤다(testbed 저장소; `post-boot-check` 가 겹 수도 본다). 이후 한 겹·~40s Ready,
  `make post-boot-check` PASS=72. **호스트 콜드부팅은 미실증**(세션에서 호스트 재부팅 불가 — BACKLOG).
- **2026-10-22 testbed 보안·리뷰 반영(문서만)**: testbed 저장소가 빌드 소스 export 를 체크아웃별·워커 IP 한정으로 좁히고(부모
  `/home/mason/dms-dev` 에 testbed 의 SSH 키·CA 키·secrets 가 있었다), `client.dmsk8s` 를 OSD `namespace=k8s` 로도 가두고,
  PostgreSQL pg_hba 를 DB 별로(LDAP 로그인이 `dmsdb_k8s` 에 못 닿게) 바꾼 것에 맞춰 deploy/README §1-빌드 소스·§10·§13-1 갱신.
  k8s 포탈의 평문 릴레이 :8081 삭제(force-ssl-redirect 가 포트 없는 :443 = ssc 포탈로 보냈다). 표·「Unresolved values」의
  비밀번호 위치 정정: `dmsapp`·`search_dms` 비밀번호는 testbed `group_vars/all.yml` 인라인 데모값이고 `secrets.yml` 엔
  `postgresql_app_password_k8s` 만 있다(2026-08-30 「CHANGEME 마커」 서술은 사실이 아니었다). 테스트베드 CA 영구 사본 위치 명기.

### ✅ 배치 rm 자동 확인(옵션, 기본 꺼짐) + drm 심링크 실증 — **완료·실증**(2026-10-21, d184)

사용자 요청: 「Rm 배치작업에서 sync와 마찬가지로 사용자 확인 버튼 없이 바로 rm 작업 수행하도록 (자동 확인) 하는 옵션 추가해줘.」 —
같은 날 d183 의 결정 D1(「rm 배치는 자동 확인 없음 — 늘 사람이 「배치 확인」」)을 사용자가 뒤집었다. 단건 sync·rm 은 그대로
사람이 컨펌한다(이 경로 밖).

- **술어 하나**: `domain.auto_confirmable`(명시 집합 sync·rm) — 켜는 라우트(생성·실행 설정 PATCH)·orchestrator PreviewReady
  분기·`auto_confirm_hold` 세 곳이 같이 쓴다(예전엔 셋이 각자 `== SYNC`). scan(확인 단계 없음)은 여전히 422
  `auto_confirm_sync_only` — 이름은 옛 탭·스크립트 계약이라 그대로 두고 문구만 「sync·rm 배치에만」으로 고쳤다(양쪽). DB 변조
  미지 연산은 자동 확인하지 않는다(`confirm_gated` 와 방향이 반대인 fail-closed).
- **켤 때 「되돌릴 수 없음」 동의**: rm 은 생성 `auto_confirm: true` 와 실행 설정의 꺼짐 → 켜짐에 본문 `acknowledge_irreversible:
  true`(StrictBool)가 있어야 한다 — 없으면 새 사유 422 `batch_rm_auto_confirm_ack_required`(reasonCodes.json·api.ts 양쪽). 사람의 rm
  `:confirm` 이 매번 받던 동의(`batch_rm_confirm_ack_required`)를 켜는 순간 한 번 받는 것이다. 이미 켜진 배치에 true 를 다시 실은
  저장은 아무것도 켜지 않아 묻지 않고, 끄기·sync 는 보지 않는다.
- **감사**: 생성에서 켠 자동 확인도 감사 행 `batch/auto_confirm_on`(after = 켠 사람·연산, rm 은 `acknowledged_irreversible: true`)
  — 예전엔 끄기(`auto_confirm_off`)·종단 배치에서 켜기(`execution_settings`)만 남고 생성에서 켠 것은 배치 행 말고 기록이 없었다
  (sync 도 이제 남는다). 실행 설정 경로는 `execution_settings` after 에 같은 키. 새 DB 열은 없다 — 켠 사람 칸을 쓸 수 있는 손은
  동의 칸도 쓰므로 동의 열은 방어가 아니라 기록일 뿐이고, 방어는 확인 직전 자격 재확인이다. 그래서 자동 확인의 `batch/confirm`
  행(actor `system:auto-confirm`, `files_total`·`files_unknown` 은 사람 확인과 같은 `preview_files`)에는 동의를 쓰지 않는다 —
  루프는 동의를 본 적이 없다(`auto_confirm_by` 가 켤 때의 행을 가리킨다).
- **실행 경로는 그대로**: 같은 `BatchesRepository.confirm`(회차·Queued CAS + 도장 + 감사 + `expected_auto_confirm_by`), 도장 찍힌
  미리보기만 실행, 만료된 미리보기는 실행하지 않음, 항목 추가·재실행은 Previewing 으로 돌아가 켜져 있고 보류가 없을 때만 다시 자동
  확인, `target_path_redirected` 봉쇄(preflight·exec_preflight·러너)도 그대로. `auto_confirm_hold` 의 옵션 재검증을
  `validate_options` → `validate_batch_options`(사람 확인의 `_reject_stale_options` 와 같은 함수 — rm 은 recursive 동의까지; sync 는
  같은 결과).
- **포탈**: 켜는 체크·「자동 실행 끄기」·자동 안내문이 같은 명시 집합(`useBatches.autoConfirmable`). 생성 화면 rm 에 「미리보기 후
  자동 실행」(기본 꺼짐) — 켜면 빨간 「자동 삭제 경고」(「미리보기가 끝나면 사람 확인 없이 root 권한으로 삭제됩니다 — 되돌릴 수
  없습니다」) + **필수** 동의 체크(체크 전 생성 잠금·힌트, 체크했을 때만 `acknowledge_irreversible` 을 싣는다; 자동 실행 체크나
  연산을 바꾸면 풀리고, 다른 연산에서 rm 으로 들어오면 자동 실행도 꺼진 채 시작), 연산 안내·「삭제 범위」·요약 「실행 확인 = 자동 —
  미리보기가 끝나면 확인 없이 삭제」(빨강)·제출 위 경고가 켜진 동안 「확인 없이 삭제」로 바뀐다. 실행 설정 변경 다이얼로그 rm 도
  같은 체크 + 꺼짐 → 켜짐일 때만 경고·필수 동의. 배치 상세: 헤더 빨간 「자동 실행 — 미리보기가 끝나면 확인 없이 삭제 (켠 사람)」,
  「자동 실행 끄기」, Previewing·PreviewReady·보류·끝난 배치·항목 추가 안내의 rm 문구, 실행 설정 행. 목록의 「자동」은 rm 이면 빨강.
  sync 화면은 그대로다.
- 문서: CLAUDE.md(「rm 배치에 자동 확인을 넣지 마라」 → 2026-10-21 사용자 결정), ARCHITECTURE 「배치 재검토·확인 게이트」.
- **e2e E13**(`12-batch-rm-auto-confirm.spec.ts`): 생성 화면에서 rm + 자동 실행 → 경고·동의 체크 전엔 생성 잠김 → 체크 → 「배치
  확인」을 누르지 않고 실 오케스트레이터가 미리보기 → 확인 대기 → 자동 확인 → 가짜 drm 실행으로 **하네스 스토리지의 그 경로가 실제로
  지워지고**(walk 5·2) 목록 밖 형제는 남는다, 375 헤더 넘침 0. 동의 없는 API 켜기는 422 `batch_rm_auto_confirm_ack_required`, 끈 rm
  배치는 확인 대기에서 멈추고(3초 더, 파일 그대로) 취소로 정리. E12 는 「자동 실행 칸 없음」 → 「기본 꺼짐」, 03-layout 에 rm 자동
  실행 켠 생성 화면 1280·375.
- 테스트: 백엔드 전체 3456(skip 7) — 그중 `-k "batch or auto_confirm or reason"` 572 · 마이그레이션·계약 117, vitest 1392 · tsc, e2e 26 통과.
  `auto_confirmable` 에서 rm 을 빼면 rm 자동 확인 테스트 9건이 빨간불(변이 확인). 실 Playwright 캡처(1280·375): 생성 화면 경고·
  동의, 실행 설정 다이얼로그, 진행 중·끝난 상세 헤더 — 가로 넘침 0.

- **리뷰 반영**(같은 날): 자동 확인의 같은 UPDATE 동의 절이 계정 화면 부여(root_granted)를 다시 보지 않아, 직전 판정 뒤
  회수된 부여가 그 틱의 확인을 막지 못했다(sync 도 같았던 틈) — env 목록이거나 지금 부여가 서 있어야 한다. 「CSV로 전체 교체」
  rm 안내가 자동 실행 배치에서도 「배치 확인을 거쳐」라고 약속하던 것, 동의 체크박스 aria-label 이 보이는 문장을 덮어쓰던 것.
- **롤링 배포 주의**: d184 이전에 열어 둔 포탈 탭은 rm 배치를 늘 「자동 실행 없음」으로 그리고 「자동 실행 끄기」도 없다(옛
  화면은 sync 만 안다) — 배포 뒤 열린 포탈 탭을 새로고침한 다음 rm 자동 실행을 쓴다. 옛 탭에서 켜는 것은 불가능하다(서버가
  동의를 요구한다).
- **drm 심링크 실증**(사용자 요청 「drm이 symlink를 따라가서 원본 파일까지 삭제하는지 실증 체크해봐」, d183 잡 이미지의 실 drm,
  root 단건 rm, /cephfs-third 일회용 트리): 대상 디렉터리 안에 바깥 원본을 가리키는 상대·절대·하위 디렉터리 안·끊어진 링크
  → 미리보기 9·삭제 9(대상과 그 안 항목, 링크는 링크만), 원본 파일·디렉터리 전부 남음. 대상 자체가 디렉터리 링크·파일 링크
  → 1·1, 링크만 지워지고 원본 남음. 즉 **drm 은 걷는 동안 링크를 따라가지 않는다** — 따라가는 것은 경로 해석의 **중간** 성분
  (커널)뿐이고, 그 경우는 d183 의 봉쇄가 `target_path_redirected` 로 막는다(ARCHITECTURE rm 봉쇄 불변식에 기록).
- **실증(d184, 테스트베드)**: 동의 없이 rm 자동 실행 켜기 → 422 `batch_rm_auto_confirm_ack_required`. 자동 실행 끈 rm 배치 →
  PreviewReady 에서 60초 더 멈춤(디스크 17항목 그대로) → 취소. 동의하고 켠 rm 배치 → **「배치 확인」 없이** Previewing →
  PreviewReady → Running → Completed, a·b 만 지워지고 keep·keep2·x 남음. 감사: `batch/auto_confirm_on`(mason,
  acknowledged_irreversible) → `batch/confirm`(system:auto-confirm, files_total 9). 실 Chrome: 생성 화면 경고·필수 동의(체크 전
  생성 잠김), 상세 「자동 실행 — 미리보기가 끝나면 확인 없이 삭제 (켠 사람 mason)」, 1280·375 넘침 0, 콘솔 오류 0. 백엔드 3460,
  vitest 1393, e2e 26 통과. 배포: api·controller d184(잡 이미지 d183·에이전트 d179 그대로). 실증 데이터 정리.

### ✅ 배치 rm + 사용량 분석 파일 크기 분포·스토리지 합계 — **완료·실증**(2026-10-21, d183)

사용자 요청: 「1. 배치작업에 rm도 할수있도록 추가해줘.」 근거: 슬라이스 26 §7 「대량 삭제는 항목별 미리보기·확인 흐름 설계가
선행」 — 2026-10-07 배치 확인 게이트(회차·도장·항목별 미리보기 요약)로 충족됐다. 조사·결정: u1021-1(백엔드)·u1021-2(포탈)·
design-1021 ①.

- **서버**: `domain.validate_batch` 가 rm 을 받는다(`BATCH_OPERATIONS`). 확인 게이트 연산을 술어 하나로 —
  `domain.confirm_gated`(scan 밖 전부, 미지 연산도 게이트 쪽): 생성 상태·Queued 재생성 뒤 복귀·`:rescan`·**orchestrator
  Running 분기**. 이전 Running 분기는 `== SYNC` 라, rm 을 허용만 하면 확인 도장이 찍힌 자식이 scan 가지로 떨어져 **영영
  ConfirmPending**(만료까지 정체)이었고 Running 중 Queued 는 사람 확인 없이 미리보기됐다(조사 탐침으로 재현).
- **자동 확인 없음**(D1): 되돌릴 수 없는 root 삭제라 늘 사람이 「배치 확인」 — 생성·실행 설정 422 `auto_confirm_sync_only`
  (문구를 rm 문맥으로), PreviewReady 분기의 `== SYNC`, `auto_confirm_hold` 세 겹이 DB 변조 행까지 막는다(테스트로 고정).
  → 같은 날 사용자 결정으로 뒤집혔다(위 「배치 rm 자동 확인」 — 켤 때 「되돌릴 수 없음」 동의를 붙여 옵션으로).
  실행 신원은 배치 정책 그대로(자격 있으면 root, D2).
- **한 배치 안 겹침 422 `batch_rm_targets_overlap`**(D3, 새 사유 코드 — reasonCodes.json·api.ts 양쪽): 같은 경로 두 번·조상과
  자손(정규화 경로의 **성분** 단위 — a 와 ab·「a b」는 무관). `validate_batch` 한 곳이라 생성·항목 추가·수정·교체 모두, 판정
  집합은 종단 항목 포함 전체. 자식 충돌 판정은 resource_key 가 정확히 같을 때만이라 a 와 a/b 가 둘 다 돌아 확인 창 합계가
  부풀고 a/b 는 실패 항목이 됐다. 다른 요청과의 겹침은 BACKLOG.
- `domain.validate_batch_options`(validate_options + rm recursive 동의) — 실행 설정 PATCH·`_reject_stale_options`(확인·재실행
  전)도 recursive 를 뺀 rm 옵션을 422 `rm_recursive_required` 로 바로 거부(예전엔 저장되고 재실행에서 항목마다 Rejected).
- 확인 감사 행 `batch/confirm` after 에 `files_total`(ConfirmPending 미리보기 files 합 — 아는 값만)·`files_unknown`(null≠0,
  bool·음수는 모름) — 「누가 몇 개 삭제를 확인했나」. sync 에도 같이 남는다.
- **포탈**: 연산을 두 축으로 가른다 — 항목 모양(sync = 쌍, 그 밖 = 대상 하나)과 확인 흐름(`needsBatchConfirm` = sync·rm 명시
  집합). 생성 화면 rm: 1열 「삭제할 경로」, 재귀 삭제(필수) 동의 체크·stat/lite 상호 배타·quiet(SubmitJob 과 같은 문구), 「삭제
  범위」 빨간 안내, 행 즉답(관리 디렉토리 자신·「..」·「/」, 그리고 겹침 — `lib/rmTargets.ts` 가 서버와 같은 규칙으로 「2행: 1행의
  경로(x) 아래입니다」처럼 행끼리 말한다), rm 정책 실값 캡션, 자동 실행 칸 없음, 요약 「실행 확인 = 직접 …(rm 은 자동 실행
  없음)」·제출 버튼 위 경고. 「배치 확인」 대화상자 rm 갈래: 삭제 문장·삭제 경고, 「삭제 대상 N개(대상 경로 포함)」·「대상 경로
  없음」(미리보기 0), **항목별 삭제 대상 전부**(수 + 실제 경로, 목록만 스크롤, 0 = 「대상 경로를 찾지 못함」 빨강), 「되돌릴 수
  없음」 체크 뒤에만 「삭제 실행 확인」(열 때마다 풀림), 소유권 줄은 sync 만, 넓은 창(lg — md 폭에선 1280×900 에서 버튼이 창
  아래로 밀렸다). 헤더 안내·실행 설정 행·항목 추가(재확인 안내 + 겹침 즉답)·CSV 교체(교체만으론 안 지워진다 + 겹침 즉답)·
  펼침(「삭제한 항목」+「삭제 대상(미리보기)」)·실행 설정 변경 다이얼로그 rm 키 집합(빠지면 recursive 를 「옛 옵션」으로 빼고
  scan 옵션을 보냈다 — 계약 테스트를 rm 까지 넓혔다).
- **e2e E12**(`11-batch-rm.spec.ts`): 생성 화면 → 겹침 즉답 → 실 오케스트레이터가 확인 대기에서 멈추고(3초 더 지나도, 파일
  그대로) → 대화상자가 실 조인으로 항목별 삭제 대상(5·2·0)을 그리고 → 체크 뒤 「삭제 실행 확인」 → **하네스 스토리지의 그
  경로가 실제로 지워지고** 목록 밖 형제는 남는다. 이를 위해 e2e 컨트롤러 진입점을 `fixtures/e2e_controller.py` 로 바꿨다 —
  같은 `cli.main` 배선에 drm 잡만 가짜 drm(fixtures/bin/drm, 하네스 tmp 스토리지 아래만, 진입점·스크립트 두 겹 봉쇄)으로 실제로
  돌리고 출력은 러너 파서로 읽는 어댑터(argv 는 실 빌더). 다른 연산은 종전 stub 그대로. 03-layout 에 rm 생성 화면 1280·375.
- 테스트: 백엔드 배치 8파일 244 · `-k "batch or reason or option"` 598, vitest 1351, e2e 24 통과(Running 분기를 `== SYNC` 로
  되돌리면 rm 테스트 3건이 빨간불 — 변이 확인).
- **리뷰 반영**(같은 날):
  - **rm 대상 봉쇄**(중간): root 배치 rm 은 `test -w "$(dirname 대상)"` 가 늘 참이라, 사용자가 상위 디렉터리를 심링크
    (`users/alice/data -> ../bob`)로 바꿔 두면 확인 창의 「실제 경로」와 다른 트리를 drm 이 지웠다(스토리지 mount_path 전체가
    마운트된다 — 스크래치 재현). rm preflight·exec_preflight 에 「realpath(상위) == realpath(managed_root) + 글자 그대로의 상대
    상위 경로」(managed_root 는 positional `$2`, 마지막 성분 링크는 허용) — 아니면 새 사유 `target_path_redirected`(양쪽 등록).
    stepper 가 target 을 조합한 같은 managed_root 를 `spec.paths` 에 싣는다(없으면 빌더 거부). 러너도 drm 직전에 같은 규칙으로
    다시 본다(env `DMS_JR_RM_ROOT`, `DMS_EXEC_REASON=target_path_redirected`) — **잡 이미지(dms-mpifileutils)가 바뀐다**. 남은 창은
    BACKLOG §4. 실 dash 로 셸·러너 두 판정을 같은 트리에 대조(`tests/test_rm_containment_sh.py`).
  - **rm 확인의 「되돌릴 수 없음」을 서버도 본다**(중간): 롤링 배포 중 옛 포탈 탭은 rm 배치에도 sync 문구(「복사 대상」)의
    확인 창을 그려 {preview_round} 한 번으로 root drm 을 시작했다. `ConfirmBatchBody.acknowledge_irreversible`(StrictBool) —
    rm 은 명시 true 가 없으면 422 `batch_rm_confirm_ack_required`(양쪽 등록), 포탈은 체크했을 때만 싣는다, sync 는 그대로.
  - **겹침·동질성 판정을 쓰기 트랜잭션 안으로**(낮음): 추가·수정·교체가 트랜잭션 밖 스냅샷으로 판정해 두 탭이 a 와 a/b 를
    같이 넣을 수 있었다 — 저장소가 항목 행 → 배치 행 잠금 뒤 읽은 목록으로 콜백 판정(PG·sqlite), 끼어들기를 결정적으로 재현한
    테스트.
  - **자동 확인 감사 행에도 `files_total`·`files_unknown`**(낮음): 사람·자동 확인이 같은 `batch_orchestrator.preview_files`.

사용자 요청 2·3: 「사용량 분석 화면에 최근 스캔 기준 파일의 사이즈별 정보도 보여지게끔 추가해줘.」 「사용량 분석에 스토리지별
사용량 및 정보들의 총합을 볼수있도록 구현해줘.」 조사·결정: u1021-3(데이터·합계)·u1021-4(UI)·design-1021 ②③.

- **파일 크기 분포(최신 scan)**: 데이터는 이미 목록 latest·이력 포인트에 실려 있었다(dscan `file_size_histogram`, 10구간 —
  **개수만**, 구간별 용량은 리포트에 없다). 공용 가로 막대 목록 `components/ui/SizeDistribution`(줄 = 구간: 「4 KiB 이하」…「4 TiB
  초과」 · 막대(최다 구간 대비) · N개 · 비중, 단색 — 크기는 온도 축이 아니다; 라벨 규칙 `lib/sizeBuckets.ts`, 줄 title 에 정확한
  바이트 경계, 모름·빈 트리·일부 구간 모름을 따로 말한다). 펼친 상세 맨 위 「최신 scan」 블록(lg: 수치 2×2 | 분포).
- **스토리지 합계** `GET /api/admin/usage/storage-totals?storage=`: 대상 경로가 겹쳐(team ⊃ team/sub1) 단순 합은 이중 계산이라
  **최상위 대상만**(경로 성분 단위 조상 판정 — team 은 team-x 의 조상이 아니다), 각 대상의 최신 성공 scan 을 목록 열과 같은 규칙으로
  더한다. 지표마다 {sum, known, unknown}(known 0 → null, null≠0), hot 은 bytes 가중(hot_ratio 와 한 벌), 크기 분포는 같은 구간
  서명끼리, scan 시점 범위, 1만 창(넘으면 truncated). 리포트 읽기는 호출당 500(나머지 pending — 포탈이 1초 재조회), 읽기 실패는
  10분 기억해 예산을 다시 먹지 않는다(영구 캐시엔 넣지 않는다). **파일시스템(df)**: 에이전트가 이미 보내는 statvfs 를 그 스토리지가
  **Ready 마운트인 노드만** 골라 싣는다(마운트 안 된 노드는 루트 디스크 값을 보고한다 — 실측), 스토리지끼리 더하지 않는다(테스트베드
  cephfs 셋은 같은 파일시스템). 화면: 패널 맨 위 「이 스토리지 합계」(실 사용량·파일·디렉터리·hot·df | 크기 분포 + 각주 「최상위
  N개 기준 · 하위 M개 제외 · scan 시점 …」), 머리말 아래 접힌 「스토리지별 비교」(열 때만 요청, 행 클릭 = 그 탭, 부분 합은 「이상」).
- 리뷰 반영: 못 읽는 리포트가 읽기 예산을 독점하던 것, 재조회 실패 뒤 「읽는 중」, 태블릿 폭 칸 겹침, 비교 표 부분 합 표식.
- **실증(d183, 실 Chrome·테스트베드)**:
  - 사용량: cephfs-dms 합계 17,786,075 B(17.0 MiB)·파일 662·디렉터리 243·최상위 4/9(하위 5 제외)·크기 분포 590/66/2/4·hot 100%·
    scan 시점 65일 전~18일 전 — 조사 때 손으로 계산한 기대값과 같다(단순 합은 34,563,326 B). df 32.0 MiB / 22.8 GiB(Ready 노드),
    펼친 상세 artifacts 분포 552/66/2(=620), 비교 표는 열 때만 나머지 2개 요청, 1280·375 넘침 0, 콘솔 오류 0.
  - 배치 rm(/cephfs-third 일회용 트리): 겹침(a, a/sub) 422 `batch_rm_targets_overlap` → 배치(a·b·없는 경로) 미리보기 6·3·0 =
    실제 트리와 같음, 확인 대기 중 디스크 그대로(17항목), 동의 없는 확인 422 `batch_rm_confirm_ack_required` → 실 Chrome 대화상자:
    항목별 목록·「대상 경로를 찾지 못함」, 체크 전 주 버튼 잠김 → 체크 → 「삭제 실행 확인」 → Completed, **a·b 만 지워지고 keep·
    keep2·x 는 남음**. 심링크 우회(`x/link -> ../keep2`, 대상 x/link/sub, root 단건 rm) → Rejected `target_path_redirected`,
    keep2/sub/secret.txt 그대로. 회귀 scan 10/50. 백엔드 3445, vitest 1383, e2e 24 통과. 배포: api·controller·잡 이미지 d183
    (에이전트 d179 그대로). 실증 요청·트리는 정리.

### ✅ 사용량 분석 스토리지별 탭 + 창 상한 1만 + UI 정리 / 비 UTF-8 파일 이름에 잡이 Failed 되던 문제 — **완료·실증**(2026-10-20, d182)

사용자 요청 1: 「사용자 분석 내용이 지금은 처음부터 전체 등록된 내용이 보여지고 필터를 걸면 전체의 5천개가 서버에서
스캔되는거같아. 이 구현내용을 각 스토리지 별로 처음부터 나뉘어져서 보이게끔 하고 필터 및 서버의 스캔도 각 스토리지 별로
진행되도록 구현 업데이트해줘. 서버의 스캔 상한선도 5천개에서 1만개로 상향 조정해줘. 마지막에 깔끔하고 심플하고 직관적으로
보이게 UI 개선작업도 수행해.」

- **처음부터 스토리지 탭**(「전체」 없음): 등록 이름순 | 미등록 이름순(「미등록」 표시, 정리 버튼은 그 탭의 경고 띠). 목록·
  지표 정렬 창·CSV 요청에 늘 storage 가 실린다 — 서버의 창(최근 스캔 순 상한)도 그 스토리지 안에서 만든다. 기본 탭은
  기록 있는 등록 스토리지 이름순 첫째(URL 에 쓰지 않고, 고른 뒤엔 붙잡는다). URL `?storage=` = 탭, `&target=` = 펼친 행.
- **창 상한 1만**(`routes_usage._WINDOW_LIMIT`): 상수만 올리면 1만 행 CSV 동시 2~3건이 api 1Gi 를 넘었다(실측 +465MiB/건).
  목록은 정렬 키만 500개 묶음으로 계산하고 반환 행만 전체 포인트, 내보내기는 500 타깃 묶음 스트리밍(JSON 모양 그대로, count
  맨 뒤), 다이제스트 캐시 `put_many`. 1만 타깃 sqlite: 내보내기 16.5초·+469MiB → 2.8초·+53MiB, 지표 정렬 15초·+283MiB →
  1.3초·+29MiB. 응답은 옛 구현과 바이트 비교 테스트로 고정(`tests/test_usage_equivalence.py`).
- 인덱스 `idx_data_jobs_scan_target (storage_name, state, operation, target, updated_at)` — 스토리지별 조회가 DB 수준에서
  그 스토리지만 읽는다(부분 인덱스는 PG generic plan 함정으로 쓰지 않는다). 탭 요약 API `GET /api/admin/usage/storages`
  (window_limit + 스토리지별 대상 수·성공 scan 수·최근 스캔, 등록 ∪ 성공 scan 이름). 총 사용량은 싣지 않는다(타깃 경로가 겹쳐
  합이 이중 계산). storage 는 서버에서 선택 인자(배포 중 옛 탭 호환), 실렸으면 빈 값이라도 정확 일치.
- **UI 정리**: 스토리지 열·행 배지 제거(6열), 경로 열 고정(375 가로 스크롤 중에도 어느 경로인지), 넓은 화면에선 경로 칸이
  남는 폭만(긴 경로가 최근 스캔 열을 밀지 않는다), 펼친 상세는 타일 4개 → 한 줄 수치 + 공용 Segmented + 스캔 이력 접기,
  375 에서 상세 폭 = 보이는 표 폭(예전엔 표 전체를 밀어야 보였다), 각주 한 줄, CSV 는 탭 하나씩 `dms-usage-<storage>-…csv`.
- 리뷰(5개 축 + 반박 검증) 13건 반영 — 빈 이름 탭이 전 스토리지로 새던 범위, 요약 재조회의 기본 탭 흔들림·자리표시 회귀,
  경로 검색 중 「1만 개 안에서 정렬」 단정, 흐린 정렬 아이콘(opacity)이 고정 칸 위로 비침, 탭 key·화살표 포커스 노출 등.
- 실증(d182, 실 Chrome): 탭 cephfs-dms(9)·cephfs-secondary(0)·cephfs-third(1), scan-targets·export 6건 모두 storage 실림,
  실 사용량 내림 16.0 MiB → 6 B, CSV 두 파일이 각각 그 스토리지 행만(9·1), 화살표는 요청 0건·Enter 로 선택, 375 넘침 0·상세
  293 = 래퍼 293, 행 접기 후 ?storage 유지, 콘솔 오류 0. PG 에 새 인덱스 생성 확인.

사용자 요청 2: 「작업을 수행하다가 파일이름에 오류가 있으면 Failed 가 되고있어. Broken path로 분류된거 같긴한데, Failed 로
종료가 안되고 나머지 파일/디렉토리들도 수행 완료되게 해줘.」

- 원인: 러너가 도구 출력을 strict UTF-8 로 디코드했다(`subprocess.run(text=True)`). 도구(dscan·dsync·drm·nsync)는 이름을
  바이트로 다뤄 **이미 전부 처리하고 rc 0** 인데, dscan --print 의 broken 표본·drm --dryrun 목록·오류 줄에 CP949 이름 바이트가
  찍히면 러너가 UnicodeDecodeError 로 죽어 Failed(rm 은 미리보기에서 죽어 컨펌 불가). 그 경로가 broken 인 이유는 이름이 아니라
  `abnormal_time`(시각이 10년보다 오래됨)이다.
- 수정(잡 이미지만): `runner._subprocess_run` — UTF-8 `errors="replace"`(surrogateescape 금지: 로그·summary·DB·JSON 에서
  터진다), `parsers.parse_scan_counts` 도 replace(크래시만 고치면 files/bytes 가 조용히 null 이었다). 실제 자식 프로세스로
  원시 바이트를 찍는 회귀 테스트. ARCHITECTURE 불변식 「파일 이름은 바이트다」.
- 재현·실증(테스트베드 cephfs-third, EUC-KR 「다운로드」 디렉터리 + 2009년 시각 파일 + Latin-1·깨진 바이트 이름, 264 항목):
  수정 전(잡 이미지 d179) scan → `execution_failed`(launcher 의 같은 `UnicodeDecodeError … 0xb4`), rm 미리보기 →
  `preview_failed`. 수정 뒤(d182) 같은 트리: scan Succeeded files 264·bytes 265,216(find 실측과 같다), stdout.log 의 broken
  2줄은 U+FFFD 로; quiet scan 도 값 채움; rm 미리보기 6 → 컨펌 → Succeeded(실제로 지워짐); dsync 미리보기 264 → 컨펌 →
  Succeeded, 소스·목적지 매니페스트(이름 바이트·종류·권한·크기)와 내용 해시 일치, 2009 mtime 보존, `ls -b` 이름 바이트 동일;
  회귀 scan(d64-sync-a) 10/50 그대로. 백엔드 3334, vitest 1317+, e2e 23 통과. 배포: api·controller·잡 이미지 d182(에이전트 d179
  그대로). 실증 요청·트리는 정리.
- 후속(BACKLOG §4): 비 UTF-8 이름을 리포트에 드러낼지(dscan 사유·카운터 — 결정 대기), drm unlink 실패 rc 0, 제출 경계 lone
  surrogate 500.

### ✅ 사용량 분석 목록 열 정렬(실 사용량·파일 수·hot 비율·스캔 횟수·최근 스캔) — **완료·실증**(2026-10-19, d181)

사용자 요청: 「사용량 분석에서 실사용량, 파일수, hot비율 등을 오름/내림차순 정렬할수있게 기능 구현해줘.」

- **서버 정렬**(`scan-targets`·`export` 의 `sort`=last_scan·scans·bytes·files·hot + `order`): 목록은 100개로 잘려 오므로
  화면이 받은 묶음만 정렬하면 「최근 N개 안의 순위」가 되어 그 밖의 큰 디렉터리가 상위에 안 나온다. last_scan·scans 는
  SQL, 실 사용량·파일 수·hot 비율은 리포트 요약 값이라(잡 행 files_count 는 디렉터리까지 센 항목 수라 화면의 total_files 와
  다르다) 필터에 맞는 대상 창(최근 스캔 순 상한 5000)의 최신 요약(캐시)으로 화면과 같은 값을 계산해 정렬한 뒤 자른다
  (`usage_metrics`). 모름(—)은 방향과 상관없이 맨 뒤.
- hot 비율 규칙은 포탈·서버 두 벌 — 공용 예제 `hotRatioCases.json` 을 vitest·pytest 가 함께 읽는다.
- 화면: 머리글 5개가 정렬 버튼(다시 누르면 방향, 다른 열은 큰·많은·최신 것부터, aria-sort 는 정렬 중인 열만), CSV 도 같은
  정렬, 목록이 상한(100)을 채우면 「상위 100개만」 안내(예전엔 조용히 잘렸다).
- 실증(d181, 실 Chrome): 테스트베드 9개 대상 — 실 사용량 내림(16.0 MiB → 6 B)·오름, 파일 수 내림(620 → 1)·오름이 값 순서와
  일치, aria-sort 는 정렬 열만, 넘침 0, 콘솔 오류 0(테스트베드 hot 은 전부 100% — 순서는 서버 테스트로 고정). 백엔드 3309,
  vitest 1288, e2e 23 통과. 배포는 dms 이미지만(api·controller d181).

### ✅ 큐 흐름 히어로 가로 배치 1024px 부터 + TTL 이전 vcjob 정리 — **완료·실증**(2026-10-17, d180)

d179 보고의 남은 두 사항(사용자: 「작업 진행해 줘.」).

- **1024–1279px**: 세로 레일이 카드 오른쪽을 비워 두던 것을 가로 흐름으로(`lg:`). 이 폭의 칸(≈96–130px)엔 「Volcano 실행 중」이
  한 줄에 못 들어 본선 라벨 줄을 두 줄 자리(40px)로 고정하고 리본 높이를 lg 69px · xl 53px 로 나눴다(원·리본은 라벨 줄 수와
  상관없이 같은 높이). 확인 관문 라벨은 한 줄(고리 기하 그대로), 끝 마디만 홀로 넘어가지 않게 숫자 끝 마디·세 낱말 라벨의
  끝 낱말을 줄바꿈 없는 공백으로 붙였다. xl(1280+)·좁은 폭(세로 레일)은 그대로.
- **TTL 도입 이전 vcjob**: 테스트베드에 남아 있던 24개(2026-08-03~04 생성, Completed, ttlSecondsAfterFinished 없음 — 지우기
  전 목록 확인)와 그 launcher 파드를 지웠다(vcjob·launcher·PodGroup 0). BACKLOG 항목 삭제.
- 실증(d180, 실 Chrome): 대시보드 히어로 1024·1180 가로 격자, 1440 xl, 375 세로 레일 — 가로 넘침 0, 콘솔 오류 0. vitest 1284,
  e2e 23 통과. 배포는 dms 이미지만(api·controller d180, 에이전트·잡 이미지 d179 그대로), guard-images 통과.

### ✅ 워커가 프로세스 수만큼 CPU 를 항상 요청 + 큐 흐름 히어로(흐르는 파스텔 리본) — **완료·실증**(2026-10-16, d179)

사용자 지시: 「기본으로 worker가 cpu를 실제로 요청하게 해. 프로세스 개수만큼 코어 사용하도록. 옵션이 아니라 항상 그렇도록
해줘.」 · 「큐 대기가 일종의 파이프라인 이잖아? … 시각적으로 흐름 형식으로 애니메이션화해서 예쁘고 직관적으로 보여줬으면
좋겠어. 최신 UI 트랜드를 참고해서 구현해줘.」 · 「3번의 내용이 대시보드의 제일 위에 대표적으로 보여지게 해줘. 애니메이션 색깔
파스텔 흐르는 느낌으로 각 단계별로!」

- **워커 CPU 요청(항상)**: 모든 워커 컨테이너(primary·nsync 양면, 미리보기·실행)가 `requests.cpu = 노드당 프로세스 수`
  (`execution_manifests.processes_per_node` — hostfile slots 와 같은 단일 원천, limits 없음 — CFS 스로틀이 MPI 를 늦춘다),
  launcher 100m, preflight·exec_preflight 맨 Pod 는 BestEffort 그대로. slice21 의 「BestEffort 유지」 결정을 번복한다.
  이제 Volcano 큐가 실제로 줄을 선다(예전엔 전부 BestEffort 라 8개 잡이 128코어를 한꺼번에 나눠 썼다).
- **노드 CPU 상한(영구 Pending 방지)**: 에이전트가 Node allocatable 을 보고(실패하면 마지막 값을 stale 로 이어 싣는다),
  상한 = floor((allocatable − 100m − `DMS_NODE_CPU_RESERVE_MILLICORES`(500)) / 1000). planner 는 상한 < 1 노드를 빼고(0대면
  `node_cpu_insufficient`), 고른 노드의 최소 상한으로 노드당 프로세스를 줄인다(「요청 2 → 노드 CPU 상한 1」 표시·이벤트).
  노드는 (상한 충족, 남은 여유 충족, DMS 예약 코어, 이름) 순으로 골라 잡이 한 노드에 몰려 줄 서지 않는다. stepper 는 제출
  직전 다시 줄이고, Volcano 대기 중 상한이 더 작아지면 `node_cpu_insufficient_at_step` 으로 끝낸다. 정책 노드당 프로세스 ≤ 1024.
- **큐 흐름 히어로**: 대시보드 맨 위. 배치 대기 → 계획 대기 → 잡 픽업 → 사전 점검 → Volcano 대기 → 실행 중 → 완료가 단계별
  파스텔(버터·피치·코랄·라벤더·페리윙클·아쿠아·민트)을 잇는 리본 위 역으로 서고, 리본이 천천히 흐르며 최근 5분 실제 단계
  이동량(`flow` 축 — state_transitions PK 역순 5000행, 새 인덱스 없음)만큼 빛 입자가 구간을 흐른다. 확인 대기(오키드)는 실행
  중에서 사전 점검으로 돌아가는 고리. 붐비는 역은 숨쉬는 후광, 오래 기다리면 링 색(주의·경고), 모르면 점선·「—」. 375 는 세로
  레일, 움직임 줄이기면 전부 정지. 라이브러리 없이 CSS·SVG(에어갭).
- 리뷰: 리뷰 워크플로 3회(확인 15 + 재검토 3, 전부 반영 — 1024–1279px 은 세로 배치로 남김). 덤으로 로그아웃 직후 셸의 me 401
  재조회 경합을 고쳤다(router.test 가 렌더 타이밍에 따라 빨갛던 원인).
- 배포: dms-mpifileutils·dms·dms-agent d179, 에이전트를 **먼저** 릴리스해 allocatable 보고가 깔린 뒤 api·controller(상한을
  모르는 창 없음), 잡 이미지 d179, guard-images 통과.
- 실증(d179, 실 Chrome, 일회용 데이터 `/cephfs/managed/cpuproof-1016`·배치 2개·자식 12개 삭제): 테스트베드(노드 allocatable
  1800m, 정책 노드당 2) 6항목 scan 배치(동시 6) → 자식 worker_pool `procs_per_node 1 (요청 2, 노드 상한 1, cpu_cap_known)`,
  vcjob 6개 모두 worker `requests.cpu: "1"` ×4 · launcher `100m` → 대시보드 히어로 「Volcano 대기 5 · 실행 중 1」, 대기 표에
  Volcano 사유 「Inqueue · gang 5 · NotEnoughResources … Insufficient cpu」 → 차례로 실행돼 6개 전부 성공·실패 0.
  1280·375 가로 넘침 0, 콘솔 오류 0, 움직임 줄이기에서 애니메이션 26 → 0. 첫 시도는 컨트롤러 롤아웃 겹침(옛 파드가 종료
  유예 30초 동안 루프를 계속 돌아 5개를 옛 코드로 계획·제출 — BACKLOG 「롤아웃 겹침 창」)으로 무효, 다시 돌려 확인.

### ✅ 배치 취소 뒤 남는 launcher/worker 파드 · 실제 CPU 사용률 · 큐 현황 상세화 — **완료·실증**(2026-10-16, d178)

사용자 보고·요청: 「배치작업 Cancel 했는데 몇분 후에 k8s 을 직접 확인해보니 아직 돌아가고 있는 launcher/worker pod 들이
보여. 이거 개선해 줘.」 · 「대시보드의 cpu 사용량은 어떻게 집계하는거야? 코어수가 128이어도 200이 넘어가고 막 그러던데.」 ·
「대시보드에서 큐 현황에 대해 조금만 더 자세히 그리고 개선해서 보여주면 좋겠어.」

- **배치 취소 원인(재현)**: 취소가 자식마다 k8s 를 지운 **뒤에야** 항목·배치를 썼다 — 그 사이 stepper 가 지워진 vcjob 을
  실패로 보고 슬롯이 비면 orchestrator 가 Queued 항목에서 **새 자식**을 만들었고, 그 자식은 Pending 으로 남아 취소 뒤에
  끝까지 돌았다. 그 밖에 종료 부분 실패 시 500·launcher PID 1 이 SIGTERM 을 무시해 30초 Terminating·컨트롤러 그물 없음.
- **해결**: 한 트랜잭션으로 Queued 장벽 + 배치 **Cancelling**(비종단 — orchestrator 가 굴리지 않고 종단 전용·재큐 경로가
  받지 않는다, 409 `batch_cancelling`) → 자식마다 종료(실패한 자식은 기록하지 않음 — 거짓 취소 금지) → 다 끝나면 Cancelled.
  stepper 는 그 배치 자식의 다음 단계를 내지 않고, 취소가 지우러 온 증거(`batch_cancel_terminate` 이벤트)가 있을 때만 실패를
  Cancelled 로 기록(실패 수·「실패분 재실행」 밖). planner 는 Pending 자식을 계획하지 않고, 컨트롤러 그물(`sweep_cancelled`,
  유예 60초·무작위 순서·자식마다 격리)이 남은 자식을 마저 끝낸다. 잡 파드 종료 유예 5초. 포탈 상태 「취소 중」.
- **pod-gc**: 치운 잡에 `data_jobs.pods_gc_at`(+ 부분 인덱스) — 같은 앞쪽 200건만 되풀이하던 고착 해소. 성공이 아닌 종단
  잡의 vcjob 도 max(창, vcjob TTL) 뒤에 지운다(Aborted vcjob 은 Volcano TTL 이 안 치운다, TTL 0 이면 Pod 만). 실패한 잡은
  1시간 뒤 재시도.
- **CPU**: 대시보드 값은 CPU 사용률이 아니라 `/proc/loadavg` 의 load1(실행 중 + 실행 대기 + I/O 대기(D) 스레드 수의 평균)이라
  코어 수를 넘을 수 있었다(CephFS·GPFS I/O 대기). 에이전트가 `/proc/stat` 차분으로 실제 사용률(0–100%, I/O 대기 별도)을 보내고
  화면은 「CPU 사용률」과 「부하(load 1분)」를 나눠 보인다(노드 화면 「42.3% · 부하 213.45 / 128코어」).
- **큐 현황**: Volcano PodGroup 만 보이던 카드를 DMS 대기 단계 띠(계획·픽업·사전 점검·Volcano 대기·실행 중·확인 대기·배치
  대기) + 대기 항목 표(단계 필터, 단계마다 20건)로. 확인 대기는 사람이 누를 수 있는 것만(확인된 배치의 차례 대기는 배치
  대기 held), 실행 전 재점검은 사전 점검으로, 드레인·유지보수 배지는 사유를 툴팁으로.
- 리뷰: 리뷰 워크플로 2회(확인 19건 + 재검토 14건, 전부 반영 — 빌드 파드 GC 창은 BACKLOG). 이 과정에서 7ccf4c6 이 BACKLOG
  미해결 항목 ~17건을 잘못 지운 것을 되살렸다(0c940b5).
- 배포: dms-mpifileutils·dms·dms-agent d178(agent 빌드는 같은 태그의 mpifileutils 가 필요해 셋을 함께), 잡 이미지 d178(러너
  무변경), guard-images 통과.
- 실증(d178, 실 Chrome, 일회용 데이터 `/cephfs/managed/cancelproof-1016`·배치·요청 삭제): 6항목 scan 배치(동시 2)가 워커 파드
  Running 일 때 화면 「취소」 → 응답 Cancelled, 파드 +0.2s Terminating·+4.5s 0개, vcjob 0, 81초 동안 새 자식 없음(2개 그대로),
  배치 Cancelled·성공 0·실패 0·항목 6 전부 Cancelled(cancelled_by_batch). 배포 뒤 첫 pod-gc 로 8일 된 preflight 파드·Aborted
  vcjob 0 개(남은 24 개는 TTL 이전 Completed — 일회성 정리 대상). 노드 CPU 사용률 3–6%(노드에서 직접 잰 /proc/stat 4.2% 와
  일치), 큐 현황 확인 대기 1·표 행, 1280·375 넘침 0, 콘솔 오류 0.

### ✅ 계정 화면에서 root 실행 자격 부여(재배포 없이) — **완료·실증**(2026-10-12, d177)

사용자 보고: 「관리 -> 계정 에서 일반 사용자명에게 admin 역할을 줬어. 근데 root로 실행 체크 옵션이 작업 등록할때 안뜨네.
해결해줘.」

- **원인(설계대로)**: root 실행 자격 = admin 역할 + 세션 + 특권 목록(env `DMS_PRIVILEGED_REQUESTERS`, 기동 때 한 번 읽음).
  역할만 바꾸면 목록 밖이라 `can_run_as_root=false` → 체크박스 대신 안내. 목록은 **관리자 사이의 경계**(2026-10-07)라 「admin =
  root」로 바꾸지 않았다 — 목록 밖 관리자가 아무 계정이나 admin 으로 올려 root 를 얻게 된다.
- **해결**: 이미 root 자격이 있는 세션 관리자가 계정 화면 「root 실행」 열에서 활성 admin 계정에 자격을 주고 뺀다
  (`PUT /api/admin/accounts/{u}/root`, `accounts.root_granted`, 감사 `root_grant`/`root_revoke`). 효력 집합
  `privileged.privileged_names`(env ∪ 부여된 활성 admin) — 제출·me·실행 신원 지정·배치·planner·자동 확인, 보호 집합
  `protected_names`(env ∪ 플래그 계정, 비활성 포함) — 계정 가드·셀프 재설정. 강등·승격은 남은 플래그를 지우고, 공유 토큰
  actor 이름은 부여 불가, 회수 뒤 컨펌 대기 root 잡은 컨펌에서 Rejected. SubmitJob 안내가 어디서 받는지 말한다.
- 리뷰: 자동 보안 리뷰(비활성 부여 계정 보호 누락) + 리뷰 워크플로 확인 9건 반영, 남은 둘은 BACKLOG(보호 계정 셀프 비밀번호
  변경 없음 · 회수 뒤 진행 중 배치 자식은 비 root 로 계획).
- 실증(d177, 실 Chrome, 일회용 계정 `rootproof*` 삭제): mason(env 목록)이 계정 화면에서 admin 계정 생성(봉인 전송) → 그 계정의
  별도 세션은 `can_run_as_root:false`·체크박스 없음·안내 → 「자격 주기」(확인 창: 비밀번호를 아는 사람은 모두 root) → 행 「있음 ·
  부여」·포커스 상태 글자 → 다시 로그인 없이 체크박스 표시·기본 켜짐 → 「자격 빼기」 → 체크박스 없음, 감사 create·root_grant·
  root_revoke(mason), 375 넘침 0, 콘솔 오류 0.

### ✅ 사용량 분석: 미등록 스토리지 기록 스토리지별 정리 + CSV 스토리지 열 누락 수정 — **완료·실증**(2026-10-12, d176)

사용자 요청: 「사용량 분석에 "미등록 스토리지" 에 대한 항목들은 스토리지 항목별로 전체 clean up 할수있도록 해줘. 그리고 사용량
csv로 추출하니까 두번째 행부터는 backend type, mount path등 몇몇 column 들이 누락되어서 저장되는데 이슈 확인하고 해결해줘.」

- **CSV 원인**: 포탈이 backend_type·mount_path·managed_root(→ abs_path)를 **지금 등록된** 스토리지 목록에서만 찾아, 삭제된
  (미등록) 스토리지의 행은 네 열이 비었다(최근 스캔 순이라 첫 행만 등록 스토리지). 잡·요청은 스토리지 설정을 스냅숏하지 않아
  지운 스토리지의 원천은 스토리지 감사 기록뿐이다 → 내보내기 행마다 `storage`(등록 = 지금 값, 미등록 =
  `StoragesRepository.last_known_config`, 없으면 null) + CSV 열 `storage_registered`·`storage_info_source`. 요약 키가 파손·
  히스토그램 열과 겹치면 `summary_` 접두.
- **정리**: `GET /api/admin/usage/unregistered-storages`(이름·사용량 규모·정리할 작업·섞인 배치·마지막 설정, 묶음 질의) +
  `POST …:purge`(세션 관리자, 회차 단건 ≤ 200·배치 ≤ 10, 일반 작업 삭제와 **같은 몸통**에 `scan_storage=` — 트랜잭션 안
  재판정 `storage_registered`·`storage_history_mismatch`·`storage_history_batch_mixed`, 회차 감사 `storage_history/purge`,
  `exclude_*`·`remaining_untried` 로 회차를 잇는다). 대상 = 그 스토리지의 scan 요청 전부(성공·실패·취소·잡 없는 거부) —
  rm·sync 와 스토리지 데이터는 그대로. 포탈: 사용량 분석 「미등록 스토리지」 칸(스토리지별 빨강 「기록 정리」 → 수·범위
  안내 + 확인 → 회차 반복 → 결과 줄), 목록 행 「미등록」, 사라진 스토리지 필터 해제, 경로 버튼 한 줄.
- 리뷰 워크플로(4관점 + 반박 검증) 확인 11건 반영(멈춤 조건, 실패 scan 만 남은 행, 섞인 배치 이중 계산, 필터 고착, 첫 회차
  오류, 포커스 반복, 재조회 실패, 이름마다 전체 훑기).
- 실증(d176, 실 Chrome, 일회용 스토리지 `usageproof-*`(cephfs-dms 와 같은 마운트)·대상 `dms_test/usageproof-*` 정리): 등록 →
  Ready → scan 단건 2·배치 1 성공 → 스토리지 삭제 → 「미등록 스토리지」 칸(마지막 설정 gpfs · /cephfs, 대상 3·정리할 작업 3)·
  행 「미등록」·375 넘침 0 → CSV 미등록 3행이 `last_known`(gpfs·/cephfs·/cephfs/managed·절대경로)으로 채워짐, 등록 9행
  `registered` → 끝난 지 60초 안의 정리는 3건 모두 「방금 끝난 작업」으로 건너뛰고 행이 남음(설계대로) → 다시 「기록 정리」 →
  3개 삭제(배치 포함)·목록·칸에서 사라짐·배치·요청 404·결과 줄 포커스, 정리 대기 0, 콘솔 오류 0.

### ✅ 실행을 멈추는 취소 버튼 강조 — **완료·실증**(2026-10-12, d175)

사용자 요청: "화면 버튼에 취소버튼을 조금 눈에띄게 강조해줘."

- `Button` 에 `danger` 변형(흰 바탕 · 빨강 글자·테두리 `bad`, 호버 `badbg`) + `components/ui/CancelButton`(danger + `CircleX`
  아이콘 `aria-hidden` — 접근 이름은 글자 그대로라 정확 일치 단언·e2e 무수정). 솔리드로 칠하지 않는다 — 「작업 컨펌」 같은 주
  동작보다 앞서 보이면 오클릭을 부른다.
- 적용: 잡 카드 「취소」, 결과 배너 「작업 취소」·「컨펌하지 않고 취소」·「요청 취소」, 배치 상세 「취소」. 대화상자 닫기
  「취소」·「편집 취소」·폼 이동 「취소」는 회색 ghost 그대로(멈추는 동작만 빨갛게 — BatchDetail.test 가 확인 대화상자 닫기를 회색으로 고정).
- 실증(d175, 실 Chrome, 일회용 rm `dms_test/cancelbtn-*` 정리): 컨펌 대기 화면 카드·배너 버튼 color·border `rgb(180,35,24)`·흰 바탕·
  아이콘, 「작업 컨펌」은 파랑 솔리드 그대로, 호버 `rgb(254,228,226)`, 375 가로 넘침 0, 배너 버튼 → 잡·요청 Cancelled, 콘솔 오류 0.

### ✅ 컨펌 대기·대기 중 작업 취소 버튼 + 취소 경합 · 스토리지 간 sync 경로 오판 · 작업 단계 설명 툴팁 — **완료·실증**(2026-10-12, d174)

사용자 요청(세 가지, rm 미리보기 작업 중 함께 받음): "1. Pending과 confirm pending 에 취소 버튼이 필요해. 2. 소스 스토리지가
/home/gpu1, 목적지 스토리지가 /mirr24/gpu1 이고 경로를 둘다 cocoa.song으로 적으니까 「목적지가 소스 하위 경로일 수 없습니다」
라고 오류메시지가 발생해. 이상한데 확인하고 문제있으면 해결해줘. 3. Dms 의 작업 단계에 대한 내용을 툴팁으로 설명 추가해줘."
(같은 날 앞서 취소 구현을 설명하며 찾은 경합도 이 묶음에서 막는다.)

- **취소 버튼**: 잡 카드 「취소」를 끝나지 않은 모든 상태에(예전엔 컨펌 대기에서 숨겨, 미리보기를 보고 「안 하겠다」를 화면에서 할 길이
  없었고 만료 24시간 동안 같은 대상은 Conflict). 요청 상단 배너에 단건 잡 Pending 「작업 취소」, 단건 컨펌 대기 「컨펌하지 않고
  취소」(배치 자식은 배너가 배치 안내 — 카드 「취소」는 있다). 배너 실패 문구는 배너에만.
- **취소 경합**(`api/cancel.sweep_after_cancel`, `requests.cancel_if_pending`): ① 취소가 스냅숏의 ref 만 끝내던 창 — 그 사이 stepper 가
  제출한 단계(실행 vcjob 등)가 Cancelled 잡 밑에서 끝까지 돌았다 → Cancelled 커밋 **뒤** 다시 읽어 새 ref 를 끝냄(실패는
  `terminate_failed` 이벤트). ② stepper 가 먼저 종단시켰는데 200 Cancelled(「요청 Cancelled · 잡 Succeeded」) → 실제 결과로 맞추고
  409 `already_terminal`. ③ 잡 없는 요청 취소 vs planner 잡 생성 — 요청만 Cancelled 로 덮이고 잡은 Pending 으로 남아 실행됐다 →
  Pending CAS(지면 다시 읽어 잡 경로). 배치 취소와 오케스트레이터 자식 생성의 경합(BACKLOG 기재)은 이번 범위 밖.
- **스토리지 간 sync 경로 오판**: `domain.validate_sync_paths` 가 스토리지를 보지 않고 상대경로끼리만 비교했다 → 같은 스토리지일
  때만 상대경로 포함 검사(제출 시점), 다른 스토리지는 `sync_overlap_problem`(managed_root 를 붙인 실제 경로)으로 planner 가 도구를
  정한 **뒤 dsync 에서만** 판정 — 사용자 사례 통과, 한 노드에 함께 마운트된 두 스토리지의 루트가 포개져 실제로 같은 곳(/c/m 의
  t/x → /c/m/t 의 x)은 새로 막는다. nsync(서로 다른 노드의 다른 파일시스템)는 비교하지 않는다(검증 지적 — 처음엔 제출·배치 API 에서
  거부해 CPU 노드 /home 과 GPU 노드 /home/gpu1 같은 합법 sync 를 막을 수 있었다). stepper `_abs` 와 같은 조합 규칙
  (`managed_abs_path`). 문구 「…(스토리지 경로를 붙인 실제 경로 기준)」.
- **단계·상태 설명 툴팁**: 설명 원본 `frontend/src/lib/stateHelp.json`(요청·잡·배치 상태 + 단계, 백엔드 계약 테스트가 서버 상태
  목록과 키를 대조). 상태 배지(전체 작업 목록·요청 상단·잡 카드·배치 목록·배치 상세)는 포커스·마우스·탭으로 설명을 열고 Esc 로
  닫는다(첫 줄 「상태 코드 X」), 단계 머리(사전 점검·미리보기 / 실행)와 컨펌 관문에 「? 」 설명 버튼. 도메인별로 명시해서만 붙인다
  (빌드·릴리스 배지는 그대로). 설명 sr-only 를 배지 감싸개 안에 묶어 375 가로 스크롤 표에서 문서가 넓어지던 것(e2e L1 619/375)을
  잡았다.
- **검증 지적 반영**(취소·경로·툴팁 렌즈 + 지적마다 반박 검증, 확인 9건): ① 배치 취소에 커밋 뒤 회수가 없어 취소 중 제출된 root
  실행이 Cancelled 배치 밑에서 돌았다(재현) → 자식마다 회수, 요청 마무리는 회수 뒤 지금 잡 상태로(그 사이 성공한 자식을 Cancelled 로
  덮지 않음), 잡 없는 자식은 Pending CAS. ② 경로 판정을 처음엔 제출·배치 API 에서 했는데, nsync(소스·목적지가 다른 노드의 다른
  파일시스템)에서는 문자열 비교가 무의미해 합법 sync 를 막을 수 있었다 → planner 가 도구를 정한 뒤 dsync 에서만. ③ 툴팁 클릭이
  토글이라 진입·포커스로 연 직후 닫혔다(터치 첫 탭에 안 뜸) → 클릭은 열기만. ④ 설명 노드 sr-only → hidden(낭독기 읽기 모드·복사에
  섞이던 것, 가로 스크롤 표의 문서 넓힘도 함께 사라짐). ⑤ 문구 4곳 정정: 실행 직전 재점검은 권한·경로만(파일 변화 재비교 없음),
  scan 소요는 대기열 시간 포함, 확인 대기에도 이미 확인된 항목은 계속 실행, 시간 초과도 일부 변경이 남을 수 있음.
- 테스트: 백엔드 새 `test_api_cancel_race.py` 10(커밋 뒤 회수·정직한 409·회수 실패 이벤트·planner 경합·CAS·컨펌 대기 취소·배치
  취소 회수·배치 자식 실제 결과·배치 잡 없는 자식 경합), `test_sync_cross_storage_paths.py`(순수 판정 표·제출·배치·planner dsync 거부/
  nsync 비교 안 함/사용자 사례 dsync 계획), `test_state_help_contract.py` 3. vitest 1227(+11), `tsc -b`, 빌드 외부 URL 0, e2e 21(새 E9 2).

배포: 테스트베드 **d174**(아래 rm 미리보기 묶음과 함께 — dms-api·dms-controller + 잡 이미지 dms-mpifileutils d174, guard-images
통과, 오버레이 newTag·patch-config DMS_JOB_IMAGE d174).

실증(2026-10-12, 일회용 경로만 — 끝에 정리):
- 스토리지 간 같은 상대경로 sync(cephfs-dms `xsproof-…` → cephfs-secondary `xsproof-…`): 예전엔 422 → 202, 미리보기 「복사 대상 3」
  까지 진행(한 노드에 함께 마운트 = dsync, 실제 경로는 겹치지 않음).
- 실 Chrome: 컨펌 대기 XS 의 잡 카드 「취소」 표시, 배너 「컨펌하지 않고 취소」 → 잡 Cancelled. 컨펌 대기 rm(Q)은 잡 카드 「취소」 →
  Cancelled. 관문 「?」·전체 작업 목록 상태 배지·단계 머리 설명 툴팁이 열리고 Esc 로 닫힘, 1280·375 문서 넘침 0, 콘솔 오류 0.

### ✅ rm 미리보기 「삭제 대상 모름」 → 삭제 대상 수 — **완료·실증**(2026-10-12, d174)

사용자 보고: "rm 작업에 대한 미리보기의 결과가 삭제대상 모름 으로 표시돼. 확인해서 개선해줘."

- **원인**(테스트베드 실측 — 최근 rm 잡 11건 전부 미리보기 files null, 같은 잡 실행은 2·4·6): `drm --dryrun` 은 삭제하지
  않아 「Removed N items」를 찍지 않는다 — walk 요약 뒤에 지울 목록(`mfu_flist_print`, 앞·뒤 10개만, 중간 `<snip>`)뿐이다
  (이미지와 같은 mpifileutils 1b93d54 소스로 확인). 러너가 실행 파서(`parse_rm_counts`)를 미리보기에도 써서 늘 null →
  컨펌 창·미리보기 결과 「삭제 대상 모름」, 지문도 사실상 상수. 2026-09-17 dsync 미리보기와 같은 유형이다.
- **수정**: `parsers.parse_rm_dryrun_counts` — walk 요약의 첫 최종 줄 = 지울 수(DMS 는 drm 에 regex 필터를 싣지 않아 walk
  목록 전체가 지울 대상, 실행의 「Removed N」과 같은 값 — 실측 Walked 6 → Removed 6, 대상 경로 포함). 러너는 drm 미리보기에서
  이 파서를 쓴다. 미리보기 argv 에서 `--quiet` 를 뺀다(drm·dsync·nsync — `-q` 가 로그 수준을 NONE 으로 내려 walk 요약·
  「Planned actions」를 지워 quiet 미리보기는 고쳐도 늘 모름이었다, 실행에는 그대로). 포탈: rm 의 수가 무엇을 센 것인지
  (대상 경로 포함 합계), 0 = 대상 경로를 찾지 못함, 모름(옛 잡) = 미리보기 출력의 'Walked N items' 줄, quiet 툴팁.
- **검증 지적 반영**(도구 출력·argv·UI 렌즈 + 지적마다 반박 검증): ① dry-run 파서의 「Removed N 우선」 분기 제거 — dry-run 은
  그 줄을 절대 찍지 않아 목록의 파일 이름(「Removed 1 items.txt」)만 잡아 walk 25만을 1 로 덮었다(재현). ② walk 정규식을 MFU
  INFO 접두사에 고정 — 앞서 찍히는 「Walking <경로>」·walk 오류 줄의 경로 텍스트가 개수로 잡혔다(재현, dsync 미리보기의 기존
  노출도 함께 닫힘). ③ drm 의 0 은 빈 대상이 아니라 대상 lstat 실패(빈 디렉터리도 대상 자신 1) — 포탈이 「대상 경로를 찾지
  못함」으로 따로 말한다(컨펌 창·미리보기 결과·KPI). ④ 실패 시점 미리보기에는 rm 설명 줄을 붙이지 않음. ⑤ 「목록 확인」 대신
  'Walked N items' 줄(목록은 앞·뒤 10개). ⑥ quiet 툴팁에 실행 결과 개수도 「—」. 범위 밖으로 남긴 것: 취소 경합·컨펌 대기 잡의
  포탈 취소 버튼(같은 날 취소 구현 설명에서 사용자에게 보고).
- **푸시 뒤 보안 검토 반영**(parser-differential): 경로 이름에 줄바꿈 + 「[ts] Walked 1 items in 0.0 seconds (」를 심으면 줄 머리
  앵커를 통과하는 가짜 줄이 진짜 요약 앞(「Walking」·walk 오류 줄)이나 뒤(drm 목록)에 생겨 컨펌 창 수를 속일 수 있었다. 가짜는
  더할 수만 있으므로 walk 횟수보다 많이 보이면 모름 — drm 미리보기는 최종 walk 줄 정확히 1개, dsync 미리보기는 2개 이하.
- 테스트: 백엔드 parsers·runner·manifests 133(실측 캡처, 큰 트리 `<snip>`, quiet 출력, 파일 이름·경로 이름 공격 재현, 0 =
  대상 없음/빈 디렉터리 = 1, 미리보기 argv 의 quiet 제외·실행 유지), vitest 1216(+5), `tsc -b`, 빌드 외부 URL 0, e2e 19.

배포: 테스트베드 **d174**(잡 이미지 dms-mpifileutils 와 dms 를 함께 — 러너 파서는 잡 이미지, 미리보기 argv 는 제어면. d173 은
보안 보강 전 커밋이라 빌드만 하고 배포하지 않았다).

실증(2026-10-12, 일회용 트리 — 대상 자신 + sub/ + 파일 3 = 5항목): rm 미리보기 A(기본) **5개**, Q(quiet 옵션) **5개**(미리보기 argv 에
--quiet 없음 확인), 없는 경로 M **0개**(「Failed to stat」 → Walked 0). 실 Chrome: 미리보기 결과 「삭제 대상 5개」 + 「대상 경로 자신과 그
아래 … 합계」, 컨펌 창 「삭제 대상 5개(대상 경로 포함, 파일·디렉터리 합계)」, M 은 「삭제 대상 0개 — 대상 경로를 찾지 못했습니다…」·KPI
「미리보기: 대상 경로를 찾지 못함」. A 컨펌 → 실행 「Removed 5 items」(미리보기와 같음). Q·M 은 취소, 트리 정리.

### ✅ 배치 sync 자동 확인(옵션, 기본 꺼짐) — **완료·실증**(2026-10-11, d171·d172)

사용자 요청: "운영자 권한으로 sync 실행 시, preview 후 confirm 을 자동으로 승인해서 바로 작업 실행시키도록 하고싶어.
구현 검토해 줘." → 검토(정독 5·설계·반박 3 워크플로) 뒤 사용자 결정: **단건 sync 는 그대로 사람이 승인**, **배치 sync 는
자동 승인을 옵션으로(기본 false)**, 자격은 **특권 세션 관리자만**, 포탈 체크박스 기본 꺼짐. 원 설계 「preview→confirm 은
root 도 우회 불가」(clean-slate 스펙)와 d161 「사람이 보지 않은 미리보기는 자동 컨펌하지 않는다」를 **배치 옵션에 한해**
사전 동의로 바꾸는 결정이다 — 단건 쪽은 그대로.

- **설계**: 새 실행 경로를 만들지 않는다. `batches.auto_confirm_by`(켠 사람, NULL = 꺼짐)가 있는 sync 배치는 PreviewReady
  에서 orchestrator 가 사람의 「배치 확인」과 **같은** `BatchesRepository.confirm`(회차·Queued 없음 CAS + 그 순간
  ConfirmPending 자식 도장 + audit_log `batch/confirm`, actor `system:auto-confirm` — 계정 이름 규칙 밖의 ':' — 와 after 의
  `auto_confirm_by`)을 부른다. 도장·Running 분기(도장 없는 미리보기면 Previewing 복귀)·항목 추가/재실행의 Previewing 복귀는
  그대로라 확인은 여전히 한 회차의 미리보기 전부를 대표한다.
- **켜기·끄기**: 생성 본문 `auto_confirm`(StrictBool, sync 만 — scan 은 422 `auto_confirm_sync_only`)과 종단 배치의 실행
  설정 변경(PATCH /execution)에서만 켠다(둘 다 특권 3중 게이트 — 토큰·목록 밖 관리자 403). 끄기는 어느 상태에서나
  `POST /api/admin/batches/{id}:auto-confirm-off`(require_admin — 실행을 줄이기만 한다, 유지보수 중에도, 멱등, 감사
  `batch/auto_confirm_off`).
- **확인 직전 재검증**(`batch_orchestrator.auto_confirm_hold`, DB 가 신뢰 경계): 사이트 특권 실행 꺼짐
  (`auto_confirm_privileged_disabled`), 켠 사람이 특권 목록 밖(`auto_confirm_not_privileged`), 계정이 비관리자·비활성·없음
  (`auto_confirm_not_admin`), 옵션이 지금 규칙에 어긋남(예 `chown_name_not_supported`)이면 확인 대기에 남고 사람이 누른다
  — 경고 이벤트 `batch_auto_confirm_held` 는 회차마다 한 번. 상세 GET 의 `auto_confirm_hold` 가 같은 술어다.
- **포탈**: 생성 화면 「실행 제어」에 「미리보기 후 자동 실행」(sync 만, 기본 꺼짐) + 요약 「실행 확인」 행 + 연산 안내 문장
  교체. 배치 상세: 헤더 「자동 실행 (켠 사람 X)」(어느 상태에서나), 미리보기 중·확인 대기 안내(곧 실행 / 보류 사유),
  「자동 실행 끄기」, 실행 설정 「실행 확인」 행, 끝난 자동 배치의 재실행 안내, 항목 추가 문구, 확인 대화상자의 「시스템이 곧
  같은 확인」 안내. 실행 설정 변경 대화상자에 토글(바꿨을 때만 실음). 배치 목록 작업 칸 「자동」.
- **검증 지적 반영**(보안·동시성·UI 세 렌즈 + 지적마다 반박 검증, 확인 7건): ① 끄기가 진행 중인 자동 확인을 못 막았다 —
  틱이 배치를 읽은 뒤 「자동 실행 끄기」가 200 을 받았는데 루프가 옛 읽기로 확인해 root 로 돌던 창(재현) → 확인 UPDATE 를
  동의에 묶음(`confirm(expected_auto_confirm_by=…)` — 같은 문장에서 `auto_confirm_by` 일치 + 계정 활성 관리자 EXISTS). ②
  컨트롤러가 틱마다 orchestrator 를 새로 만들어 「회차마다 한 번」 경고가 5초마다 쌓였다 → 모듈 수준 중복 방지(테스트도 틱마다
  새 인스턴스). ③ UI: 헤더 상시 표시·끝난 배치 재실행 안내·확인 대화상자 경합 안내·사람 확인이 자동 확인에 진 409 를
  「이미 자동 확인돼 실행 중」으로·사이트 특권 꺼짐 별도 사유·보류 시 미리보기 중 안내/항목 추가 문구. 기각 2건(위조 행에서만
  생기는 순환, 켠 사람 유지는 의도한 설계).
- 테스트: 백엔드 새 `test_batch_auto_confirm.py` 26(켜기·끄기·게이트·같은 확인 함수·도장·전체 주기·Queued 둑·사람과의 경합 두
  방향·재검토 재확인·보류 6갈래·틱 중간 끄기/강등 재현·위조 scan 행·단건 무관·기배포 DB 마이그레이션) + 실 PG16 통과, 마이그레이션
  그물 41 → 42. vitest 1211(+15 — 생성 체크박스·바디·요약, 상세 안내·보류·끄기·헤더·대화상자·409 경합, 실행 설정 토글,
  목록 표시), `tsc -b`, 빌드 외부 URL 0, e2e 19(새 E8 2건 — 생성 화면 체크 → 실 오케스트레이터 자동 확인 → Completed,
  끈 배치는 확인 대기에서 멈춤 → 사람 확인 → Completed). 최종 백엔드 전체 2994 passed.
- 실증에서 잡은 것(d172): 375 폭 배치 상세가 가로로 넘쳤다 — 끝난 배치의 버튼 넷이 한 줄이라 자동 아닌 배치도 387~394/375
  (기존 결함), 「자동 실행 (켠 사람 …)」 표시가 붙으면 455/375. 헤더 세 줄을 flex-wrap 으로, e2e E8 에 375 문서 넘침 0 단언
  (수정 전 클래스로 되돌리면 452 > 375 로 실패함을 확인).

배포: 테스트베드 **d171**(dms-api·dms-controller, 잡 이미지·에이전트 d158 그대로) — migrate 가 `batches.auto_confirm_by`
를 붙였다(기존 배치 전부 꺼짐). **d172** = 375 헤더 수정만(실 Chrome 375: 끝난 sync·scan 배치 상세 393·394 → 375/375,
버튼 두 줄). guard-images 통과.

실증(2026-10-11, 일회용 경로 `dms_test/dst_new/autoproof-*` 만):
- 실 Chrome(mason): 생성 화면 체크박스 기본 꺼짐 → 켜면 요약 「자동 — 미리보기가 끝나면 바로 실행」. 켠 배치 A 는 Previewing
  (헤더 「자동 실행 (켠 사람 mason)」·「자동 실행 끄기」) → PreviewReady → **5초 뒤 사람 확인 없이 Running** → Completed. 감사
  `batch/confirm` actor `system:auto-confirm`·auto_confirm_by mason·회차 1·도장 1, 이벤트 `batch_auto_confirmed`, 자식 잡
  ConfirmPending → Executing(batch-orchestrator) → Succeeded, 목적지 생성.
- 브레이크: 켠 배치 B 를 미리보기 중 「자동 실행 끄기」 → 확인 대기 뒤 15초 그대로(자식 ConfirmPending), 안내가 「「배치 확인」을
  눌러야」로 돌아옴, 감사 `batch/auto_confirm_off`(mason) → 취소(자식 Cancelled, 목적지 없음).
- 권한: 공유 토큰으로 `auto_confirm: true` 배치 생성 403 `privileged_not_authorized`(아무것도 안 생김).
- 보류 경로(특권 목록·강등·옵션)는 라이브 설정을 바꾸지 않고 단위 테스트(틱 중간 끄기·강등 재현 포함)로 고정.
- 정리: A·B 배치 단위 삭제, A 가 만든 목적지 삭제.

### ✅ 전체 작업: 배치 단위 삭제 + 「배치」 열 — **완료·실증**(2026-10-10, d170)

사용자 요청: "전체 작업에서 배치 요청도 배치 단위로 삭제할수 있도록, 그리고 배치작업에 대한 식별도 할수있게 column
추가해줘". 전제(이전 결정 유지): 배치 자식은 **개별로는** 지우지 않는다(`batch_child_not_deletable`), 삭제는 세션 관리자·
종단·조용한 창, scan 은 확인 창에서 사용량 경고. 결정(스펙 §0·§12 기본값): 배치 화면 「배치 삭제」는 **기록만** 지우는
동작을 유지하고 문구만 고친다, 배치당 작업 상한 1000(넘으면 `batch_delete_too_large` — 청크 삭제는 BACKLOG), 「배치」 열은
관리자만, 목록 시각의 「 KST」 는 머리줄로.

- **저장소**(`repositories/request_purges.py`): 단건 몸통을 트랜잭션을 열지 않는 집합 코어 `_purge_locked` 로 뽑아 단건
  (`delete_terminal`, CAS `batch_id IS NULL`)과 새 `delete_batch`(CAS `batch_id = :bid`)가 같이 쓴다. `delete_batch` = 배치
  하나(또는 배치 행이 없는 dangling 묶음)를 **한 트랜잭션**으로: 잠금 batch_items → batches → requests(request_id 순) →
  data_jobs(오케스트레이터·`reject_queued_item` 과 같은 방향), 게이트(배치 종단 → 자식 ≤ 1000 → 확인 창이 본 자식 수 CAS →
  다른 배치 항목 비참조 → 자식 전부 종단 → 잡 전부 종단 → 조용한 창), 자식 전부 삭제 + batch_items·batches DELETE + 유령
  자식 재확인(PG READ COMMITTED 의 동시 INSERT) + 감사(자식마다 기존 행 — 스냅숏에 batch_id 추가 — + `('batch','delete')`
  1행, 32 KiB). 자식 집합은 `requests.batch_id`(재실행 이력 포함 — 항목 참조가 아니다). `batches.list_summaries`(목록용 배치
  요약 6키), `add_item` 은 배치 행 재확인(지워진 배치에 고아 항목 방지).
- **API**: `POST /api/admin/requests:delete` 가 본문 `batches:[{batch_id, expected_request_count}]`(호출당 ≤ 10)를 받아
  `deleted_batches`·`skipped_batches` 를 돌려준다(배치마다 예외 격리 `batch_delete_failed`). `GET /api/user/requests` 는
  **관리자 응답의 배치 자식 행에만** 배치 요약(존재·이름·상태·자식 수·비종단 자식 수·성공 scan 자식 수)을 붙인다. 사유
  코드 신규 4(`batch_delete_too_large`·`batch_changed`·`batch_delete_failed`·`delete_batch_selection_too_large`) + 문구 교체 2
  (`batch_not_deletable`·`batch_child_not_deletable`).
- **포탈**(`features/jobs`): 「요청」 다음에 **「배치」 열**(관리자만 — 이름 링크, 이름 없으면 id 12자, 기록이 지워진 배치는
  링크 없는 「삭제됨 xxxxxxxxxxxx」, 단건 「—」). 배치 자식 행의 체크박스는 **배치 전체 토글**(`batchGroups.ts` — 같은 배치의 불러온
  행이 함께 체크·옅은 배경, 고를 수 없는 배치는 진행 중·끝나지 않은 작업·1000개 초과·요약 없음별 사유 title), 헤더 전체
  선택은 단건만. 툴바 「배치 B개 선택됨(작업 M개 · 성공 scan k개)」(M·k 는 서버 수 — 화면 밖 자식까지), 배치 10개 초과 잠금,
  유령 정리(재실행으로 다시 활성이 되면 선택에서 빼고 알림), 결과 「N개 · 배치 B개(작업 M개) 삭제됨 · …제외」 + 배치마다
  제외 줄(「배치 X: 사유 (작업 abc…)」). 확인 창은 배치 목록(이름·연산·상태·작업 수)·안내 두 줄(목록·필터와 무관하게 전부,
  배치 기록도 지워져 재실행 불가)·사용량 경고 합을 보이고, 연 순간의 자식 수를 `expected_request_count` 로 보낸다. 폭 예산:
  요청 id 10rem → 8rem, 배치 열 6rem, 시각 칸 「 KST」 제거(`kstStampBare`, 머리줄 「생성(KST)」). 단건만 고른 경우의 모든
  문구는 글자 단위로 그대로다. 배치 상세 「배치 삭제」 확인 문구는 「배치 기록만 삭제 — 작업까지는 전체 작업에서 배치 단위로」.
- **검증 1차 지적 반영**(17건 — DB 동시성·API 보안·UI 세 렌즈): CSV 항목 교체(`replace_items`)도 트랜잭션 안에서 배치 행·
  상태를 다시 봐 배치 단위 삭제와 경합하면 404(예전엔 지울 길 없는 고아 항목 + 거짓 200), 잠금 batch_items → batches. 아웃박스
  기존 행 조회를 자식마다가 아니라 묶음마다 한 번(PG 일반 계획의 Seq Scan 이 자식마다 아웃박스를 훑어 1000자식 배치 10연속에서
  트랜잭션이 361 → 747ms 로 늘던 것 → 339 → 317ms). 배치 감사 스냅숏은 자식 id(자식 감사와 중복)부터 줄이고 항목은 남긴다.
  정리 루프의 파드 대기는 그 행의 첫 k8s 스윕부터 잰다(1000자식 배치에서 거짓 「지연」 260건 → 0). `expected_request_count` 는
  JSON 정수만(true·"1"·1.0 422). 배치를 단건보다 먼저 처리해 한 응답이 같은 요청을 「제외」와 「삭제」로 동시에 말하지 않는다.
  포탈: 배치 열 고정 6rem **두 줄**(접두가 같은 이름 구별, 「삭제됨 + id 12자」가 다 보임, ink/70), 목록에서 밀려난 배치는
  「목록에서 사라져」(고를 수 없게 된 것과 나눔), 제외 줄의 작업 id 는 상세 링크, 배치 10개 초과 꼬리말을 짧게(1024·375 툴바
  높이 무변 실측), 불러온 행이 끝나지 않았으면 서버 요약이 0 이어도 묶음 선택 불가, 헤더 전체 선택 이름 「…(배치 제외)」, 문구
  셋(「아직 삭제할 수 없습니다」·요약 없는 묶음 「배치 정보를 확인할 수 없어…」·확인 창 「배치 기록 없음」), 배치 목록·상세의
  기록만 삭제 안내(늘 있는 줄·「삭제됨 xxxxxxxxxxxx」로 보인다는 예고).
- **검증 2차 지적 반영**(19건 — DB 동시성·API 보안·UI): 목록 배치 요약은 배치마다 `LIMIT 1001` 갈래로 세고 넘으면 capped
  (비종단·성공 scan 은 null — 실 PG 배치 밖 성공 scan 1M 위 자식 2만 110.8ms → 0.4ms, data_jobs 전체 Seq Scan 소멸).
  retention `prune_events` 는 PG 에서 `FOR UPDATE SKIP LOCKED`(기다리지 않으니 배치 삭제와 교착하지 않는다 — 실 PG 재현
  스크립트 deadlock → 둘 다 성공). 배치 감사는 넘치면 항목을 「들어가는 만큼(자식 없는 항목 먼저)」 남기고 null 키를 뺀 줄인
  모양 + item_count·items_kept(항목 600개: 0개 → 600개, 1만 개: 0 → 918개). 항목 상한 1만(`batch_delete_too_large`,
  5만 항목 509ms → 3문장 거부). 배치 행·자식 없이 항목만 남은 묶음도 지운다(옛 경합·롤링 업데이트 잔재 — 그 항목이 막던
  단건 삭제도 풀린다). 다른 배치 항목이 자식을 가리키면 새 사유 `batch_child_shared`(배치 단위로 고른 사람에게 「배치 단위로
  선택해 삭제하세요」를 돌려주던 순환 문구). 정리 루프 전역 단계의 원 행 재등장 확인을 묶음 한 번으로(`present_targets` —
  1만 행 틱 1.3s → 0.37s, 나머지 선형 비용은 BACKLOG). 목록 API `batch_id` 필터 + 포탈 `/jobs?batch=`(필터 표시·해제) + 배치
  상세 머리줄·「배치 삭제」 창·「기록 없음」 칸의 링크(오래된 배치의 작업을 찾을 길이 없던 것). 포탈 배치 칸: 고를 수 없는
  배치는 둘째 줄에 사유(「배치 진행 중」·「작업 진행 중」·「작업 1000개 초과」, 체크박스 aria-describedby — hover 전용이던
  것), 긴 이름은 앞 조각 말줄임 + **끝 조각**(「…이관(1차)」·「…(2차)」 구별), 1440px 이상은 12rem 한 줄(1920 행 높이 39px
  균일 — 실측), 「삭제됨」 → 「기록 없음」(그 묶음만 거른 목록 링크), 오른쪽 여백. 판정 순서를 서버와 맞춤(1000개 초과가 끝나지
  않은 작업보다 앞). 포커스를 쥔 배치 체크박스가 폴링으로 잠기면 포커스를 툴바 상태 줄로. 확인 창: 기록 없는 묶음만이면
  「배치 기록도 함께 지워져…」를 그리지 않음, 두 목록에 보이는 머리말. 「단건」 → 「단일 작업」, 생성·갱신 시각 사이 여백
  (2px → 13px), 일반 사용자의 요청 id 칸은 10rem 그대로. 라우트 docstring 에 「모양이 틀린 본문은 유지보수 중에도 422」
  (다른 Pydantic 라우트와 같은 성질 — 수정 없음). 1280 표 래퍼 958/958 유지(실측).
- **검증 3차 지적 반영**(11건 — DB 동시성·API 보안·UI): 인덱스 `idx_requests_batch(batch_id)` → `idx_requests_batch_order
  (batch_id, commit_order)`(만든 뒤 옛 것 DROP, 전수 열거 그물 갱신) + 한 배치의 자식 읽기를 범위 표기(`batch_match` — `batch_id
  >= :b AND batch_id <= :b` + `ORDER BY batch_id, commit_order`)로: PG 가 정렬 키를 상수로 지워 큰 배치에서 UNIQUE(commit_order)
  역방향·Seq Scan + LIMIT 로 테이블 대부분을 훑던 것(실 PG 32만 행: `?batch_id=` 오래된 배치 31.6ms·자식 2만 배치 22~41ms →
  0.02~0.03ms, 일반 계획 동일, 요약 갈래 6ms → 0.3ms). `delete_batch` 상한 판정은 상한 + 1 행까지만(자식 2만 배치 거부 73.6ms
  · 20001행 → 0.4ms · 2행). 목록 요약에 `batch_item_count`(batches.item_count — 항목 1만 초과 배치도 포탈이 미리 잠근다).
  `batch_child_shared` 로 빠진 배치는 같은 호출에서 다른 배치가 지워지면 다시 시도([A, B]·[B, A] 같은 결과, 사슬도 바퀴마다
  풀림). 같은 호출에서 고른 배치가 거부되면 그 자식 id 의 단건 사유(「배치 단위로 선택해…」)를 싣지 않는다. 포탈: 배치 열 폭을
  머리칸이 예약(`w-[6.5rem]` — 첫 배치 행이 폴링으로 들어와도 표 재배치·행 밀림 0), 1440px 이상 12rem 폐지(모든 폭 6rem, 긴
  이름 두 줄), 요청 id 6.5rem·생성 칸 여백 8px — 대상 열 1280 202 → 210px(글꼴을 제대로 띄운 HEAD 208px 이상, 1280~1920 에서
  단일 행이 HEAD 보다 높은 폭 0 — 실측). 잠긴 배치의 포커스 복귀는 같은 행의 요청 링크(행이 없으면 상태 줄), `preventScroll`,
  빈 곳 클릭 뒤엔 옮기지 않음(스크롤 1200px 위치 유지 실측). 「필터 해제」 뒤 포커스는 상태 필터로. 사유 줄 「작업 진행 중」 →
  「미완료 작업 있음」, 「작업 1000개 초과」 → 「삭제 상한 초과」(6rem 한 줄 실측). 옛 용어 「삭제된 배치」 주석 정리.
- 테스트(검증 1차 수정 반영 후): 백엔드 2940 passed(새 저장소·API·목록 요약·오케스트레이터 재생성 불가·add_item·replace_items
  경합, 실 PG 두 커넥션 경합 실증 스크립트 + 수정 범위 실 PG 재실행), vitest 1180 passed(배치 열·묶음 선택·비활성 사유·헤더·유령 정리·필터·상한·결과 조합·확인 창 스냅숏·훅·
  `kstStampBare`), `tsc -b`, 빌드 외부 URL 0, e2e 16 passed(새 2건 — 실 오케스트레이터 배치 + 재스캔 4자식을 한 행 체크로 묶음
  삭제·배치/자식 404·공유 토큰 403·1280 표 래퍼 넘침 없음·375 기하, 배치 기록만 지운 묶음 「삭제됨」 삭제).
- 테스트(검증 2차 수정 반영 후): 백엔드 2953 passed(요약 상한·문장 모양, prune SKIP LOCKED, 감사 부분 항목·줄인 모양, 항목
  상한, 항목만 남은 묶음, batch_child_shared, present_targets·전역 단계 문장 수 고정, batch_id 필터), vitest 1190(라우터
  로그아웃 1건은 알려진 부하 flake — 단독 18 passed; 새: 사유 줄·aria-describedby, 앞·뒤 조각 이름, capped, 배치 필터·해제·
  「기록 없음」 링크, 포커스 이동 2건, 확인 창 머리말·기록 없는 묶음 안내, 요청 칸 폭), `tsc -b`, 빌드 외부 URL 0, e2e 16
  passed(배치 상세 → 거른 목록 → 필터 해제, 「기록 없음」 링크 → 거른 목록에서 삭제). 실 PG 재측정: 요약·교착·감사·항목
  비용·정리 루프 틱(검증 스크립트 재실행).
- 테스트(검증 3차 수정 반영 후): 백엔드 2963 passed(인덱스 교체·기배포 DB 경로·필터 문장 계획, 상한 + 1 읽기·판정 순서,
  항목 수 요약, batch_child_shared 재시도(두 순서·사슬·진전 없음 멈춤), 거부된 배치 자식의 단건 사유 접기) + 수정 범위 실 PG16
  163 passed, vitest 1194 passed(항목 상한·사유 줄 문구, 배치 머리칸 예약 폭, 포커스 복귀 3건(같은 행 링크·상태 줄·빈 곳 클릭 뒤
  무변) preventScroll, 「필터 해제」 뒤 포커스), `tsc -b`, 빌드 외부 URL 0, e2e 16 passed(배치 열 폭 = 104px · 1920 에서도 같음
  · 배치 행 없는 화면에서도 같음).
- **검증 4차 지적 반영**(7건 — DB·UI): PG 세션 **jit=off**(`db.py` 연결 직후 `SET jit = off`, 재연결 공용, 실패는 삼키고 연결 유지 — 시작 옵션은
  PG 10 이하·풀러에서 모든 연결을 FATAL 로 만들어 쓰지 않는다, URL options 가 jit 를 말하면 그 값): 목록 요약의 배치당 UNION ALL 갈래가 문장 비용을 JIT 임계 위로 올려 쪽에 큰 배치 50개가
  섞인 관리자 목록 GET 이 5.7초, 그동안 /readyz 5.5초 대기(readinessProbe 실패) → 0.23초 · /readyz 9ms(실 PG16 재측정).
  포탈 배치 칸은 **상태와 무관하게 두 줄 이하** — 막히면 사유 줄이 뒤 조각(이제 text-xs)·「기록 없음」의 id 줄을 대신한다
  (긴 이름 배치가 Running → Completed 폴링에 59 → 43px 로 줄어 표가 최대 160px 움직이던 것 → 0, 1280~1920·375 실측). 배치
  머리칸 예약 폭 = 6.5rem + 1px(UA 왼쪽 여백 — 104px 은 링크 칸 105px 보다 짧아 첫 배치 행이 열을 넓혔다). 막힌 체크박스의
  설명에 처방까지(사유 줄 안 sr-only — 「삭제 상한 초과 — 작업이 1000개 또는 항목이 10000개를…」). 확인 대기(PreviewReady)
  배치는 「배치 확인 대기」·「배치 상세에서 확인하거나 취소한 뒤…」(「배치 진행 중 · 끝난 뒤에」였다). 「필터 해제」는 키보드로
  눌렀을 때만 상태 필터로 포커스(마우스엔 select 의 :focus-visible 링이 남았다), 칩 title = 이름 + id. 규칙 줄을 줄여 375·414
  툴바 184/168 → 168px, 768 은 HEAD 와 같은 152px(한 줄).
- 테스트(검증 4차 수정 반영 후): 백엔드 2967 passed(세션 jit=off SET·실패 시 연결 유지·재연결 재적용·URL 의 jit 명시 존중·sqlite
  무변), vitest 1196 passed(칸 두 줄 구조 — 막힘 ↔ 고를 수 있음 전이, 뒤 조각 text-xs, 설명 = 사유 + 처방, 확인 대기 사유,
  필터 해제 키보드/마우스 포커스, 칩 title, 머리칸 폭 클래스, 사유 한 줄 폭), `tsc -b`, 빌드 외부 URL 0, e2e 17 passed(새 1건
  — 목록 응답만 흉내 내 1280·375 에서 Running → Completed → Running 전이 전후 행 높이·아래 행 y 동일, 배치 열 폭이 배치 행
  유무와 **정확히** 같음, 사유 줄 말줄임 없음, 규칙 줄 375 ≤ 2줄·768 1줄; 옛 머리칸 폭·세 줄 칸으로 되돌리면 각각 실패함을
  확인). 기존 E7 배치 열 단언도 「≤ 1px」 → 정확히 같음·105px.

- 최종 전체 회귀(jit 를 시작 옵션 → 연결 직후 SET 으로 바꾼 뒤): 백엔드 2968 passed.

배포: 테스트베드 **d170**(dms-api·dms-controller — 잡 이미지·에이전트 d158 그대로, guard-images 통과). migrate initContainer 가
인덱스 교체를 적용(`idx_requests_batch_order` 존재 확인), API 세션 `SHOW jit` = off.

실증(2026-10-11, 이 실증용 일회용 배치 P1~P5 만 — 기존 배치·dangling 묶음 무접촉):
- 권한: 공유 토큰 403 `admin_session_required`, 일반 사용자(alice) 403 `admin_required`, 기대 자식 수가 틀린 배치는
  `batch_changed` 로 건너뜀(무변).
- 실 Chrome(1280, 관리자): 「배치」 열 — 재스캔으로 자식 4개인 P1 은 이름 링크(앞 조각 + 끝 조각 두 줄), 배치 상세에서 기록만
  지운 P2 는 「기록 없음 290234aabc4c」, 확인 대기 P3 는 체크박스 잠김 + 「배치 확인 대기」 사유 줄. P1 한 행 체크 → 자식 4행
  전부 체크, 툴바 「배치 2개 선택됨(작업 5개 · 성공 scan 4개)」, 확인 창(배치 2개 목록·전부 삭제 안내·사용량 경고) → 「5개 영구
  삭제」 → 200 `deleted_batches` 2(P2 `dangling: true`), 「배치 2개(작업 5개) 삭제됨」, 행 5개 사라짐. 표 래퍼 958/958, 375 문서
  넘침 0(표는 래퍼 안 가로 스크롤), 콘솔 오류 0.
- 일관 삭제: P1·P2 의 batches·batch_items·자식 요청·잡 행 0, 배치 감사 1행씩(스냅숏 = 배치 행·자식 id·항목 / `dangling: true`)
  + 자식마다 요청 삭제 감사, 요청 이벤트 0, 배치 GET 404, 정리 대기열 pending 0·stalled 0, P1 잡 결과 폴더 4개 → 없음,
  `.dms-trash` 비어 있음(root 0700), k8s 잔여물 0.
- 서버 게이트: 확인 대기 P3 → `batch_not_deletable`(무변), 취소 직후 → `request_recently_finished`, 정지 창 뒤 삭제. 막 끝난
  P4 → `request_recently_finished`, 70초 뒤 삭제. P5 삭제. 끝에 5개 배치 전부 행 0·배치 감사 1건씩·결과 폴더 없음·정리
  대기열 0, 지운 배치 id 로 요청이 다시 생기지 않음(오케스트레이터 여러 틱 뒤 0).
- 범위 밖 관찰: 배치 상세 「배치 삭제」(기록만, `batches.delete`)는 감사 행을 남기지 않는 기존 관례 그대로다.

### ✅ 작업(요청) 선택 삭제 — DB·결과 파일·파드·로그 일관 삭제 — **완료·실증**(2026-10-09, d169)

사용자 요청: "포탈에서, 작업 목록에서 선택적으로 삭제하는 기능을 추가하고 싶어. 상태가 완료된 작업만 삭제를 허용할 예정이고,
삭제할때 시스템 전체적으로 일관되게 삭제하는게 중요해. 예를 들면 해당 작업과 관련된 아티팩트 및 로그들도 db정보와 함께
삭제되어야겠지." 사용자 결정: 종단 요청 전부(Succeeded·Failed·Rejected·Conflict·Cancelled — 진행 중·ConfirmPending 불가),
**관리자만**, scan 도 삭제 가능(확인 창에 사용량 분석 경고), **배치 자식은 개별 삭제 불가**. 설계 열린 질문 5개는 권장안으로
확정: 삭제된 배치의 자식은 계속 불가(BACKLOG), 조용한 창 60초, root 잡에 특권 세션 추가 요구 없음, 기존 누수(pod-gc 창·
Aborted vcjob·빌드 삭제 docstring)는 BACKLOG, 옛 base 사본은 경고만.

- **DB 는 API 가 한 트랜잭션으로 즉시**(`repositories/request_purges.py` `delete_terminal`, 설계 D1): 게이트(요청 종단 ∧
  `batch_id IS NULL` ∧ batch_items 비참조 ∧ 잡 전부 종단 ∧ 요청·잡 마지막 갱신 후 `DMS_REQUEST_DELETE_QUIET_SECONDS`) →
  requests → data_jobs 행 잠금(PG FOR UPDATE) → 7개 테이블(requests·results·plans(job_id NULL plan 포함)·data_jobs·
  state_transitions 3종·events·scan_report_digests) DELETE → 마지막 CAS DELETE(지면 전부 롤백, `request_not_deletable`) →
  **정리 아웃박스** `request_purges`(잡 id·phase_refs·artifact_uri·삭제 시점 base) + `audit_log('request','delete')` 1행
  (32 KiB 상한 스냅숏 — 요청·결과·전이 actor·잡 실행 신원 4키·run_as_root, diag_logs·요약 원문 제외, 넘치면 전이부터
  자르고 끝내 뼈대·id 만). 커밋 한 번으로 목록·상세·잡·아티팩트·로그·사용량·지표가 동시에 일관된다 — 읽기 경로에 「삭제
  중」 필터 0. FK 가 0건이라 삭제 목록이 곧 일관성의 전부다 — `PURGED_TABLES`/`PURGE_EXEMPT_TABLES` 와 스키마 전수 열거
  테스트(`test_request_delete_covers_every_reference_table`)가 새 테이블의 누락을 잡는다.
- **API**(`api/routes_request_purge.py`): `POST /api/admin/requests:delete` — **세션 관리자만**(공유 토큰 403
  `admin_session_required` — 컨펌·취소 기록과 root 산출물을 없애는 증거 삭제라 빌드·레지스트리 삭제와 같은 경계), 유지보수 503,
  1..200건(422 `empty_selection`·`delete_selection_too_large`), 중복 접기, 형식 오류 id 는 `request_not_found`(존재 오라클
  없음), **부분 성공**(deleted[].job_ids / skipped[].reason / purge_pending, 전부 skipped 여도 200). `GET
  /api/admin/request-purges`(조회 — 토큰도 됨): pending·stalled·oldest·items 50 — 정리의 유일한 운영 표면. api 는 FS·k8s 무접촉.
  artifact base 잠금 = 잡 + 정리 대기(force 없이 정리 중 base 가 바뀌지 않게).
- **컨트롤러 `request-purge` 루프**(`request_purger.py`·`purge_runner.py`·`artifact_trash.py`, 기본 15초): 아웃박스 행을
  `k8s` → `files` → `purging` → finish 로 멱등 수렴. k8s: **전체 job_id 로 확인된 객체만** 지운다 — 라벨 `dms.io/job-id`
  Pod·vcjob + launcher(`volcano.sh/job-name in (ref·라벨 vcjob ∪ 결정적 이름 6개)` 로 찾되 소유 vcjob(ownerReference uid)이
  이 잡의 라벨 vcjob 이거나 이미 없는 고아일 때만 — launcher 엔 dms 라벨이 없다). 기록된 ref 는 그 잡의 DMS 명명일 때만
  받아(`parse_ref` — 변조 행이 제어면 파드를 가리키는 것을 거른다, 거른 ref 는 `purge_ref_rejected`) launcher 를 찾을 이름
  후보로만 쓴다. 삭제 후 다시 세어 **Terminating 포함 0** 이 아니면 파일로 넘어가지 않는다(종료 중 launcher 가 디렉터리를
  다시 만든다; 10분 넘으면 `purge_waiting_pods`).
  files: cap 없는 제어면 root 는 요청자 소유 0755 phase 를 못 지우므로(실측 EACCES) `<base>/<job_id>` 를 `<base>/.dms-trash/
  <job_id>`(root 0700, 같은 FS) 로 **renameat 만** 한다(base fd·fstat 검사, phase 안으로 들어가지 않음). purging: 전역 1개의
  단명 **purge 파드**(root + DAC_OVERRIDE·FOWNER 만, base 볼륨 하나, SA 토큰 없음, 읽기 전용 루트 fs, 고정 스크립트 + positional
  이름 — 이름을 전부 먼저 검사하고 하나라도 틀리면 아무것도 지우지 않음, `rm -rf --one-file-system` 은 이름마다 끝까지 시도
  하고 하나라도 실패면 마지막에 exit 1, 앞선 파드가 못 지운 행은 다음부터 혼자 실림, 노드 = 지금 base 를
  writable 로 보고한 신선 노드 − 배치 제외·cordon·스케줄 불가)가 trash 를 비운다. 완료는 파드 상태가 아니라 FS 재확인(base·
  trash 둘 다 없음) → finish(늦게 들어온 events·digest·전이 최종 scrub + 행 삭제, 원 행이 되살아났으면 no-op) + `request_purged`.
  포기 없음 — 백오프(min(15s×2^n, 900s)) + last_error 로 지연 표면화. **「DB 에 없는 디렉터리 = 고아」 추론 금지**(아웃박스가
  가리키는 job_id 만), 옛 base 는 열지도 지우지도 않고 `artifact_left_at_old_base`, 지운 id 가 DB 에 다시 있으면
  `purge_target_still_present`(k8s·FS 무접촉). 모든 purge 이벤트는 request_id=NULL. RBAC 변경 없음.
- **ARCHITECTURE §7 root 제어면 규칙 13 개정**: 컨트롤러의 유일한 FS 변경은 `.dms-trash` mkdirat 과 `<job_id>` renameat 이고
  실제 삭제는 purge 파드(규칙 12 — 제어면이 아니고, 이미 도는 잡 launcher 보다 엄격히 약하다). `src/dms` 의 셸·subprocess·
  shutil·os.access·chown·chmod 0건과 정리 모듈의 unlink·rmdir 0건을 `tests/test_control_plane_static.py` 가 AST 로 고정.
- **선행 보강**(삭제가 새로 여는 경합을 구조적으로 닫음, 설계 D9): stepper — `set_phase_ref` 가 행 부재면 False(PG 행 FOR UPDATE
  로 삭제 트랜잭션과 직렬화), 네 제출 경로가 그때 방금 만든 ref 를 terminate + `submitted_for_deleted_job`(terminate 실패면
  error), `_reclaim_if_terminal` 도 행 부재면 회수, 행 없는 잡의 `step_error` 는 request_id=NULL. planner — emit 을
  `data_jobs.create_plan_and_job`(요청 행 잠금 + plan·job INSERT + 조건부 Pending→Planned 한 트랜잭션, 지면 전부 롤백)으로,
  멱등 분기는 `requests.mark_planned_if_pending` — 삭제된 요청에 잡을 만들어 실행하던 길과 함께 **취소↔planner 경합(Cancelled
  → Planned 부활)도 닫혔다**(BACKLOG 🔍 항목 갱신). 사용량 digest `put` 은 잡 행이 있을 때만.
- **포탈**: 작업 목록(관리자만) 체크 열 — 종단·단건만 활성(진행 중·배치 항목은 disabled + 이유 title), 전체 선택(불러온 쪽 전부,
  indeterminate), 필터 변경·폴링으로 사라진 행은 선택에서 빠짐, 200개 초과면 잠금. 툴바(자리 예약 — 표가 뛰지 않음)에
  「N개 선택됨(성공 scan M개)」/「N개 삭제됨 · M개 제외」+ 항목별 사유, 정리 현황 「결과 파일·파드 정리 중 N건 · 지연 M건」
  (+ 바 아래 「정리 지연: 사유」). 확인 창(`DeleteRequestsDialog`): 연 순간 선택을 스냅숏, 개수·연산별·앞 10건, 함께 지워지는 것, **스토리지의 실제
  데이터는 건드리지 않음(실행 취소가 아님)**, 성공 scan 이 있으면 사용량 분석 경고, 「되돌릴 수 없음을 확인」 체크 뒤에만
  「N개 영구 삭제」. 요청 상세는 404 면 「요청을 찾을 수 없습니다 — 삭제됐거나 볼 수 없는 요청입니다」 화면(재시도 없음, 요청
  폴링·포커스 재조회·잡 조회 중지). 삭제 성공 시 지운 요청·잡 캐시 제거 + 목록·정리 현황·사용량·잡 통계·감사·artifact-base
  무효화를 기다린 뒤 결과 표시. 덤: 상태 필터에서 요청 상태가 아닌 Previewing·ConfirmPending 제거(고르면 늘 0건이던 결함).
- 사유 코드(양쪽 등록): `request_not_deletable`·`request_job_active`·`request_recently_finished`·`batch_child_not_deletable`·
  `delete_selection_too_large`·`purge_k8s_failed`·`purge_waiting_pods`·`purge_base_unavailable`·`purge_base_unsafe`·
  `artifact_dir_unexpected`·`purge_detach_failed`·`purge_no_node`·`purge_pod_failed`·`purge_target_still_present`·
  `purge_row_invalid`·`purge_failed`(2차 반영으로 `request_delete_failed`·`purge_pod_stuck`, 3차로 `purge_entry_failed` 추가), `request_not_found`·
  `job_not_found`·`admin_session_required` 문구 갱신.
- 스키마·설정: 새 테이블 `request_purges`(새 테이블이라 `_ensure_columns` 불필요) + 인덱스 `idx_data_jobs_request`·
  `idx_plans_request`·`idx_batch_items_request`(전수 열거 그물 갱신). env `DMS_REQUEST_DELETE_QUIET_SECONDS`(60, api, 음수 기동 거부)·
  `DMS_REQUEST_PURGE_INTERVAL_SECONDS`(15, controller, 1 미만 기동 거부) — `deploy/k8s/20-config.yaml` 에 기본값 그대로.
  운영 runbook 은 `deploy/README.md` §12(지연 사유별 조치, Terminating 파드 강제 삭제 판단, `.dms-trash`, 정리 대기 중 롤백 금지).
- **구현 중 설계에서 바뀐 것**: (1) 정리 루프는 실행 어댑터 대신 purge_runner 의 자기 클라이언트로 지운다(먼저 나열해야
  `k8s_deleted` 를 정확히 센다) — `KubernetesClient.list_vcjob_briefs`(Terminating 표시·uid, CRD 404 는 빈 목록이 아니라
  예외)와 `list_pod_briefs` 의 `deleting`. (2) 틱 순서는
  끝난 purge 파드 수거·실패 귀속 → 행 단계 → 새 파드·완료 판정(반대면 pending_trash 가 풀린 새 사본을 「파드가 못 지운 것」으로
  오인 — 테스트가 잡음). (3) 새 사유 `purge_row_invalid`(깨진 아웃박스 행 — 진행하면 위험)와 경고 `artifact_reappeared`(떼어낸 뒤
  base 에 다시 생기면 k8s 단계부터). (4) purge 파드 Pending 600초·이미지 pull 실패 등은 즉시 실패로 접는다(activeDeadlineSeconds
  는 스케줄 전 파드엔 발화하지 않는다). (5) `finish` 는 원 행 재출현을 트랜잭션 안에서 다시 보고, 같은 id 재삭제(DB 복원 뒤)는
  아웃박스 행을 갱신(잡 열쇠 합집합 — PK 충돌 500 대신). (6) planner 경합 테스트는 `tests/test_planner.py` 에 둔다.
- **검증 지적 반영(1차, 2026-10-09)** — 13건(fs-k8s 2·db-api 2·ui 9): (a) purge 스크립트가 `set -e` 로 첫 rm 실패에서
  멈춰 정렬상 뒤 이름이 시도조차 안 되고, FS 기반 귀속이 같은 파드의 무고한 행까지 같은 백오프로 영영 묶었다 → 이름마다 끝까지
  시도 + 마지막 exit 1, `purge_pod_failed` 행은 다음부터 혼자 실림(실 sh 로 재현·고정). (b) k8s 스윕이 결정적 이름·ref 이름
  (job_id[:12])으로 지워, 접두가 같은 변조·복원 아웃박스 행이 살아 있는 다른 잡의 launcher·worker·vcjob 을 죽일 수 있었다
  (target_still_present 는 전체 id 비교) → 전체 id 확인(라벨, launcher 는 소유 vcjob 의 라벨·uid — 파드 나열 **뒤** 조회라
  살아 있는 주인을 놓치지 않는다), 이름으로는 아무것도 지우지 않음. DB 쪽 접두 가드(`substr(job_id,1,12)`)는 넣지 않았다
  — 인덱스를 못 타는 전체 스캔이 행·틱마다 돌고, k8s 확인이 이미 정확하다. (c) `batch_items.request_id` 인덱스 누락(게이트가
  행 잠금을 쥔 채 요청마다 전체 스캔) → `idx_batch_items_request`. (d) 확인 창 사용량 경고가 요청 **상태**로 판정해 취소 경합의
  「요청 Cancelled · scan 잡 Succeeded」(사용량 분석은 잡 상태를 본다)를 놓쳤다 → 목록 API 에 `has_succeeded_scan`
  (`data_jobs.usage_scan_request_ids` — 사용량 분석과 같은 조건). (e) 포탈: 진행 중 주 버튼 disabled 로 포커스가 <body> 로
  떨어짐 → aria-disabled + 가드, 성공해 닫히면 트리거가 잠겨 <body> → 툴바 결과 줄(tabIndex -1)로 / 같은 틱 두 번 클릭이 POST
  2회 + 「0개 삭제됨」 → 동기 ref 가드 / 새 제출에 밀려 선택이 말없이 줄던 것 → 「N개는 목록에서 사라져 선택에서 뺐습니다」 /
  선택 불가 사유가 hover title 뿐 → 미선택 안내가 두 규칙을 다 말함(ink/70 — text-muted 3.54:1 대비 미달도 함께) / 폴링 오류
  복구 뒤 전체 선택 칸 indeterminate 소실 → 콜백 ref / 한국어 낱말 중간 줄바꿈 → break-keep, 지연 사유는 바 아래 한 줄
  (넓은 화면에서 툴바가 두 줄로 접히던 것) / `maintenance_mode` 문구가 「새 작업 제출」만 말함 → 「작업 제출·삭제·빌드 같은
  변경」. CLAUDE.md 의 공유 토큰 목록·참조 테이블 규칙 한 줄은 서브에이전트가 고칠 수 없는 파일이라 오케스트레이터 몫으로 남겼다.
- **검증 지적 반영(2차, 2026-10-09)** — 10건(fs-k8s 2·db-api 2·ui 6): (a) 끝나지 않는 purge 파드(죽은 노드의 Running·
  Terminating 고착, D 상태 rm 으로 데드라인 미집행)가 「진행 중」으로만 보여 그 뒤의 모든 정리가 last_error 없이(stalled 0·
  이벤트 0) 멈췄다 → `list_purge_pods` 가 모든 파드의 나이를 보고 데드라인 + 유예(3600 + 600초)를 넘긴 미종료 파드를 stuck
  으로, 그 뒤에 막힌 행(trash 항목이 있는 due 행)을 새 사유 `purge_pod_stuck` 으로 defer(이벤트 행마다 1회). 파드는 지우지도
  하나 더 띄우지도 않는다(운영자가 노드 확인 후 force — runbook 행 추가), 파드가 사라지면 표시를 거둔다. (b) `due()` 가 삭제 순이라
  k8s 단계에서 오래 기다리는 행 20개가 매 틱 상한을 채워 새 삭제가 시작조차 못 했다 → 재시도 시각 순 + 지연이 된 대기 행의
  재확인 간격 = 기다린 시간의 1/10(상한 300초). (c) 잠금 없이 상태를 읽은 종단 전이(finalize_from_job·set_state_with_result)가
  삭제 커밋 뒤에 쓰면 0행 UPDATE 위에 전이·results 가 커밋돼 영구 고아(지표 plan_rejected 가 읽음)가 됐다(조용한 창이 유일한
  가드, 창 0 이면 무작위 경합 3,664회 중 66건) → `_apply_state`·`set_job_state` 가 PG 행 잠금 + UPDATE 영향 행 수 확인(0 이면
  KeyError 로 전부 롤백), `finish` 가 results 도 scrub. (d) 일괄 삭제 중 한 항목의 DB 오류가 응답 전체를 500 으로 만들어 이미
  지운 항목을 숨기고 뒤 항목을 건너뛰었다 → 그 항목만 새 사유 `request_delete_failed` 로 제외하고 계속, 깊게 중첩된 변조 JSON 의
  RecursionError 도 깨진 JSON 으로. (e) 포탈: 부분 성공 때 목록 재조회 렌더가 onDeleted 의 선택 비우기를 덮어 결과 요약 대신
  「2개 선택됨 · 1개는 목록에서 사라져…」가 뜨고 제외된 행이 체크된 채 남았다(실 브라우저에서만 재현) → 유령 정리 함수형 갱신 +
  삭제 결과가 떠 있는 동안 「사라짐」을 세지 않음(e2e 로 고정 — jsdom 은 재현 못 함) / 414~768px 에서 긴 미선택 안내가 두 줄로
  접혀 첫 체크에 툴바가 104→56px 로 줄며 표가 튐 → 상태 줄은 lg 미만에서 늘 자기 행 + 두 줄 높이 예약, 선택 규칙은 늘 있는 별도
  줄 / 배치 자식 안내가 없는 삭제 경로(「배치 화면에서 관리」)를 가리킴 → 「배치를 지워도 작업 기록은 남습니다」(배치 삭제 창도
  같은 사실을 말함) / 삭제 POST 진행 표시 없음 → 「삭제 중…」(버튼·role=status) + 창 aria-busy / 문구: 조용한 창 숫자 제거(「잠시
  뒤에」), 「실패 로그 박제」→「실패 시 보관한 로그」, 툴바 이름 「작업 일괄 처리」 / 375px 에서 대상 열이 두 글자 폭 → 최소
  8rem(넘치면 표 가로 스크롤). CLAUDE.md 두 줄(공유 토큰 목록에 작업 삭제, 요청·잡 참조 테이블은 삭제 목록에도)은 이번에도
  서브에이전트 권한 밖이라 적용할 패치만 준비했다.
- **검증 지적 반영(3차, 2026-10-09)** — 4건(backend 2·ui 2): (a) 파드 수준 실패(레지스트리 순단의 ImagePullBackOff·
  Pending 상한·생성 실패)가 실린 행 전부를 `purge_pod_failed` 로 몰고, 1차의 「실패 행은 혼자」 규칙이 그 행들을 한 행씩
  직렬로 되돌렸다(20행 = 파드 21개·42틱, 새 삭제도 그 뒤에 섬) → 귀속을 둘로: 근거가 있을 때만 새 사유 `purge_entry_failed`
  (끝난 상태로 끝난 파드에서 마지막으로 지워진 이름보다 앞에 남은 이름 + 그 바로 뒤 첫 남은 이름 — 스크립트가 순서대로
  지우고 실패해도 계속하므로, 끊긴 파드의 시도조차 못 한 뒷이름은 근거가 아니다), 그 밖은 `purge_pod_failed` 로 표시·이벤트만
  남기고 계속 묶어 싣는다. 혼자 갈 행은 묶을 행이 없을 때 가고(맨 앞이라고 새 삭제 묶음을 세우지 않는다) due 5분이 넘으면
  먼저(굶김 상한), 혼자 간 파드에서 또 남으면 혼자 남는다. runbook 의 `purge_pod_failed` 행(「다른 요청은 끝나고 이 요청만
  혼자」가 이미지 pull·Pending 에선 거짓)을 고치고 `purge_entry_failed` 행 추가, BACKLOG 의 거대 트리 항목에 「정렬상 첫
  이름이면 근거가 없다」 한계를 적었다. (b) 일괄 삭제 응답의 정리 대기 건수(`pending_count`)가 항목별 격리 밖이라 DB 가
  도중에 끊기면(재연결 실패) 이미 지운 항목을 500 뒤에 숨겼다 → 세지 못하면 `purge_pending: null`(모름 — 포탈은 이 값을
  읽지 않는다, 타입 `number | null`). (c) 포탈: 360~393px 에서 삭제마다 나타나는 「결과 파일·파드 정리 중 N건」이 버튼 행에
  끼어 「선택 해제」가 다음 줄로 밀려 툴바가 128↔174px 를 오가며 표가 손가락 밑에서 튐 → 정리 자리를 늘 렌더(lg 미만은
  맨 아래 자기 행·한 줄 예약, lg 이상은 버튼 앞) + 두 버튼을 줄바꿈 없는 한 덩어리로(320~768px 툴바 152px 고정, lg 이상
  80px 고정 — 드문 「정리 지연: 사유」 줄만 알림으로 늘어난다). (d) 창이 열린 동안 폴링이 선택한 행을 모두 목록에서 지워
  「선택 삭제」가 잠긴 뒤 닫기·Esc 로 닫으면 포커스가 <body> 로 떨어짐 → 트리거가 잠겨 있으면 성공 때처럼 툴바 결과 줄로.
- 남은 일(BACKLOG): 보존 정책(자동 만료), 단건 삭제 버튼, 삭제된 배치의 자식, 지표 박제, 정리 이벤트 뷰어, pod-gc 200건 창 고착,
  Aborted vcjob TTL 비회수, 빌드 삭제 docstring 거짓 전제, pod-gc·취소의 ref 미검증 terminate, 요청 삭제 잔여 위험(노드 분할 +
  force 삭제 → 행 없는 디렉터리 등).

테스트: 백엔드 전체 2858 passed(새 파일 9개 241건 — 라우트·원자성·전수 열거 그물·trash FS·purge 파드 계약·실 sh 스크립트·
k8s 스윕·루프·stepper 삭제 경합, 그리고 planner 경합·digest·base 잠금·설정·배선·마이그레이션 계약 확장; `test_rollout_runner`
의 파드 흉내에 `deletion_timestamp=None` 보강 — 실 V1ObjectMeta 는 늘 가진 속성), 프런트 vitest 1136
(알려진 부하 플레이크 router 로그아웃 1건은 단독 재실행 통과) + tsc + 빌드(`dist/index.html` 외부 URL 0), e2e 11 passed(새 E7 2건 —
UI 삭제 → 행·상세 소멸 → 정리 대기 0 수렴, 공유 토큰 403·무변화). 검증 지적 반영(1차) 뒤: 백엔드 2866 passed(실 sh
스크립트의 실패 이후 계속·혼자 싣기·접두 형제 잡 무접촉·소유 uid 경합·목록 has_succeeded_scan 회귀 테스트), vitest 1141
(포커스·같은 틱 두 번 클릭·선택 빠짐 알림·indeterminate 복구·잡 상태 기준 경고), 빌드 외부 URL 0, e2e 11 passed(E7 에
「삭제 후 포커스 = 결과 줄」 실 브라우저 단언 추가). 검증자 탐침 3건(무고한 행 정체·접두 형제 파드·접두 형제 vcjob)이
이제 재현되지 않는다. 검증 지적 반영(2차) 뒤: 백엔드 2877 passed(stuck 파드 표면화·굶김·재시도 순서·대기 간격 상한·경합 상태
쓰기 롤백·PG 행 잠금 문장·finish 의 results scrub·항목별 DB 오류·깊은 중첩 JSON — 각각 옛 코드에서 빨간불 확인), vitest
1145(진행 표시·문구·상태 줄 구조), 빌드 외부 URL 0, e2e 13 passed(E7 에 부분 성공 경합·툴바 높이(414·768·1280)·375 대상 열
— 옛 코드에서 둘 다 검증자 증상 그대로 실패). 검증자 PG 탐침: 종단 전이↔삭제 경합 결정적 재현 PASS(results 0), 무작위
스트레스 60초(조용한 창 0) 3,291건 삭제에 고아 0(이전 results 66건). 검증 지적 반영(3차) 뒤: 백엔드 2882 passed(파드 수준
실패의 묶음 유지·끊긴 파드의 귀속·근거 판정 단위·혼자 갈 행의 굶김 상한·DB 장애 중 응답 200), vitest 1148(잠긴 트리거의 포커스
복귀 2건 — 옛 코드에서 빨간불 확인, 정리 자리 구조), 빌드 외부 URL 0, e2e 14 passed(E7 에 정리 대기 0·1·200건 툴바 높이
(360·375·393·1280)·두 버튼 한 행). 검증자 탐침 2건(직렬 회복 — 이제 파드 1개·2틱, 장애 중 500 — 이제 200)이 재현되지 않는다.

화면 다듬기(마지막 검증 낮음·미세): 정리 상태 줄을 모든 폭에서 자기 행(1024~1150px 에서 선택 시 툴바가 두 행으로 접혀 28px
튀던 것), 제외 사유는 사유별 한 줄(「사유 (N개: 앞 3개 id 외 K개)」 — 대부분 제외되면 표가 한두 화면 밀렸다), 하나도 안 지워지면
「삭제된 작업 없음 · N개 제외」, 확인 창 진행 문구는 보조기기 전용(「삭제 중…」 두 번 보이던 것)·미리보기 목록 높이 상한(375px 에서
경고 문구가 화면 밖). 최종: 백엔드 2882, vitest 1150(router 플레이크 1건 단독 재실행 통과), 빌드 외부 URL 0, e2e 14 passed.

배포: d169(빌드 / 커밋 359a856) — dms 이미지만(정리 파드는 기존 잡 이미지 사용). 릴리스 dms-api·dms-controller(migrate
initContainer 가 request_purges 테이블·인덱스 생성), 오버레이 dms newTag d169(가드 통과).

실증(테스트베드, 일회용 요청만 — 기존 데이터 무접촉):
- 사전: 결과 폴더 `<job_id>` 173개 전부 0:0 755, `.dms-trash` 없음, k8s 기준선(파드 105·vcjob 56) 기록.
- 케이스: A scan(mason → 실행 신원 alice, 비 root — phase 가 alice 10001 소유), B scan(root, 전부 0:0), C sync(alice, 미리보기 →
  컨펌 → 성공, preview·execution 둘 다 alice 소유), D rm(미리보기 후 취소), E sync(목적지 부모 쓰기 불가로 거부 — 결과 폴더 없음,
  Error preflight 파드), F rm(ConfirmPending — 진행 중). 일반 사용자의 scan·rm 은 원래대로 403 operation_admin_only.
- 권한: 공유 Bearer 토큰 → 403 `admin_session_required`, alice 세션 → 403 `admin_required`, 행 무변화.
- 실 Chrome(/jobs, mason): F·기존 배치 항목 체크박스 disabled + 이유 title, 「5개 선택됨(성공 scan 2개)」, 확인 창(5개, sync 2 ·
  scan 2 · rm 1, 성공 scan 2개 사용량 경고, 스토리지 데이터 무접촉, 되돌릴 수 없음 확인) → POST 200 deleted 5·skipped 0 → 「5개
  삭제됨」, 5행 목록에서 사라짐, 지운 요청 상세는 「요청을 찾을 수 없습니다 — 삭제됐거나 볼 수 없는 요청입니다」.
- 커밋 직후 DB(api 파드 읽기 전용 SELECT): 5건 모두 requests·results·plans·data_jobs·events·전이·digest 0, audit_log
  ('delete') 1건씩(actor mason, 스냅숏에 요청 payload·run_as_root·잡별 identity(username·uid·gid·privileged)·전이 actor).
- 수렴(1~2분): request-purges pending 0, 지운 잡 `<job_id>` 와 `.dms-trash/<job_id>` 전부 부재(alice 소유 phase 포함),
  `.dms-trash` root 0700 비어 있음, 지운 잡의 preflight 파드·vcjob·Error 파드 0, purge 파드 0. `request_purged` 이벤트 5건
  (request_id NULL, outcomes deleted 4·absent 1(E), k8s_deleted 3·3·6·1·0). 사용량: `dms_test/src` scan 5 → 3건, 최신이 이전 scan.
- 정지 창: F 를 취소 직후 삭제 → skipped `request_recently_finished`, 70초 뒤 → deleted, 수렴 후 결과 폴더 수 173(기준선).
- 무관 객체 무접촉: 기준선 대비 사라진 다른 잡의 vcjob·launcher 는 Volcano TTL(86400s) 회수, api·controller·빌드 파드는 롤아웃·
  빌드 정리 — 지운 잡 외 요청(예: 92ce91b8)과 그 결과 폴더는 그대로.

### ✅ 릴리스 태그 목록 결함 6건(레지스트리 404·tags null·페이지 나눔·익명 토큰·새로고침·순서) — **완료·실증**(2026-10-08, d168)

사용자 보고: "프로덕션에서 포탈에서 이미지 빌드했는데 릴리즈에 해당 이미지 버전이 목록에서 안보여" → 점검(3갈래 조사 +
가짜 레지스트리 재현) 중 사용자가 다시 시행해 정상 확인 — "기존 소스 그대로, 함께 확인된 결함 중 R2·3·4·5·8·10 만 해결,
HTTP 관련은 건드리지 마". 그래서 조회 주소(`http://{registry}/v2/…`)·리다이렉트·프록시·타임아웃은 그대로다.
- **R2 레지스트리가 아닌 404**(`registry.py`): 예전엔 모든 404 를 「리포 없음 = 태그 0개」로 접어, 웹서버·ingress 기본
  백엔드의 404 면 경고 없이 빈 목록 + 실제로 있는 태그 제출이 422 `unknown_tag` 였다. 이제 []는 레지스트리 자신의 404
  (`Docker-Distribution-Api-Version` 헤더 또는 `NAME_UNKNOWN`/`NOT_FOUND` 오류 본문)일 때만, 그 밖은 응답 불가(None, 로그).
- **R10 `{"tags": null}`**: 태그를 전부 지운 리포에 v2 가 주는 응답 — 응답 불가(화면 전체 빨간 문구)가 아니라 태그 0개.
- **R5 페이지 나눔**: `Link: <…>; rel="next"` 를 같은 레지스트리(스킴·호스트·포트) 안에서만 상한 50쪽까지 따라간다.
  상한·다른 호스트 다음 주소면 `TagList.truncated` — 잘린 목록에 없는 태그는 "없다"가 아니라 검증 안 됨(제출 202 +
  `tag_verified:false`, `routes_releases._unverifiable`), 화면 행에 「목록 일부만 보입니다」.
- **R8 토큰 인증**: 401 + `WWW-Authenticate: Bearer realm=…` 면 그 realm 에서 **익명** 토큰을 받아 한 번 재시도(태그 조회·
  digest·삭제 공통 `_send`). 자격 증명은 다루지 않는다(Basic 은 그대로 실패), 토큰은 로그에 남기지 않는다. realm 은 레지스트리와
  **같은 호스트**일 때만 따른다(커밋 보안 검토 SSRF 지적 반영 — 응답이 정한 주소로 api 파드가 요청을 보내므로 평문 HTTP 중간자가
  realm 을 메타데이터·내부 서비스로 바꿀 수 있었다). 다른 호스트의 토큰 서버는 BACKLOG.
- **R4 순서**: 문자열 정렬이라 `d100` 이 `d98` 앞, 자동 태그(`b`+8자리)와 섞여 새 태그가 목록 중간에 묻혔다. 이제 태그 목록
  응답이 이 리포를 push 한 최근 성공 빌드의 태그를 맨 위(빌드 완료 최신 먼저, `built` 에 완료 시각 — 레지스트리에 실제로 있는
  태그만)에, 나머지는 숫자를 고려한 내림차순으로 준다. 드롭다운은 「d167 · 최근 빌드 10-08 13:42」(KST).
- **R3 새로고침**: 릴리스 화면이 빌드 전에 읽은 목록을 들고 있어 새로고침 전까지 새 태그가 안 보였다. 빌드가 성공하는 순간
  (`useBuilds` 목록·`useBuild` 상세) 태그 목록 쿼리 무효화, 창 포커스 재조회(30초 넘게 묵었을 때만 — 비싼 조회), 화면 진입은
  늘 재조회, 「태그 목록 새로고침」 버튼.
- 백엔드·API 계약: 태그 목록 응답 행에 `built`·`tags_truncated` 추가(옵셔널, 구 화면 호환), 사유 코드·스키마 변경 없음.
- **검증 후속**(실제 로컬 레지스트리·토큰 서버 재현): 페이지 루프에 같은 주소 반복 감지·둘째 페이지부터 시간 예산(8s)·받은
  토큰 재사용(페이지마다 401·발급 왕복이 곱해져 최악 수십 분이던 것), 둘째 페이지 이후 실패·읽을 수 없는/다른 호스트 next 는
  읽은 목록을 버리지 않고 잘림, realm 의 기존 query 보존, 챌린지 파싱 확장(합쳐진 헤더·따옴표 없는 값·대문자·탭), 헤더에 실을 수
  없는 토큰 거부(예외 문구로 토큰이 새지 않게), 숫자 정렬 키가 유니코드 숫자·4300자 넘는 숫자에서 500 내던 것(ASCII 숫자만,
  길이→글자 비교), 잘린 목록이어도 최근 빌드 태그는 드롭다운에 남김, `release_tag_unverified` 이벤트에 사유(registry silent /
  tag list truncated), 화면은 `built` 모양이 어긋나도 죽지 않음.

테스트: 백엔드 레지스트리·릴리스 관련 99 passed(test_registry 를 `_request` 심 기반으로 다시 씀 — 404 판별·tags null·페이지
나눔·상한·시간 예산·루프·다른 호스트·깨진 Link·익명 토큰·토큰 재사용·realm query·챌린지 변형·위험 토큰·Basic·토큰 비로깅·
digest/삭제 토큰, 순서·built·잘림 제출·이벤트 사유·정렬 키), 프런트 1111 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

배포: d168(빌드 / 커밋 40887d7 — d167 은 SSRF 보완 전이라 릴리스하지 않음), dms 이미지만, 오버레이 dms newTag d168(가드 통과).
실증(테스트베드, 평문 HTTP 레지스트리 pkg-01:5000 — 동작 불변 확인): 태그 목록 응답 registry_ok true, dms 행 맨 위 d168·d167·d166…
(built 에 빌드 완료 시각), dms-agent·job-image 는 그 리포를 push 한 빌드만. 실 Chrome 릴리스 화면 드롭다운 「d168 (현재) · 최근
빌드 10-08 22:10」·「d167 · 최근 빌드 10-08 22:06」…, 「태그 목록 새로고침」 → 태그 목록 요청 1건, 콘솔 오류 0.

### ✅ 요청 상세: 요청 내용 카드(옵션·실행 권한·실행 신원·자원) + root 머리 배지 — **완료·실증**(2026-10-08, d166)

사용자 요청: "작업에 대한 결과를 웹에서 보는데, 대상, 절대경로, 요청자, 제출대기, 수행시간 등은 있는데 더 자세한 요청
옵션들이나 root 권한 실행 등에 대한 내용이 전부 빠져 있어. 채워 넣고 UI 직관적이고 심플하게 개선해." 프런트만(백엔드·API·
reasonCodes 무변경).
- **배치**: 결과 배너 바로 아래 「요청 내용」 카드 한 장(region, 접지 않음) — h3 두 묶음 「대상·옵션」(대상·절대경로·옵션·
  우선순위·노드 지정)과 「실행 권한·자원」(실행 권한·실행 신원·보조 그룹(gid)·목적지 소유·실행 도구 + 실행 노드). 2열은
  xl(1280) 이상 — 사이드바가 폭을 먹는 1024–1279 에서 2열이면 값 칸이 768 의 1열보다 좁았다. root 일 때만 머리말 h1 **밖**에
  빨간 배지 「root(특권) 실행」(계획 스냅숏 privileged)/「root(특권) 요청」(계획 전·거부) — 본문 첫 줄이라 배너·KPI 아래
  카드보다 먼저 보인다. 비 root 는 배지 없이 카드의 「실행 권한」이 「root 아님 — 실행 신원의 uid/gid(권한 그대로 적용)」로
  확정한다(화면에 「root」라는 글자가 없으면 관리자가 남의 신원으로 낸 요청 — 2026-09-30 사고 모양 — 을 문장에서 추론해야 했다).
- **판정은 순수 모듈** `frontend/src/features/jobs/requestSpec.ts`(카드와 배지가 한 모델을 읽는다): root 의 진실은
  `worker_pool.identity.privileged`, 계획 전엔 요청 의도(`identity.privilege_policy` 미러 — `run_as_root === true`·배치
  자식(`batch_id` 파이썬 truthy)·그 밖 비 root, 공유 토큰 배치 자식은 계획 전에도 비 root 확정), uid 0 은 근거로 쓰지 않는다.
  실행되지 않은 root 요청은 「요청됨」 시제이고 「목적지 소유」를 단정하지 않는다(작업 없이 끝난 요청도). 계획과 의도가 어긋나면
  설명 줄 — `run_as_root` 없이 root 로 계획된 단건은 2026-09-30 규칙 변경 전 관리자 요청(정상 기록)일 수 있어 비정상이라
  단정하지 않고, 「서버가 거부」는 아직 끝나지 않은 작업에만(stepper 재확인). 옵션은 domain `_OPTION_SPECS` 카탈로그 순서로
  칩 + 출처 있는 설명(설명 없는 칩은 한 줄에 이어서), 서버 기본과 같은 값은 「기본값: …」 한 줄, 모양이 틀린 값·카탈로그 밖
  키는 원문(60자, 12개 + 「외 N개」), rm recursive true 는 생략. 우선순위는 원문, 정책 상한으로 깎였을 때만 「high 요청 → mid
  적용(정책 상한)」. 배치 자식의 노드 지정은 nsync 면 「출발·목적지 각각」(resolve_fanout 면당 캡 — 총 최대 2배). 실행 도구는
  잡이 하나면 카드에(프로세스 수·노드당·실행 노드), 여럿이면 잡 카드마다. 경로 칸은 출발·도착 조각 사이에서만 줄을 바꾼다
  (`storagePaths.pathParts/absParts` — 경로 이름의 「 → 」·줄바꿈에서 갈리지 않고, 문자열이 아닌 값은 「?」). 전부 DB 신뢰
  경계 방어(변조 payload·worker_pool·options 에서 죽지 않음, null≠0).
- **옮김·제거(한 사실은 한 곳)**: 머리말 「우선순위 mid」 → 카드, 배너의 대상·절대경로 → 카드(배너 dl 은 사유만), 잡 카드의
  보조 그룹 행 → 카드(root 는 행 없음), 잡이 하나일 때 잡 카드 도구 라벨·「데이터 작업 1개」 개수 제거, 아티팩트 줄은 잡 카드
  맨 아래 「상태 전이 N건」 옆, 성공 부제는 「{KST} 완료」만. 제출 폼과 같은 문구를 쓰도록 `optionRules.ts` 에 상수 추출
  (SYNC_OPTION_HELP·OPEN_NOATIME_NON_ROOT·PRIV_*, 바이트 동일). managed_root 가 관리자 응답에만 있다던 낡은 주석 정정.
- **같은 사실 한 번만**(검증 2차 반영): root 실행 신원 꼬리는 남의 신원을 지정했을 때만 「이름만 기록되고 권한은 root」,
  비 root 자동 chown 의 목적지 소유는 이름을 되풀이하지 않고 「실행 신원 소유 — uid:gid(주 그룹)」, 기본 bufsize 도 사람 단위,
  「·」는 앞 글자에 묶여 줄 첫머리로 가지 않음, 라벨 칸 6rem(경로가 이름 중간에서 덜 갈림), 아티팩트 줄 앞 구분선. 서버가
  root 실행을 막은 옛 작업(privilege_not_requested)은 「root 실행」 배지 없이 「root(특권)로 계획됨 — … 서버가 실행을
  중단했습니다」, 단건인데 작업 기록을 못 읽으면 「root 아님」 대신 「root 지정 없음 — … 확인하지 못했습니다」(2026-09-30 전
  관리자 행은 지정 없이 root 였다), 비 root 에 실린 open_noatime 은 상세 전용 문구(EPERM 으로 실패할 수 있음).
- 표시하지 않음: 노드 탈락 사유·큐·우선순위 클래스 원문·LDAP 그룹 이름(BACKLOG).
- 테스트: vitest 1106(신규 93 — `requestSpec.test.ts` 71·`RequestSpecCard.test.tsx` 19·`storagePaths.test.ts` 2·
  `requestOutcome.test.ts` 1, 기존 단언 2건은 위치 변경으로 갱신), e2e 9 passed(E4 에 배지·region 단언 추가), 빌드 산출물
  외부 URL 0.

배포: d166(빌드 / 커밋 fe0aefd) — dms 이미지만. 릴리스 dms-api·dms-controller, 오버레이 dms newTag d166(가드 통과).

실증(테스트베드 실데이터, 실 Chrome 1440/1280/375 — 전 화면 가로 넘침 0·콘솔 오류 0·외부 요청 0·4xx/5xx 0):
- alice 본인 sync: 배지 없음, 「root 아님 — 실행 신원의 uid/gid(권한 그대로 적용)」, 「alice (요청자 본인) · uid 10001 · gid
  10000(주 그룹)」, 보조 그룹 10010 + 주의문, 목적지 소유 「실행 신원 소유 — 10001:10000(주 그룹)」, 옵션 「지정한 옵션 없음」 +
  「기본값: batch_files=1000000 · bufsize=4194304(4.0 MiB)」, 「dsync · 4 노드 · 프로세스 8개(노드당 2)」 + 실행 노드 4대.
- mason root scan: 머리말 「root(특권) 실행」, 「root(특권) — 권한 검사 우회」, 「mason (요청자 본인) · uid 0 · gid 0」, 보조 그룹 행 없음.
- mason → alice 신원 scan(비 root): 배지 없음, 「alice (관리자가 지정한 다른 사용자) · uid 10001 · gid 10000(주 그룹)」.
- 배치 자식 sync: 「root(특권) 실행」 + 「배치 항목 — 배치를 만든 관리자의 root 자격이 적용됐습니다.」, 목적지 소유 「소스의
  소유자·그룹 그대로(root 실행)」. root rm: 빨간 「삭제가 root 권한으로 수행됩니다」.

### ✅ 요청 상세: 단계 분리(사전 점검·미리보기 / 실행) + 결과 배너 — **완료·실증**(2026-10-08, d164·d165)

사용자 요청: "요청 결과 화면 아래쪽의 preflight(preview)와 execution 의 output/log 를 분리해서 보이게 + 결과 화면 개선".
세 안(CI 파이프라인형·진단 우선형·차분한 탭형) → 두 심사 모두 진단 우선형 1위 → 단일 구현 스펙으로 합쳐 구현.
- **배치**(`/jobs/:requestId`): 머리말(h1 `{operation} 요청`·id·요청자·제출·우선순위·배치 링크·「자동 갱신 중」) → 결과 배너
  (`OutcomeCard` — 제목·요청 pill / 사유·대상·절대경로 / 「다음 할 일」 + CTA / KPI 4칸) → 잡 카드(① 사전 점검·미리보기 →
  작업 컨펌 관문 줄 → ② 실행, scan 은 ① → 연결 문구 → ②) → 활동(전이 이력·진단 이벤트, xl 2열). 옛 「요청 정보」 카드 대체.
- **판정은 순수 모듈 둘**: `stageModel.ts`(단계 상태·시각·실패 지점 — 제출 접두 → 사유 접두 → 단계 사이 관문(fail-closed) →
  마지막 종단 전이 from_state → 가장 깊은 ref → 흐름 첫 단계, 뒤 둘은 "위치 추정"이라 단정 안 함), `requestOutcome.ts`(배너 문장·
  초점 잡·KPI). 미리보기 실패의 result_summary 는 미리보기 summary 라(stepper `_surface_failed_artifact`) ①의 「미리보기 결과
  (실패 시점)」으로만 그린다. 처음 이름 `jobStages.ts` 는 컴포넌트 `JobStages.tsx` 와 대소문자만 달라 대소문자 무시 파일시스템에서
  import 가 엉뚱하게 풀려 리뷰에서 바꿨다.
- **리뷰 반영**(같은 날, 적대적 리뷰 확정 10건): stepper 의 단계 사이 관문(`_build_spec` 제출 전 검사 — 신원 변경·LDAP 보류 소진·
  root 근거·chown·스토리지·base 정적 관문·노드 제외)이 끊은 잡은 마지막 전이 from_state 가 **이미 통과한** 단계라, 그 단계를 실패로
  칠하고 그 로그를 자동으로 열던 것을 다음 단계 「시작 전」(사유·진단 이벤트 안내, 로그 없음)으로 고쳤다. 노드 제외는 앞 파드 스케줄
  대기 재검사와 구별이 안 돼 "위치 추정"(다음 제출 보류 기록이 있으면 확정). 컨펌 직후 재점검 파드 전 종단은 「소요」 없이 시작 전,
  실행 vcjob 큐 대기(`exec_submitted_at` 있고 `sched_wait_seconds` 없음)는 「진행 중」이 아니라 「스케줄 대기 중」이고 그때 관문에
  끊기면 "이미 복사/삭제됐을 수 있다" 경고를 하지 않는다. LDAP 재확인 보류(`identity_recheck_deferred`) 중엔 끝난 단계를 진행 중으로
  그리지 않고 「제출 보류 — LDAP 재확인 불가 n/max」. 그 밖: 진행 중 로그가 단계 끝에 마지막 한 번 더 읽힘(꼬리·박제 사본), 라이브
  로그·아티팩트 목록 재조회 실패가 보던 내용을 지우지 않음, 잡 첫 조회 실패 때 2초마다 화면 전체가 골격으로 흔들리던 것(데이터 없는
  실패는 폴링 중지), 실패 잡이 배너 초점일 때 다른 잡의 「작업 컨펌」이 사라지던 것, 흐린 상태 배지 글자 대비(ink/70).
- **리뷰 2~4차**(3관점 검증 × 2라운드 + 단독 반박): base 권한 사유(`artifact_base_not_traversable`·`_group_writable`)는
  사전 점검·재점검 **파드 마커**이기도 해, 관문 이벤트(`artifact_base_unsafe_at_step`)나 실행 상태 Failed 일 때만 관문으로
  읽는다 — 그룹 없는 잡은 마커 확정(그 파드 로그 자동 열림), 그룹 잡은 같은 응답의 요청이 종단이고 그 잡의
  `identity_groups_checked(preflight)` 가 있으면 확정(그보다 새 관문 이벤트는 보존 삭제·100건 창에서 먼저 지워질 수
  없다), 아니면 "위치 추정". LDAP 제출 보류 중 취소는 다음 단계 시작 전 취소, 보류가 풀린 뒤에도 통과한 파드 단계 소요에
  보류 시간을 섞지 않음, 다음 단계 ref 가 남은 Preflight→취소는 그 단계가 제출된 것. 「작업 컨펌」 창은 늘 각 잡의 관문
  줄에(폴링으로 배너 초점이 바뀌어도 열린 창 유지) — 배너엔 「컨펌하러 가기」(스크롤 + 포커스). 자동 열림은 사용자가 손대기
  전까지 모델을 따름(실시간 틈에 잘못 연 뷰어 정리). 첫 조회(데이터 없음) 진행 중 상태가 바뀌면 그 요청에 합류하지 않고
  취소 후 다시 읽음(TanStack 5 의 cancelRefetch 는 데이터가 있을 때만). 잡 조회 오류 캐시로 재진입하면 붉은 경보 대신 중립
  골격. 의미 글자 대비 text-muted·ink/60 → ink/70(칩 크기·도구 라벨·보조 그룹 행·실행 결과 키·ConfirmDialog 본문).
- **출력**: 단계 행마다 칩(로그 + 그 phase 파일) → 구획 안 인라인 뷰어(구획마다 선택 하나 — 미리보기·실행 stdout 동시 비교).
  뷰어: CSS counter 줄번호·줄바꿈 토글(localStorage, try/catch)·2,000줄 상한·꼬리부터 열기·진행 중 로그 3s 라이브 + 바닥 붙기·
  「로그 저장」(Blob, clipboard 아님)·JSON 정렬. 종단 실패는 실패 단계 로그 1건만 자동으로 연다(사용자가 고르거나 닫으면 끝).
  phase 범위 진단 이벤트(payload job_id·phase)는 단계 행 주석으로(행마다 3건). 칩 접근성 이름은 옛 탭 이름 그대로.
- **결함 수리**: TimedOut 이 잡 종단 집합에 없어(폴링 무한·「취소」 잔존) 추가, 요청 상세 3s 폴링(요청 pill·전이 이력이 낡았다),
  잡 0개 + 요청 비종단에서도 잡 폴링(`[].some()` 함정 — 제출 직후 들어온 상세가 영영 안 갱신), 상태 전이 때 아티팩트 목록 재조회
  (`refreshKey` + keepPreviousData), 목록 실패가 로그 칩을 가리지 않음, 재조회 실패는 화면을 지우지 않고 띠만, transitions·
  phase_refs·events 방어 정규화, 375 에서 32자 id `overflow-wrap:anywhere`.
- **뺀 것**: 「완료됐지만 0건」 주의 — 미리보기·실행 summary 의 files 가 같은 뜻이 아니다(dsync dry-run 훑은 수 / nsync 계획 변경 수 /
  실행 처리 수) — 비교하면 거짓 경보. 범위 밖 후보는 BACKLOG §1.
- 새 의존성·색 토큰·외부 URL 0, 공용 Button·StatusPill·tailwind 설정 무변경(ConfirmDialog 는 본문 글자 대비만), 백엔드 무변경.
  BACKLOG 에 앱 전역 의미 글자 대비, 요청 취소 ↔ planner 경합(검증 필요 — 리뷰 중 코드 읽기로 발견).

- **실화면 다듬기**(d164 실 Chrome 에서 발견 → d165): 결과 타일 bytes 원값 괄호는 1 KiB 이상에서만(「10 B (10 B)」 중복),
  컨펌 대기 중 수행시간 보조 줄은 「진행 중」이 아니라 「컨펌 대기 중 (대기 시간 포함)」.

배포: d164(빌드 / 커밋 59bc487) → d165(5f36cde) — dms 이미지만(포탈 SPA 는 dms 이미지 web 스테이지가 빌드). 릴리스 dms-api·
dms-controller, 오버레이 dms newTag d165(가드 통과, 라이브 = 동봉 매니페스트).

실증(테스트베드 실데이터, 실 Chrome 1440/1280/375 — 전 화면 가로 넘침 0·콘솔 오류 0·외부 요청 0·4xx/5xx 0):
- sync 성공(alice): ① 사전 점검·미리보기 / 작업 컨펌 관문 줄 / ② 실행 분리, 단계 행마다 칩(로그 + 그 phase 파일), 보조 그룹 재확인
  통과 이벤트가 행 주석, 실행 「스케줄 대기 5초」, 칩 → 구획 안 뷰어(375 포함).
- scan 성공(mason): ① → 「미리보기·컨펌 없이 바로 실행됩니다」 → ②. 사전 점검 거부 scan: 배너 「사전 점검 단계에서 거부되었습니다」,
  ① 붉은 테두리 + `DMS_PREFLIGHT_REASON=target_not_readable` 로그 자동 열림, ② 「실행 안 됨」.
- LDAP 회수로 끊긴 sync: 배너 「실행 직전 재점검을 시작하기 전에 실패했습니다」, ①·컨펌 완료, 재점검 「시작 전 실패」 + 이벤트 주석,
  로그 자동 열림·지어낸 소요 없음, 경고 이벤트라 「진단 이벤트」 펼침.
- ConfirmPending(alice `dms_test/src → dst_new/reqdetail-d164`, 컨펌하지 않음): 「작업 컨펌」·「컨펌하러 가기」 각 1개, 배너 버튼 →
  관문 줄 「작업 컨펌」 포커스·화면 안, 창이 잡 폴링 2회 뒤에도 유지, 닫으면 포커스 복귀(1440·375). 취소 후 「컨펌 전에 취소되었습니다」·
  목적지 미생성 확인.

테스트: 프런트 1013 passed(RequestDetail.test 42건 중 bytes 괄호 기대값 1건만 갱신 · JobViewer.test 17건 → JobStages.test 이식 +
신규) + tsc + 빌드(외부 URL 0), e2e 9 passed(E4 에 375 순회 추가, E5·E6 무수정). 픽스처 라우팅 실 Chrome 캡처 1440/1280/375 8개
시나리오(가로 넘침 0·콘솔 오류 0).

### ✅ LDAP 보조 그룹 인정 — **완료·실증**(2026-10-08, d163)

사용자 요청: "sync 목적지 권한 체크의 '보조 그룹으로 받은 권한은 인정되지 않습니다'를 근본적으로 인정하게" → 설계 검토(D1–D18)
→ 사용자 결정(권장안 + D2 보류 후 3번 재시도·D3 gid 범위 제한 없음·D9 켜진 채 출하·D11/D12/D16 안 함·D18 사전 점검 없음).
구현 C1~C5 → 적대적 리뷰(확정 11) → 반영 → 검증(신규 6) → 반영.
- **계획 시점 숫자 스냅숏**(`identity.py`): LDAP gidNumber 만(posixGroup, 이름·DN 은 어디로도 안 흐른다) worker_pool.identity
  4키(`supplementary_gids`·`_status` applied/none/over_limit/disabled/privileged·`_excluded`·`_found`). 256개 초과 = 미적용(D4),
  root 잡 = 빈 목록, 키 부재(배포 전 계획) = [](더 좁은 권한). 비특권 주 gid 0 거부(D5), owner_username 자격 planner 재확인
  (API 와 같은 술어), 명시 chown 의 gid 는 주 그룹 ∪ 적용된 보조 그룹만(`chown_group_not_member`, D7).
- **적용 지점**(`execution_manifests`): preflight 파드 **pod 수준** supplementalGroups + 자기 검증(`id -G` 같은 집합), 워커는
  `/etc/group` 의 `dmsg<gid>` 줄(sshd initgroups)을 가드 밖에서 항상·목록 검증 먼저·기존 계정 uid+gid 대조·`id -G` 검증(D13,
  `identity_groups_not_applied`). preflight·워커 목록은 같은 스냅숏에서 파생(계약 테스트).
- **재확인**(`stepper`): 4개 제출 직전 + 큐 대기(PENDING 2패스) — 스냅숏 ⊆ 최신 LDAP·uid/gid 그대로여야 제출(D1,
  `identity_changed_at_step`), 모양 위반은 `identity_missing_at_step`. LDAP 불가는 보류 후 재시도 3번(간격 ≥60s, strict 이벤트 계수,
  4번째에 `ldap_unavailable`, D2), 틱 서킷 + LDAP 예산 10s(루프 리스 30s 보호, 예산 경계는 미계수 보류).
- **LDAP 리졸버**(D14): 사용자 엔트리 중복·결과 코드 4/11·그룹 페이지 상한은 fail-closed, 페이징 500×20, resolve 마감 10s,
  시작 URI 기억(죽은 앞쪽 URI 를 매번 내지 않고, 검색만 실패하는 URI 에서도 벗어남), bind 뒤 스키마 읽기 끔(get_info=NONE).
- **artifact base**(D6·D12 대체): g+w(gid 무관)·POSIX ACL(access 쓰기 항목·default 존재) 거부, other-x 강제, 보조 그룹 잡은
  제출 전 컨트롤러 정적 관문도. 공유 부모는 root:root 750(gid 0 LDAP 그룹이 있으면 700) — 711 은 base 에만.
- **포탈**(D15): 요청 상세 잡 카드 '보조 그룹(gid)' 행 + 스토리지 종류별 주의문(NFS 16개·Lustre MDS 재판정), 조건부 문구.
- **운영**: 스위치 `DMS_IDENTITY_SUPPLEMENTARY_GROUPS`(기본 켬, 계획 시점 전용 — prod `values.env` 배관), README §2c(스위치 범위표·
  스토리지별 조건·배포 직후 확인·롤백 절차), ARCHITECTURE 불변식 5·7·8·9·10·§4 틱 시간.
- 남는 위험(문서화): gid 0 LDAP 그룹 멤버는 root 그룹 권한(D3 수용), StartTLS 인증서 미검증(D16), NFSv4/GPFS 상속 ACE 는 검사 밖,
  그룹 없는 비 root 잡은 잡 단위로 default POSIX ACL 을 보지 않음(3홉 화면만 빨강), 중첩 그룹 미해석(D10).

배포: d163(빌드 c19e1e9f / 커밋 827e49a) — dms 이미지만(워커 셸은 매니페스트 인라인). 릴리스 dms-api·dms-controller, 오버레이 dms newTag.
testbed 저장소: dmsproj(gid 10010, alice — bob 은 비소속 대조) ansible 편입(304865d, 라이브 엔트리는 그대로).

실증(테스트베드, D17):
- 양성: `dms_test/suppgrp/ro`(root:dmsproj 0750) scan(mason, 실행 신원 alice, 비 root) → Succeeded files 2 — d162 까지는
  target_not_readable. preflight 파드 `spec.securityContext.supplementalGroups=[10010]`(컨테이너 SC 엔 없음), 커널 적용
  `status...user.linux.supplementalGroups=[10000,10010]`, 워커 env `DMS_JR_SUPP_GIDS=10010`, 4단계 재확인 통과 이벤트.
  alice sync `ldap-e2e/proj-shared` → `rw`(2770) Succeeded files 2(소유 10001:10000 — 자동 chown 주 그룹), chown `10001:10010`
  → 그룹 10010(예전 EPERM), chown `10001:10020` → `chown_group_not_member`(잡 없음), 그룹 쓰기 디렉터리 안 rm Succeeded.
- 대조: bob → target_not_readable·status none·preflight 파드에 securityContext·env 없음(종전과 같은 매니페스트); root scan → privileged.
- 회수(D1): alice sync ConfirmPending → LDAP 에서 dmsproj 제거 → 확인 → exec_preflight 제출 전 `identity_changed_at_step`
  (missing [10010]) Failed, 목적지 미생성 → 멤버십 원복.
- 위조(drain 중 DB 수정): [10010,10010] → identity_missing_at_step, bob [10010]+applied → identity_changed_at_step,
  bob [10010]+none → identity_missing_at_step(상태 결속), alice [0]+applied → identity_changed_at_step, 직접 INSERT 요청 행
  (alice → owner bob) → privileged_not_authorized, owner "" → invalid_owner_username.
- LDAP 장애(컨트롤러 노드 → pkg-01:389 DROP): 그룹 잡 보류 1/4·2/4·3/4(≥60s 간격) → 4번째 `ldap_unavailable`(+197s), 그룹 없는
  잡은 LDAP 없이 진행, stepper 틱 최대 5.1s(ldap 5.0s/10s, circuit open) — 리스 30s 안. 차단 해제 후 컨트롤러 LDAP 정상.
- 실 Chrome(alice): 요청 상세 '보조 그룹(gid) 10010' + 스토리지 주의문, 콘솔 오류 0(캡처 d163-alice-sync-request-detail.png).
- 정리: 픽스처 root rm, dms_test 원복, LDAP 기준선, drain off, 미종단 요청 0.

테스트: 백엔드 전체 2580 passed, 프런트 892 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ LDAP 연결 강화 — 컨트롤러 영구 정지 결함 수리 — **완료·실증**(2026-10-07, d162)

보조 그룹 설계 검토에서 찾은 기존 결함을 사용자 결정으로 보조 그룹과 분리해 먼저 출하했다. LDAP 호출에 타임아웃이 없고 다중
URI 를 ServerPool(exhaust=True)로 묶어, 한 번 실패한 서버를 영구히 건너뛰다 전부 죽으면 connect() 가 영원히 돌아오지 않았다
(단일 스레드 컨트롤러 전체 정지, livenessProbe 없음).
- URI 를 순서대로 하나씩(`identity_ldap.connect_first`), 연결·StartTLS·bind·검색 각각 `DMS_LDAP_TIMEOUT_SECONDS`(기본 5,
  0.5~60) 상한, 연결 매번 unbind. receive_timeout 은 정수 올림(ldap3 가 SO_RCVTIMEO 로 pack -- 실 LDAP 확인에서 발견).
- 다중값 그룹 cn 펼침(요청이 plan_error 로 Pending 에 갇히던 크래시), planner 틱 서킷(한 틱에 LDAP 불가 1회면 나머지는
  다음 틱으로 -- `LdapCircuitOpen`).

배포: d162(빌드 695873ae / 커밋 69d3124) — dms 이미지만. 실증: 개발 호스트에서 실 LDAP 로 죽은 URI 를 앞에 두면 2초 뒤
페일오버로 alice(uid 10001, dmsproj·dmsusers) 해석, URI 2개 전부 죽으면 4.0초에 IdentityUnavailable. 라이브 d162 에서
alice 비특권 sync 제출 → planner 가 LDAP 로 신원 해석(worker_pool.identity uid 10001/gid 10000) → preflight 판정까지 정상,
컨트롤러 로그 LDAP 오류 0. 테스트: 백엔드 전체 통과(connect_first·ldap3 인자·unbind·다중값 cn·틱 서킷·에이전트 디렉터리 계약).

### ✅ 배치 sync 확인 강화 + 공유 토큰의 계정·배포 경로 차단 — **완료·실증**(2026-10-07, d161)

사용자 요청: "운영자가 배치작업으로 sync 할 때, 컨펌이 필요한지 체크" → 점검 결과(배치당 1회 확인은 동작하지만 우회
경로가 있음)를 보고 "고치는 방향으로 구현". 적대적 리뷰 3회(확정 26 → 9 → 5건)를 반영했다.
- 우회 경로였던 것: Running·PreviewReady 배치에 항목 추가·재실행 → 새 미리보기가 사람 확인 없이 자동 컨펌돼 root 실행;
  공유 토큰(모든 노드 에이전트 보유)·특권 목록 밖 관리자의 항목 추가·재실행·확인; 배치 자식의 단건 컨펌; 토큰으로 계정을
  지우고 다시 만들어 특권 세션 획득; 토큰 릴리스로 수정 전 이미지 롤백; 목록 밖 관리자의 "root" 계정 생성·셀프 재설정.
- 배치 확인 계약: 새 Queued 는 커밋 뒤 CAS 로 Previewing 복귀, 확인 회차(`batches.preview_round`)·Queued 없음 CAS,
  확인 트랜잭션의 **확인 도장**(confirmed_fingerprint) — orchestrator 는 도장이 지금 지문과 같은 자식만 실행하고 도장 없는
  미리보기가 보이면 Previewing 으로(업그레이드 전 옛 행 포함). 실행 중 자식은 확인 대기를 막지 않고, 확인 대기 배치도
  루프가 기록만 하러 돈다. 상태 전이 전부 CAS, 자식 생성은 요청 INSERT + 항목 claim 한 트랜잭션, 확인 감사 행.
- 경계: 계정 변경(403 `accounts_session_required`)·배포 경로(`require_session_admin`, 403 `admin_session_required`)는
  세션 관리자만, 특권 목록 이름 계정은 특권 세션 관리자만(403 `privileged_account_protected`, 셀프 재설정 불가).
- 포탈: 「배치 확인」 대화상자(실행할·실행 중·완료·실행 안 됨+원인·복사 대상·동시 실행 상한·만료·delete·소유권, 연 회차
  고정), 「확인 대기」 배지(주의색), 단계별 배너·항목 추가 안내, 409 헤더 표시.
- 동작 변화(운영 공지 대상): 배포 직후 Running sync 배치에 옛 코드가 만든 미확인 미리보기가 있으면 한 번 다시 확인을
  요구한다. 토큰으로 계정·빌드·릴리스·컨트롤 상태·레지스트리 삭제·artifact base 를 바꾸던 자동화는 403(포탈 세션으로).
  :confirm 은 본문 `{"preview_round": N}` 필수(옛 스크립트는 422). 특권 목록 이름 계정은 셀프 비밀번호 재설정 불가.
- 남은 것(범위 밖, 리뷰 기각 사유 기록): 공유 토큰이 남의 단건 run_as_root 잡을 컨펌할 수 있음(지문 일치 필요, 사전
  존재), 세션 관리자는 누구나 빌드·릴리스 가능(관리자 사이 경계는 심층 방어).

배포: d161(빌드 81c58b8a / 커밋 275ad21) — dms 이미지만. 릴리스 dms-api·dms-controller, 오버레이 dms newTag d161
(에이전트·잡 이미지 d158 유지). `batches.preview_round` 컬럼은 기동 마이그레이션(_ensure_columns)이 붙였다.

실증(테스트베드 https://dms.local):
- 토큰: 계정 생성·역할·비활성화·삭제 403 accounts_session_required, 배치 항목 추가·rescan 403 privileged_not_authorized,
  릴리스·빌드 403 admin_session_required, 조회(GET)는 200, alice 계정·배치 불변.
- 배치 2a5f6937(1항목): PreviewReady(회차 1·files 4) → 자식 단건 컨펌 409 batch_child_confirm_via_batch(잡 그대로
  ConfirmPending) → 실 Chrome: 「확인 대기」 배지 text-attn/bg-attnbg(title PreviewReady)·배너·대화상자(1/1·복사 대상 4개·
  상한 1·만료 KST·소유권 root 문구) → 「실행 확인」 POST `{"preview_round":1}` 200, 콘솔 오류 0(캡처 d161-1007b-*.png)
  → Completed → 완료 배치에 추가 = Previewing → PreviewReady(회차 2), 30초 자동 실행 없음 → 회차 없는 확인 422
  preview_round_required, 옛 회차 409 batch_preview_changed, 회차 2 확인 200 → Completed. 감사 행 2건(회차 1·2, stamped 1).
- 배치 9ad866b6(3항목, 상한 1): 확인(회차 1) 뒤 #0 실행 중·#1·#2 확인받고 대기 중에 항목 추가 → 응답 Previewing →
  #0 은 끝까지 돌아 Previewing 중에 기록(Succeeded), #1·#2 는 재확인 전까지 시작 안 됨 → #3 미리보기 → PreviewReady
  (회차 2) → 옛 회차 409 → 회차 2 확인 → #1→#2→#3 차례 실행 → Completed.
- 정리: 실증 목적지 6개를 root rm 단건(잡별 컨펌)으로 삭제, dms_test 는 dst·dst_fail·dst_new·dst_root·src 로 원복.

테스트: 백엔드 2280 passed(신규 tests/test_batch_confirm_gate.py 37 — 게이트·재검토·CAS 경합·확인 도장·회차·실행 중
자식·확인 대기 기록·materialize claim, 계정·특권 이름·셀프 재설정 가드, 배포 경로 토큰 403), 프런트 874 passed + tsc +
빌드(외부 URL 0), e2e 9 passed.

### ✅ 단일 작업·배치 생성 화면 단일 페이지화(시트 + 오른쪽 제출 요약) — **완료·실증**(2026-10-06, d159·d160)

사용자 요청: "데스크탑 웹 환경의 dms 작업 제출하는 화면(사용자, 운영자 모두)의 UI layout 및 디자인이 모바일 환경처럼
폭이 좁고 핸드폰 화면에 맞춰진 것처럼 되어 있다 — 심플하고 직관적이고 한눈에 보이는 디자인으로". 원인: 두 화면이 4스텝
위저드(max-w-xl 576px / max-w-2xl 672px 카드)라 1440 화면 오른쪽 절반이 비고, 한 스텝이 드롭다운 하나뿐이라 전체를
보려면 다음·이전을 오가야 했으며, 확인 스텝 옵션은 JSON 한 줄이라 넘쳤다.
- 공용 `components/form/SubmitLayout`: 한 장의 시트(번호 구획 — 실제 순서라서 번호) + 오른쪽 sticky 제출 요약(제출 버튼·
  잠김 이유 포함). xl(1280)부터 2열·그 아래 1열(시트 → 요약), DOM 한 벌, 왼쪽 기준선(mx-auto 없음), max-w-6xl.
  입력 | 설명 나란히(FieldRow), 옵션은 값 토큰. 위저드 자산(Wizard·BottomActionBar·Stepper) 삭제.
- 단일 작업: 작업 종류(연산 + 한 줄 설명) → 소스와 목적지(소스 → 목적지 한 줄, 입력 아래 "실제 경로") → 실행 옵션 →
  실행 설정(관리자). 제출 바디·게이트·`rootEffective`·허용 쌍·목적지 조건 카드는 그대로, Enter 는 제출하지 않음.
  경로 즉답(`storagePaths.relativePathProblem` = `domain.validate_relative_path` 미러): "/" 시작·".."·관리 디렉토리
  자신은 이유를 보이고 제출을 잠근다.
- 배치 생성: 작업 종류 → 대상 스토리지와 항목(입력 방식 세그먼트, 항목 표 스크롤) → 실행 옵션 → 실행 제어 → 이름·메모.
- 적대적 리뷰(20 에이전트, 확정 6): "실제 경로"를 다듬은 값으로 짓던 것(보내는 값 그대로 + 거부 경로는 이유), 세그먼트
  한글 음절 줄바꿈, sync 배치 캡션 모순, 관리자 부제의 rm 배치 오안내, 긴 라벨에서 설명 어긋남, e2e 주석 과장(→ 200자
  경로 칸 봉쇄 단언 추가, 변이 시험으로 빨간불 확인).
- d160: 사용자 화면이 관리자 전용 `/api/admin/policies` 를 부르던 403 잡음 제거(위저드 시절부터의 현행 동작, 실증 중 발견).

배포: d159(빌드 0ce47c16 / 커밋 35d1da3), d160(빌드 3222bc3b / 커밋 87519f0) — dms 이미지만. 릴리스 dms-api·
dms-controller, 오버레이 dms newTag(에이전트·잡 이미지는 d158 유지).

실증(실 Chrome·https://dms.local): 관리자 단일 작업(1440) — 구획 4개 + 제출 요약이 한 화면, 「다음」 버튼 0개. scan·cephfs-dms 에
"/dms_test/src" 를 넣으면 「"/" 로 시작할 수 없습니다」 + 제출 잠김, "dms_test/src" 로 고치면 「실제 경로:
/cephfs/managed/dms_test/src」·root 기본 체크·요약(scan · cephfs-dms:dms_test/src · batch_files=1000000 ·
broken_limit=100 · (정책 기본: low) · root) → 제출 → 상세 이동 → Succeeded(d159 7f75f5b2, d160 70077633).
사용자(alice): 3구획(실행 설정 없음)·연산 sync 만. 배치 생성: 5구획 + 생성 요약. 페이지·콘솔 오류는 d159 에서
1건(사용자 정책 403 — d160 에서 제거) → d160 0건. 캡처 after-d160-*-{1440,1280,375}.png(이전 before-*-1440.png).

테스트: 프런트 855 passed(SubmitJob 58·BatchCreate 49 — 위저드 동선을 제출 버튼 게이트로, Enter 미제출·사용자 바디
전체 모양·고급 옵션 오류 시 접힘 방지·경로 즉답·정책 API 게이트 추가) + tsc + 빌드(외부 URL 0), e2e 9 passed(E3 에
/jobs/new·/admin/batches/new 1280·375 순회 + 칸 봉쇄 단언, E4 한 화면 흐름), 백엔드 프런트 계약 테스트 60 passed.

### ✅ 노드 배치 제외 + 다시 포함 + k8s cordon 자동 반영 — **완료·실증**(2026-10-02, d158)

사용자 요청: "특정 노드를 스케줄러에서 제외 -- 문제가 생긴 노드에 더 이상 job 이 안 들어가게" → 조사(DMS 는 노드를 k8s 가
아니라 planner 가 에이전트 보고로 골라 required affinity 로 고정 -- `kubectl cordon` 만으로는 막히지 않고 그 노드가 낀 잡은
gang 이 안 서서 Pending 에 영원히 멈췄다) → 결정 "포탈 배치 제외 후 cordon 자동 반영, 배치 항목은 종료, 다시 포함도".
- 포탈 노드 화면 「배치」 열: 「배치 제외」(사유)·「다시 포함」, 배지(배치 제외·cordon·일시 불가), 대시보드 배지, 감사
  `node_exclusion`. 새 테이블 `node_exclusions`.
- 에이전트가 자기 노드의 cordon·NoSchedule/NoExecute taint 를 `report.k8s_node` 로 보고(kubelet 조건 taint 는 transient --
  새 계획만 피함). 에이전트 DaemonSet 은 NoExecute taint 를 견딘다.
- 강제: planner 후보(남은 노드로 계획, 막힘이 원인일 때만 0대 → `nodes_excluded`), 제출 직전·제출 뒤 스케줄 전(PENDING)
  재검사 → `node_excluded_at_step` 종단(배치 항목도 종료), 컨펌 409 `node_excluded` + 종단. 노드에서 이미 실행 중인 잡은
  그대로. nsync 런처도 후보 안으로.
- 적대적 리뷰(19 에이전트): 제출됐지만 스케줄 전 단계 미검사, NoExecute 에 에이전트가 쫓겨나 반영 실패, 일시 조건 taint 로
  계획된 잡을 죽이던 것, sync 거부 사유 오귀속, PostgreSQL NUL 500 등 반영.

배포: d158(빌드 412f7522 / 커밋 21438af, dms-mpifileutils+dms+dms-agent 세 이미지). 릴리스 dms-api·dms-controller·
dms-agent·job-image d158, 에이전트 DaemonSet 의 NoExecute toleration 은 렌더한 오버레이의 DaemonSet 문서만 `kubectl apply`
(diff 가 toleration 추가 하나뿐임을 확인 -- 전체 `apply -k` 는 불변 migrate Job 때문에 실패).

실증(실 Chrome·API, 페이지 오류 0): 에이전트 5대 모두 실제 read_node 로 `schedulable: true` 보고(null 아님). 기준 scan
후보 w1~w4 → 포탈에서 dms-w1 배치 제외(사유 입력) → 배지·머리글 "배치 제외·cordon 1대"·감사 → scan 후보 w2~w5 →
sync 를 ConfirmPending 까지 보낸 뒤 첫 후보 dms-w2 제외 → 컨펌 409 `node_excluded`·잡/요청 Rejected(`node_excluded_at_step`)
→ 다시 포함 → scan 후보 w1~w4 복귀. `kubectl cordon dms-w1` → 에이전트 보고 `schedulable: false (cordoned)` → 포탈 cordon
배지 → scan 이 w1 을 피해 w2~w5 로 Succeeded(예전엔 영원히 Pending) → uncordon → 복귀.

참고(기존 동작): 에이전트 재시작 직후 첫 보고는 마운트 목록이 비어(부트스트랩) 그 노드가 잠시(다음 보고까지 ≤60초) 후보에서
빠진다 -- 에이전트 롤아웃 직후 scan 후보가 3대로 줄어든 것으로 확인.

테스트: 백엔드 2237 passed(노드 제외 29: placement·planner·stepper 제출 직전/PENDING/RUNNING·컨펌·API·감사·에이전트 프로브·
배치 항목, DaemonSet toleration·RBAC 계약), 프런트 847 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 사용량 분석 개선(목록 컬럼·필터·정렬·온도 툴팁·CSV) + 히스토그램 즉시 툴팁 — **완료·실증**(2026-10-02, d156·d157)

사용자 요청 다섯 가지 + 작업 중 추가 두 가지("막대에 마우스 올리면 바로 -- 지금은 몇 초 기다려야", "배치작업의 히스토그램도").
1. **목록 컬럼** 실 사용량·파일 수·hot 비율(atime 180일) -- 타깃마다 최신 성공 scan 기준. 리포트를 못 읽으면 용량만 DB
   기록값 + "(DB)", 파일 수·hot 은 —.
2. **온도 추이 툴팁 위치·내용**: 열 번호 비율로 차트 전체 폭 위에 놓던 결함(실측 첫 열 x=299 인데 툴팁 x=407, 끝 열 515 인데
   1082) -> 열의 실제 사각형 옆(포털·고정 좌표). 시각·요청자·실 사용량·파일 수·hot 비율 + 색 견본별 구간("1일 이내"·
   "181일~1년"·"10년 이상")·용량·비중, 180일 경계 점선.
3. **필터**: 스토리지(정확히 일치, 등록 ∪ 스캔 기록 이름 -- 미등록 표시) + 경로(부분 문자열) 동시.
4. **최근 스캔 정렬**(서버가 limit 전에) + "N일 전", 30일 주황·90일 빨강.
5. **CSV 내보내기**: 지금 필터·정렬, 항목당 한 줄, 69열(테스트베드) -- 스토리지 정보·절대경로·스캔 횟수·최초/최근·경과
   일수·최신 요청/잡/요청자·실 사용량·직전 대비 증감·hot 비율 3축·요약 수치·파손 경로 수·축×구간 바이트·크기 구간 개수.
   RFC 4180 + 수식 주입 방어 + UTF-8 BOM. 상한 5000(넘으면 알림).
- **즉시 툴팁**(components/ui/HoverTip): 배치 상세 히스토그램·대시보드 잡 통계 막대가 브라우저 title(지연 1초+) 대신
  진입 즉시 구간·값·비중·누적.
- 백엔드: scan 리포트 **투영 결과 캐시** `scan_report_digests`(불변 리포트 -- 목록·내보내기·이력이 공유), 필터·정렬·
  최근 잡 창 쿼리, `/export`·`/scan-storages`. hot 비율이 dscan 마지막 구간 `[3651d,INF]`(상한 없음) 때문에 "—"가 되던
  기존 결함도 고침.
- 적대적 리뷰(21 에이전트) 반영: 깊은 중첩 리포트의 RecursionError 500(요청자가 자기 아티팩트를 바꿀 수 있다), 내보내기
  1만 행이 api 메모리 한도·이벤트 루프 정지, 폴링으로 막대가 줄면 툴팁이 페이지를 죽이던 것, 좁은 화면·포커스 스크롤 툴팁.
- d157: 실 Chrome 에서 오른쪽 정렬 「스캔 횟수」와 「최근 스캔」이 붙어 "4"+"1시간 전"이 "41시간 전"으로 읽히는 것을 보고
  여백.

실증(d156 빌드 72522a2f / 커밋 4482335, d157 빌드 5d2f1145 / 커밋 fc97ffc, 실 Chrome·페이지 오류 0): 목록 8타깃 새 열 값
(ldap-e2e 16.0 MiB·26·100%), 39~59일 전 주황, 오름차순 첫 행 team/sub1(59일 전), cephfs-dms+"ldap" 3행, 온도 툴팁이 첫·끝 열
오른쪽 8px 에 붙고 범례 9구간, CSV 실제 다운로드(BOM·8행·69열·"8개 항목을 내보냈습니다"), 배치 히스토그램 툴팁이 hover
3ms 뒤 표시(title 0개), 대시보드 처리량 막대도 즉시. 375px: 페이지 가로 넘침 0, 툴팁 화면 안.

테스트: 백엔드 2207 passed(사용량 분석 +13·마이그레이션), 프런트 842 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 배치 실행 설정 변경(종단 배치) + 대시보드 새로고침 + scan 히스토그램 툴팁 — **완료·실증**(2026-10-02, d155)

사용자 요청 세 가지.
1. **배치 취소 후 재실행 시 실행 환경 변경**: 종단(완료·취소) 배치에서 동시 실행 상한·우선순위·노드 수·노드당 프로세스 수·
   연산 옵션을 바꿀 수 있다(`PATCH /api/admin/batches/{id}/execution`, 배치 상세 「실행 설정 변경」). 바뀐 값은 다음 재실행
   (전체·실패분·선택 재실행, 항목 추가)의 자식부터 적용되고 끝난 항목의 기록은 그대로. 활성·PreviewReady 는 409
   `batch_settings_locked`. 생성과 같은 특권 게이트·검증, 바뀐 키만 audit_log `batch/execution_settings`. 실행 신원·연산·
   항목은 대상 아님. 옛 규칙 옵션(이름 chown·top_k)이 남은 배치도 여기서 고쳐 다시 돌릴 수 있다.
   - 적대적 리뷰(16 에이전트) 반영: sync `:rerun-failed` 가 무조건 Running 이라 바꾼 delete·chown 이 배치 미리보기·확인 없이
     root 로 돌던 것(→ `:rescan` 과 같은 분기, sync 는 Previewing), orchestrator 가 틱 스냅샷 행으로 자식을 만들어 취소→변경→
     재실행이 한 틱 안이면 옛 값이 실리던 것(→ `_drive` 가 행을 다시 읽음), 다이얼로그의 숫자 칸·명시 false·64 초과 저장값·
     옛 옵션 키 처리, 공허하게 통과하던 음성 테스트.
2. **대시보드 노드/리소스 새로고침 버튼**: 노드 메트릭(고른 기간 그대로)과 노드 목록을 다시 읽고 옆에 「갱신 HH:MM:SS」.
3. **scan 히스토그램**: 데이터 온도 막대 위 용량 글자(길면 잘림)를 빼고 누적 % 선만 — 구간별 용량·비중은 막대 툴팁.
   파일 크기 분포도 툴팁(개수·비중), 총 개수는 제목 「파일 크기 분포(개수) · 총 N개」로.

실증(d155 빌드 9ce7bacc / 커밋 afb3de4, 실 Chrome·페이지 오류 0):
- 실행 설정: 실증 배치(scan, 노드 4·프로세스 1) 실행 중 PATCH → 409 `batch_settings_locked`, 취소 뒤 다이얼로그가 지금 값
  (4/1)으로 채워지고 「변경 없음」 잠김 → 노드 2·프로세스 2 저장 → 전체 재실행 → Completed. 새 자식 payload node_count 2·
  procs 2, **mpi-hostfile 2줄 모두 `slots=2`**, 감사 `mason {node_count:4, procs_per_node:1} → {2, 2}`. 옛 `top_k` 배치의
  다이얼로그는 "지원하지 않는 옛 옵션 — 저장하면 빠집니다: top_k=100"(저장은 하지 않음).
- 대시보드: 새로고침 클릭 → 메트릭 1회 재조회, 갱신 시각 12:50:12 → 12:50:14.
- 히스토그램(8월 데이터 온도 실증 배치): 차트 안 용량 글자 0, 막대 툴팁 `[2d,7d]: 565.9 KiB (61%)`, 제목 「파일 크기
  분포(개수) · 총 547개」, 툴팁 `0~4K: 484 (88%)`.

테스트: 백엔드 2194 passed(실행 설정 32+α·다이얼로그 옵션 키 == 서버 스펙 계약·orchestrator 재확인·sync 재실행 미리보기),
프런트 814 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 잡 러너 mpi-hostfile IP 전용(워커 준비 재시도) + `workers_unreachable` — **완료·실증**(2026-10-02, d154)

프로덕션 간헐 실패: dscan rc 255, stderr `ssh: Could not resolve hostname <job>-worker-0.<job>: Temporary failure in name
resolution`, hostfile 에 worker-0 만 이름·나머지는 IP. 원인 — 러너가 호스트당 getent 를 **한 번만** 하고 실패하면 DNS 이름을
그대로 hostfile 에 썼고, ssh 대기는 90회 뒤 조용히 통과했다. Volcano svc 는 Ready 파드만 DNS 에 올리는데(publishNotReady-
Addresses 없음) launcher 가 워커보다 먼저 Ready 가 되는 일이 흔해, 성공한 테스트베드 잡의 hostfile 에도 앞 번호 워커가 이름으로
남아 있었다 — mpirun 시점 이름 조회가 한 번 더 실패하면(airgap 업스트림 SERVFAIL → EAI_AGAIN) 잡이 죽었다.
- 러너 `_wait_workers_ready`: 호스트마다 getent 가 **IP 를 줄 때까지** + 그 IP 로 ssh 가 될 때까지 재시도, 전체 공유 제한
  300초(`DMS_JR_WORKER_READY_TIMEOUT_SECONDS`). hostfile 은 **IP 만**(이름 폴백 제거 — ARCHITECTURE 불변식). 워커별
  `DMS_JR_WORKER_READY host= ip= waited=` 줄.
- 제한 초과면 mpirun 없이 `DMS_EXEC_REASON=workers_unreachable` + `DMS_JR_WORKER_UNREACHABLE host= stage=resolve|ssh` 를
  남기고 summary returncode null. stepper 가 표식을 사유 코드 `workers_unreachable` 로 승격(폴백 preview_failed/
  execution_failed, TIMED_OUT 무변경), 사유 코드 양쪽 등록.

실증(d154 빌드 9ff1b82f / 커밋 41fe294, 잡 이미지 dms-mpifileutils:d154 릴리스): 테스트베드 scan 4회(dms_test·ldap-e2e 교대,
4노드) 전부 Succeeded, mpi-hostfile 16줄 전부 IP, 워커 16개 중 15개가 IP 를 받기까지 1~2초 대기(옛 코드라면 이름으로 남았을
워커). 실패 경로는 실 d154 이미지로 — 풀리지 않는 워커 이름 + 제한 6초: mpirun 없이 7초 뒤 exit 1, 표식·`stage=resolve
ready=0/1` 줄, summary `returncode: null`, mpi-hostfile 미생성.

테스트: 백엔드 2154 passed(러너 재시도·공유 제한·실패 표식·stepper 승격·사유 코드 커버리지), 적대적 리뷰 반영(뮤테이션 4/4 검출).

### ✅ 정책 카드 지표 한 줄 정렬 — **완료·실증**(2026-10-02, d152·d153)

사용자 요청: 정책의 작업 종류별 카드(dsync·nsync 등)에서 병렬 실행·우선순위·큐 등이 두 줄에 걸쳐 있는데 한 줄에
들어갈 것 같다 — 부족하면 자연스럽게 두 줄로.
- 고정 3열(병렬·우선순위·큐) + 2열(타임아웃 둘) 두 격자를 **한 격자**로: `grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]`.
  넓으면 다섯 칸 한 줄, 좁아지면 칸 수가 줄며 줄바꿈.
- d152 실 Chrome 에서 좁은 칸의 한국어 보조 문구가 낱자로 끊기는 것("낮춰집/니다", "프로세/스")을 보고 d153 에서
  `break-keep`(단어 단위 줄바꿈).

실증(d152 빌드 65de15be / 커밋 cd9c618 → d153 빌드 9c904448 / 커밋 5c9a619, 실 Chrome·페이지 오류 0): dsync·nsync 카드
지표 칸 — 폭 1440·1280 은 한 줄 5칸, 1024 는 3+2, 768 은 2+2+1, 375 는 1열, 모든 폭에서 가로 넘침 없음. d153 은 보조 문구가
단어 사이에서만 줄바꿈.

테스트: 프런트 799 passed(정책 지표 격자 테스트 추가) + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 포탈 서브네임(운영자 설정) + 탭 아이콘 — **완료·실증**(2026-10-02, d150·d151)

사용자 요청 2건: ① 브라우저 탭 아이콘을 마블 '닥터 둠'으로 ② 포탈 메인 이름의 서브네임을 운영자가 설정(예:
"AI Storage Portal - SSC", DAI-CAE, DAI-OA).
- **서브네임**: `control_state.portal_subtitle`(CREATE + `_ensure_columns`), GET `/api/portal-info`(공개 — 로그인
  화면도 그린다), PUT `/api/admin/portal-settings`(관리자, 감사 `portal_settings`, 40자·제어/서식 문자 거부 →
  `invalid_portal_subtitle`). 관리 → **포탈 설정** 화면(미리보기·저장·지우기). 사이드바는 이름 아래 한 줄(240px 폭에
  "메인 - 서브" 한 줄은 넘친다), 로그인 화면·브라우저 탭 제목은 "AI Storage Portal - SSC". 2026-08-20 의 "서브텍스트
  없음" 결정을 이번 요청으로 바꿨다.
- **탭 아이콘**: `frontend/public/favicon.svg`(번들 — 런타임 airgap, 외부 URL 0). 닥터 둠은 마블의 저작권·상표
  캐릭터라 그 도안을 옮기지 않고 **오리지널 "강철 가면" 아이콘**을 넣었다 — 사용 허가된 이미지가 있으면 이 파일만
  교체하면 된다(포탈 설정 화면에 안내).
- **d150 실증에서 잡은 결함**: 서버는 200 image/svg+xml 을 줬는데 아이콘이 깨져 보였다 — SVG 주석 안의 `--` 가
  XML 위반이라 브라우저 파싱 실패(빌드·타입검사·단위 테스트 어느 것도 못 잡음). d151 에서 고치고 `tests/test_favicon.py`
  가 SVG 를 XML 로 읽고 외부 참조가 없음을 고정한다.

실증(테스트베드 d150 빌드 104c82b6 / 커밋 07ba1fc → d151 빌드 8744be66 / 커밋 a0781ea): 실 Chrome(페이지 오류 0) —
포탈 설정에서 "SSC" 저장 → 미리보기·사이드바 두 번째 줄 "SSC"·탭 제목 "AI Storage Portal - SSC"(대시보드로 이동해도
유지)·쿠키 없는 로그인 화면 브랜드와 탭 제목 "AI Storage Portal - SSC" → 지우기로 원복(서브네임 없음, 탭 제목 "AI
Storage Portal"). d151: /favicon.svg 200 image/svg+xml, 탭 아이콘·화면 미리보기 요청 둘 다 200, 이미지 naturalWidth
150(그려짐), 16·32·64·128px 렌더 확인.

테스트: 백엔드 2129 passed(d150) + test_favicon 3, 프런트 798 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ sync chown 숫자 uid:gid 전용(이름·옛 배치 거부) + 대시보드 노드/리소스 한 줄 — **완료·실증**(2026-10-01, d149)

사용자 결정 2건: ① chown 이름 처리는 "1번 — 서버가 숫자 아닌 chown 을 거부", 이름이 든 기존 배치도 거부 ② 대시보드
노드/리소스를 펼침 없이 한 줄로(Load(1분평균)·메모리·수신·송신, 스토리지 사용% 제외).
- **왜**(d146 때 미룬 결정, 이번에 코드로 재확인 — d146 기록·경고 문구의 원인 서술 일부 정정): 잡 이미지에 LDAP NSS 가
  없어 dsync/nsync 의 getpwnam/getgrnam 이 컨테이너 파일만 본다. LDAP 이름은 못 찾아 미리보기가 사유 없는
  preview_failed, `users` 같은 이름은 데비안 기본 gid(100)로 풀려 미리보기는 통과하고 실행에서 실패/무시, **root 실행이면
  실행 신원 이름이 /etc/passwd 에 덧붙인 uid 0 줄로 풀려 목적지가 조용히 root 소유**(숫자 변환 실패가 아니다).
- **세 곳에서 막는다**(`domain.chown_problem` 하나로 판정: 숫자 = 정상, 이름 모양 = `chown_name_not_supported`, 그 밖 =
  `invalid_option`): 제출 검증(단건·배치 생성·항목 추가/수정/교체 422), 이름이 든 옛 배치(확인·항목 재실행·실패분
  재실행·전체 재실행 422 — `_reject_stale_options`; 자식 생성 시점엔 orchestrator 가 그 항목만 Rejected — 예외를 올리면
  run_once 가 **모든 배치**를 매 틱 막는다; `reject_queued_item` 은 아직 Queued 일 때만 바꾸고 그때만 실패 집계), 규칙
  전의 대기 잡(stepper `_build_spec` 관문, dsync·nsync, `chown_name_at_step` + fail-closed).
- **포탈**: 단건·배치 생성의 이름 chown 은 경고가 아니라 오류(다음 잠김, 서버와 같은 분류), 고급 옵션은 오류가 있으면
  스텝을 오가도 펼친 채, 배치 상세는 확인·재실행 거부 사유를 보이고(전엔 버튼이 죽은 것처럼 보였다) 이름 배치엔 "더 이상
  실행할 수 없음" 안내. 대시보드 노드/리소스는 노드당 한 줄(펼침·load5/15·스토리지 사용%·마운트/도구/계정 요약 제거 —
  스토리지 사용%는 공유 FS 라 노드마다 같은 값, 상세는 노드 화면).
- **적대적 리뷰 2라운드**(1차 7건 → 2차 0건): 확인·재실행 422 가 화면에 안 보이던 것, 거부 집계 경합(삭제와 겹치면
  failed_count 과다), nsync 관문 테스트 공백, 단건 폼에 뜨던 배치 전용 문구, 접힌 고급 옵션에 숨은 오류.

실증(테스트베드 d149, 빌드 f62544b2 / 커밋 2140afb): d148 에서 이름 chown 옛 배치를 만들어 즉시 취소(그땐 받아들여짐) →
d149 스크립트 13/13 — 단건 이름 4모양 422 `chown_name_not_supported`·이상한 모양 `invalid_option`·숫자 202(즉시 취소)·배치
생성 422·옛 배치 전체 재실행/항목 추가/전체 교체/항목 수정 422 + 상태·항목 불변. 실 Chrome(페이지 오류 0): 대시보드 노드 5개
× 4칸(Load(1분평균) 코어 2 기준선·메모리·수신·송신), load1/5/15·마운트 줄 0, 노드 이름 버튼 0; 옛 배치 상세 안내 +
전체 재실행 거부 사유 표시. 실증 배치 삭제.

테스트: 백엔드 2114 passed, 프런트 790 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 인증 메일 Knox 릴레이 + 포탈 메일 설정 + 인증번호 무차별 대입 상한 — **완료·가짜 릴레이 실증**(2026-10-01, d147·d148)

사용자 요청: `request_verification_code()` 를 참고 코드(mailer.py — 메신저 서버의 Knox 메일 릴레이
`knox_mail_dms_certi`, TCP 8025, Bearer RELAY_TOKEN)로 교체하고, Knox 인증 키·릴레이 IP·포트(8025) 등을 포탈에서
설정. 사내 실 API 는 테스트베드 밖이라 "구현 및 fake 검증 및 리뷰까지" — 가짜 릴레이 `tests/fake_knox_relay.py`
(mailer 가 기대하는 계약의 거울)로 끝까지 태웠다. **실제 릴레이 응답 모양은 사내에서 처음 확인된다**(계약이 다르면
mailer 쪽 가정이 틀린 것).
- **발송**(`api/mailer.py` = 참고 구현 + 리다이렉트 미추종·프록시 무시 + `/healthz` 연결 확인 + 테스트 메일):
  인증번호는 HTML 본문에만, 발송 성공 뒤에만 저장(실패가 메일함의 이전 코드를 죽이지 않게), 요청은 갔는데 응답이
  없으면(`relay_no_response`) 저장 + 화면 "발송 확인이 늦어지고 있다", HTTP 가 아닌 응답(포트 오설정)은
  `relay_bad_response` 502. 미지·빈 발송 방식은 발급 전 500.
- **상한**: 수신자 5/10분(참고 구현)·IP 20/10분·전체 300/10분·동시 8 — 모두 통과할 때만 모두 기록, 거절 이벤트는
  (상한, 키)마다 창에 한 번. **인증번호 추측 상한 세 층**: 코드당 5회, 아이디·용도별 누적 10회/24시간
  (`verification_failures`, 재발급으로 초기화 안 됨 → 429 `verification_locked`), IP 별 틀린 코드 20회/24시간
  (429 `verification_client_locked`, 검사~기록 원자).
- **포탈 관리 → 메일 설정**(`routes_mail_settings`, 단일 행 `mail_settings`, 해석은 `mail_config.resolve_mail_config`
  하나 — 포탈 > env > 기본, 칸별 출처 태그): 발송 방식·프로토콜·IP·포트·인증 키·타임아웃·서비스명, 연결 확인, 테스트
  메일. 키는 봉인 전송(비밀번호와 같은 통로, 용도 `mail_relay_token`) + `secret_box` 저장 암호화, 응답·감사·이벤트에
  값 없음. 키는 주소에 묶임(주소 변경 시 재입력 422, env 키는 env URL 에만, 오래된 탭의 키 저장 409), 변경·발송은 세션
  관리자만, stub 전환은 위험 확인 체크 뒤에만, 키 지우기는 2단계·키만. 로그인·계정 화면의 `@samsung.com` 하드코딩
  제거(`GET /api/auth/mail-info`).
- **적대적 리뷰 워크플로 5라운드**(1차 지적 반영 뒤 2차 20건 → 3차 9건 → 4차 2건 → 5차 0건): 재발급마다 시도 횟수가
  초기화돼 4자리를 하루 ~30% 맞히던 계정 탈취(high, 재현), 아이디별 상한만으로는 IP 하나가 계정을 돌며 하루 ~1.4 계정
  (high), 거절이 앞 상한(남의 수신자 몫)을 태우던 잠금 DoS, 거절마다 events 행, 오래된 탭의 키 저장이 진짜 키를 남이
  바꾼 주소에 묶던 유출, 동시 요청이 IP 상한을 2~3배 넘던 경합(락 없으면 32/20 — 대조 실험), HTTP 아닌 응답을 "갔을
  수도"로 분류해 보낸 척하던 것, 저장 중 입력 유실, 프록시·리다이렉트 테스트가 회귀를 못 잡던 것 등.

실증(테스트베드 d147 → d148, 가짜 릴레이 luminous:8025, dms-api 파드에서 도달 확인): 빌드 b5359403(커밋 c2f28bb) →
dms-api·controller d147 applied. 스크립트 22/22 + 누적 잠금 별도 — 봉인 키 저장(평문 422)·키 없이 주소 변경 422·
연결 확인·테스트 메일·가입(메일 코드)·로그인·재설정·수신자 상한 429(Retry-After 600)·막힌 요청 무발송·마지막 코드
유효·틀린 코드 10회 뒤 재발급·맞는 코드 모두 429 `verification_locked`(retry-after 86386)·잘못된 키 502 + 메일함 이전
코드로 가입 201(발송 성공 뒤에만 저장)·테스트 메일 reason=unauthorized. 실 Chrome(페이지 오류 0): stub 경고 → UI 로
knox_relay·IP·포트·키 저장 → 연결 확인·테스트 메일 성공, 포트 9025 면 키 재입력 요구·저장 꺼짐, 로그인 화면 도메인
안내·"인증번호를 보냈습니다"(개발용 코드 미노출) → 아웃박스 코드로 UI 가입 완료, 인증 메일 HTML 렌더 확인. 프로토콜·포트
칸의 출처 태그가 두 줄로 쪼개져 d148(빌드 d670dddf, 커밋 a2273a8)로 폭 수정 → 태그 6개 모두 한 줄. UI 로 원복(키 지우기
2단계 → stub 확인 체크 전 저장 꺼짐 → 저장) — 발송 방식 env(stub)·포탈 칸 전부 비움·키 없음, 테스트 계정 삭제, 가짜 릴레이
종료.

테스트: 백엔드 2093 passed(3차 수정 기준 전체) + 4차 수정 관련 파일 통과, 프런트 784 passed + router 로그아웃 1건(부하
시 알려진 불안정 — 단독 18/18) + tsc + 빌드(외부 URL 0), e2e 9 passed(최종 코드).

### ✅ sync 목적지 조건·소유권 안내(사용자·운영자) + 정책 카드 한 줄·정책 키 제목 — **완료·실증**(2026-10-01, d146)

사용자 요청 2건: ① Sync 안내사항에 "목적지가 없는 경우"와 "기본적으로 목적지는 요청자 본인 uid:gid 로 셋업된다"를
추가 — 사용자 및 운영자 포탈 둘 다 ② 정책 카드를 한 줄씩, 이름을 동기화·노드 간 동기화 대신 dsync·nsync 등으로.
- **안내 문구의 단일 출처** `lib/syncOwnership`(서버 `_auto_chown` 미러): chown 지정 > root(소스 소유 보존) > 실행 신원
  uid:LDAP 주 gid. 사용자는 늘 "요청자 본인", 운영자는 실제 설정대로 — 운영자 기본(root)은 "소스 그대로"라서 사용자 요청
  문구("요청자 본인 uid:gid")를 운영자에게 그대로 쓰면 거짓이 된다.
- **단일 작업**: 대상 단계 카드 "목적지 조건과 소유권"(목적지가 없는 경우 — 새로 만들고 상위는 이미 있어야 하며 중간
  디렉토리는 안 만듦 / 이미 있는 경우 / 소유권 / 보조 그룹 권한 미적용), 확인 단계 "목적지 조건"·"목적지 소유" 행.
  **배치 생성**: 같은 안내(root) + 확인 행. **배치 상세** 항목 추가·수정·CSV 교체에 한 줄 안내. 거부 사유 문구는 역할
  중립("작업을 실행하는 계정").
- **적대적 검증 워크플로 4회**(사실 — 백엔드·러너·포크 dsync/nsync 소스·테스트베드 실측, UI·테스트, 누락 탐색)가 처음
  문구의 오류를 잡았다: root 는 최상위만이 아니라 **이미 있던 같은 경로 항목 전부**를 소스 소유·권한·시각으로 되돌린다
  (dsync/nsync 기본 비교); 비 root 에서 남의 소유로 chown 하면 dsync 는 실패하지만 **nsync 는 소유 변경을 건너뛰고
  성공**; 권한 비트·시각은 소스 그대로라 소스 그룹 권한이 주 그룹에 적용; preflight·도구는 uid·주 gid 만(보조 그룹 미적용);
  **chown 의 이름은 잡 컨테이너(LDAP NSS 없음)에서 풀리지 않아 미리보기가 실패하고 root 실행에선 uid 0 으로 잘못
  해석**(기존 결함 — 이번엔 예시를 숫자로 바꾸고 이름 입력에 경고만, 서버 검증 변경은 별도 결정). 4차 지적 0건.
- **정책 카드**: 2열 격자 → 한 줄에 하나, 제목 = 정책 키(scan·dsync·nsync·rm — 수정 창 제목·감사 로그와 같은 이름),
  실행 도구명이 다른 scan(dscan)·rm(drm)만 옆에 표기.

실증(테스트베드 d146): 빌드 38245b0e(커밋 b9ee2d9) → dms-api·controller 릴리스 applied, 가드 "이미지 변경 없음". 실 Chrome
(페이지 오류 0, 제출 없음): alice 카드 "요청자 본인 계정 기준"·목적지 없는/있는 경우·"요청자 본인(alice)의 uid:gid"·"실행
신원" 미노출, 확인 행 목적지 소유 = 요청자 본인(alice)의 uid:gid(주 그룹); mason(root 기본) 카드 = 소스 소유 그대로(기존
같은 경로 항목 포함)·상위 디렉토리는 있어야(권한 검사 우회), 확인 행 = 소스의 소유자·그룹 그대로(root 실행); 정책 카드 4장
x=260·폭 1160 세로 배치, 제목 dsync / nsync / rm(도구 drm) / scan(도구 dscan); 배치 생성 안내·배치 상세 항목 추가 한 줄 정상.

테스트: 백엔드 2019 passed, 프런트 764 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 배치 작업 메뉴를 작업 그룹으로 + 배치 동시 실행 상한 기본 32 — **완료·실증**(2026-10-01, d145)

사용자 요청: 배치 작업 메뉴가 운영 밑에 있는데 작업 밑에 둬야 한다, 동시 실행 기본값을 32로.
- **메뉴**: 작업 그룹 = 단일 작업 → 배치 작업 → 전체 작업(제출 동선 둘 다음 목록). 배치 작업은 관리자 전용
  화면이라 항목에 `adminOnly` -- 사용자에겐 지금처럼 단일·전체 두 항목만. 크럼도 `HOME > DMS > 작업 > 배치
  작업`(생성·상세는 부모 항목으로 귀속).
- **동시 실행 상한 프리필 2 → 32**(`BatchCreate.DEFAULT_MAX_CONCURRENCY`, placeholder 도). 서버엔 기본값이
  없고(필수 필드, 1..64) 화면이 늘 바디에 싣는다 -- API 무변경. 상한 의미(배치 하나가 동시에 미리보기·실행하는
  항목 수, 배치 간 전체 상한 없음, 자원이 모자라면 Volcano 큐 대기)는 그대로.

실증(테스트베드 d145): 빌드 74ab5b48(커밋 d96a11e) → dms-api·controller 릴리스 applied, 가드 "이미지 변경
없음". 실 Chrome(페이지 오류 0): mason 사이드바 운영 = [대시보드, 사용량 분석, 빌드, 릴리스, 컨트롤 상태,
아티팩트 경로], 작업 = [단일 작업, 배치 작업, 전체 작업], `/admin/batches` 크럼 `HOME > DMS > 작업 > 배치 작업`,
배치 생성 실행 제어 단계의 동시 실행 상한 = 32(제출 전 단계에서 멈춤 -- 배치 미생성); alice 작업 = [단일 작업,
전체 작업].

테스트: 프런트 743 passed + tsc + 빌드(외부 URL 0), e2e 9 passed(백엔드 코드 무변경).

### ✅ 감사 로그 무한 스크롤 — **완료·실증**(2026-10-01, d144)

사용자 보고: 감사 로그 히스토리가 수십 개 수준밖에 안 보인다 -- 스크롤을 내리면 계속 더 보이게. 원인은
`GET /api/admin/audit-log` 가 최신 50건(limit 기본값)만 주고 화면이 그 한 번의 조회를 그렸던 것.
- **API**: `before`(키셋 커서 = 이전 쪽 마지막 행의 id) + `limit` 1..200(범위 밖 422 -- 예전엔 상한이 없어
  limit 로 전량 SELECT 가 가능했다). 파라미터가 없으면 예전처럼 최신 50건, 응답 모양(목록) 그대로. offset 이
  아닌 이유: 보는 동안 새 기록이 위에 쌓여도 쪽 경계가 밀리지 않는다(id 는 PK 라 범위 조회가 싸다).
- **포탈**: `useInfiniteAuditLog`(한 쪽 50건, 덜 찬 쪽 = 끝) + 표 끝 감시 노드(IntersectionObserver, 바닥
  200px 전) -- 전체 작업 화면과 같은 방식. "N건 표시 — 스크롤하면 더 불러옵니다" / "마지막 기록입니다 — 전체
  N건". 다음 쪽 실패는 알리고 **자동으로 다시 당기지 않는다**(감시 노드가 보이는 채라 관찰자가 다시 붙을
  때마다 실패 요청이 연달아 나간다) -- 「다시 시도」 버튼. 재조회 실패는 받아 둔 목록을 두고 경고만.

실증(테스트베드 d144): 빌드 2e755975(커밋 88a6794) → dms-api·controller 릴리스 applied, 가드 "이미지 변경
없음". API 8항목 ALL OK -- 파라미터 없음 = 최신 50건, 50건씩 끝까지 340건 7쪽(내림차순·겹침 없음) = 200건
쪽 2쪽과 같은 결과, limit=0·201·100000·before=0 → 422. 실 Chrome(페이지 오류 0): 스크롤마다 50→100→…→300→340건,
요청 `before=291,241,191,141,91,41`, 끝에서 "마지막 기록입니다 — 전체 340건"(API 합계와 일치).

테스트: 백엔드 2019 passed, 프런트 741 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 사용자 sync 허용 스토리지 쌍(기본 전부 불가) + 메뉴 접힘 상태 유지 — **완료·실증**(2026-09-30, d143)

사용자 요청 2건: ① 왼쪽 메뉴는 처음 로그인했을 때 전부 펼치고, 그 후 화면을 오갈 때는 접힘 상태 유지
② 사용자 sync 가능한 스토리지 쌍 policy -- 기본 전부 불가에 허용 쌍을 추가, 사용자가 소스 또는 목적지를
고르면 다른 쪽 선택지에서 불가 항목을 뺀다.
- **메뉴**: `lib/navState`(localStorage `dms.nav.collapsed.v3`) -- 셸이 라우트마다 리마운트돼도·새로고침·
  새 탭에서도 유지. 로그인 성공·로그아웃이 저장분을 지워 로그인 직후는 전부 펼침. d142 의 경로 이동 자동
  펼침은 "유지"를 깨서 제거하고, 접힌 그룹이 현재 화면을 품으면 헤더에 "현재 화면" 표식(aria-describedby).
  e2e 가 잡은 회귀: 그룹 버튼에 aria-label 을 달자 `getByLabel("스토리지")` 가 단일 작업 폼 셀렉트와 겹쳐
  E4 strict 위반 → 이름은 내용에서, 표식은 aria-hidden + 설명으로.
- **허용 쌍**: `sync_pairs`(방향 있음 -- A→B·B→A 별개, A→A 도 한 쌍) + `SyncPairsRepository`(멱등 추가·
  삭제·감사, 존재 확인은 삽입과 같은 트랜잭션). 강제는 `sync_pair_allowed` 하나로 제출 403·planner 재확인
  (`pair_exempt` = 관리자 계정·토큰 모양·배치 자식)·컨펌 게이트. 스토리지 삭제는 같은 트랜잭션에서 쌍 정리.
  API `/api/admin/sync-pairs`(목록·추가·삭제), `/api/user/sync-pairs`(restricted + 사용자가 고를 수 있는
  스토리지끼리의 쌍만).
- **포탈**: 관리 → 정책에 「사용자 Sync 허용 스토리지 쌍」 매트릭스(행 소스 × 열 목적지, 체크 = 즉시 저장,
  관리자 전용·비활성이 낀 칸은 회색 "사용자 미적용", 허용 쌍 칩 목록, 적용 쌍 0개 경고). 단일 작업 화면은
  사용자에게 허용 조합만 보인다(`lib/syncPairs.syncChoices` -- 한쪽을 고르면 다른 쪽이 그 짝만, 현재
  선택은 목록에서 빠져도 남겨 비울 수 있게, 허용 밖 조합은 대상·확인 단계에서 이유와 함께 잠금). 관리자는
  조회·필터 없음.
- 독립 리뷰(에이전트 1): high/medium 0, low 6건 전부 반영 -- 배치 면제가 d142 관리자 전용 판정으로 번진 것
  분리(`pair_exempt`), 존재 확인 트랜잭션화, 업그레이드 노트(롤아웃 시점 Pending 사용자 sync 는 Rejected),
  확인 단계 문구, 삭제 시 쌍 캐시 무효화, 재조회 실패에도 매트릭스 유지, 죽은 `groupLabelFor` 제거.
- **업그레이드 주의**(deploy/README §6): 허용 쌍이 비어 있으면 일반 사용자 sync 가 전부 403 -- 롤아웃 직후
  관리 → 정책에서 조합을 허용해야 한다.

실증(테스트베드 d143): 빌드 96d9c8af(커밋 793fa18) → dms-api·controller 릴리스 applied, 가드 "이미지 변경
없음". API 13항목 ALL OK -- 쌍 0개: alice 조회 restricted·빈 목록, alice sync 403 `sync_pair_not_allowed`, 관리자
조회 restricted=false / 쌍 추가 201 → alice 조회에 보임, 반대 방향 403 / **planner 게이트**: 제출 202 직후 쌍
해제 → Rejected `sync_pair_not_allowed` / **컨펌 게이트**: ConfirmPending 중 해제 → alice 컨펌 403, 잡은
ConfirmPending 유지 → 취소 / 관리자는 비허용 조합도 202(취소). 감사 로그에 sync_pair add·remove 11행.
실 Chrome(페이지 오류 0): alice 선택지 처음 소스·목적지 [cephfs-dms, cephfs-third](쌍 없는 cephfs-secondary
제외) → 소스 cephfs-third 선택 시 목적지 [cephfs-third] → 목적지 cephfs-dms 선택 시 소스 [cephfs-dms];
mason 정책 매트릭스 9칸·체크 3·"허용된 쌍 3개"; 메뉴는 저장분 없는 새 컨텍스트에서 전부 펼침 → 운영 접기 →
사이드바 링크 이동·운영 화면 직접 이동·새로고침에도 접힘 유지 + 헤더 "현재 화면". 테스트베드에는 alice
흐름용으로 **cephfs-dms → cephfs-dms 쌍 하나**를 남겼다.

테스트: 백엔드 2018 passed, 프런트 737 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 포탈 개선 7종 — 스토리지 사용 범위(관리자 전용)·노드 상세 모달·메뉴 펼침·잡 통계·아티팩트 툴팁·정책·sync 조건 — **완료·실증**(2026-09-30, d142)

사용자 요청 7건: ① 스토리지를 관리자에게만/사용자에게도 노출할지 설정(비활성 두 종류: 완전 비활성 ·
사용자에게만 비활성) ② 노드 상세를 창으로, UI 개선, 마지막 리포트 열을 맨 끝에, 오래되면 빨간 경고 ③ 왼쪽
메뉴 기본 전부 펼침 ④ 대시보드 잡 통계 내용별 구분·테이블 경계 ⑤ 아티팩트 경로 변경 주의점 경고 툴팁
⑥ 정책 UI 개선 ⑦ sync 목적지 상위 디렉토리 쓰기 권한 조건 명시.
- **사용 범위**: `storages.user_enabled`(CREATE + `_ensure_columns`, 기배포 NULL → 1 백필) × 기존 `enabled`.
  정의는 `storage_open_to_users` 하나. 관리자 전용 강제 지점: 사용자 목록 제외(관리자 피커는 "(관리자 전용)"),
  제출 403 `storage_admin_only`, planner 재확인, **컨펌 게이트**(ConfirmPending 중 관리자 전용이 된 사용자
  잡), 스캔 경로 등록. PUT 생략 = 유지(옛 클라이언트). 스토리지 탭: 행 셀렉트 + 범례(개수) + 비활성 행의
  이전 범위, 다이얼로그 세 상태 라디오.
- **노드**: 목록(상태·Ready 배지·CPU·메모리 막대·상세·**마지막 리포트 맨 끝**), 서버 fresh=false 면 빨간
  "리포트 지연"(placement 와 같은 판정), 노드 시각과 서버 수신 시각 2분 초과 차이도 빨강(음수는 "시계 또는
  프로브 지연" -- probed_at 이 프로브 전에 찍혀 원인을 단정하지 않음). 상세는 xl 모달(요약 타일·구획 표).
- **메뉴**: 첫 진입 전부 펼침(sessionStorage 키 v2). **잡 통계**: 요약 타일 + 구획 4개 + 박스·boxed 표 +
  세그먼트 기간 선택. **아티팩트**: "변경 전 주의" WarnTooltip(의존성 없음, hover·focus·클릭·Esc).
  **정책**: 도구별 카드(용도, 병렬도, nsync 면당·합계 2배, clamp, 적용 시점) + 묶음 다이얼로그.
  **sync 조건**: 대상 스텝 카드에 "상위 디렉토리가 이미 있고 쓰기 권한 필요(목적지가 있어도)" + 실제
  절대경로(`destinationParent`), 확인 스텝·배치 생성에 재노출. 공용: Dialog size·창 닫기(X, DOM 끝).
- 배포 전 화면 확인: vite 개발 서버(/api → 테스트베드 프록시) + 세션 쿠키로 7개 화면을 실데이터로 찍어
  범례 톤·메모리 열 여백·모달 X·사유 표 "건수" 줄바꿈·목적지 문장을 다듬었다.
- 독립 리뷰(에이전트 1) 11건 중 10건 반영(위 컨펌 게이트, 토큰 판정 좁힘(shared-token·node:* 모양만),
  시각 차이 문구, nsync 면당, 기본 우선순위 적용 시점, 비활성 행 이전 범위, 상위 디렉토리 존재 조건, 툴팁
  Esc·틈, X 첫 포커스, 테스트 공백). 전환 전 등록된 스캔 경로의 통계 조회는 잡 생성 불가·완전 비활성과 같은
  동작이라 유지.

실증(테스트베드 d142): cephfs-third 를 관리자 전용으로 → alice 목록에서 빠짐, mason 피커 admin_only 표식,
alice 제출 403 `storage_admin_only`, 필드 없는 옛 PUT 은 관리자 전용 유지 → 전체 사용으로 원복(라이브 PG
마이그레이션: 기존 행 user_enabled=1). 라이브 브라우저로 7개 화면 확인(페이지 오류 0). 테스트: 백엔드
2002 passed, 프런트 718 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

### ✅ 관리자 기본 root(포탈) + artifact 쓰기 감사·preflight base 통과 검사 — **완료·실증**(2026-09-30, d141)

사용자 요청: "관리자는 기본 root로 실행하도록 해줘" / "artifact 가 공용 스토리지인데 디렉토리가 루트
소유권·접근권한이라 예전 수정 때 root 로 실행되도록 됐던 것 같다 — artifact 쓰기 이슈가 없는지 확인".
- **관리자 기본 root**: 포탈 SubmitJob 이 유일한 구현 지점 — 자격(`/api/auth/me` `can_run_as_root` =
  관리자 + 특권 목록 + 세션) 있는 관리자는 'root 권한으로 실행' 기본 켜짐, 실행 신원에 **다른 사용자**를
  적으면 기본 꺼짐(같은 날 사고 경로를 기본값으로 되살리지 않음), 관리자에겐 확정값을 항상 명시.
  서버는 명시 true 만 root(생략 = 비 root). 적대적 리뷰(13 에이전트)가 "서버 생략 = root" 초안을 잡았다:
  오늘 배포된 d140 포탈 탭(생략 = 비 root 라고 표시)이 새로고침 전까지 화면과 다른 root 로 돈다.
- **artifact 쓰기 감사**(워크플로 21 에이전트 — 코드·라이브·이력 → 반박 검증 → 종합): 관리자 root 로
  새로 생기는 문제는 없다. "root 로 바꿨던 것" 은 d128 **제어면**(api/controller, base 가 root:root 라
  65532 로는 3홉 쓰기 실패) 이야기이고 잡 launcher/worker 는 원래 root, 도구만 요청자 신원이다. 살아
  있는 조건 하나: 도구가 요청자 uid·**주 gid 만**으로 `<base>/<job>/<phase>` 의 mpi-hostfile·rank.sh 를
  읽고 dscan 리포트를 쓰므로 **base 자체에 other x 가 필요**(711/755) — 그런데 README 는 "권장 700" 이었다.
  → preflight `_ARTIFACT_BASE_CHECK`(실행 신원으로 `test -x /dms-artifact-base`,
  `artifact_base_not_traversable`), README·ARCHITECTURE 불변식 정정, BACKLOG(러너 chown 반환코드).

실증(테스트베드):
- 기준선(d140): base 700 + alice 비 root sync → preflight 통과 후 **preview_failed**("Open RTE was unable
  to open the hostfile").
- d141, base 700: alice 비 root sync·mason owner=alice 비 root scan → preflight **artifact_base_not_traversable**,
  mason root sync(run_as_root: true) → Succeeded(root 잡은 base mode 무관). base 711: 비 root sync·scan
  Succeeded, dscan-report.json 10001:10000 0644·API 200. 끝나면 base 755 원복 확인.
- API: mason 생략 → 비 root → ldap_identity_not_found(옛 탭·스크립트가 조용히 root 가 되지 않음),
  true → root 성공, owner=alice + false → dst_fail destination_not_writable, alice root → 403.
- 라이브 브라우저: me.can_run_as_root=true, 체크박스 기본 켜짐 → 실제 제출 바디 run_as_root: true →
  잡 identity uid 0(확인 후 취소), 실행 신원 alice → 자동 꺼짐·확인 스텝 "실행 신원의 uid/gid", 사용자는
  체크박스 없음.
- 테스트: 백엔드 1981 passed, 프런트 700 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.
- 잔여: 체크박스 캡션 `</strong>` 뒤 공백 누락(HEAD 에서 수정, 다음 빌드에 포함).

운영 확인 권고: 운영 artifact base 의 mode·ACL — `stat -c '%a %U:%G' <base>` 가 700/750/770 이면 비 root
잡(일반 사용자 전부, 실행 신원을 지정한 관리자 잡)이 d141 부터 `artifact_base_not_traversable` 로
거부된다(그 전엔 preview 에서 hostfile 오류) — `chmod 711`(또는 755). 부모 디렉터리 770 은 그대로 둬도 된다.

### ✅ sync 가 목적지 소유권을 바꾸던 사고 — root 실행 명시 opt-in + 목적지 권한 preflight — **완료·실증**(2026-09-30, d139→d140)

사용자 보고(프로덕션): `dms_test`(root 755) 아래 사용자 903436(gid 104)이 쓸 수 없는
`dst_fail`(903333 소유, 700)로 `src → dst_fail` sync 를 냈는데 실패하지 않고 `dst_fail` 소유가
903436:104 로 바뀌며 성공했다. 원인(코드 + 테스트베드 재현): `identity.resolve_job_identity` 가
특권 목록의 세션 요청자면 owner_username·화면과 무관하게 **무조건 uid 0** 을 줬다 → preflight 가
root 로 통과, 비특권이면 붙는 `--chown` 도 빠짐, root dsync 는 소스 최상위 디렉터리의
소유·권한·시각을 **기존 목적지에 적용**한다. 테스트베드에서 mason(특권)·owner=alice 로 같은 구조를
만들어 identity uid 0, `dst_fail` bob(10002) → alice(10001) 를 재현했다.
- **root 는 명시적일 때만**: `identity.privilege_policy` 단일 규칙 — 단건은 `run_as_root: true`
  (StrictBool, admin + 자격(세션) 아니면 403 `privileged_not_authorized`), 배치 자식만 "자격 있으면
  root", 그 외(기본)는 실행 신원의 LDAP uid/gid. 포탈에 관리자 전용 'root 권한으로 실행' 체크박스
  (기본 꺼짐, 확인 스텝에 실행 권한 표시), `open_noatime` 은 root 실행에서만.
- **stepper 재확인**: 신원은 계획 시 worker_pool 에 얼기 때문에 규칙 변경 전에 계획된 root 잡이
  배포 뒤에도 root 로 돈다 — 매 제출 직전 요청 행을 다시 읽어 근거가 없으면
  `privilege_not_requested` 로 종단.
- **preflight 목적지 검사**: 목적지가 있으면 목적지 자체의 쓰기·진입(`destination_not_writable`),
  비 root 면 소유자 == 실행 uid(`destination_not_owned` — 남의 그룹 쓰기 디렉터리는 dsync 가
  데이터를 복사한 뒤 최상위 chmod/utime EPERM 으로 부분 복사 Failed 였다, 실측), 그다음 항상 부모 쓰기.
- 적대적 리뷰(워크플로 19 에이전트, 14건 중 8건 생존 → 5개 결함) 반영: 얼린 root 신원 재확인,
  관리자 단건 `open_noatime` EPERM(비 root 인데 기본 ON), e2e E4/E6(LDAP 없는 하네스가 암묵 root 에
  기댐), 운영 문서(deploy/README·20-config), chown 캡션.
- **d139 실증에서 잡은 회귀 → d140**: d139 는 "목적지가 있으면 부모 대신 목적지만" 보도록 바꿨는데,
  root 755 부모 아래 alice 본인 `dst` 로의 sync 가 **Succeeded 인데 복사 0건**이었다. 포크 dsync 는
  목적지 존재와 무관하게 부모 W_OK 를 요구하고 실패 시 `rc` 초기값 0 인 채 `goto ERROR` 로 **종료
  코드 0** 이다(dry-run 은 경고만이라 미리보기도 정상). 예전 부모 검사는 오탐이 아니라 도구의 실제
  요구였다 → 부모 검사를 항상 유지(d140). dsync rc 0 자체는 BACKLOG §4(포크 패치 필요).

실증(테스트베드, `repro-owner.py` 가 제출·컨펌·종단 후 `dms_test` 소유·목록 스냅숏 전후 비교):
- 얼린 잡(d138 에서 mason owner=alice → dst_fail 을 계획해 ConfirmPending, identity uid 0) → d139
  릴리스 후 컨펌 → exec_preflight 전에 **Failed `privilege_not_requested`**, 변화 없음.
- d140 스위트 10/10: V1 mason owner=alice→dst_fail `destination_not_writable`(사고 경로, 변화 없음) ·
  V2 alice→dst_fail 동일 · V3 alice→dst/grp(bob 770, 그룹원) `destination_not_owned`(복사 0) · V4
  alice→dst(부모 root 755) `destination_parent_not_writable` · V4b alice→dst/mine(본인·부모 본인)
  **Succeeded, 파일 복사·소유 10001:10000 700 불변** · V5 mason owner=alice→dst/mine alice uid 로
  Succeeded · V6 mason root 명시→신규 dst_new root 로 Succeeded · V7 alice root 요청 403 · V8 mason
  (LDAP 밖) 생략 `ldap_identity_not_found` · V9 mason root 명시→dst_fail 은 경고대로 소유가 소스에 맞춰짐.
- 라이브 브라우저(d139): 관리자 옵션 스텝에 체크박스(기본 꺼짐)·open_noatime 잠금+캡션, 확인 스텝
  "실행 신원의 uid/gid(권한 그대로 적용)" / root 선택 시 경고 문구, 사용자(alice)에겐 체크박스 없음.
- 테스트: 백엔드 1958 passed, 프런트 699 passed + tsc + 빌드(외부 URL 0), e2e 9 passed.

운영 영향: 특권 목록의 **LDAP 밖 로컬 관리자 계정**은 이제 '실행 신원'을 지정하거나 'root 권한으로
실행'을 체크해야 잡이 돈다(아니면 `ldap_identity_not_found`). 관리자의 단건 scan 도 기본은 실행
신원 권한이라 전체를 훑으려면 root 체크.

### ✅ 방안 A — 디렉터리 설정을 보고 응답으로 하달, 포탈 이미지 릴리스만으로 에이전트 수렴 — **완료·실증**(2026-09-29, d138)

사용자 질문: "2단계(apply -k)가 꼭 필요한가 / 1단계만으로 충분해질 방법은?" — 포탈 릴리스는 DaemonSet
**이미지만** 패치하므로(rollout_runner.image_patch_body) env 로 배선한 bind 계정은 apply 없이는 파드에
들어가지 않는다. 방안 비교(API 하달 / 볼륨 마운트 / 포탈의 매니페스트 apply / SA 로 Secret 직접 읽기)
끝에 **A 채택**: 제어면이 자기 LDAP 설정을 `/api/agent/report` 응답 `directory` 로 내려주고 에이전트가
nslcd 를 수렴시킨다. DaemonSet env 는 첫 보고 전 부트스트랩일 뿐이다.
- 단일 추출점 `identity_ldap.ldap_directory_config` 를 리졸버(`build_ldap_resolver`)와 하달 블록
  (`agent_directory.directory_block`)이 함께 쓴다 — 같은 설정을 두 배선으로 나눴다가 한쪽이 빠진
  이번 사고 유형 자체를 제거.
- 비밀번호 노출 최소화: 보고에 `directory` 객체를 실은(능력 선언) 에이전트에게만, 에이전트가
  보고한 해시와 HMAC(session_secret, 설정)이 **다를 때만** 전체 블록(비밀번호 포함), 같으면
  `{hash}` 만. 옛 에이전트엔 키 자체가 없다. 보고·로그·오류 문구엔 비밀번호가 없다.
- 에이전트 `agent/directory.NslcdDirectory`: 같은 엔트리포인트 렌더러(`--render-nslcd-conf`)로
  `.dms-new` 에 렌더 → 내용이 같고 nslcd 가 건강하면 해시만 기록, 아니면 원자적 교체 + nslcd 재기동
  (부트스트랩 nslcd 를 PID 파일로 정지·거둠, `/proc/<pid>/comm` 확인으로 PID 재사용 보호, 잔여 소켓
  제거). 렌더 거부·기동 실패는 오류로 보고하고 해시를 올리지 않아 다음 주기에 재시도. 관리 여부는
  엔트리포인트가 nslcd 를 띄운 컨테이너에서만(`DMS_AGENT_NSLCD_MANAGED=1`).
- 테스트 `test_agent_directory` 38건(서버 능력 게이트·해시 게이트·HMAC·미구성 null·리졸버와 같은
  추출·DB 에 비밀번호 없음 / 실제 렌더러로 수렴·무변경 무재기동·죽은 nslcd 재기동·렌더 거부 시
  보존·소켓 타임아웃 재시도·잔여 소켓·PID 재사용·잘못된 블록·비관리 / 러너 능력 선언·비밀번호
  미전송·apply 예외 격리 / 설정·엔트리포인트). ARCHITECTURE §6, BACKLOG(에이전트 채널 TLS, nslcd
  그룹 멤버 속성).
- 적대적 리뷰(워크플로, 5개 관점 → 발견마다 독립 반박 검증): 23 에이전트, 18건 발견 중 17건 생존 → 중복을 합쳐 7개 결함, 전부 반영: [중] A dash echo 가 백슬래시를 해석해 'Q7\cz'→'Q7'·'\\' 절반·리터럴 '\n' 이 개행 가드 우회(d02fead 렌더러 결함 실측, 에이전트는 성공 보고) → printf '%s'; B 수렴 뒤 해시만 오는 주기엔 nslcd 생존 미확인·좀비를 산 것으로 판정 → 생존 확인 + waitpid(WNOHANG)/stat; C 실패해도 옛 해시 유지로 설정 되돌리면 고착 → 실패 시 해시 비움. [하] D 비밀번호 전송 빈도 문서 과소서술 정정; E pidfile 이 nslcd 소유 /run/nslcd(심볼릭 링크 유도) → root 전용 /run/dms-agent + O_NOFOLLOW; F 수렴·실패가 kubectl logs 에 안 보임 → 상태 변화마다 한 줄; G 단일 추출 테스트 동어반복 → 가짜 ldap3 로 리졸버 실제 인자 고정. 보강: nslcd 최소 env(공유 토큰이 데몬 environ 에 남지 않게). 뮤테이션 점검: 각 버그를 되살리면 해당 테스트 실패 7/7. pytest 1912.
- 실증(테스트베드 d138, 2026-09-29~30): ① 라이브 DaemonSet 에서 bind env 제거(kubectl set env …-, 프로덕션 모양) → d137 5노드 모두 익명 바인드 확인(40/40). ② **포탈 릴리스만**(dms-agent·dms-api·dms-controller d138, apply 없음): 5노드 모두 env 에 bind 가 없는데도 nslcd.conf 에 binddn/bindpw(API 하달), ldap_simple_bind_s("uid=search_dms,…") over StartTLS, getent 정상, 보고 directory source=api·error None, 비밀번호가 로그·보고에 없음, 75초 안정 구간 동안 재기동 없음(PID·시작 횟수 불변); kubectl logs 에 'directory applied source=api … bind=dn=… restarted=yes'. ③ dms-w1 nslcd SIGKILL → 다음 해시만 오는 주기에 'nslcd not running … restarting' → 'nslcd restarted', 새 PID, alice 해석 복구, 좀비 0. ④ alice sync end-to-end(bind env 없는 DaemonSet): 신원 준비 → Planned(110s) → preview → 컨펌 → Succeeded(files 2), 타인 404. ⑤ 복원: 오버레이 dms·agent newTag d138 + guard exit 0 + apply -k → env 부트스트랩이 API 설정과 같아 5노드 모두 재기동 없이 해시 채택(시작 1회, 'restarted=no'), 75초 안정(45/45). 릴리스 3종 Applied.

### ✅ 에이전트 nslcd LDAP bind 계정·StartTLS·URI 정규화 — **완료·실증**(2026-09-29, dms-agent d137)

**프로덕션 사고**(요청 b07e68d0, yo.hong, sync gpfs-mirr24-test): 마운트가 있는 ion2106~2109 전부
`identity_not_ready_on_node` → 5분 뒤 Rejected. 현장 진단: dms-agent 컨테이너에 `DMS_LDAP_BIND_DN/PW`
가 주입되지 않아 nslcd 가 **익명 바인드** — 사내 LDAP 은 익명에게 rootDSE 만 보여주고 사용자 검색은
막아 cocoa.song 까지 아무도 해석되지 않았다(파드 안에서 binddn/bindpw 만 넣자 즉시 해석). 부수로
sssd 식 콤마 URI 가 nslcd `uri` 에 그대로 들어가 한 덩어리 호스트명(gaierror)이 되어 페일오버가 없었다.
테스트베드 slapd 는 익명 읽기를 허용해 둘 다 가려졌다(사전 실측: `uri` 1줄, `ldap_simple_bind_s(NULL,NULL)`).

권장안(DaemonSet 에 bind 자격 주입 + URI 정규화)에 **원론 보강 하나**: 제어면은 StartTLS 를 bind **전에**
올리는데 에이전트 nslcd 엔 StartTLS 설정 자체가 없었다 — bind 계정만 넣었다면 검색 계정 비밀번호가 평문
389 로 나갔을 것이다. 그래서 엔트리포인트가 제어면 리졸버(`identity_ldap.py`)를 통째로 미러한다:
- `50-agent-daemonset.yaml`: `DMS_LDAP_BIND_DN`·`DMS_LDAP_USE_START_TLS` ← dms-config,
  `DMS_LDAP_BIND_PW` ← dms-secrets **키 하나만**(secretKeyRef; envFrom 금지 원칙 유지), `optional: true`.
- `agent-entrypoint.sh`: URI 콤마/공백 분해·후행 `/` 제거 → `uri` 한 줄씩; StartTLS(미설정=true,
  `_parse_bool` 미러)면 `ssl start_tls` + `tls_reqcert never`; umask 077 로 처음부터 0600; 값의 개행은
  설정 주입 방지로 거부(값 비노출); DN 만 있고 PW 없으면 경고 후 익명; 앞뒤 공백 PW 경고; 기동 로그에
  `dms-agent: nslcd uri=N server(s) start_tls=on bind=dn=… (password set)` 한 줄(비밀번호 없이) —
  이번 사고엔 이런 신호가 없었다. `--render-nslcd-conf <path>` 렌더 전용 모드.
- 테스트: `test_agent_nslcd_conf` 21건(엔트리포인트 실제 실행), `test_agent_daemonset_contract` +4
  (자격 출처, secret 키는 SHARED_TOKEN·BIND_PW 둘뿐, envFrom 금지, ConfigMap 키 존재, **엔트리포인트가
  읽는 `DMS_LDAP_*` == DaemonSet 이 주는 변수 양방향** — 옛 매니페스트면 BIND_DN/BIND_PW/USE_START_TLS
  누락으로 실패함을 확인). pytest 1853(+렌더 5건 별도 21/21). ARCHITECTURE §6 불변식.
- 실증(테스트베드): 포탈 빌드 d137(mfu+dms+agent, commit d02fead) → **1단계** 릴리스 dms-agent d137
  (새 이미지+옛 매니페스트 = 프로덕션 롤아웃 전환 구간): 5노드 모두 StartTLS 수행(이전 0회)·익명·해석
  정상·진단 줄 `bind=anonymous` (40/40) → **2단계** 오버레이 agent newTag d137 + guard exit 0 + `apply -k`:
  5노드 모두 `binddn/bindpw` + `ldap_simple_bind_s("uid=search_dms,…")` over StartTLS, `getent`
  alice·cocoa.song 정상, nslcd.conf 0600, 비밀번호가 `kubectl logs` 에 없음(45/45). alice sync
  end-to-end: 신원 준비 → Planned(100s) → preview → 컨펌 → Succeeded(files 2), 타인 404.
- 프로덕션 적용: `git pull`(dms-ssc) → 포탈 빌드 images=[dms-mpifileutils, dms, dms-agent] 새 태그 →
  릴리스 dms-agent(이미지 먼저) → `deploy/overlays/ssc` 태그 맞춘 뒤 guard + `apply -k`(env 적용).
  기동 로그에서 `bind=dn=uid=search_sc,…` 확인.

### ✅ 사용자 포탈 스토리지 피커에 관리 루트(managed_root) 표시 — **완료·실증**(2026-09-29, d136)

사용자 보고: 단일 작업 요청에서 스토리지를 고르면 운영자 포탈엔 "관리 디렉토리: …" 캡션이
뜨는데 사용자 화면엔 없다. 원인은 `/api/user/storages` 가 2026-08-15 결정으로 managed_root 를
**관리자에게만** 실었기 때문(당시 소비 화면이 관리자 전용). 사용자 셀프서비스 sync 도 같은
`StoragePicker` 를 쓰고 입력 경로가 managed_root 기준 상대경로라 같은 이유로 뿌리가 필요하다 →
역할 무관으로 싣는다(사용자 결정). `mount_path`·`status_detail` 은 계속 숨김. 프런트는 무변경
(서버가 주면 캡션을 그림). 계약 테스트 갱신.
- 실증(테스트베드 d136, 2026-09-29): 포탈 빌드 d136(commit 8002cac) → 릴리스 dms-api·dms-controller Applied. API: 비관리자 alice·관리자 mason 모두 /api/user/storages 3행에 managed_root(/cephfs/managed 등) 포함, mount_path·status_detail 없음(6/6 PASS). 실 브라우저(Playwright, alice 세션): /jobs/new → 다음 → 소스 스토리지 cephfs-dms 선택 시 캡션 '관리 디렉토리: /cephfs/managed — 입력 경로는 이 아래 상대경로입니다' 표시(role user). 오버레이 testbed dms newTag d136, guard exit 0. pytest 1833·vitest(jobs) 90·tsc.

### ✅ 잡 옵션 서버 기본값 + "작업 컨펌" 창의 미리보기 요약 — **완료·실증**(2026-09-17, d135)

**사용자 요청 1**: sync `batch_files 1,000,000`·`bufsize 4,194,304`, scan `batch_files 1,000,000`·
`broken_limit 100` 을 포탈 프리필이면서 **서버 기본값**으로. 조사(같은 날)에서 "안 골랐는데
적용되는 값"은 비특권 sync 의 `--chown uid:gid` 자동 주입, 관리자/배치 sync `open_noatime` ON,
sync 프리필뿐이었고 서버는 기본값을 박지 않았다(빈값 = 도구 기본). `domain._OPTION_DEFAULTS` 가
검증 뒤 생략 키를 채우고(rm 은 없음 — recursive 는 동의 게이트), payload/요청 상세에 그대로
남는다. sync `batch_files` 하한 1→0: 서버 기본값이 생기며 "키 생략 = 배칭 끔" 표현이 사라져
0 명시가 유일한 표현. 포탈은 `SCAN_INT_FIELDS` 로 scan 도 프리필하고 placeholder/캡션이
"비우면 기본 N 적용 · 0 = 배칭 끔" 을 말한다. `test_domain_option_defaults` 가 프리필 == 서버
기본(optionRules.ts 파싱)과 범위 안임을 고정.

**사용자 요청 2**: ConfirmPending 의 "미리보기 확인" → **"작업 컨펌"**(버튼·제목, 확인 버튼
"컨펌"). "(요약 없음)" 원인: 창이 `result_summary`(실행 **종단** 결과)를 읽어 컨펌 시점엔
항상 NULL 이었고 `_poll_preview` 는 dry-run summary.json 을 지문에만 쓰고 버렸다. 흐름은
Pending → Planned(planner) → **Preflight**(요청자 신원으로 경로 접근 검사 파드) →
**PreviewRunning**(dsync/drm `--dryrun` Volcano 잡) → **ConfirmPending**(지문 저장) → 컨펌 →
Executing(exec_preflight 재검증) → Running → Succeeded. 이제 `data_jobs.preview_summary`
(CREATE + `_ensure_columns`, JSON) 에 지문과 같은 UPDATE 로 사본을 남기고 창이 "복사 대상
N개 · 12.0 MiB"(rm 은 삭제 대상, null=모름·0 정상값 구분) 로 보여준다. 구 잡은 그 사실을
말한다. 마이그레이션 열거 그물 38.
- 실증(테스트베드, 2026-09-17): 포탈 빌드 d135(commit f2db73f) → 릴리스 dms-api·dms-controller Applied(migrate 가 preview_summary 컬럼 보강). 옵션 생략 sync(alice): 요청·잡 options = {batch_files 1000000, bufsize 4194304}, preview/execution vcjob argv 에 --batch-files 1000000 --bufsize 4194304(+비특권 --chown), 컨펌 → Succeeded(files 2). 옵션 생략 scan(admin): options = {batch_files 1000000, broken_limit 100}, argv --batch-files 1000000 --broken-limit 100, Succeeded. batch_files 0 명시 sync: options {batch_files 0, bufsize 4194304}, argv --batch-files 0 → 취소. 서빙 번들에 '작업 컨펌' 포함·'미리보기 확인' 0건. **추가 발견·수정**: 첫 실증에서 preview_summary 가 {returncode 0, files null, bytes null} — dsync --dryrun 은 복사 요약을 찍지 않고 walk 요약만 남겨 러너 파서가 개수를 못 뽑았고, 그래서 지문(summary 해시)이 사실상 상수라 fingerprint_mismatch 보호가 무력했다(기존 결함). runner: dryrun 이면 소스 walk 항목 수를 files 로(parsers.parse_sync_dryrun_counts, bytes 는 null) → dms-mpifileutils d135 빌드·잡 이미지 오버라이드 전환(job-image 릴리스, Applied) → 재실증: preview_summary {files 2, bytes null, rc 0}, 지문 == sha256(preview_summary), 컨펌 → d135 잡 이미지에서 Succeeded, 실행 요약 files 2·bytes 10 불변. 오버레이 testbed dms newTag d135, guard exit 0. (DMS_JOB_IMAGE patch-config 는 종전대로 d110 유지 — DB 오버라이드가 진실.)

### ✅ 에이전트 호스트 루트 단일 마운트 — 스토리지 등록만으로 자동 프로브 — **완료·실증**(2026-09-16, dms-agent d124)

**프로덕션 보고**: 스토리지를 등록하고 노드에 마운트해도 포탈은 Missing — 에이전트 DaemonSet 이
스토리지마다 hostPath 를 손으로 나열해야 프로브(`isdir/access/statvfs`)가 그 경로를 볼 수 있었다
(마운트포인트 여부만 호스트 mountinfo 로 봤다). 방안 비교 후 A 채택: 호스트 `/` 를 `/host/root` 에
**읽기 전용·HostToContainer** 로 한 번만 붙이고 프로브가 `mount_path` 를 그 접두로 번역
(`DMS_AGENT_HOST_ROOT`). 컨트롤러가 DaemonSet 을 패치하는 B(라이브·git 분기, 스토리지마다 재시작)와
`hostPID`+`/proc/1/root` C(CAP_SYS_PTRACE)는 기각.
- writable 은 `os.access(W_OK)` 대신 호스트 mountinfo 옵션(per-mount·superblock rw/ro) — 에이전트는
  root 라 W_OK 는 "마운트가 rw 인가" 만 답했고, ro 바인드 아래 W_OK 는 전부 False 라 placement
  (`require_writable`)가 sync 목적지를 전부 배제하는 함정을 피했다. 아티팩트 base 는 덮는 마운트 옵션.
- 전파 자가 진단 `propagation_stale`(호스트 `/` 가 shared 아님)·`host_root_missing`; 보고에 `probe_mode`.
- 레거시 모드(env 미설정 = 직접 경로) 로 이미지 → 매니페스트 순 무중단 롤아웃.
- 계약 `test_agent_daemonset_contract`: hostPath 는 `/`·`/proc/*`·`/sys/*` 만(스토리지별 hostPath 재도입
  차단), host-root readOnly+HostToContainer, env==mountPath. 단위 `test_agent_host_root` 10건.
  pytest 전체·ARCHITECTURE §6/§7·README §2.
- 실증(테스트베드, 2026-09-16): 포탈 빌드 d134(dms-mpifileutils·dms·dms-agent 한 빌드 — agent 는 같은 태그의 dms/mfu 를 FROM 하므로 단독 빌드 불가, d124 단독 시도는 manifest unknown 으로 실패) → 릴리스 3종 Applied(새 이미지+옛 매니페스트 = 레거시 모드로 무중단) → apply -k 로 DaemonSet 볼륨이 host-root 하나로 교체·5/5 롤아웃. 기준선: 전 노드 probe_mode=host_root, cephfs-dms Ready 5, cephfs-third/secondary 는 설계대로 Degraded 3/5·2/5(w1-3/w4-5), writable True(옵션 기반), artifact_base exists+writable. 파드 기동 **후** 노드 5대에 /cephfs-alt 바인드 마운트 → 포탈 등록만으로(DaemonSet 무수정) Ready ready_nodes=5. w5 umount → 60초 내 Degraded 4/5, w5 사유 not_a_mountpoint·writable False → 재마운트 → Ready 5. alice sync cephfs-dms→cephfs-alt preview→confirm→Succeeded(files=2). 실측: readOnly 는 최상위 바인드만 — 파드 안 touch /host/root/cephfs/x 성공(전파된 하위 마운트는 호스트 옵션 rw 유지, recursiveReadOnly 는 HostToContainer 와 병용 불가) → 문서·주석을 그 의미로 정정. 정리(스토리지 삭제·바인드 해제) 완료, guard exit 0.

### ✅ hostPath 볼륨 이름 RFC 1123 정규화 + 제출 실패 원문 보존 — **완료·실증**(2026-09-15, d133)

**프로덕션 사고**: mount_path=`/mgmt_storage` 사이트에서 첫 sync 요청이 `preflight_submit_failed:
submit_failed` 로 즉시 Rejected. 원인은 `execution_volcano._volumes` 가 볼륨 이름을 경로에서
슬래시만 `-` 로 바꿔 만들어 `mgmt_storage`(밑줄) 가 되고 apiserver 가 422(`spec.volumes[0].name:
Invalid value … RFC 1123 label`, `volumeMounts[0].name: Not found`)로 거부한 것. 테스트베드
(`/cephfs`)에선 드러나지 않았다. 진단은 더 나빴다 — 컨트롤러가 예외를 삼켜 코드만 남고 원문은
로그·events·DB 어디에도 없어 컨트롤러 파드 안에서 제출 경로를 재현해야 했다.
- `volume_name(mount_path)`: 허용 밖 문자 연속 → `-`, 소문자화, 경로 sha256 앞 8자 **항상**
  덧붙임(`/data_1` vs `/data-1` 충돌 방지), 63자 상한. volumeMounts 는 같은 이름을 파생.
- 원문 보존: `stepper._record_submit_failure` 가 4개 제출 지점에서 관측 이벤트 `submit_failed`
  (message=원문) + `diag_logs` 합성 항목(`pod="submit:<phase>"`)을 남김(기록 실패는 종단을 안
  막음). API `get_job_logs` 는 phase_ref 없이도 박제를 200(archived, ref=null)으로 돌려주고,
  포탈 `JobViewer` 는 reason_code 의 `<phase>_submit_failed:` 접두사로 로그 탭을 만들어 그
  자리에서 원문을 보여준다.
- 테스트: `test_volume_name`(규칙·결정성·충돌·`/mgmt_storage` 로 Pod/vcjob 렌더 + 마운트 짝),
  `test_stepper_submit_failure_record`, `test_api_job_logs` 폴백, JobViewer 탭 2건. pytest 1803·
  vitest 694·tsc·빌드 외부 URL 0. ARCHITECTURE §6 불변식 추가.
- 실증(테스트베드 d133, 2026-09-15): 워크트리 코드로 /mgmt_storage 스토리지의 preflight Pod·Volcano Job(sync/scan 4종)을 렌더해 apiserver 서버측 dry-run 수용(rc=0), 볼륨 이름을 옛 방식 mgmt_storage 로 되돌리면 프로덕션과 동일한 422(RFC 1123; vcjob 은 Volcano admission 거부) 재현. 포탈 빌드 d133(commit 2555693) → 릴리스 dms-api·dms-controller Applied(live==manifest) → alice sync 회귀 잡 preview→confirm→Succeeded(files=2), 접근 매트릭스 소유자/관리자 200·타인 404. 오버레이 testbed newTag d133, guard exit 0. dms-ssc 에 체리픽·푸시(프로덕션은 git pull 후 포탈 빌드·릴리스로 반영).

### ✅ 스토리지 백엔드 식별자 추가 — DDN Lustre·Pure Storage·NetApp — **완료·실증**(2026-09-15, d132)

사용자 요청: 등록 백엔드에 DDN Lustre, Pure Storage("everpure" 로 표기), NetApp 추가. 사전
확인 결과 `backend_type` 은 검증(`_BACKENDS`)·저장·표시·진행 중 잡 변경 가드(409
storage_in_use)에만 쓰이는 라벨이고 마운트 프로브(mountinfo 마운트포인트 집합)·잡 볼륨
(hostPath=mount_path)·경로 해석(stepper._abs)은 백엔드를 보지 않는다 — 그래서 값만 더했고
런타임 분기·마이그레이션(컬럼에 CHECK 없음)은 없다. 식별자는 기존 관례(소문자 제품명)로
`lustre`·`purestorage`·`netapp`, 표시명은 DDN Lustre (EXAScaler) / Pure Storage (FlashBlade) /
NetApp (ONTAP). 셋을 함께 움직여야 하는 세 곳(서버 상수·프런트 BACKENDS·api.ts invalid_storage
문구)은 `tests/test_storage_backends.py` 가 순서열 일치로 고정한다. pytest 1787·vitest 692·
tsc·빌드 외부 URL 0.
- 실증(테스트베드 d132, 2026-09-15): 포탈 빌드 d132(commit 5372fd4) → 릴리스 dms-api·dms-controller Applied(live==manifest, 배지 applied). 라이브 API 로 lustre·purestorage·netapp 각각 create 201 → 목록에 식별자 그대로 → delete 200, cephfs→netapp update 200, 'everpure'·'Lustre'·'nfs' 는 422 invalid_storage, 잔재 없음(17/17 PASS, verify-backends.py). 서빙 번들(index-BPbKFE7N.js)에 세 표시명 포함. 오버레이 testbed newTag d132 로 bump.

### ✅ 사용량 분석 — 타깃 상세를 클릭한 행 아래 펼침(expand) — **완료·실증**(2026-09-14, d131)

사용자 요청: 항목을 클릭하면 상세가 모든 항목 아래(별도 카드)에 나오던 것을 expand 형태로.
`TargetDetail`(요약 타일·실 사용량 추이·온도 추이·스캔 이력)을 분리해 선택한 행 바로 아래
펼침 행(colSpan, 왼쪽 강조선, 회전 chevron)으로 렌더. 한 번에 하나: 같은 행 재클릭 = 접기
(URL 파라미터 제거), 다른 행 클릭 = 펼침 이동. URL(storage/target)이 그대로 진실이라 딥링크·
새로고침·뒤로가기 유지; 행 버튼 aria-expanded/aria-controls, 펼침 영역 role=region. 표시
창·온도 축 state 는 상세 국소(타깃 전환 시 초기화). 선택 타깃이 현재 목록(검색 결과)에 없으면
표 아래 폴백 카드(제목 포함). 테스트 2건 추가(펼침 이동·접기·다음 형제 행, 폴백), vitest
691·tsc·빌드 외부 URL 0.
- 실증(테스트베드 d131, 실 Chrome): main 푸시 → cron 동기화 → 포탈 빌드 d131(자리표시자 base, commit e1b8e79) → 포탈 릴리스 dms-api·dms-controller Applied → 배지 live == manifest d131 → 오버레이 newTag d131 bump 커밋 → Job 삭제·가드 통과·apply -k → diff 0. 화면: 타깃 5개 중 `ldap-e2e/growth` 클릭 → 그 행 **바로 아래** region(좌표 대조)·aria-expanded=true·URL `?storage=…&target=ldap-e2e%2Fgrowth`, 나머지 타깃은 펼침 아래에 이어짐(캡처 d131-usage-expanded-1.png); `ldap-e2e/group-shared` 클릭 → 펼침 이동(region 1개, 첫 항목 false; 캡처 -2.png); 재클릭 → region 0·URL `/admin/usage`.

### ✅ base 매니페스트 사이트 중립화 + 오버레이 apply 이미지 가드 — **완료·실증**(2026-09-14, d130)

사용자 보고(프로덕션): 소스를 git pull 하면 소스에 커밋된 테스트베드 태그(d1xx)가 배포를
덮어써 이미지 태그 문제가 난다. 진단: 포탈 빌드·릴리스 경로는 원래 사이트 값으로 일관됐고
(빌드는 이미지에 COPY 되는 사본만 스탬프, 릴리스는 build_registry + 레지스트리 실태그),
오염 경로는 base(`deploy/k8s`)에 커밋된 테스트베드 실 레지스트리·태그를 raw
`kubectl apply -f`·`apply -k deploy/k8s`(images 변환 없음)·낡은 values.env 로 재적용하는
것뿐이었다. 두 층으로 닫았다:
- **B: base 는 사이트 중립 자리표시자만**(`set-by-overlay.invalid/<img>:set-by-overlay`,
  image 6줄 + DMS_JOB_IMAGE). 실 태그는 오버레이가 넣는다 — 신규 `deploy/overlays/testbed`
  (테스트베드의 매니페스트-우선 단일 진실: newTag d130/d123 + DMS_JOB_IMAGE d110), prod/ssc
  는 `images.name` 을 자리표시자로. `.invalid` 라 raw apply 는 ErrImagePull 로 즉시 실패
  하고 `site_image` 가 동봉 자리표시자를 None(모름)으로 접는다. 계약 테스트 2건(base 전
  이미지 줄 자리표시자, 오버레이 images.name 일치).
- **가드**(`deploy/overlays/guard-images.sh`, `deploy/install.sh`·ssc install.sh 가 apply 직전
  호출): 렌더된 Deployment/DaemonSet 이미지가 라이브와 다르면 exit 3 거부, 의도한 변경은
  `ALLOW_IMAGE_CHANGE=1`, 첫 설치는 통과 — 포탈 릴리스 뒤 오버레이 태그를 안 맞춘 재적용이
  라이브를 옛 태그로 되돌리는 잔여 사고(C)를 막는다.
- 사전 dry-run(2026-09-14): testbed 오버레이 kustomize → 라이브 diff 0·서버 dry-run 통과;
  ssc/prod 샘플 values 렌더 → migrate·initContainer·DMS_JOB_IMAGE 포함 전부 사이트 값,
  자리표시자·pkg-01 잔여 0; 빌드 스탬프 sed 가 빌드 대상만 치환; pytest 1771. 부수 발견:
  테스트베드 agent 커밋값 d118 ≠ 라이브 d123(포탈 릴리스 후 bump 누락 — 같은 사고 유형).
- 실증(2026-09-14): main 푸시 → cron 동기화 → **포탈 빌드 d130**(자리표시자 base 에서;
  동봉 매니페스트 = dms 계보 5줄 d130, agent·잡 이미지 자리표시자 → site_image None) →
  **포탈 릴리스** dms-api·dms-controller Applied(migrate init 포함 d130) → 배지 원천:
  api/controller live == manifest d130, agent·job_image manifest 모름. 릴리스 직후 오버레이
  (d129)로 `kubectl diff -k` → 4곳 d130→d129 되돌림 예정(C 재현) → 가드가 exit 3 으로
  거부(두 Deployment 나열), 플래그 시 허용 → 오버레이 d130 bump 커밋·푸시 → Job 삭제 →
  가드 통과 → `apply -k` → diff 0. **raw `kubectl apply -f deploy/k8s/40-api.yaml` 실 재현**:
  새 파드 `ErrImagePull`(set-by-overlay.invalid DNS 실패)로 Pending, 기존 d130 파드가 계속
  서비스(readyz 200 유지), 오버레이 apply 로 d130 복구·롤아웃 완료. d130 에서 alice sync
  Succeeded·열람 매트릭스·3홉 정상. 완료된 migrate Job 은 불변이라 오버레이 태그 변경 뒤
  `kubectl diff -k` 가 exit 2 를 낸다 — README 절차대로 apply 전 Job 삭제(가드는 Job 을
  보지 않는다).

### ✅ 테스트베드·DMS 재기동 영속성 — 공유 FS 레이아웃 코드화 + 재부팅 실증 — **완료**(2026-09-09)

사용자 요청: 테스트베드·DMS 를 재기동해도 현재 상태(공용 디렉터리 770, base 755, 데이터
root `/cephfs/managed` + e2e 픽스처, 스토리지 managed_root)가 그대로이도록. 조사: 테스트베드
IaC(`make ceph`)는 CephFS 마운트만 하고 그 안의 디렉터리·픽스처는 손으로 만든 것이라
`make destroy` 재프로비저닝이면 사라진다(VM 재부팅·`vm-down/up` 은 OSD 볼륨이 남아 유지).
DB 상태(스토리지·control_state)는 PostgreSQL(pkg-01)에 있어 DMS 재기동과 무관.
- `deploy/testbed/dms-shared-fs.yml`(신규, 멱등): `/cephfs/dms` 770 · `artifacts` 755 ·
  `managed` 755 · `ldap-e2e` 픽스처(소유자·mode·내용 실물 그대로, growth old-* 는 고정 과거
  mtime) · nsync managed 디렉터리(마운트 있을 때만). 테스트베드의 ansible.cfg/인벤토리를 그대로
  쓴다(테스트베드 저장소는 이 세션의 워크트리 격리로 편집 불가 — Makefile 타겟 한 줄은
  플레이북 헤더에 스니펫). README §2 의 수동 mkdir 을 권한 포함으로 정정, §2b 에 영속성 절.
- 실증: 드라이런 = 현재 상태와 전부 일치(유일한 변경 old-*.bin mtime 고정) → 적용
  changed=2(mtime 2건 + nsync managed 2곳 생성) → 재실행 changed=0. DMS `rollout restart`
  (api·controller·agent) 정상. k8s 노드 6대 동시 재부팅(30초 내 복귀, fstab CephFS 자동
  마운트, 770/755/755 그대로, kubelet·crio active) → pkg-01 재부팅(14초 복귀, PostgreSQL·
  slapd·registry(restart=always)·ceph(cephadm systemd) 자동 기동, 볼륨 healthy) → 노드 Ready
  6대, DMS 파드 전부 Running(재시작 1회), readyz ok, 3홉 정상, 스토리지 `cephfs-dms=
  /cephfs/managed` Ready, control-state 유지. 재부팅 후 alice sync 잡(에이전트 첫 보고·프로브 뒤 제출) preview → 확인 → **Succeeded**(files 2·bytes 10), 열람 매트릭스 alice 200·mason 200·cocoa.song 404, 노드 홉 5대 정상.

### ✅ 공용 디렉터리 root:root 770 지원 — 잡 파드의 아티팩트 base 전용 마운트 — **완료**(2026-09-09, d129)

사용자 요청: DMS 공용 디렉터리(`/cephfs/dms`)를 root:root 770 으로 만들고 DMS 가 정상
셋업·동작하는지 확인. 실험(d128, 770 적용): 제어면·에이전트(전부 root)는 3홉 포함 정상
이지만 요청자 uid 로 도는 부분이 막힌다 — (1) 테스트베드는 `cephfs-dms` 의 managed_root
가 `/cephfs/dms` 로 드리프트해 있어(README §6 시드는 `/cephfs/managed`) alice sync 가
preflight 에서 10초 만에 `source_not_readable`, (2) 데이터가 밖이어도 잡 파드가 `/cephfs`
전체를 마운트해 rank.sh 실행·dscan 리포트 쓰기가 `/cephfs/dms` 를 통과해야 한다(에이전트
파드 `runuser -u alice` 프로브: dms-BLOCKED·artifact-BLOCKED). (2)는 DMS 설계 문제라
고쳤다: `execution_volcano._volumes` 가 아티팩트 base 를 스토리지 마운트와 별개의
**전용 hostPath 볼륨**으로 `/dms-artifact-base`(`artifact_base.ARTIFACT_MOUNT`)에 붙이고
`execution_manifests._artifact_dir` 이 그 파드 안 경로를 러너에 준다 — 마운트 루트 위의
호스트 부모 권한은 커널이 검사하지 않으므로 공용 디렉터리를 770 으로 잠가도 잡이 돈다.
호스트 경로(제어면 읽기·artifact_uri)는 그대로. 스토리지 mount_path 가 그 경로와 겹치면
`invalid_storage`. (1)은 배포 전제로 문서화(README §2b-3): 데이터 root 는 공용 디렉터리
밖. 잡 이미지 변경 없음(러너는 env 경로만 쓴다).
- 실증(테스트베드, 2026-09-09): 게이트 백엔드 1769 passed(신규 5). 순서대로 —
  ① `/cephfs/dms` 를 root:root 770 으로(에이전트 root 셸 `chown 0:0; chmod 770`), 요청자
  프로브 `runuser -u alice`: dms-BLOCKED·data-BLOCKED·artifact-BLOCKED. 제어면 3홉(API·
  컨트롤러·노드 5대)·readyz 는 전부 정상(root). ② d128(구 마운트) + 데이터 root
  `/cephfs/dms`: alice sync → 10s 만에 `source_not_readable`(preflight, 요청자 uid).
  ③ 픽스처를 `/cephfs/managed/ldap-e2e` 로 복사(cp -a, 소유권·mode 보존)하고 `cephfs-dms`
  managed_root 를 `/cephfs/managed` 로 PUT(README §6 시드 복원) → d128 에서 다시: preflight
  통과, preview 가 30s 만에 `preview_failed` — stderr "Open RTE was unable to open the
  hostfile: /cephfs/dms/artifacts/<job>/preview/mpi-hostfile"(요청자로 도는 mpirun 이 770
  부모를 통과 못 함). ④ d129 롤아웃(root·cap 0 유지) 후 같은 잡: preview → 확인 →
  **Succeeded**(files 2·bytes 10), 목적지 `/cephfs/managed/ldap-e2e/dest/rootcheck-d129b/
  g1.txt` 생성, vcjob(preview·execution) 파드 스펙 = 볼륨 `cephfs:/cephfs` +
  `dms-artifact-base:/cephfs/dms/artifacts→/dms-artifact-base`, `DMS_JR_ARTIFACT_DIR=
  /dms-artifact-base/<job>/<phase>`; 호스트 쪽 산출물은 그대로 `/cephfs/dms/artifacts/<job>/
  execution`(phase alice:dmsusers 755, root 산출물 3종 0644). 열람 매트릭스 alice 200·
  mason 200·cocoa.song 404, root 전용 부정 케이스(심링크·하드링크·rename·FIFO·mode 000 →
  404, allowlist 422, root:root 755 validate 200) 전부 유지, 트레이스백 0. `/cephfs/dms` 는
  770 root:root 로 **유지**한다(테스트베드 = 운영 조건).
- 관찰(BACKLOG): d129 롤아웃 직후 첫 잡은 옛 컨트롤러 파드가 종료 유예 중 마지막 스텝
  (preview vcjob 제출, 새 파드의 preflight 파드 2초 뒤)을 옛 코드로 수행해 구 마운트로
  실패했다 — 재실행은 성공. 롤아웃 겹침 창의 일반 현상이지 이 변경의 결함이 아니다.

### ✅ 제어면(api·컨트롤러) root 전환 + 봉쇄 사슬 강화 — **완료**(2026-09-09, d128)

사용자 지시: 운영 공용 디렉터리(아티팩트 base)가 `root:root` 라 3홉 검증이 비root
(65532)에서 실패한다 — api·컨트롤러를 root 로 돌리되 포탈 API 에 취약점이 생기지 않게
코드 에이전트 문서에 규칙을 박고, 구현 전 모든 케이스(preflight·아티팩트/로그 읽기
권한 등)를 실제 코드로 검토하라. 검토는 6영역(아티팩트 읽기·artifact base·정적/입력·
컨트롤러 fs·이미지/매니페스트·os.access/subprocess) 리뷰 + 발견마다 2렌즈 반박 검증
(에이전트 61개)으로 했고, 결과 MUST-FIX 를 전부 같은 커밋에 넣었다:

- **매니페스트**(`40-api.yaml`·`41-controller.yaml`): 컨테이너 수준 securityContext
  `runAsUser 0·runAsGroup 0·allowPrivilegeEscalation false·readOnlyRootFilesystem true·
  capabilities drop ALL`. 파드 수준이 아니라 migrate initContainer 는 65532 유지, Dockerfile
  `USER 65532` 유지(root 는 매니페스트만이 진실). 계약 테스트(`test_release_manifest_contract`
  root 절 7건 + `manifest_tags` securityContext 리더)가 모양·오버레이 우회까지 고정.
- **봉쇄 사슬 공용화**(`src/dms/artifact_files.py`, 신규): 단일 open(O_NOFOLLOW|O_NONBLOCK)
  → S_ISREG → **nlink==1** → **소유자 st_uid∈{0, 요청자 uid}** → fd realpath 봉쇄 → 크기
  상한. 65532 시절 EACCES 가 조용히 하던 3번째 장벽(rename/하드링크로 들여온 남의 파일)을
  소유자·nlink 검사가 대체한다. API 라우트 6곳(목록·뷰·다운로드·scan 통계 3종)이
  `owner_uid=job_owner_uid(job)` 를 넘기고(None 은 fail-closed 404), 목록도 같은 판정.
- **컨트롤러 summary.json**(`wiring.build_summary_reader`): 예전 `open(path).read()` 는 root
  로 심링크를 따라가 남의 파일을 요청자 잡 상세(result_summary)에 그대로 노출하고, mkfifo
  면 단일 스레드 컨트롤러 전체 정지, 다GB 면 OOM 크래시 루프, 비-UTF-8 이면 매 틱
  step_error 였다 — 같은 사슬로 열고 1MiB 상한·ValueError 도 None(summary_unavailable).
- **artifact base allowlist**(`DMS_ARTIFACT_BASE_ALLOWED_PREFIXES`, 기본 `/cephfs`): root 면
  존재하는 모든 디렉터리가 저장 가능해지므로 validate/PUT/GET 즉석 홉·컨트롤러 홉 모두
  allowlist → 쓰기 왕복 순. 새 사유 `artifact_base_outside_allowlist`(양쪽 등록).
- **신원 가드**(`stepper.identity_problem`): uid/gid 부재를 0 으로 기본값 처리하던
  execution_manifests 경로를 제출 전에 끊는다 — `identity_missing_at_step`(양쪽 등록).
  uid 0 은 privileged 짝이 맞으면 정당.
- **테스트**: root 로 pytest 하면 도달 불가한 EACCES 분기 2건 skipif(삭제 아님), 신규
  `test_artifact_files.py`(소유자·하드링크·심링크·FIFO·크기·비-UTF-8·경로 모양, 실제
  wiring 클로저 대상). 아티팩트를 읽는 API 테스트 픽스처는 요청자 uid 를 싣는다.
- **문서**: CLAUDE.md 규약 1개, ARCHITECTURE §3-11 + §7 「root 제어면」 14규칙, deploy/README
  §2b(배포 전제: base root:root 비-world-writable, 모든 호스트 protected_hardlinks/symlinks,
  allowlist, 검증 명령, 롤백), 40/41/00 매니페스트 주석 정정.
- **구현 후 적대적 리뷰(5렌즈 + 반박 검증, 세션 한도로 일부 검증은 직접 판정)** 반영:
  allowlist 파서가 `..`/`.` 성분을 정규화 전에 거부(`/cephfs/..` 가 realpath `/` 로
  allowlist 를 무력화하던 것, 검증됨) · base 는 **프로세스 euid 소유·비-world-writable**
  이어야 통과(`artifact_base_not_owned`/`artifact_base_world_writable`; root 면 allowlist
  아래 777 디렉터리가 그대로 통과했다 — 테스트베드 base 777 도 755 로 정정) · 컨트롤러
  리더 배선 고정 테스트(wiring 한 줄을 옛 open() 으로 되돌려도 초록이던 것, 검증됨) ·
  디렉터리가 uid 0 을 주는 비특권 요청은 계획 시점 `identity_root_without_privilege`
  (stepper 가드는 변조 행 백스톱) · `owner_uid` 를 네 공개 함수의 기본값 없는 키워드
  인자로(생략 = TypeError) · 매니페스트 파서가 흐름/블록 시퀀스를 같은 list 로 정규화
  (kubectl 출력 붙여넣기 호환) · 오버레이 그물을 모든 YAML + kustomization inline 까지 ·
  음수 uid·비-dict worker_pool 도 fail-closed · 문구(root 는 cap 없이 소유자 mode 의
  지배를 받는다, DAC_READ_SEARCH 금지, /tmp 없음) 정정.
- **배포 주의**: securityContext 는 매니페스트 필드라 **포탈 롤아웃(이미지 patch)만으로는
  실리지 않는다** — d128 은 `kubectl apply -f deploy/k8s/40-api.yaml -f 41-controller.yaml`
  을 한 번 반드시 거쳐야 하고, 드리프트 배지는 이미지만 비교하므로 이 어긋남을 못 본다
  (BACKLOG: securityContext.runAsUser 드리프트 관측).
- **보류(BACKLOG)**: 러너의 root 쓰기 심링크 추종(`runner.write_text`)과 root 산출물 3종
  chown — 잡 이미지 재빌드가 필요해 이번 범위 밖. 그때 API 소유자 검사를 `== 요청자` 로
  좁힌다.
- 실증(테스트베드 d128, 2026-09-09): 게이트 백엔드 1764 passed(신규 50)·vitest 689·tsc·
  dist 외부 URL 0. 배포: base `/cephfs/dms/artifacts` 를 777→`root:root 755` 로 정정 후
  `kubectl apply`(00/20/30/40/41) — api·controller 파드 `uid=0(root)`, CapPrm/Eff/Bnd 전부
  `0000000000000000`, `/app`·`/tmp` touch → Read-only file system, migrate initContainer
  securityContext 없음(65532)·Completed, ConfigMap `DMS_ARTIFACT_BASE_ALLOWED_PREFIXES=/cephfs`.
  3홉: API(즉석)·컨트롤러·노드 5대 전부 정상(실 Chrome 「모두 정상」 + 새 문구, 캡처
  `d128-artifact-base.png`). 잡: alice sync(ldap-e2e/group-shared → dest/rootcheck-d128)
  Planned 100s → ConfirmPending → confirm → **Succeeded**(files 2·bytes 10 — 컨트롤러가
  root 로 summary.json 을 봉쇄 사슬로 읽음); 열람 매트릭스 alice 200 · mason(admin) 200 ·
  cocoa.song 404 job_not_found(아티팩트·실행 로그·프리플라이트 로그 동일). 잡 디렉터리는
  root:root, phase 는 alice(10001:10000) 755, root 산출물 3종 0644. root 전용 부정 케이스
  (에이전트 root 셸로 alice 의 execution 디렉터리에 심음): 심링크→/etc/shadow ·
  하드링크(타인 1001 소유 0600, nlink 2) · rename(타인 0600, nlink 1) · FIFO · 자기 소유
  mode 000 → 전부 **404 artifact_not_found, 0.0s**, 목록에서 leak 제외, 다운로드도 404;
  root 소유 0644 와 stdout.log 는 200. allowlist: validate `file:///tmp`·`/etc`·`/cephfs2`
  → 422 artifact_base_outside_allowlist(readOnlyRootFilesystem 의 EROFS 보다 먼저),
  `/cephfs/dms/../dms/artifacts` → 422 artifact_base_traversal; root:root 755 디렉터리
  validate → 200 ok, 프로브 잔여 0. API·컨트롤러 로그 트레이스백 0, HTTP 500 0.

### ✅ 스토리지 등록 백엔드 선택 목록 — **완료**(2026-09-09, d127)

사용자 보고: 스토리지 등록에서 이름 gpu1·마운트 /home/gpu1·관리 루트 /home/gpu1·
백엔드 "IBM GPFS" 로 저장하니 "스토리지 설정이 올바르지 않습니다". 원인: 서버
(`repositories/storages._BACKENDS`)는 `cephfs`·`gpfs`·`wekafs` 식별자만 받는데 화면의
백엔드 칸이 자유 입력이라 표시명이 그대로 갔다(이름·경로는 규칙 통과). 수정: 백엔드를
선택 목록(CephFS / IBM GPFS (Storage Scale) / WekaFS → 식별자)으로, 기존 행의 알 수
없는 값은 편집 시 옵션으로 보존, `invalid_storage` 문구에 이름·경로·관리 루트·백엔드
규칙 명시. (즉시 우회: 백엔드에 `gpfs` 입력.)

### ✅ 사내 프록시 CA(TLS 가로채기 프록시) — **완료·실증**(2026-09-09, d125)

사용자 요청: 빌드 이미지에서 사내 프록시를 쓰려면 CA 가 필요하다 — 사내 CA 경로를
포탈에서 입력하면 반영되게. (확인: CA 파일·경로는 빌드 노드에만 있으면 된다.)
사용자 지적: `--tls-verify=false` 는 push 전용이라 해결책이 아니고, 파드 스펙은
코드가 생성하므로 밖에서 `-v pip.conf` 류를 끼워 넣을 수 없다 — 즉 CA 주입 경로가
build_manifests.py 에 있어야 한다.

- `control_state.build_proxy_ca_path`(CREATE + _ensure_columns, 전수 그물 36→37),
  PUT 검증 `invalid_proxy_ca_path`(절대 경로·셸 문자 없음), 컨트롤 상태 화면 입력.
- 빌드 파드: 파일 hostPath(type File) → `/etc/dms-proxy-ca/ca.crt`; 스크립트가
  시스템 번들(Fedora `/etc/pki/tls/certs/ca-bundle.crt` 또는 Debian) + 사내 CA 합본을
  만들어 buildah 자신은 `SSL_CERT_FILE`, RUN 단계는 `-v /tmp/dms-proxy-ca:
  /etc/dms-proxy-ca:ro` + `--env`(SSL_CERT_FILE·NODE_EXTRA_CA_CERTS·npm_config_cafile·
  PIP_CERT·REQUESTS_CA_BUNDLE·CURL_CA_BUNDLE·GIT_SSL_CAINFO) + 같은 키 `--unsetenv`.
- 프로브: 부모 디렉토리 hostPath(type 없음) → 존재·PEM 검사
  `build_proxy_ca_missing`, 프록시 CONNECT 위 TLS 핸드셰이크(시스템 CA + 사내 CA)
  `build_proxy_tls_failed`(발급자 로그).
- 부수: 2026-09-09 실사고 재발 방지 — 롤링 중 새 파드의 migrate 가 컬럼을 더하면
  옛 파드의 psycopg 준비 문장(`SELECT *`)이 "cached plan must not change result
  type"(FeatureNotSupported)으로 영원히 실패해 control_state 를 읽는 모든 요청이
  500 이었다(같은 태그 재적용으로 롤아웃이 없어 11시간 방치). db.py 죽음 판정에
  세 번째 모드로 추가: 커넥션은 살아 있어도 재연결(빈 캐시) + 1회 재시도.
- **실증(테스트베드, d125)** — luminous 에 TLS 가로채기 프록시(proxy.py
  `--ca-key-file/--ca-cert-file/--ca-signing-key-file`, 자체 생성 CA "DMS Test
  Intercepting Proxy CA")를 세우고 `ssh -R 7229:127.0.0.1:3129 dms-w1` 로 빌드 노드
  loopback 에 걸었다(호스트 네트워크 모드와 결합). 노드에서 `curl -x
  http://127.0.0.1:7229 https://pypi.org` = CA 없이 exit 60(TLS 실패), `--cacert` 로 200.
  1. Before(d124, CA 미지정): 빌드 45초 만에 `build_failed` — buildah 가 베이스
     이미지(node:20-bookworm-slim) pull 의 `registry-1.docker.io` 인증서 검증에서
     죽음(사용자가 예상한 정확한 증상).
  2. After(d125, CA 경로 `/home/ubuntu/dms-proxy-ca.pem`): 프리플라이트 로그 `tls via
     proxy ok host=quay.io issuer=DMS Test Intercepting Proxy CA`; 빌드 파드에
     `proxy-ca` hostPath(type File) → `/etc/dms-proxy-ca/ca.crt`, env
     `DMS_BUILD_PROXY_CA`; 스크립트 `bundle_certs=147`(시스템 146 + 사내 1); dms
     이미지 **빌드 성공 195초**. 가로채기 프록시 로그에 registry-1.docker.io·
     auth.docker.io·cloudfront(buildah pull) + registry.npmjs.org(npm ci) +
     pypi.org/files.pythonhosted.org(pip) + dl.k8s.io(curl) + deb.debian.org(apt) —
     즉 buildah 자신과 RUN 단계 컨테이너 모두 재서명된 인증서를 사내 CA 로 통과했다
     (`--env` 가 RUN 단계에 적용됨을 실증).
  3. 최종 이미지 검사(`kubectl run pkg-01:5000/dms:ca-after`): CA 관련 env 0개,
     `/etc/dms-proxy-ca` 없음, 파이썬 기본 신뢰 저장소 정상 — `--unsetenv` 가
     런타임 이미지를 오염시키지 않았다.
  4. 부정: 없는 경로 `/home/ubuntu/no-such-ca.pem` → 25초 만에
     `build_proxy_ca_missing`; 다른 CA(테스트베드 포탈 CA) → 30초 만에
     `build_proxy_tls_failed`(프로브가 그 CA 로 핸드셰이크를 검증하므로 "CA 가
     틀렸다"를 빌드 전에 알린다).
  정직한 한계: 인증 프록시(Basic)는 미지원. apt 는 http(deb.debian.org)라 CA 와 무관.
  git 은 이번 dms 단독 빌드에 없었으나 `GIT_SSL_CAINFO` 로 같은 번들을 받는다
  (mpifileutils 빌드 시 github.com clone).

### ✅ 빌드 파드 호스트 네트워크 모드(loopback 프록시) — **완료·실증**(2026-09-09, d123)

사용자 보고: 프록시를 `ssh -R` 리버스 터널로 빌드 노드 호스트의 `localhost:7227`
에 걸어 쓰는데, 빌드 파드는 자기 네트워크 네임스페이스라 파드 안의 127.0.0.1 이
파드 자신이어서 닿지 않는다 — hostNetwork 우회 검토·구현 요청.

- 검토: 파드 `hostNetwork` 만으로는 부족하다. buildah 의 RUN 단계는 기본
  `--network=private` 로 자기 netns 를 또 만들어 npm/pip/apt 가 보는 localhost 는
  RUN 컨테이너 자신이다. 프리플라이트 프로브도 같은 네트워크여야 CONNECT 검사가
  거짓 실패하지 않는다.
- 구현: `host_network_for(proxy)` — 프록시 호스트가 loopback(`localhost`/`127.0.0.1`/
  `::1`)이면 자동, 아니면 `control_state.build_host_network` 스위치(컨트롤 상태
  체크박스). 켜지면 빌드·프로브 파드 `hostNetwork: true` + `dnsPolicy:
  ClusterFirstWithHostNet`(NO_PROXY 대상인 사내 레지스트리 이름을 클러스터 DNS 로
  풀기 위해) + 빌드 스크립트 `buildah bud --network=host`(env
  `DMS_BUILD_NETWORK=host`). 컬럼 1(CREATE + _ensure_columns, 전수 그물 35→36).
  현재 상태 카드가 "호스트 네트워크(자동 — 프록시가 127.0.0.1)" / "(스위치)" /
  "파드 네트워크" 로 판정 근거를 보여준다.
- **실증(테스트베드, 사용자 구성 재현)**: luminous 의 proxy.py(127.0.0.1:3128) 를
  `ssh -R 7227:127.0.0.1:3128 dms-w1` 로 빌드 노드에 걸어 dms-w1 에는
  `127.0.0.1:7227`/`[::1]:7227` 만 리슨(sshd 기본 GatewayPorts=no).
  1. Before(d122): 프록시 `http://127.0.0.1:7227` → 30초 만에 `build_proxy_unreachable`
     (프로브 파드 hostNetwork 없음) — 사용자 증상 그대로.
  2. After(d124): 같은 설정 → 프로브·빌드 파드 `hostNetwork=true`,
     `dnsPolicy=ClusterFirstWithHostNet`, podIP = 노드 IP 10.10.10.11, 빌드 파드 env
     `DMS_BUILD_NETWORK=host`; dms 이미지 빌드 **성공 135초**. 프록시 액세스 로그
     (클라이언트 = 터널의 luminous 쪽 127.0.0.1)에 registry-1.docker.io·npmjs·
     pypi·deb.debian.org·dl.k8s.io — 즉 buildah pull 과 RUN 단계(npm/pip/apt/curl)
     모두 호스트 loopback 의 터널을 탔다(파드 hostNetwork + `--network=host` 조합의
     증명).
  3. 부수 실측 — d123 태그 충돌: 전날 포탈에서 같은 태그(d123)로 3이미지 빌드·릴리스가
     있었고 제 d123 빌드가 레지스트리를 덮어썼지만 노드 캐시(IfNotPresent)의 옛 d123
     이 그대로 떴다(BACKLOG 의 "태그 재사용 = stale" 그대로). d124 로 재빌드. 커밋
     5ef2cee 메시지의 "체크아웃 경합" 서술은 오진이며 이 항목이 정정본이다.

### ✅ 빌드 프록시 + 신규 사이트 태그 누출 차단 — **완료·실증**(2026-09-08, d120/d121)

사용자 보고(프로덕션 SSC 클러스터에서 dms-ssc 셋업 후): "빌드 화면에 이미지 태그가
d119 로 나온다 — 신규면 d1 이 맞다", "빌드 노드가 프록시로만 인터넷에 닿는다 —
http_proxy/https_proxy 를 포탈에서 설정하게 하고 빌드로 실증해 달라".

**태그 누출 원인**: 이미지에 동봉된 `deploy/k8s` 는 소스 트리의 값이라, 포탈 밖에서
부트스트랩한 이미지는 테스트베드 커밋값 `pkg-01:5000/dms:d119` 를 그대로 담는다.
서버는 그것을 "이 사이트의 매니페스트 기준"으로 읽어 드리프트 배지·레지스트리
"사용 중"에 남의 태그를 실었고, 포탈 빌드의 스탬프 sed 는 `$DMS_BUILD_REGISTRY/img:`
로만 맞춰 다른 레지스트리 사이트에서는 한 줄도 안 맞아 **조용히 무동작**이었다.
빌드 화면의 제안 태그는 라이브 태그 하나만 봤다.

- `manifest_tags.site_image`: 동봉 이미지의 레지스트리 ≠ `DMS_BUILD_REGISTRY` 면
  None(모름) — routes_metrics(드리프트)·routes_registry(사용 중) 적용. 스탬프는
  `[registry]/<img>:<tag>` 전체 치환(dms/dms-agent 콜론 경계 유지, 테스트가 sh 로
  실제 sed 를 실행해 고정). 빌드 화면 제안 = 라이브·레지스트리 dms 태그·빌드 이력의
  dNN 최대+1, 없으면 **d1**; 라이브 태그는 정직하게 그대로 표시.
- **빌드 프록시**: `control_state.build_http_proxy/https_proxy/no_proxy`(CREATE +
  _ensure_columns, 전수 그물 32→35), PUT control-state 검증(`invalid_proxy_url`:
  http(s)://host[:port] 만·자격증명 거부, `invalid_no_proxy`), 컨트롤 화면 입력 3종
  + 현재 상태·이력 diff, BuildRunner 가 제출 시점 콜러블로 읽어 빌드·프로브 파드
  env(HTTP(S)_PROXY/NO_PROXY 대소문자, NO_PROXY 에 레지스트리·localhost 자동), 프로브
  egress 는 CONNECT 터널 검사·`build_proxy_unreachable`.
- **d120 실사고와 교훈**: 프록시 컬럼의 CREATE TABLE 주석에 적은 `user:pass@` 를
  PostgreSQL 어댑터(`db._NAMED` → `%(name)s`)가 `:pass` 파라미터로 읽어 migrate 가
  "query parameter missing: pass" 로 죽었다(SQLite 는 주석을 그대로 넘겨 전 테스트
  초록). 구 파드(d119)가 계속 서비스해 무중단이었고 d121 로 재빌드. 회귀 그물:
  파라미터 없이 실행되는 모든 마이그레이션 문장(주석 포함)에 `:name` 토큰이 없음을
  PostgreSQL 방언 대역으로 고정(`test_no_migration_statement_smuggles_a_named_placeholder_in_comments`).
- **워처 관용(d122)**: 프로브 create 의 일시 오류(파드는 생겼는데 응답만 잃음)를 즉시
  Failed 로 못박아 실제 프로브가 찍은 `build_proxy_unreachable` 대신 `submit_failed`
  가 남은 실측 → poll 오류와 같은 I6 관용구(경고 로그 + 다음 틱 재시도, 영구 오류는
  프리플라이트 타임아웃 회수). 빌드 파드 제출 실패는 k8s 오류 문구를 log_text 로 박제.
- **실증(테스트베드, 컨트롤러 d121, 프록시 = luminous `proxy.py` 10.10.10.1:3128)**:
  1. 부정: 프록시를 닿지 않는 `:3129` 로 저장 → 빌드 제출 30초 만에
     `build_proxy_unreachable`(프로브 로그 `proxy=http://10.10.10.1:3129`).
  2. 긍정: `:3128` 로 저장 → 3이미지(dms-mpifileutils·dms·dms-agent, 태그 px1) 빌드
     **성공 260초**. 빌드 파드 env = `HTTP_PROXY/HTTPS_PROXY=http://10.10.10.1:3128`,
     `NO_PROXY=pkg-01:5000,pkg-01,localhost,127.0.0.1`(+소문자), 프로브 env
     `DMS_PF_PROXY`. 프록시 액세스 로그(클라이언트 = 빌드 노드 10.10.10.11):
     `CONNECT registry-1.docker.io/auth.docker.io/production.cloudfront.docker.com`
     (buildah 베이스 pull) · `CONNECT registry.npmjs.org`(npm ci) · `CONNECT
     pypi.org/files.pythonhosted.org`(pip) · `GET deb.debian.org:80/...`(apt, 평문) ·
     `CONNECT github.com`(mpifileutils 의존 git clone) · `CONNECT dl.k8s.io`(kubectl
     curl) · `CONNECT quay.io`(프리플라이트). **pkg-01 항목 0건** — push/pull 은
     NO_PROXY 로 프록시를 우회했다. 즉 buildah 가 자기 env 를 RUN 컨테이너·pull 에
     전파하므로 **HTTP_PROXY/HTTPS_PROXY/NO_PROXY(대소문자) 만으로 충분**하다는 것이
     클라이언트 종류별로 확인됐다(사용자 질문 "http_proxy, https_proxy 만 하면
     되는지"에 대한 답: 그 둘 + no_proxy 에 사내 레지스트리, 그리고 서버가 자동으로
     보탠다).
  3. d122(dms) 도 프록시 상태로 빌드해 두 번째 확인 후 프록시 해제·적용.
  정직한 한계: 테스트베드는 직접 egress 도 열려 있어 "프록시 없이는 실패한다"는
  증명이 아니라 "모든 클라이언트가 프록시 env 를 따른다"는 증명이다. 인증 프록시
  (Basic)는 미지원(평문 자격증명 저장 금지) — 프록시 쪽 IP allowlist 로 푼다.

### ✅ 웹 인증 하드닝: 로그인 감속 + 비밀번호 전송 봉인 — **완료·실증**(2026-09-07, d119)

웹 보안 검토(2026-09-07, dms-ssc 기준)에서 남은 두 갭을 닫았다. 사용자 결정:
"로그인 rate limiting(1분 10회) + 사용자 비밀번호 암호화, 전 코드베이스 정밀 적용".

**전수 감사 결과(구현 전)**: 저장은 이미 전 경로 scrypt(`accounts._hash_password`:
create·set_password·reset_password) — 갭은 **전송**이었다. 브라우저→API 본문의
`password` 가 평문이고 TLS 는 ingress 에서 끝나 클러스터 내부 hop·TLS 검사 프록시·
인증서 경고를 무시한 접속에서 그대로 보인다. 부수 누출: FastAPI 기본 422 가 오류
항목 `input` 에 본문(비밀번호 포함)을 에코.

- **전송 봉인** (`api/password_transport.py` ↔ `lib/passwordTransport.ts`): 서버
  P-256 키를 `DMS_SESSION_SECRET` 에서 HKDF 로 결정적 유도(레플리카 동일·DB 없음·
  시크릿 회전 = 키 회전) → 브라우저 임시 키 ECDH → HKDF-SHA256 → AES-256-GCM,
  AAD 에 용도|사용자명 바인딩. 비밀번호를 받는 **네 경로 전부**(login/signup/
  password-reset/admin accounts) 가 `_password_from` 하나를 거치고, 프런트 훅 넷은
  `postWithSealedPassword` 하나를 거친다(평문 `password` 는 와이어에 실리지 않음).
  라이브 정책 `DMS_PASSWORD_ENCRYPTION_REQUIRED=true`(from_env 기본) 는 평문을 422
  `password_encryption_required` 로 거절; x-admin-token 부트스트랩만 평문 허용.
  kid 불일치는 별도 사유(프런트가 키 재수신 후 1회 재시도), 나머지 실패는 한 사유
  (복호 오라클 방지). WebCrypto 없는 평문 접속은 평문으로 떨어지지 않고
  `password_encryption_unavailable` 로 멈춘다. 의존성 `cryptography` 추가(빌드 타임).
- **로그인 감속** (`api/login_limiter.py`): 사용자명·클라이언트 IP 키별 슬라이딩
  60s/10회 **실패** 계수, 상한이면 검증 **전에** 429 `login_rate_limited` +
  `Retry-After`. 거절된 시도·봉인 오류는 세지 않는다(영구 잠금 DoS 방지), 성공은
  user 키를 비운다. 상한 도달 시 키당 1회 `events(auth/login_rate_limited)`. IP 는
  X-Real-IP → XFF 마지막 → 소켓(첫 항목은 위조 가능). 0 = 명시적 비활성.
- **422 에코 차단**: RequestValidationError 핸들러가 `type/loc/msg` 만 남긴다.
- 사유 코드 6종 추가(양방향 계약), ConfigMap 키 3종, e2e E1 이 실브라우저 봉인
  본문(평문 없음)을 단언, Python↔WebCrypto 상호운용은 e2e + 테스트베드로 실증.
- **실증(테스트베드, dms:d119 = 커밋 2d7a6d2, 에이전트 d118 유지)** — 적용 전 임시
  파드로 이미지 검증(cryptography 50.0.1·새 모듈 import·번들에 transport-key·
  동봉 매니페스트 새 키). 라이브 `https://dms.local`:
  1. 평문 로그인(정답) → **422 `password_encryption_required`**
  2. 봉인 로그인(파이썬 `seal_with_info`) → **200** + `Set-Cookie dms_session … secure`
  3. 봉인 오답 10회 → 401 ×10, 11번째 **정답** → **429 `login_rate_limited`,
     `Retry-After: 60`**; 형식 오류 422 응답에 본문 문자열 에코 없음
  4. 61초 뒤 봉인 정답 → 200(창 만료로 자동 해제)
  5. 실 Chrome(playwright, vite dev → port-forward → 라이브 파드): 로그인 폼 제출
     본문 키 = `username, password_enc`(평문 `password` 키 없음, kid = 라이브 키
     `7215cbe0…`), 요청 순서 transport-key → login(200) → me, 대시보드 도달; 별도
     컨텍스트에서 오답 10회 후 정답 → 429 + 화면에 "로그인 시도가 너무 많습니다 —
     1분 뒤 다시 시도하세요" 표시.
  게이트: backend 전체 스위트(1656) · vitest 676 · tsc · e2e 9/9 · dist 외부 URL 0.

### ✅ 슬라이스 35: 잡 이미지 릴리스 통합 — **완료**(2026-08-18, d81)

d80 실증에서 남은 마지막 구멍을 닫았다: mfu 를 빌드·릴리스해도 잡은 옛 이미지로
돌았다(릴리스는 워크로드 3종만 패치, `DMS_JOB_IMAGE` 는 ConfigMap env 라 재시작
필요). **artifact_base 선례(슬라이스 18 "DB 가 env 를 이긴다") 그대로** 잡 이미지를
DB 오버라이드로 승격했다:

- `control_state.job_image`(신규 컬럼) + `resolve_job_image(control, settings)` --
  DB 값 우선, NULL 이면 env. 소비자(VolcanoAdapter 의 잡·프리플라이트 매니페스트,
  BuildRunner 프로브)는 str|callable 계약(artifact_base 와 동일)으로 **호출
  시점마다** 해석 -- 릴리스 즉시 다음 잡부터 새 이미지, 재시작·파드 churn 없음.
- 릴리스 화면 넷째 행 `job-image`: targets 가 유효값·mfu 태그 목록을 실어 주고,
  제출 시 워크로드 배치와 갈라 `set_job_image`(감사) + releases 에 즉시 Applied
  행(`record_applied`)으로 남긴다. 검증은 워크로드와 같은 규칙(태그 형식·레지스트리
  존재·same_tag -- same_tag 는 유효값 기준). COMPONENTS 에 넣지 않은 이유:
  그 표는 patch/observe/ROLLOUT_ORDER 좌표라 섞으면 컨트롤러가 없는 워크로드를
  patch 하려 든다.
- 드리프트 보정: metrics 의 job_image.live = 유효값 + `source`(db|env). source=db 면
  "다음 kubectl apply 가 되돌립니다"가 거짓이 되므로 대시보드 문구를 가른다
  ("릴리스 오버라이드가 우선이라 되돌아가지 않습니다").
- 교훈(테스트): registry in_use 테스트가 실 deploy/k8s 를 읽어 태그 bump 커밋마다
  깨졌다 -- 동봉본을 목으로 고정해 저장소 상태 의존을 끊었다.

### ✅ 슬라이스 34: 드리프트 방지 + 이미지·이력 관리 — **완료**(2026-08-18, d75)

**① 드리프트 방지(빌드 시 매니페스트 스탬프).** 빌드 파드가 tar 스냅샷 뒤
`$DMS_BUILD_IMAGES` 각 이미지의 `/src/deploy/k8s/*.yaml` 태그를 빌드 태그로
sed 스탬프한다(콜론 구분 `/$img:` 로 dms 가 dms-agent 를 안 문다) — `Dockerfile.dms`
가 그 스냅샷을 COPY 하므로 배포 시 live == 동봉 manifest 가 되어 드리프트 배지가
안 뜬다. **빌드하는 이미지 줄만** 스탬프한다: dms 만 빌드하며 agent 줄까지 스탬프하면
dms 이미지가 담은 매니페스트가 "agent 도 이 태그"라 거짓 주장해(드리프트는 그 값을
dms-api 이미지에서 읽는다) 없던 드리프트를 만든다. 빌드 폼은 현재 적용 태그(인프라
메트릭 live)를 보여주고 dNN 이면 d(N+1) 을 제안한다. 실증(d75): dms 를 태그 d75 로
포탈 빌드→배포하니 dms-api·dms-controller `live=d75 manifest=d75 drift=no`(스탬프
로그 `stamped deploy/k8s tags -> d75`). dms-agent 는 손대지 않아 기존 드리프트 유지.

**② 빌드 이력 삭제.** `DELETE /api/admin/builds/{id}`(종단만 — 활성은 409
build_not_deletable, active() 가 읽는 행을 지우면 파드 도는 중 두 번째 빌드가 뜬다).
빌드 이력 화면에 다중 선택 삭제(BatchesList 관례: 늘 렌더 툴바로 체크 시 표가 안
밀림, 2단 확인, 부분 실패를 data.failed 로).

**③ 레지스트리 이미지 관리(신규 하위 페이지 「이미지 관리」).**
`GET /api/admin/registry/images`(3종 리포 태그+in_use), `DELETE .../{repo}/{tag}`.
**사용 중 태그 보호**: live(rollout observe) + manifest(동봉본) 태그를 모아 그 태그
삭제를 레지스트리 건드리기 전 409(registry_tag_in_use)로 막는다 — 드리프트와 같은
재료라 화면 간 두 번째 진실이 없다. 삭제는 태그(매니페스트)만 지운다: 블롭 회수
(garbage-collect)·노드 캐시는 별개, 시간 기반 자동 GC 는 두지 않는다(사용자 결정).
registry.py 에 OCI Accept 헤더로 digest HEAD 조회 + DELETE(405→disabled/404→not_found
매핑) 추가.

**④ 인프라(직접 수행).** pkg-01 의 docker `registry:2` 를 데이터 볼륨(`/opt/dms-registry`,
4.7GB) 보존한 채 `-e REGISTRY_STORAGE_DELETE_ENABLED=true` 로 재생성 → DELETE 가
405→404 로 바뀜(삭제 수용). 전 노드(6대) `crictl rmi` 로 pkg-01:5000 미사용 pull
캐시 정리(사용 중은 crictl 이 거부, 노드당 ~1–1.5Gi 확보).

실증(포탈 API 종단): 사용 중 d75 삭제 시도 → 409 보호. b99d97238 3종(dms·
dms-mpifileutils·dms-agent) 삭제 → 200(digest 반환) → 재조회 부재 확인.

한계/정직: 레지스트리는 ansible 미관리(수동 docker run)라 재생성이 수동이다 —
idempotent 화하려면 별도 role 이 필요(BACKLOG 후보). 블롭은 태그를 지워도
`registry garbage-collect` 전엔 디스크에 남는다(화면·문서에 명시).

### ✅ 슬라이스 33: 로컬 소스 빌드 — **완료**(2026-08-18, d73·d74)

포탈 빌드를 git clone 에서 **빌드 노드의 로컬 소스 경로**로 완전 전환했다(사용자
결정: 병행 없이 대체). 소스 경로는 빌드 노드처럼 컨트롤 상태(`build_source_path`)가
단일 진실이고, 빌드 파드가 그 경로를 **같은 절대경로에 ro hostPath** 마운트해 tar
스냅샷으로 `/src` 를 만든다 — **커밋·push 안 한 작업 트리도 빌드된다**(SHA 는
마운트의 .git 에서 읽고 미커밋 변경은 `-dirty` 접미, 워크트리 등 읽기 불가면
`unknown` 으로 정직하게 접는다). (선택) 태그 지정(`builds.tag` 컬럼)으로 관례
태그(dNN)를 붙이면 매니페스트-우선 배포가 포탈로 완결된다. 프리플라이트에 소스
센티널 검사(`deploy/docker/Dockerfile.dms` → `build_source_unavailable`)를 앞세웠고
egress 는 quay.io·registry-1.docker.io 둘로 줄었다. 사유 코드 4 추가·2 제거
(invalid_git_ref/invalid_repo_url), `build_repo_url` 설정·`repo_host()` 제거.
전제 인프라: 테스트베드 호스트 `/home/mason/dms-dev` 를 ro NFS 로 워커에 동일
절대경로 마운트(testbed 저장소 `make storage`, 별도 세션 작업).

실증(d73·d74):
- **양성**: 포탈 제출 → 프리플라이트 OK → 본 체크아웃(`faca75e`, 클린)에서 빌드,
  `commit_sha=faca75e…`(접미 없음)·태그 `t-local1` 레지스트리 push 확인.
- **도그푸딩**: d74 는 **워크트리 경로를 소스로 포탈에서 태그 d74 로 빌드**해
  배포 — 배포 후 dms-api/controller `live == manifest == d74`, **드리프트 배지
  없는 최초의 포탈 완결 배포**. 워크트리라 SHA 는 unknown(설계된 정직 폴백).
- **음성**: 오타 경로는 프로브의 hostPath 자동 생성이 **ro NFS 부모에서 mkdir
  실패** → 프로브가 못 떠 180s 뒤 `build_preflight_timeout` 으로 접혔다(실측).
  쓰기 가능한 부모(실 클러스터 로컬 디스크)에서만 빈 디렉토리가 생겨
  `build_source_unavailable` 로 즉답한다 — 이 한계를 코드 주석과 타임아웃 사유
  문구(소스 경로 확인 안내)에 남겼다.

교훈: 게스트 마운트 경로를 호스트와 일치시킨 것(테스트베드 결정)이 워크트리
`gitdir:` 절대경로 해석을 살릴 뻔했지만, 파드가 **지정 경로만** 마운트하므로
워크트리 SHA 는 여전히 unknown 이다 — 저장소 루트를 지정하는 것이 SHA 기록의
정상 경로다.

### ✅ dscan 1b93d54 정합 — **완료**(2026-08-14)

신 dscan(chahwansong/mpifileutils `1b93d54`, top-K 제거·스트리밍 재작성·
`--batch-files`/`--broken-limit` 신설)에 전 계층을 정합했다. ① 도메인:
scan 옵션 top_k 제거(unknown_option 거부 고정), batch_files 0..10억(실측:
0 = 배칭 끔)·broken_limit 0..10,000(실측: 0 허용 — 표본 미보관, 총계는 정확)
신설 — 상한은 DMS 위생 상한(도구 파싱 parse_uint64는 uint64 전체 수용).
② 렌더: `_SCAN_VALUE_FLAGS` 교체(--broken-limit은 롱네임뿐). ③ 리포트:
신 스키마(top_k·oldest 삭제, broken_paths_total/limit·summary.scan_errors
신설)로 픽스처 전환 — 러너 파서(summary.total_entries만 읽음)는 무변경이고
그 무변경이 안전함을 신 스키마 픽스처가 증명. stats 라우트는 broken 총계
2필드(숫자만, 모양 투영)를 신규 노출하되 구형 리포트는 None(미기록, null≠0).
④ 포탈: SubmitScan·BatchCreate에서 top_k 입력 제거, 두 신규 옵션 입력
(빈값 = 플래그 생략 = 도구 기본, placeholder에 기본값 명시) + 통계 패널
파손 경로 표시 한 줄. ⑤ Dockerfile.mpifileutils REF pin 갱신.
검증: 손댄 영역 백엔드 218 passed / vitest 전체 398 passed / tsc 0 /
e2e 9 passed(스캔 제출 흐름 E4 포함 — 무변경).

---

### ✅ 슬라이스 31 «포탈 디자인 개편 — DS Cloud 스타일» — **완료**(2026-08-13, d42)

플랜 `docs/plans/2026-08-13-dms-portal-redesign-slice31.md`(새 문서 체계 첫 플랜).
vitest **312 passed / 58 files**(기준선 266 +46) / tsc 0 / e2e 9 / **airgap 게이트 통과**
(dist 외부 로드 0, 폰트 전부 `/assets/` 번들 — 라이브에서 폰트 서빙 200 확인).

회사(DS Cloud) 디자인 언어로 전면 리스킨: ① 토큰 스왑(액센트 보라→DS 블루 #1a56db,
네이비·연파랑·panel 신설, radius 12→6px, 그림자→보더) + Noto Sans KR 셀프호스팅
② 셸 개편 — TopBar("AI Storage Portal" 네이비 브랜드), **데이터 기반 사이드바**
(navigation.ts — DMS 최상위 + 작업/스토리지/운영/관리 4그룹 16링크 + NAS·Monitoring
자리, 기본 펼침), Breadcrumb ③ 컴포넌트(Button 3계층·Stepper·BottomActionBar·
InfoPanel·InfoCard, StoragePicker 공용 이사) ④ **재사용 위저드 프레임** + SubmitJob
4스텝(연산→대상→옵션→확인, 제출 바디 계약 원문 보존) ⑤ 페이지 타이틀 격상 24곳.

의존성 2건 신설(승인): `@fontsource/noto-sans-kr`(dist +13MB — airgap 의 의도된 비용,
woff 폴백 제거는 후속 최적화 후보), `lucide-react`. e2e 불변식(사이드바 240px·L4)은
전부 유지된 채 통과 — 스킨이 계약을 안 깨뜨렸다는 증거.

구현 중 에이전트 판단: busy 색을 액센트와 구분(#1749b8 — 진행 배지≠링크), blocked
가드가 위저드 canNext 뒤에서 관측 불가해지자 강제 submit 테스트로 이빨 복원,
StoragePicker 사본 잔존 대신 진짜 이사(두 정의 갈라짐 방지).

**남긴 다듬기 거리**: NavLink prefix 매칭으로 /jobs/new 에서 "내 작업"도 활성 표시
(`end` 필요), woff 폴백 7.7MB 제거 검토. 디자인은 사용자 눈 실증으로 계속 반복.

---


### ✅ 슬라이스 16 «배포 안전망» — **완료**(2026-08-10, d26 배포·§6 실증 6/6 통과)

실증 결과: (1) 매니페스트-우선 관례대로 배포하니 드리프트 배지 없음. (2) 포탈로
controller 를 d25 로 롤아웃하자 배지가 뜨고 원복하니 사라짐. (3) api·controller 를
동시에 올려 initContainer 두 개가 병렬 migrate → 둘 다 "migrated"(락 없으면 42701
로 하나가 죽는다). (4) 콜드 스타트 sync 가 즉시 거부 대신 Pending 유지 후 성공,
`identity_propagating` 이벤트에 source/destination 5노드 전부 기록. (5) 워커 5개가
w1~w5 **각각 다른 노드**에 — Volcano 가 템플릿 라벨을 파드에 전파함도 함께 확인.
(6) 에이전트 rx=2,806,825,281,085 vs 호스트 실측 2,806,825,725,719(파드 veth 는
8,536) — 호스트 netns 를 읽는다.

아래는 착수 당시의 원 항목이다(기록 보존용).

### 슬라이스 16 «배포 안전망» — 조용히 프로덕션을 깨는 것들
1. **매니페스트 드리프트 표시·경고**. 포탈 롤아웃은 살아있는 오브젝트만 바꾸므로
   이후 `kubectl apply -f deploy/k8s/`가 **옛 태그로 되돌린다**.
   `deploy/README.md` §9-4가 "드리프트 표시는 슬라이스 14 대시보드의 몫"이라 적었으나
   슬라이스 14는 만들지 않았다(설계 §2.4는 이미지+ready+판정으로만 범위 한정).
2. **스키마 변경 배포의 migrate 자동화**. `set image`는 migrate Job을 재실행하지
   않는다 — 슬라이스 14에서 실 500(`column "files_count" does not exist`), 슬라이스
   15에서도 수동 재실행 필요. "교훈"으로만 기록되고 자동화 안 됨.
3. **플래너 신원 전파 유예/재시도**. `placement.py:61,68,92`가 `no_eligible_nodes`/
   `no_ready_sync_candidate`를 **즉시 영구 거부**한다. `identity_probe_targets` 등록이
   첫 요청 시점이라 **신규 사용자의 첫 요청은 항상 실패**한다. phase3c에서 파킹
   (`progress.md:126`)됐고 슬라이스 15 실증에서 재현.
4. **워커 `podAntiAffinity` 미구현**. 원본 설계 §181이 "워커 anti-affinity(노드당 1개)"를
   명시했고 phase3c 레저 `:9`가 "플랜 텍스트엔 있으나 코드엔 없음"으로 파킹.
   `grep -rn "antiAffinity" src/dms/` → 0건. **`max_nodes` 정책이 노드가 아니라
   레플리카만 제한**하게 되어 MPI 팬아웃이 한 노드로 붕괴할 수 있다.
5. **에이전트 `hostNetwork` 네트워크 지표**. `probe_os_metrics()`가 파드 netns의
   `/proc/net/dev`를 읽어 `network_rx_bytes`/`tx`가 **veth 값**이다(`deploy/README.md`
   미해결 값). 슬라이스 14가 이 값을 차분해 대시보드 라인차트로 만들어 운영자가
   신뢰하게 됐다 — 틀린 수를 신뢰하게 만든 상태.

### ✅ 슬라이스 17 «큐 가시성» — **완료**(2026-08-10, d28 배포·§6 실증 6/6 통과)

실증 결과: (1) RBAC 적용 전에는 두 축 모두 `null`(알 수 없음)이고 엔드포인트는 200 —
`[]`로 뭉갰다면 운영자가 "큐가 한가하다"로 읽었을 상황이다. 적용 후 `Open` + `[]`가
되어 앞의 `null`과 구분된다. (2) 실 sync 잡에서 PodGroup 이 Inqueue(3초) →
Running(6초)로 잡히고 완료 후 사라졌다 — "PodGroup 은 잡 종료와 함께 삭제된다"가
화면에서 확인됐다. (3) 백필된 52건 중 **47건이 0초**였다(1초 해상도). falsy 검사가
한 곳이라도 남았다면 데이터의 90%가 조용히 사라졌을 것 — SQL 술어·히스토그램 가드·
라우트 세 계층에 각각 심은 가드가 값어치를 했다.

파생 항목(→ 슬라이스 20): PodGroup 이 잡과 함께 삭제되므로 **끝난 잡의 스케줄링
대기 이력이 없다**. 설계 §7 이 후속을 예고했다.

`runs` 테이블 부활은 **명시적으로 배제**하고 `data_jobs.submit_wait_seconds` 파생
컬럼 + 커버링 인덱스를 택했다(설계 §2.3). 아래는 착수 당시의 원 항목이다(기록 보존용).

### 슬라이스 17 «큐 가시성»
1. **Volcano 큐 현황 대시보드**(사용자 요청): 대기 중 작업 갯수, 대기 시간, 통계.
   슬라이스 14 비목표(`slice14-design.md:79,153`: "코드·RBAC 없음, CRD 읽기 + Role
   변경 필요"). 원본 설계 §300이 "Volcano 큐/우선순위"를 요구.
2. **전역 큐 대기 집계**. `runs` 테이블이 死物이다 — `migrations.py:69`가 만들지만
   읽기·쓰기 0건. 그래서 큐 대기는 요청 상세에서만 유도되고 전역 집계는 풀스캔이라
   금지됐다(`slice14-design.md:63-68`). 원본 설계 §293이 요구한 지표.
   → `runs` 부활 또는 `data_jobs`에 인덱스된 파생 컬럼 중 택일(설계 시 결정).

### ✅ 슬라이스 18 «아티팩트 경로 설정» — **완료**(2026-08-11, d29 배포·§6 실증 6/6 통과)

설계 `specs/2026-08-10-dms-artifact-base-slice18-design.md`, 플랜
`plans/2026-08-10-dms-artifact-base-slice18.md`. 백엔드 1043 / 프론트 219 / tsc 0.

실증 결과(테스트베드, d29):
1. DB 미설정 → `source: env`, `db_value: null`, `effective == env_value` — 기존 배포
   무변화. **라이브 DB 는 오래전에 만들어졌으므로 새 컬럼 5개는 `_ensure_columns`
   ALTER 경로로 들어왔다**(슬라이스 14 의 "한쪽만 넣으면 라이브에서만 컬럼이 없다"
   교훈이 이번엔 통과).
2. base 를 `/cephfs/dms/artifacts-slice18` 로 바꾸고 실 scan 잡을 돌리니
   `artifact_uri` 가 새 경로를 가리키고 `files_count=10` 이 채워졌다 — 컨트롤러가
   **새 경로에서 summary.json 을 실제로 읽어냈다**는 뜻이라 쓰기→읽기 사슬 전체가
   확인됐다. 디스크에도 dscan-report/summary/stdout/stderr 가 요청자 uid 로 있었다.
3. 잡 55건 상태에서 PUT 이 409 `artifact_base_locked`, `force:true` 로 통과.
   감사에 `{"forced": true, "affected_jobs": 53}` 기록. **부수 확인**: `before_state`
   의 `changed_by`/`changed_at` 이 그대로였다 — 전용 UPDATE 가 컨트롤 상태의 변경
   이력을 오염시키지 않는다(설계 §2.1)는 것이 라이브에서 확인됐다.
4. 없는 경로 → `validate` 가 422 `artifact_base_missing`. 파일을 주면
   `artifact_base_not_directory`. **PUT 은 잠금이 먼저라 409 가 난다** — 정규화 →
   잠금 → 즉석 검증 순서(설계 §2.5)가 라이브에서 그대로 관측됐다.
5. **핵심**: `/cephfs` 밖 경로(API 파드에만 만든 `/tmp/dms-outside`)로 바꾸니
   API `ok:true` / 컨트롤러 `artifact_base_missing` / 노드 `exists:false` 로
   **세 홉이 실제로 갈라졌다**. API 혼자 판단했다면 "쓰기 가능"으로 저장하고 끝났을
   상황이다. 아직 프로브하지 않은 노드는 `pending` 으로 실패와 구분됐다.
6. 경로 중간 `file://` → 422 `artifact_base_scheme_in_path`. 상대경로·`..` 도 각각
   고유 사유 코드로 거부.

포탈 화면(`/admin/artifact-base`)도 라이브 확인: 경로 변경 직후 노드 5행이 전부
「확인 대기 중」이었다가 60s 주기로 「있음/가능」으로 수렴하는 것을 브라우저에서 봤다.

**이번에 배포 순서를 틀렸다(기록)**: 이미지를 먼저 빌드하고 매니페스트를 나중에
올렸다. 드리프트 판정은 **그 이미지를 만든 소스 트리의 매니페스트**를 보므로
(`manifest_tags.py` 머리 주석 — Dockerfile.dms 가 deploy/k8s 를 이미지에 COPY 한다),
d29 안의 동봉본은 d28/d27 이고 라이브는 d29 라 배지가 떴다. 슬라이스 16 이 세운
**매니페스트-우선** 관례의 진짜 의미가 이것이다: **매니페스트를 먼저 올려 커밋하고,
그 커밋으로 이미지를 빌드해야** 동봉본과 라이브가 일치한다. 다음 슬라이스 배포부터
그 순서를 지킨다(그때 이 드리프트도 함께 해소된다).

아래는 착수 당시의 원 항목이다(기록 보존용).

### 슬라이스 18 «아티팩트 경로 설정» (사용자 요청)
- 포탈에서 **아티팩트 저장 경로 설정** + **가능여부 검증**(실제로 써도 문제없는지).
- 현재는 ConfigMap 환경변수 `DMS_ARTIFACT_BASE_URI=file:///cephfs/dms/artifacts` 고정.
- **설계 시 반드시 다룰 것**: 경로를 바꾸면 **기존 잡의 아티팩트를 못 읽는다**.
  `execution_volcano.py`가 `self._artifact_base`로 `summary.json` 경로를 재구성하므로
  (`:207-222`) 옛 잡의 요약/로그 열람이 깨진다. 마이그레이션/이중 조회/잡별 base 기록
  중 택일 필요. 검증은 "컨트롤러·API·잡 파드 세 곳에서 쓰기 가능한 공유 FS인가"를
  봐야 하며 노드별 마운트 상태(에이전트 리포트)와 교차 확인해야 한다.

### ✅ 슬라이스 19 «계정 위생» — **완료**(2026-08-11, d30/d31 배포·실증 통과)

설계 `specs/2026-08-10-dms-account-hygiene-slice19-design.md`, 플랜
`plans/2026-08-10-dms-account-hygiene-slice19.md`. 백엔드 1073 / 프론트 224 / tsc 0.

실증 결과(테스트베드, d30):
1. **스푸핑 차단**: 공유 토큰 + `x-dms-actor: root` → **400 `invalid_actor`**,
   `x-dms-actor: alice`(임의 사용자 사칭)도 400. 고치기 **전에** 체인을 실제로
   재현해 `ResolvedIdentity(uid=0, gid=0, privileged=True)` 가 나오는 것을 눈으로
   확인했다 — env 오버라이드 없이 **배포 기본값만으로** 열려 있었다.
2. **에이전트 무손상**: 5개 노드 전부 `node:<이름>` 경로로 계속 리포트(fresh=true).
   이게 깨졌으면 노드 지표·마운트 판정이 전부 멈춘다.
3. **백로그가 지목한 실제 피해 해소**: 유령 관리자 `s3verify` 를 실제로 삭제(204).
4. **마지막 활성 관리자 보호 3경로 전부**: 관리자를 한 명으로 줄인 뒤 삭제·강등·
   비활성화 시도가 **모두 409 `last_active_admin`**.
5. **자기 삭제 차단**: 세션 로그인 상태에서 자기 계정 삭제 → 409
   `cannot_delete_self`(토큰 경로에서는 actor 가 `shared-token` 이라 이 가드가
   발동하지 않는다 — 설계가 적어 둔 그대로).
6. **비종단 요청 가드**: 세션으로 scan 을 제출한 직후 그 계정 삭제 시도 → 409
   `account_has_active_requests`.
7. **세션 로그인으로 잡 제출이 정상 동작** — 설계 §2.2-3 이 예고한 새 실증 방식이
   실제로 성립한다(토큰으로는 더 이상 잡을 못 낸다).

리뷰에서 더 조인 것: `resolve_job_identity(session_authenticated=...)` 기본값이
fail-open 이었다. 프로덕션 호출자는 planner 하나뿐이라 정상 경로는 무관하지만,
미래에 호출자가 늘고 인자를 빠뜨리면 uid 0 승격이 조용히 되살아난다 →
**fail-closed(False)** 로 뒤집고 특권 검증 테스트 5곳이 조건을 명시하게 했다.

포탈에서 잡은 것(라이브에서만 보였다): 삭제 열이 붙으면서 계정 표가 뭉개졌다.
원인 두 가지 — `td` 자체를 flex 컨테이너로 쓴 것, 그리고 AppShell 의 flex 자식에
`min-w-0` 이 없어 안쪽 `overflow-x-auto` 가 발동하지 못하고 레이아웃 전체가 넓어져
사이드바를 밀어낸 것. 후자는 **넓은 표를 가진 모든 화면**의 잠복 결함이었다.

아래는 착수 당시의 원 항목이다(기록 보존용).

- **계정 삭제 API + 포탈 UI**. 슬라이스 9 비목표(`slice9-design.md:39-43`). 실제 피해:
  슬라이스 3 실증이 만든 임시 관리자 **`s3verify`가 아직 살아 있다**(삭제 수단 없음).
- **공유 토큰 actor 스푸핑**. 토큰 보유자가 `x-dms-actor: root`로 uid 0을 얻을 수 있다
  (`deploy/README.md` 미해결 값). 세션 기반 actor로 전환 검토.
- ❌ **회원가입 메일 인증은 이 슬라이스에서 제외** — 사용자 지시: 추후 회사 메일
  인증으로 교체할 계획이므로 지금 손대지 않는다. (현재 `routes_auth.py:22` 더미,
  코드 검증 없이 가입 가능. **의도적 보류**이며 미인지 결함이 아니다.)

### ✅ 슬라이스 21 «포탈 빌드 되살리기» — **완료**(2026-08-11, d33 배포·실증 통과)

설계 `specs/2026-08-11-dms-portal-build-slice21-design.md`, 플랜
`plans/2026-08-11-dms-portal-build-slice21.md`. 백엔드 1131 / 프론트 228 / tsc 0.

**이 테스트베드에서 포탈 빌드가 처음으로 성공했다** — 이전 유일한 기록은
`build_failed` 였다. 빌드 `824ce0e2`: `Succeeded`, tag `b824ce0e2`, commit
`80d06c5b2977`, `pkg-01:5000/dms:b824ce0e2` push 완료.

요구가 착수 당시와 달라졌다: 컨트롤플레인이 아니라 **워커 노드 하나**를 지정하고,
그 워커는 **데이터 잡 풀에서 빠지지 않는다**(잡과 빌드를 동시에). 그래서 아래
「원 항목」의 컨트롤플레인 과제 3건은 소멸했고, 대신 리소스 봉투와 축출 순서가
슬라이스의 핵심이 됐다.

실증 결과(테스트베드, d33):
1. **egress 차단 → 45초 만에 `build_node_no_egress`**, 로그에 실패 호스트 전부
   (`unreachable_443=github.com,quay.io,registry-1.docker.io`). 2시간 generic
   타임아웃이 아니라 45초다 — 이 슬라이스의 핵심 개선.
2. **실 빌드 성공.** 가장 큰 미지수였던 **npm(vite) 빌드가 memory limit 1Gi 안에서
   정상 동작**함이 확인됐다. emptyDir 피크는 **1.2G**(sizeLimit 10Gi 대비 여유 충분)
   — §2.2/§2.4 봉투는 재보정 없이 유지한다.
3. **빌드 중 데이터 잡 무손상**: 빌드가 도는 동안 scan 잡이 20초에 완료,
   `sched_wait=5`·`submit_wait=0` 으로 **평시와 동일**, **잡 파드 축출 0건**.
   (평시 기준선 95초는 신원 전파 지연이 포함돼 오히려 더 느렸다.)
4. **축출 순서의 입력값 확인**: 빌드 파드 `dms-build`/priority **10**/Burstable,
   데이터 잡 `dms-mid`/priority **100**/BestEffort. kubelet 은 "requests 초과 →
   priority 낮은 순"으로 축출하므로 압박 시 빌드가 먼저 죽는다. 실제 노드 메모리
   압박 유발은 클러스터를 위협하므로 **입력값 검증으로 대체**했다 — 정직하게 기록한다.

**실증이 찾아낸 결함 1건(고침)**: 프리플라이트 프로브는 **파드 네트워크**로 egress 를
검사하는데 빌더 이미지 pull 은 kubelet/CRI-O 가 **노드 네트워크**로 수행한다
(`imagePullPolicy: Always` 라 매 빌드마다). 두 경로가 갈려 있어, 노드 egress 만 막으면
프로브는 통과하고 빌드 파드가 `ImagePullBackOff` 로 앉는다(2시간 뒤 `build_stuck_pending`).
→ 빌더 이미지를 **`pkg-01:5000/buildah:stable` 미러**로 돌려 노드의 인터넷 의존을
없앴다. 이제 남는 인터넷 수요가 전부 빌드 파드 안이라 프로브가 검사하는 경로와
실제 필요 경로가 일치한다.

**미실행 실증 2건(정직하게 남긴다)**: §6-5 디스크 부족(`build_node_disk_low`)과
§6-6 레지스트리 차단(`build_registry_unreachable`)은 단위 테스트로만 덮였고
테스트베드 재현은 하지 않았다. 둘 다 프로브 스크립트의 같은 분기 구조라 위험도가
낮다고 판단했으나, 실행하지 않은 것은 실행하지 않은 것이다.

아래는 착수 당시의 원 항목이다(기록 보존용).

### 슬라이스 21 «포탈 빌드 되살리기» (사용자 요청, 2026-08-11)

**운영 방식이 정해졌다**: 이미지 빌드·배포가 필요할 때 **운영자가 DMS 노드 하나에
인터넷을 일시적으로 열어 준다**. 그 노드는 **컨트롤플레인(마스터) 노드** 중 하나로
한다. 포탈에서 그 노드를 빌드 노드로 지정하고, **빌드 착수 전에 인터넷 가능 여부를
먼저 확인**한 뒤 진행한다.

지금 막혀 있는 것(코드 좌표는 확인함):
1. **컨트롤플레인 노드는 빌드 노드로 지정할 수 없다.** `routes_control.py` 가
   `build_node_name` 을 `agent_nodes` 에 실재하는 노드로만 제한한다(422
   `unknown_build_node`). 에이전트는 DaemonSet 인데 컨트롤플레인 taint 때문에
   `dms-cp1` 에는 뜨지 않는다(현재 에이전트 5개 = 워커 5개). → 에이전트에 
   컨트롤플레인 toleration 을 주든, 빌드 노드 검증을 `agent_nodes` 밖으로 넓히든
   택일해야 한다. 전자는 노드 지표·마운트 프로브까지 따라오므로 부작용을 따져야 한다.
2. **egress 사전 확인이 없다.** 지금은 buildah 가 몇 분 돌다가 clone/npm 단계에서
   죽고 `build_failed` 만 남는다 — 원인이 "인터넷이 안 열렸다"인지 알 수 없다.
   짧은 프로브(예: 빌드 파드와 같은 노드·같은 이미지로 `curl -sS -m 5 <ref>` 1회)를
   빌드 제출 경로에 넣고 **고유 사유 코드**(예: `build_node_no_egress`)로 즉시
   거절해야 한다. 그래야 운영자가 "인터넷을 아직 안 열었다"를 바로 안다.
3. **빌드 파드가 컨트롤플레인에서 돌 수 있어야 한다** — `build_manifests.py` 의
   파드 스펙에 컨트롤플레인 toleration 이 필요하다.

배경: 이 테스트베드는 "pkg-01 만 인터넷, dms 노드는 ssh 만" 모델이라 포탈 빌드가
구조적으로 불가했고(§2.3), 슬라이스 18~20 의 이미지는 전부 pkg-01 에서 podman 으로
만들었다. 이 슬라이스는 그 우회를 없애는 것이 목표다.

### ✅ 슬라이스 20 «Volcano 대기 이력» — **완료**(2026-08-11, d32 배포·실증 통과)

설계 `specs/2026-08-10-dms-sched-wait-slice20-design.md`, 플랜
`plans/2026-08-10-dms-sched-wait-slice20.md`. 백엔드 1090 / 프론트 225 / tsc 0.

**원안(컨트롤러가 PodGroup 샘플링)을 기각**하고 스테퍼가 이미 매 틱 하는 vcjob
phase 관측을 썼다 — 추가 k8s 호출 0, **RBAC 변경 0**, 계약 테스트 개정 0. 측정
앵커는 전이 행이 아니라 `data_jobs.exec_submitted_at` 컬럼으로 확정했다: 전이 행
방식도 지금은 동작하지만 그 유일성이 세 모듈 교차 불변식에 얹혀 있어, 어느 쪽이
깨져도 sync/rm 값이 **조용히** 틀어진다(설계 §2.1 이 PodGroup 이름 유도를 기각한
것과 같은 실패 모드).

실증 결과(테스트베드, d32):
1. 배포 직후 `sched_wait_counted=0`, `sched_wait_excluded=55` — 백필이 없으므로
   과거 잡 55건이 전부 "기록 없음"으로 정직하게 표면화됐다(대조군 `submit_wait` 은
   백필이 있어 55건 전부 counted).
2. **실 scan 잡에서 `sched_wait_seconds=5`, 같은 잡의 `submit_wait_seconds=0`** —
   두 지표가 **서로 다른 것을 재고 있음**이 라이브에서 증명됐다. 제출 대기만 봤다면
   운영자는 "대기가 전혀 없었다"고 읽었을 잡이다. 이 슬라이스의 존재 이유다.
3. 집계 반영: `counted=1 → 2`, 히스토그램 `<10s` 버킷에 계상.
4. **Running 미도달 잡**(preflight 거부)은 `exec_submitted_at`·`sched_wait_seconds`
   둘 다 NULL — 앵커가 execution 제출 경로에서만 찍힌다.
5. 포탈: 「제출 대기 분포」와 「스케줄 대기(Volcano) 분포」가 나란히, 각각 집계/제외
   건수와 함께. 스케줄 대기 캡션이 근사 오차(스테퍼 틱 5초)를 그대로 적는다.

**라이브에서 새로 알게 된 것 — 해상도 바닥**: 관측된 두 잡이 **정확히 둘 다 5초**
였다. 스테퍼 틱이 5초라 첫 RUNNING 관측이 사실상 틱 해상도에 걸린다 — 슬라이스 17
의 제출 대기(52건 중 47건이 0초)와 **정반대 분포**다. 즉 이 값의 실질 해상도는
5초이고, 5초 미만의 실제 큐 대기는 구분되지 않는다. 0 초 기록은 vcjob 이 제출 직후
첫 폴링에서 이미 Running 일 때만 나오므로 실제로는 드물다(가드는 그래도 4계층 전부
있고 뮤테이션으로 이빨을 확인했다 — 값이 드물다는 것과 없어도 된다는 것은 다르다).
더 정밀한 값이 필요해지면 스테퍼 틱을 줄이는 것이 아니라 PodGroup
`status.conditions` 를 읽어야 하는데, 그건 슬라이스 17 §7 이 금지한 항목이다.

### 슬라이스 20 «Volcano 대기 이력» (슬라이스 17 파생) — 착수 당시 원 항목(기록 보존용)
- 끝난 잡의 스케줄링 대기가 사후에 없다 — PodGroup 이 잡 종료와 함께 삭제되기 때문.
- 백필 원천이 존재하지 않으므로 **과거 잡은 전부 NULL 이 맞다** — 지어내지 않고
  `excluded` 건수로 표면화한다.

### 슬라이스 22 후보 «SSH 의존 점검·완화» — **실증으로 대부분 해소됨(2026-08-11)**

> **결론 먼저**: Cilium 기본 구성(`routing-mode = tunnel`, `tunnel-protocol = vxlan`,
> 라이브 cilium-config 실측)에서는 **노드 간 22 번 차단이 MPI 를 깨지 않는다.**
> 테스트베드에서 직접 재현했다: w1·w2 에 `FORWARD -p tcp --dport 22 -j REJECT` 를 건
> 상태로 w2 파드 → w1 파드 22 번이 **CONNECTED**, 같은 규칙 아래 대조군(파드→외부 22)은
> **BLOCKED**. 즉 규칙이 무효했던 게 아니라 **VXLAN 캡슐화가 안쪽 22 를 가린 것**이다.
> → 아래 할 일 2·3(포트 이동·런처 대체)은 **프로덕션이 native routing 일 때만** 필요하다.
> 프로덕션에서 확인할 한 줄:
> `kubectl -n kube-system get cm cilium-config -o jsonpath='{.data.routing-mode}'`
> `tunnel` 이면 끝. `native` 면 그때 2 부터 착수한다.
>
> **남는 것은 설치 시점 SSH 하나뿐이다**(할 일 4) — 사용자 판단으로 **나중에 다룬다**.



**계기**: 사용자 프로덕션 클러스터는 노드 간 네트워크는 되지만 **SSH 가 제한**된다.

**조사 결과(2026-08-11, 코드 전수)**:
- **DMS 런타임에 노드↔노드 SSH 는 없다.** `paramiko` 0건, 노드 호스트명 접속 0건.
  legacy DMS 는 노드 root SSH 를 썼지만(`testbed/docs/ARCHITECTURE.md` §15 의
  `ssh-host-exec`) **clean-slate 구현은 그 의존이 없다.**
- **SSH 는 정확히 한 곳, MPI rank 기동에 파드↔파드로만 쓰인다.**
  vcjob 이 `plugins: {"ssh": [], "svc": []}` 선언(`execution_manifests.py:359,399`)
  → Volcano 가 파드에 키쌍 물질화 + task 별 hostfile 제공. **워커 파드가 컨테이너 안에서
  `sshd -D`** 를 띄우고(`deploy/docker/Dockerfile.mpifileutils:121`), 런처가
  `OMPI_MCA_plm_rsh_agent="ssh -o StrictHostKeyChecking=no …"`
  (`dms_job_runner/commands.py:20-22`)로 **워커 파드 호스트명**에 접속한다
  (`runner.py:165` — `/etc/volcano/<task>.host`). 대상은 전부 파드이지 노드가 아니다.
- **그래도 프로덕션에서 깨질 수 있다**: 파드↔파드 SSH 도 물리적으로는 노드 사이를
  지난다. **CNI 데이터패스에 달렸다** — 오버레이/캡슐화(VXLAN·Geneve·IPIP)면 안쪽 22 가
  터널에 감싸여 무관하지만, **네이티브 라우팅이면 노드 간 22 차단이 MPI 를 깬다.**

**할 일**:
1. **프로덕션 CNI 캡슐화 여부 확인**(사용자 환경 정보 필요) — 이게 갈림길이다.
2. 막힌다면 **파드 내 sshd 포트를 22 밖으로 이동**: `Dockerfile.mpifileutils` 의
   sshd_config `Port`, `commands.py` 의 `plm_rsh_agent` 에 `-p <port>` — 포트 기반
   제한이면 이걸로 끝난다. 가장 싼 해법.
3. 그래도 안 되면 SSH 런처 자체를 대체(PMIx/PRRTE 등) — 범위가 크고 mpifileutils
   빌드까지 얽히므로 2 가 실패한 뒤에만 검토한다.
4. **설치 시점 SSH 도 정리 대상**: `deploy/docker/registry-setup.sh` 가 노드에 SSH 해
   `/etc/containers/registries.conf.d/` 를 쓴다. 런타임은 아니지만 SSH 제한 환경에서는
   설치가 막히므로 Ansible/DaemonSet/운영자 수기 중 하나로 대체 경로를 문서화한다.

### 슬라이스 21 잔여 (다음 작업 리스트로)

1. ✅ **미실행 실증 2건 — 완료(2026-08-11)**. 둘 다 **45초** 만에 각자의 사유 코드로
   실패했고 로그에 실측값이 남았다: `build_node_disk_low`
   (`avail_bytes=17918570496 need_bytes=18957493248`, 노드에 3.5GB 파일을 만들어 공식
   아래로 내림), `build_registry_unreachable`(`unreachable_registry=pkg-01:5000`,
   `iptables -I FORWARD -p tcp --dport 5000 -j REJECT`). **세 사유 코드(egress·disk·
   registry)가 각각 구분되어** 나오는 것을 확인했다. 규칙 제거 후 대조 빌드가
   `pushed pkg-01:5000/dms:b2d3749d6` 로 성공해 원상 복구도 확인했다.
   재현 시 주의(실증에서 헛짚고 배운 것): **파드 egress 는 `FORWARD` 로 막아야 한다.**
   `OUTPUT` 은 노드 자신이 만든 트래픽만 걸리므로 파드는 그대로 나간다.
   덤으로 `build_node_report_stale` 도 의도치 않게 실증됐다 — API 가 90분간 불능이던
   동안 에이전트 리포트가 수집되지 못해 전 노드가 stale 이 됐고 제출이 422 로 거절됐다
   (§1 슬라이스 22 후보 참고).
2. **`build_failed` 세분화** — OOMKilled(memory limit 1Gi)와 sizeLimit 축출이 파드
   phase Failed 로 접혀 전부 `build_failed` 가 된다(설계 §4 가 한계로 명시). 로그가
   급단절된 build_failed 를 만나면 운영자가 OOM/축출을 의심해야 하는 상태 — 파드
   `status.containerStatuses[].state.terminated.reason` 을 읽어 구분하면 된다.
3. **리소스 봉투의 설정화** — 지금은 상수다(`build_manifests.py`). 실증에서 emptyDir
   피크 1.2G·memory 1Gi 통과가 확인됐으므로 당장 급하지 않지만, 노드 사양이 다른
   환경에서는 env 튜너블이 필요해진다.
4. **빌더 이미지 미러 갱신 절차의 자동화** — 지금은 `20-config.yaml` 주석의 수기 3줄
   (pkg-01 에서 pull/tag/push)이다. 미러가 낡으면 buildah 버전이 고정된다.
5. **pkg-01 podman 우회 삭제** — 포탈 빌드가 성공하므로 `deploy/README.md` §1 의 수기
   빌드 경로를 "비상용"으로 격하하고 §8 의 "구조적 불가" 경고를 걷어낸다. (슬라이스 21
   이 §8 경고를 아직 안 걷었다 — 실증 통과 뒤 정리하기로 했던 항목이다.)
6. **빌드 동시 2개 허용** — 지금은 `api-replicas=1` 전제의 단일 활성 빌드 가드다.

---

### ✅ 슬라이스 22 «DB 커넥션 재연결» — **구현 완료·부분 실증**(2026-08-11, d34)

설계 `specs/2026-08-11-dms-db-reconnect-slice22-design.md`, 플랜
`plans/2026-08-11-dms-db-reconnect-slice22.md`. 백엔드 1164 / 프론트 228 / tsc 0.

**통과한 실증(핵심)**: pkg-01 에서 `pg_terminate_backend` 로 dmsdb 커넥션 **3개를 전부
강제 종료**했는데 — 즉 사건과 같은 상황을 만들었는데 — **첫 요청이 200** 이었고
`reconnects: 1`, `last_reconnect_at` 이 찍혔다. **API·컨트롤러 둘 다 RESTARTS=0**
(사건 당시 컨트롤러는 크래시로 재시작했다). events 에 `db_reconnected` 2건이
남았다(api 13:43:32 / controller 13:43:31) — 양쪽 배선도 확인됐다.

**🔴 실증이 이 슬라이스 자체의 결함을 찾았다 — 자기 종료가 발화하지 않는다.**
API 파드 노드에서 5432 를 차단해 "재연결조차 실패하는" 상황을 만들었더니, 파드
이벤트가 `Readiness probe failed: context deadline exceeded (x35 over 11m)` 였다 —
**`/readyz` 가 503 을 낸 게 아니라 응답 자체를 못 했다.** 원인 사슬:
1. `Database` 는 단일 커넥션 + RLock 이라 모든 쿼리가 직렬화된다.
2. 재연결의 `connect()` 에 **연결 타임아웃이 없다**(psycopg 가 내부적으로 재시도한다 —
   로그의 `raise last_ex.with_traceback(None)` 가 그 흔적).
3. 그래서 readyz 핸들러가 락을 오래 쥔 채 매달리고, 프로브가 타임아웃한다.
4. **연속 실패 카운터는 `except` 분기에서만 증가**하는데 거기 도달하지 못하므로
   카운터가 안 늘고 **자기 종료가 영원히 발화하지 않는다.**

즉 재연결(§2.2)은 실증됐지만 **"재연결까지 실패"를 다루려던 §2.4 가 정확히 그
상황에서 무력하다.** 설계가 스스로 적은 "RLock 안에서 대기하면 API 전체가 멈춘다"가
재연결 경로에서 실현된 것이다.

**✅ 후속 조치 완료(2026-08-11)**: `db.py` 에 `DB_CONNECT_TIMEOUT_SECONDS = 5` 를
두고 `_open()` 의 psycopg 분기가 `connect_timeout` kwarg 로 넘긴다. 5 를 고른 이유는
**프로브 주기(10s)보다 짧아야 매 프로브가 반드시 503 으로 끝나기** 때문이다 — 이
값을 10 이상으로 올리면 위 사슬이 그대로 되살아난다(코드 주석에 박아 뒀다).
URL 이 이미 `connect_timeout=` 을 지정했으면 우리 기본값을 얹지 않는다(libpq 는
kwargs 를 URL 파라미터보다 우선하므로, 안 걸러내면 운영자 명시값이 조용히 무시된다).
테스트 2건 신설(`tests/test_db_reconnect.py`): 기본값 전달 / URL 명시 시 미덮어씀.
뮤테이션으로 이빨 확인(가드를 `if True:` 로 바꾸면 후자가 빨개진다).

**남은 것**: **라이브 발화 재실증** — 5432 를 다시 차단해 `/readyz` 가 (타임아웃이
아니라) 503 을 내는지, 카운터가 30 에 닿아 자기 종료가 실제로 발화하는지 확인.
단위 테스트는 카운터·리셋·비활성을 이미 고정했으므로 남은 건 라이브 확인뿐이다.

아래는 착수 당시의 원 항목이다(기록 보존용).

### 🔴 슬라이스 22 후보 «DB 커넥션 재연결» — **최우선(프로덕션 영향)**

**2026-08-11 라이브에서 실제로 발생했다.** API 파드가 90분간 `0/1 Running` 으로
방치돼 있었다. 포탈·API 전면 불능이었고 **아무도 몰랐다**.

**원인**: `src/dms/db.py` 의 `Database` 는 **단일 커넥션**(`self._conn`)을 들고
**재연결 로직이 전혀 없다** — `OperationalError`/`InterfaceError` 처리도, `closed`
검사도, 재시도도 0건이다(`db.py:32,57-80` 전수 확인). 커넥션이 한 번 끊기면 이후
모든 쿼리가 영구히 실패한다.

**왜 자동 복구가 안 되는가(이게 진짜 문제다)**:
- `/readyz` 는 정직하게 503 을 낸다(`api/app.py:51-60` — DB 에 SELECT 1). 좋은 설계다.
- 그런데 `/healthz`(liveness)는 DB 를 안 보고 **200 을 낸다** → **kubelet 이 파드를
  재시작하지 않는다.**
- readiness 503 → Service 에서 빠짐 → **API 가 죽지도 살지도 않은 채 무한정 방치**된다.
- 컨트롤러는 같은 사건에서 크래시해 재시작으로 살아났다(재시작 1회 기록) — 즉 **API 만
  이 함정에 빠진다.** 죽는 편이 나았던 셈이다.

**실측 확인**: 파드에서 DB 로 TCP 는 정상(`10.10.10.30:5432` connect OK)인데
`SELECT 1` 만 실패 — 네트워크가 아니라 **커넥션 객체가 죽은 것**이다. 파드를 지우니
즉시 복구됐다.

**할 일**:
1. `Database` 에 **재연결**을 넣는다 — 쿼리 실패 시 커넥션 상태를 보고 1회 재연결 후
   재시도. 단일 커넥션 + RLock 구조라 재연결 지점이 한 곳이라는 게 그나마 다행이다.
   트랜잭션 중간 실패는 재시도하면 안 된다(부분 적용) — 그 경계를 설계에서 정할 것.
2. **liveness 를 DB 에 묶을지 결정**한다. 묶으면 DB 가 잠깐 흔들릴 때 전 파드가 재시작
   루프에 빠질 수 있고, 안 묶으면 이번처럼 영구 방치된다. 절충안: liveness 는 그대로
   두되 **연속 N 회 readiness 실패가 지속되면 자기 종료**(고전적 패턴).
3. 이번 사건이 **왜 커넥션을 끊었는지**는 미확인이다 — 조사 중 iptables 실험을 한
   시각과 겹치지만 5432 를 막은 적은 없다. 원인 불명이라는 사실 자체를 적어 둔다.
   재연결이 있으면 원인과 무관하게 복구된다는 것이 이 항목의 요지다.

---

### ✅ 슬라이스 30 «테스트 부채 마감» — **완료**(2026-08-13, d41) — 위생 슬라이스 연쇄 종결

플랜 `plans/2026-08-12-dms-test-debt-slice30.md`. 백엔드 **1280 passed**(기준선 1266
+14) / 프론트 266 무변경 / e2e 무영향. **§2.5 의 행동 가능한 테스트 부채를 전량 소진**했다.

**테스트 그물 4건**(앱 코드 무변경): ① **전수 열거 그물** — 실 sqlite_master ==
ALL_TABLES ∪ 3(batches·batch_items·schema_migrations) 양방향 + 인덱스 16 등식. 슬라이스
27 이 발견한 ALL_TABLES 사각지대를 닫아, 이제 테이블·인덱스 추가·삭제가 반드시 걸린다.
② **이중 경로 일반 그물** — 현재 컬럼 == v1 ∪ ensure 등식으로 "CREATE 에만 넣고 ensure
를 잊는" 슬라이스 14 실 500 계열을 미래형으로 잡는다. ③ **KubernetesClient lazy-init**
이중검사 결정적 테스트(실 k8s 경로는 pragma 유지). ④ **슬라이스 15 잔여** — 파서 None
입력 그물·summary 픽스처 현행화.

**코드 위생 2건**: ⑤ `information_schema` 쿼리 2곳에 `current_schema()` 한정(타 스키마
동명 테이블 오판 봉쇄). ⑥ **planner 비원자 쌍 2곳 원자화** — 슬라이스 27 의 `_apply_state`
후속. `set_state_with_result`(전이+results 한 트랜잭션)로 `_reject`·conflict 를 교체해
`record_result` 단독 호출을 src 에서 0 으로 만들었다. 크래시 시 "종단인데 results 없음
→ 영구 결손"(finalize 계열)이 구조적으로 불가능해진다. **라이브 파드에서 코드 반영
확인**(set_state_with_result 존재), /readyz 200.

**구현 중 에이전트가 잡은 플랜 결함 2건**: T2 패리티 테스트가 정규식 0매치면 공허
통과하는 구멍(`len(pairs)==23` 자기검증 추가), T3 fast path 단언이 안쪽 재검사로 초록
유지되던 무이빨(`__enter__` 가 던지는 락으로 "락 없는 조기 반환"을 실제 단언).

**실측으로 뺀 것**: KubernetesClient 전체 커버(대역을 테스트하는 꼴), 실 PG ALTER 하니스
(위생 슬라이스 과잉) — 의도적 잔존. 완전 무효 판정은 0건(6후보 전부 부분 유효).

---

**🏁 위생 슬라이스 연쇄(27~30) 종결.** 남은 §2 백로그는 **결함이 아니라 기능 백로그·
운영 결정·의도적 제약**뿐이다: CI 기술적 강제 부재(수기 게이트), 실 k8s API 경로(실증
대상), LDAP 익명 바인드(자격증명 대기), 미구현 기능면(아티팩트 보존·배치 CSV 등),
클러스터 내 registry·Prometheus(의도적 제외), by_storage 해석·KPI 의미(침묵의 해석
기록), 프로세스 기록. 슬라이스로 묶을 결함은 더 없다.

### ✅ 슬라이스 29 «포탈 위생» — **완료·실증 통과**(2026-08-12, d40)

플랜 `plans/2026-08-12-dms-portal-hygiene-slice29.md`. 프론트 **266 passed**(기준선
257 +9) / tsc 0 / e2e 9. 앱 코드는 3파일(AppShell·useDenylist·api.ts)만, 나머지는
테스트다(백엔드·스키마 무접촉). **§2.2 의 남은 유일 포탈 🔴(로그아웃 URL)을 닫아
포탈 🔴 이 전부 사라졌다.**

- **로그아웃 URL** — qc.clear() 유지 + AppShell 명시 nav("/login"). nav 를 훅이 아닌
  AppShell 에 둔 이유는 useAuth.test 가 Router 없이 훅을 렌더하기 때문. 무한 루프
  (슬라이스 26 계열)는 /login 이 쿼리 관찰자 0 이라 성립 불가 — router.test 가 "me
  호출 횟수 불변"으로 못박고, e2e E1 이 세션 파기만 단언하던 것을 `/login` URL 도달
  까지 확장했다.
- **poll_failed 문구 일반화** — "빌드 상태를…" → "상태를 확인하지 못했습니다"(빌드·잡
  로그 공유 코드). reasonCodes.json 무접촉. **라이브 dist 번들에서 옛 문구 0건·새 문구
  존재 실증**.
- **useDenylist URL 인코딩** — encodeURIComponent 로 `#`(fragment 절단)·`?`(쿼리 흡수)
  wrong-target 봉쇄. subject 의 `/` 는 ASGI %2F 디코드라 여전히 백엔드 404(근본 해결은
  경로 재설계, 범위 밖).
- **테스트 부채 4건** — jobState 잔여 상태·BatchDetail waitFor·Sparkline NaN/Infinity·
  by_state 비배열. 앱 코드 무변경.

**구현 중 에이전트가 잡은 플랜 결함**: by_state 테스트의 `findByText("잡 통계")` 즉시
단언이 로딩 첫 렌더에도 존재해 데이터 착지 전 초록으로 끝나는 무이빨 단언이었다 —
waitFor 로 관찰 창을 데이터 뒤로 밀어 이빨을 만들었다. **실측으로 2건은 뺐다**:
PolicyDialog tool 필드는 label 감싸기로 이미 접근 가능(결함 아님), Sparkline NaN 은
슬라이스 26 이 이미 필터(테스트만 추가).

**배포**: dms d40 — 프론트만 바뀌었지만 Dockerfile.dms 가 dist 를 이미지에 COPY 하므로
재빌드 필요(제어면이 포탈 dist 를 서빙). migrate 재실행 불요.

---

### ✅ 슬라이스 28 «운영·보안» — **완료·실증 통과**(2026-08-12, d39)

플랜 `plans/2026-08-12-dms-ops-security-slice28.md`. 백엔드 **1266 passed**(기준선
1259 +7) / 프론트 **257**(255 +2) / tsc 0 / e2e 9. §2.3 의 세 항목을 다뤘다.

**항목 1 — 레지스트리 fail-open 비침묵화(tradeoff 유지).** fail-closed 로 뒤집는 건
설계 §7 이 거부한 것(레지스트리 브리프 다운에도 롤아웃이 막힘 > ImagePullBackOff)이라,
"조용한 fail-open"을 "표시되는 fail-open"으로만 바꿨다: `tag_verified` 응답 플래그 +
`release_tag_unverified` 이벤트(create_batch 성공 뒤에만 — 422/409 거절엔 유령 이벤트
없음) + 포탈 경고 배너. 검증 강제는 1비트도 안 바뀐 거동 동치 재구성이다.

**항목 3 — LDAP `DMS_LDAP_REQUIRE_AUTH_BIND` fail-closed(자격증명 없이 가능한 강화).**
플래그를 켰는데 bind DN/PW 가 결측·자리표시자(CHANGE_ME 등)면 config 경계에서
SettingsError 로 기동 거부. resolver 가 아닌 기동 시점 발화라 운영자가 배포 순간에
"인증 바인드 의도했는데 익명으로 조용히 도는" 상태를 안다. **실 파드 env 에서 발화
실증**했다(플래그만 켠 1회성 프로세스 → BIND_DN·BIND_PW 지목한 SettingsError).

**낡은 전제 정정(항목 2).** DaemonSet 600s 는 총 수렴 상한이 아니라 노드-단위 정체
상한이다(진행 틱마다 applied_at 재장전) — §2.3 참조. 순수 실증 항목이라 코드 0.

**자격증명 블록(정직한 보고).** 실제 LDAP 인증 바인드 전환만 자격증명이 막는다:
OpenLDAP 바인드 계정 발급 + dms-secrets 주입 + 플래그 "true" 전환(순서 엄수).
코드·플래그·라이브 fail-closed 는 이 세션이 끝냈고, 전환은 자격증명 대기(§2.3).

**배포**: dms 만 d39(러너·에이전트·스키마 무접촉), migrate 재실행 불요.

---

### ✅ 슬라이스 27 «DB 정합성» — **완료·실증 통과**(2026-08-12, d38)

플랜 `plans/2026-08-12-dms-db-integrity-slice27.md`(설계문서 없음 — 백로그가 「왜」).
백엔드 **1259 passed**(기준선 1254 -5 정리 +5 신규 +... 순증) / 프론트 무변경 / e2e 9.
남은 백로그(§2)에서 두 항목을 닫았다.

**항목 A — 死物 `runs` 제거(이 저장소 최초의 파괴적 마이그레이션).** CREATE·`ALL_TABLES`
삭제 + CREATE 실행 루프 **뒤에** `DROP TABLE IF EXISTS runs`(멱등 — 신규 DB no-op,
기존 DB 빈 테이블 삭제). `len==20` 단언 2곳 + 모듈 docstring + `ALL_TABLES` 를 전부
19 로 갱신. **실증**: 삭제 전 실 DB 의 runs 가 0행임을 확인(데이터 손실 없음) → migrate
재실행 → `information_schema` 에서 runs 부재 확인(기존 DB 경로가 실제로 먹었다), 나머지
테이블 무영향(22 = 19 + batches·batch_items·schema_migrations). 배포 후 `/readyz` 200.

**항목 B — `finalize_from_job` 원자화(슬라이스 24 실증이 관측한 실 결함).** 전이는
커밋됐는데 `record_result` 가 터지면 요청은 종단인데 results 행이 없고, 종단 요청은
고아 스윕 시야 밖이라 결손이 영구였다. **함정**: 단순히 `with transaction()` 으로
감싸는 건 불가능하다 — `set_state` 가 이미 트랜잭션을 열어 중첩이 되면 sqlite 는 즉사,
PG autocommit 은 안쪽 COMMIT 이 바깥을 조기 커밋해 `record_result` 가 트랜잭션 밖에서
도는 **조용한 비원자**(고치는 척만 하는 최악)가 된다. 전이 몸통을 무트랜잭션
`_apply_state` 로 추출해 `set_state`(단독)와 `finalize`(전이+results 합동)가 각자 경계를
소유하게 했다. 멱등 가드는 읽기 후 조기 반환이라 트랜잭션 밖(회귀 그물로 계약 고정).
원자화로 "results 는 있는데 요청은 비종단"이 구조적으로 불가능해져 UniqueViolation
재시도 창도 함께 닫혔다.

**남긴 것**: planner 에 동종 비원자 쌍 2곳(`_reject`·conflict) — `_apply_state` 로 후속이
각 2줄(§2.4). `ALL_TABLES` 가 batches/batch_items/schema_migrations 를 빠뜨리는 사각지대
(§2.4→슬라이스 30). finalize 원자화는 크래시 인위 유발이 어려워 단위 테스트로 계약을
고정했다(슬라이스 24 가 이미 그 결함을 실증한 바 있다).

---

### ✅ 슬라이스 26 «포탈 기능 잔여» — **완료·실증 통과**(2026-08-12, d37)

설계 `specs/2026-08-11-dms-portal-features-slice26-design.md`, 플랜
`plans/2026-08-11-dms-portal-features-slice26.md`.
백엔드 **1254 passed**(기준선 1233 +21) / 프론트 **255**(232 +23) / tsc 0 / **e2e 9**.

**넣은 것 4묶음**: ① 아티팩트 다운로드(전체 파일 획득 경로 신설) ② FAST-FOLLOW 6건
③ 고급 sync 옵션 폼(open_noatime·batch_files·bufsize·chmod·chown) ④ Sparkline 1점.
자른 것(삭제·보존 UI, 배치 CSV 개편, rm 배치)은 설계 §7 그대로 — 실증이 두 방향으로
갈라지지 않게.

**다운로드 보안 실증(실 클러스터 d37, §6-1·§6-2)** — 요청자가 phase 디렉터리 소유자라는
위협 모델을 실제로 재현했다:

| 검증 | 결과 |
|---|---|
| 정규 리포트 다운로드 | sha256 원본과 **정확히 일치**(12739B), 헤더 3종(octet-stream·attachment·nosniff) 고정, Content-Length 일치 |
| 뷰 공존 | 무 `/download` GET 은 여전히 JSON 꼬리 — 256KB 뷰 경로 불변 |
| 심링크(`→/etc/passwd`) | **404 `artifact_not_found`** — 탈출 봉쇄 |
| FIFO | **404 즉답 0.00초** — `O_NONBLOCK` 이 열기에서 안 막힌다 |
| 10G sparse | **413 `artifact_too_large`** — 헤더 전 판정, 절단 아닌 명시 거부 |
| 목록 | 심링크·FIFO **안 뜸**, sparse 만 정규파일로 노출 |

**불변식이 실증한 것**: 404 가 4경우(심링크·FIFO·미존재)에서 **body 까지 동일** — 존재
오라클 없음. 413 은 봉쇄·소유권 통과 뒤에만 나와 자기 잡 디렉터리 안에서만 관측된다.
검사한 fd 그대로 스트림하므로 경로 재해석 TOCTOU 창이 없다.

**FAST-FOLLOW 6건 + 슬라이스 23 이 찾은 flex td 결함**을 이 슬라이스가 종결했다:
- **StoragesList flex td 수리** — 9fbef86 형태(td 안 div 로 flex 이동). 슬라이스 23 e2e 의
  `knownNonTableCells: 1` 인자를 **같은 커밋에서 제거**했다(안 지우면 "수리됐으니 이 줄을
  지우라"고 e2e 가 빨개진다 — 정확 개수 단언의 상환 구조가 실제로 작동했다).
- 스토리지 배지 색(Ready=초록/Degraded=황색), api.ts 401 분기 통합(403 이 로그인으로
  안 튕긴다), Login `instanceof ApiError`(영어 원문 노출 제거), 잡 취소 오류 카드 한정,
  ConfirmDialog 닫힘 reset, Home `me.isError` 오류+재시도, 무효화 접두 중복 제거,
  Sparkline 1점 circle.

**구현 중 에이전트가 잡은 플랜 결함 2건**:
- **Home `me.isError` 가 401 을 삼키면 무한 요청 루프**가 된다. 플랜 스니펫 `if (me.isError)`
  는 세션 없음(401)까지 "서버 오류" 화면으로 뭉개는데, `/` 에서 관찰자가 언마운트되지
  않아 `dms:unauthorized`→me 무효화→재조회 401 이 끝없이 돈다(AuthContext 주석이 명시한
  루프 조건). 401 은 기존 /login 경로로 빠지도록 가드를 추가했다.
- **무효화 dedup 의 기존 테스트가 뮤테이션에 하나도 안 빨개졌다** — confirm/cancel 후 목록
  갱신을 단언하는 테스트가 실제로 없었다(플랜은 "기존 그물"로 간주했다). 취소 후 갱신
  테스트를 추가하고 폴링(2s)과 무효화를 시간축으로 구분했다.

**정직한 한계**: 로그아웃 후 URL 이 30초간 안 바뀌는 결함(useLogout 의 `qc.clear()`)은
**범위 밖 유지**했다 — 쿼리 캐시 수명주기의 별도 결정이 필요하고, 세션 파기 자체는
정상이라 보안 결함이 아니며, 지금 안 고쳐도 e2e 가 빨개지지 않는다. §2.2 에 잔존 명시.

**배포**: `dms` 만 d37(프론트+API+설정 키 1개, 러너·에이전트·스키마 무접촉 — `git diff`
확인). 스키마 무변경이라 **migrate 재실행 불요**.

**슬라이스 1~26 완료 후, 남은 §2 백로그를 위생·결함 슬라이스로 이어 처리 중이다**
(사용자 결정: 신규 기능 보류, 결함·위생 먼저 — 슬라이스 27~30). 슬라이스 27(DB
정합성)이 그 첫째다.

---

### ✅ 슬라이스 25 «실행 단계 진단» — **완료·실증 통과**(2026-08-12, d36)

설계 `specs/2026-08-11-dms-exec-diagnostics-slice25-design.md`, 플랜
`plans/2026-08-11-dms-exec-diagnostics-slice25.md`.
백엔드 **1233 passed**(기준선 1189 +44) / 프론트 **232**(228 +4) / tsc 0 / **e2e 9**.
**슬라이스 5 가 "범위 밖"으로 남긴 지 10슬라이스째, 실행 단계 진단이 아티팩트 전용에서
벗어났다.**

**한 일**: ① `read_log` 의 vcjob 거절을 풀었다(`volcano.sh/job-name` 셀렉터, launcher
항상 + 나머지는 Failed 만, launcher 가 앞). ② 실패 종단 4경로가 **종단 전이 직전에**
파드 로그를 `data_jobs.diag_logs` 에 박제한다(write-once). ③ `/logs` 는 라이브 우선·
박제 폴백이고 어느 쪽인지 `source: live|archived` 로 **정직하게 밝힌다**. ④ 실패 잡도
summary·artifact_uri 를 표면화한다.

**실증(실 클러스터 d36) — 핵심은 "파드를 지워도 살아남는가"다:**

| # | 검증 | 결과 |
|---|---|---|
| 1 | 스키마가 **기존 DB** 에 먹었나(ALTER 경로) | `information_schema` 에 `diag_logs / text / nullable` — 빈 DB 생성 경로와 다른 코드가 실제로 동작 |
| 2 | preflight 실패 박제 | `Rejected/preflight_failed` + `diag_logs` 에 `DMS_PREFLIGHT_REASON=target_not_readable` |
| 3 | **파드 삭제 전** `/logs` | `source: live` |
| 4 | **파드 삭제 후** `/logs` | **`source: archived`, 로그 내용 동일** ← 이전이라면 증거가 영영 사라지던 지점 |
| 5 | write-once(실 PG) | 재박제 시도가 첫 사본을 못 덮음, 공격 문자열 미침투 |
| 6 | 다행 조회 팽창 방지 | `list_jobs` 에 diag_logs 없음 / `get_job` 에만 있음, 차집합 정확히 `{diag_logs}` |

**배포**: `dms` 이미지만 d36(러너·에이전트 무접촉이라 d35 유지 — `git diff` 로 확인).
**스키마 변경이라 migrate Job 재실행이 필수**였고 순서는 빌드 → migrate → 40/41 apply.
빌드 커밋(`DMS_COMMIT_SHA`)이 범프 커밋과 일치하는지도 확인했다.

**구현 중 에이전트가 잡은 플랜 결함 3건** — 셋 다 "검사하는 척"을 막는 쪽이다:
- **꼬리 자르기가 상한을 넘겼다.** 플랜의 `raw[-16KB:].decode(errors="replace")` 는
  경계에서 잘린 1~3바이트 조각을 U+FFFD(**3바이트**)로 부풀려 **16386 > 16384** 를
  만든다(실측). 한국어 실패 사유가 흔한 이 시스템에서 "파드당 16KB·총 64KB" 계약이
  거짓이 되고, 덤으로 원본에 없던 깨진 글자를 진단 로그에 심는다. 선두 연속 바이트를
  **버리고** 물러나도록 고쳤다(재확인: 16383 ≤ 16384, U+FFFD 0건, 꼬리 보존).
- **플랜이 지정한 뮤테이션이 아무것도 못 잡았다**(`/logs` 폴백의 `all`→`any`). 그
  테스트의 라이브 항목이 1개뿐이라 둘이 구분되지 않았다. 실전 vcjob 은 **로그 있는
  launcher + 이미 사라진 워커**가 섞이므로, `any` 였다면 파드 하나가 null 이라는
  이유로 살아 있는 launcher 로그가 통째로 박제 사본에 가려진다 — 섞인 목록 테스트를
  새로 만들어 막았다.
- `_archived_entries` 의 **모양 검사 부재**: 문법은 맞고 모양이 틀린 diag JSON 이 오면
  `/logs` 가 500 이 되어 **라이브 열람까지 같이 죽는다**. 폴백 실패가 본 기능을
  무너뜨리면 안 되므로 "깨짐"의 정의에 모양 불일치를 포함시켰다.

**판단 1건(설계에 없던 것)**: 슬라이스 24 가 추가한 종단 경로 2건
(`unknown_tool`·`storage_missing_at_step`)은 **박제 비대상**이다. Pending 종단은 파드가
생성된 적이 없고, 진행 중 종단이라도 `_fail_closed` 가 finalize 전에 refs 를 terminate
하며, 무엇보다 그 경로의 증거는 파드 로그가 아니라 **DB 행 자체**(변조된 tool·사라진
storage)다 — 파드 로그는 정상 실행 중이던 잡의 것이라 실패 원인을 담지 않는다.
`test_fail_closed_paths_do_not_archive` 가 이 판정을 계약으로 고정한다.

**정직한 한계**: 러너가 아티팩트를 쓰기 전에 크래시하는 경로의 **실 클러스터** 실증은
결정적 유도 수단이 없어 기회 실증으로 남겼다(단위 테스트가 계약을 고정한다). 그리고
`poll_failed` 의 화면 문구는 아직 "빌드 상태를 확인하지 못했습니다"라 로그 조회 409 에도
그대로 보인다 — 설계의 "사유 코드 신설 0" 방침을 지킨 결과이고, 문구 일반화는 §2.2 에 남긴다.

---

### ✅ 슬라이스 23 «포탈 e2e 테스트» — **완료·e2e 9건 통과**(2026-08-12, 클러스터 무관)

설계 `specs/2026-08-11-dms-portal-e2e-slice23-design.md`, 플랜
`plans/2026-08-11-dms-portal-e2e-slice23.md`. **15슬라이스째 e2e 0건의 종결.**
백엔드 1189 / 프론트 228·49 / tsc 0 / **e2e 9 passed (24.2s)**.

**앱 코드 변경 0 이 계약이었고 지켰다** — `git diff 70561a8..HEAD -- src frontend/src
deploy/k8s` 가 **빈 출력**이다. data-testid 도 달지 않았다. e2e 가 앱을 바꾸기 시작하면
"실제로 배포되는 것을 검사한다"는 전제가 무너지기 때문이다. 유일한 예외는
`vite.config.ts` 의 vitest include 잠금 4줄(e2e 스펙이 vitest 에 빨려드는 것을 막는다).
새 의존성은 승인된 `@playwright/test` 1건뿐이고 **브라우저 다운로드도 0**(시스템 크롬
147, `channel:"chrome"`).

**이빨 검증 — 이 슬라이스의 존재 증명.** 두 결함을 각각 재주입해 두 계층을 비교했다:

| 재주입한 결함 | 단위 228건 | e2e |
|---|---|---|
| 사이드바 밀림(6bc2ecb 이전: `md:shrink-0`·`min-w-0` 제거) | **전부 초록** | `[L1] /admin/accounts: 표가 자기 컨테이너 안에서 스크롤하지 못하고 문서 전체가 넘쳤다(scrollWidth=1567 > clientWidth=1280)` |
| 계정 표 뭉개짐(9fbef86 이전: `td` 자체를 flex) | **전부 초록** | `[L2] /admin/accounts: computed display 가 table-cell 이 아닌 셀 4개(기대 0개)` + 어느 셀인지 전문 |

즉 **라이브에서만 드러나던 결함 유형이 이제 로컬에서 잡힌다.** 원복 후 9건 재통과.

**🔎 e2e 가 만들자마자 실물 결함 1건을 찾았다** — `StoragesList.tsx:50` 이 9fbef86 이
계정 표에서 걷어낸 것과 같은 구조로 남아 있다(§2.2 에 항목 등록). 앱 무변경 계약이라
고치지 못하고 `knownNonTableCells: 1` 로 정확한 개수를 못박았다.

**시나리오 6개(E1~E6)**: 부팅+세션 / SPA fallback 딥링크 / 레이아웃 불변식 L1~L4 순회
(1280×800 + 375×667) / 잡 종단 흐름(UI 제출→리로드 없이 Succeeded) / 목록 폴링 수렴 /
상세 잡 폴링 종단 중지. 실행은 로컬 풀스택(tmp sqlite + migrate + api **dist 서빙** +
controller 1s + agent --once) — **클러스터 불요**. dev 서버가 아니라 dist 를 서빙하는
이유는 vite dev 의 자체 fallback 이 `spa_fallback` 코드를 가려 그 회귀를 영원히 못 잡기
때문이다.

**구현 중 에이전트가 플랜을 고친 것들(전부 "검사하는 척"을 막는 강화)**:
- 플랜의 전제 단언이 사이드바 결함에 **정반대 수리를 지시**했다 — `min-w-0` 이 없으면
  래퍼의 `overflow-x-auto` 가 발동조차 못 해 래퍼는 안 넘치고 문서가 넘치는데, 플랜대로면
  `E2E_SEED_TOO_NARROW`(= "시드를 늘려라")로 보고된다. 문서 오버플로를 먼저 갈라 `[L1]`
  로 보고하도록 고쳤다.
- E6 의 `getByText("Succeeded").first()` 는 폴링 없는 **요청 카드** 배지에 걸려 잡 쿼리에
  대해 아무것도 증명하지 못했고, 잡 배열이 비어도 통과했다(§1-11 의 빈 배열 함정).
  잡 ID 가시성 + API 에서 유도한 개수 단언으로 교체.
- `window.__dmsE2eNoReload` 표식으로 "새로고침 없이"를 주석 규율이 아니라 **실행 시점에**
  강제(누가 `page.reload()` 를 끼워 넣으면 조용히 무의미해지는 대신 빨개진다).
- 하네스: 컨트롤러 spawn 을 시드 **뒤로** 옮겼다 — 기동 첫 틱의 리스 획득 버스트가 sqlite
  쓰기 락과 경합해 6회 중 1회 `POST /storages` 500 을 실제로 냈다(운영은 PG 라 하네스 한정).
- `forbidOnly: true` — CI 가 없어 수기 실행이 유일한 게이트인데 남겨진 `test.only` 하나면
  스위트가 1건으로 줄고도 exit 0 이다.

**정직한 한계**: CI 는 없다(설계 §7). 이 게이트는 **수기**이고 `deploy/README` 의
"이미지 빌드 전" 단계로 명문화했을 뿐, 기술적 강제 수단은 없다 — 숨기지 않는다.

---

### ✅ 슬라이스 24 «파괴적 경로 fail-open 봉인» — **완료·실증 5/5**(2026-08-12, d35)

설계 `specs/2026-08-11-dms-destructive-failopen-slice24-design.md`, 플랜
`plans/2026-08-11-dms-destructive-failopen-slice24.md`.
백엔드 **1189 passed**(기준선 1166 +23) / 프론트 228 / tsc 0. §2.1 의 4건을 닫았다.
이미지는 제어면·에이전트·**잡 러너까지** d35 (층3 이 잡 이미지에 살기 때문 —
`DMS_JOB_IMAGE` 가 d27 로 뒤처져 있었다).

**실증(전부 실 클러스터, 되돌릴 수 있는 조작만)**

1. **§6-1 파괴적 정상 경로 무회귀** — 전용 드릴 디렉터리
   `/cephfs/dms/slice24-rm-drill`(f1·f2·sub/f3, 소유 10003:10000)에 rm 잡을
   preview→confirm→실행. **Succeeded**, `{"files": 5, "returncode": 0}`.
   드릴 디렉터리는 사라졌고 **형제 9개는 전부 무손상**. 층1~3 을 모두 무변경
   통과함을 파괴적 연산으로 직접 확인했다.
2. **§6-2 `"/"` 등록 거부** — `{mount "/", root "/"}` 와 `{mount "/cephfs", root "/"}`
   둘 다 **422 `invalid_storage`**. 같은 요청에서 정상 조합은 **201** (무회귀).
3. **§6-3 층1 — 이번 슬라이스의 핵심 증거.** Pending 잡 2건(대조군 `dscan` +
   변조 `dwalk`)을 만들고 drain 해제. 변조 잡은 **Pending → Rejected
   `unknown_tool`**(중간 상태 없음), **pod/vcjob 0건** — 제출 자체가 막혔다.
   같은 틱에 대조군은 **Succeeded, 453 파일 스캔** — 정상 경로는 끝까지 정상이다.
   대조군이 있어서 "막혔다"와 "그냥 안 돌았다"가 구분된다.
4. **§6-4 층3 단독** — d35 잡 이미지 파드에서 `DMS_JR_TOOL=sh` 로 러너만 실행:
   `rc=1`, stderr `DMS_JR_UNKNOWN_TOOL tool='sh' allowed=('dscan','dsync','nsync','drm')`,
   `summary.json == {"returncode": 1, "files": null, "bytes": null}`(3키 계약, 모름은
   null). mpirun/ssh 시도 흔적 0 — 부작용 이전에 끊겼다.
5. **§6-5 고아 복구** — 3건 재현 → **한 틱에 전부 복구**(`orphan_recovery` 전이 3건),
   재스윕 **0건**.

**🔎 실증이 설계 전제 2건을 정정했다(§1-10 관련):**
- 설계는 "`record_result` 가 무조건 INSERT 라 **results 중복 삽입**이 가능하다 —
  복구가 이력을 오염시킨다"고 적었다. **틀렸다.** `results.request_id` 는
  **PRIMARY KEY**(`migrations.py:117`)라 중복은 구조적으로 불가능하고, 실제로는
  `UniqueViolation` 으로 **시끄럽게** 실패한다. 조용한 오염 위험은 없었다.
  따라서 플랜 §6-5(d) 의 "중복 results 원복 DELETE" 절차도 불필요했다 — 실측
  결과 request 당 results 는 정확히 1행이었다.
- 그 대신 **행 단위 격리(§2.3)가 라이브에서 실제로 발화했다**: 위 재현이
  (요청을 되돌리는 방식 탓에 results 행이 이미 있어) 독 행 3개를 만들었고,
  세 행이 **각각 독립적으로** 실패해 `orphan_recovery_failed` 이벤트 3건을 남겼으며
  **서로를 막지 않았다**. 플랜은 이 경로를 "독 행 없인 발화하지 않으니 단위 테스트
  몫"이라고 정직하게 적었는데, 재현이 우연히 진짜 독 행을 만들어 **프로덕션에서
  증명**됐다. 구 코드였다면 첫 예외가 나머지 전부를 다음 틱으로 밀었을 자리다.
- 부수 관찰: `finalize_from_job` 은 원자적이지 않다 — 상태 전이는 커밋되고 그
  뒤 `record_result` 가 터졌다(그래서 재스윕은 0인데 이벤트는 3건). 실 고아
  (finalize 가 아예 안 돈 경우)엔 results 행이 없어 이 경로가 안 생기지만,
  "부분 적용된 finalize" 자체는 남는 관찰이다 → §2.1 에 항목으로 남긴다.

**구현 중 에이전트가 잡은 플랜 결함 3건**(전부 고쳐서 반영):
- **가장 중요**: 플랜의 `posixpath.join(root, rel)` 은 `rel` 이 절대경로면 root 를
  **통째로 버린다**(`join("/cephfs/dms", "/etc") == "/etc"`). 기존 f-string 은
  `"/cephfs/dms//etc"` 로 **안에 가두고 있었다** — `//` 를 없애는 수정이 그 봉쇄까지
  걷어내면 fail-open 하나를 닫으면서 **더 나쁜 것(drm 이 managed_root 밖을 삭제)을
  연다**. `rel.lstrip("/")` 로 구현하고 회귀 테스트
  (`test_absolute_target_in_db_cannot_escape_managed_root`)를 추가했다.
- 플랜이 지정한 storages 뮤테이션이 **살아남았다**(일반 경로 규칙이 이미 `"/"` 를
  잡으므로 명시 분기는 이빨이 0이었다) → `detail == "root filesystem is not a storage"`
  까지 고정하는 테스트를 추가해 명시 분기 자체를 계약으로 걸었다.
- 플랜이 **기존 테스트 1건을 놓쳤다** — `test_run_job_unknown_tool_summary_is_nulls`
  가 미지 도구의 `rc == 0`(= 이 슬라이스가 닫는 fail-open)을 고정하고 있었다.
  삭제 대신 `_build_summary` 순수 함수 층으로 **재조준**해 회귀 그물을 보존했다.

**남은 것**: 없음(설계 §7 의 비목표는 의도적 제외). 잔여 창은 §2.4 의
check-then-act 비원자성 — `_abs` fail-closed 가 최종 방어라는 것을 코드 주석에
명시했다.

---

