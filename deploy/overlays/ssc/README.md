# DMS SSC 설치 — 웹 노드 hostNetwork 엣지 (한 화면 체크리스트)

**모드 요약**: MetalLB 를 쓰지 않는다. public IP 는 웹 노드 호스트 NIC 에 직접
설정돼 있고(사용자 검증 완료 — 방화벽 통과 확인), 그 노드에 고정된 ingress-nginx
가 hostNetwork 로 호스트 :80/:443 를 직접 리슨한다. 사용자는 표준 HTTPS로
`https://<public IP>` 에 바로 닿는다. DMS 는 Secure 쿠키·강제 리다이렉트라
**HTTPS 전용**이다(평문 HTTP 는 로그인이 조용히 깨진다).

```
사용자 → https://<public IP>   (443)
  → 웹 노드 커널(호스트 IP, 네이티브 — MetalLB/VIP 광고 없음)
  → ingress-nginx [hostNetwork, 웹 노드 고정] : TLS 종단(dms-portal-tls) · 80→443 · 라우팅
  → dms-api Service(ClusterIP) → dms-api 파드(아무 노드나)
```

overlays/prod(MetalLB VIP) 와 같은 base·앱을 쓰고, 다른 것은 **노출 방식뿐**이다.
(방화벽이 443 이 아닌 비표준 포트만 여는 사이트만 `PORTAL_PORT` + 애드온
`containerPort.https` 를 그 포트로 맞춘다 — hostNetwork 라 NodePort 대역 제약이 없다.)

> **보안(웹 노드의 public IP 가 곧 노드 IP 인 경우 필수)**: ion2110 처럼 노드의
> 유일 IP 가 public 이면 그 인터페이스에 kubelet(10250)·NodePort(30000–32767)·
> (제어면이면 6443/etcd) 등 클러스터 포트가 함께 뜬다. 방화벽에서 public 쪽은
> **443(과 80→443 리다이렉트용 80)만** 허용하고 나머지는 전부 차단할 것.

## 절차

```sh
# 1) 웹 노드 라벨 (public IP 가 있는 노드)
kubectl label node <WEB_NODE> dms.io/web-node=true

# 2) ingress-nginx 를 hostNetwork 로 설치(웹 노드 고정, 표준 :443 리슨) — 애드온, 오버레이 밖
#    helm:  helm upgrade --install ingress-nginx ingress-nginx/ingress-nginx -n ingress-nginx \
#             --create-namespace -f deploy/addons/ingress-nginx/values-hostnetwork.yaml
#    정적:  기존 컨트롤러에 deploy/addons/ingress-nginx/controller-hostnetwork-patch.yaml 패치
#    (자세히: deploy/addons/ingress-nginx/README.md)

# 3) 값 채우기 — 파일 하나 (PORTAL_VIP 없음; WEB_NODE·PORTAL_PUBLIC_IP 추가, PORTAL_PORT 는 443 기본)
cp deploy/overlays/ssc/values.env.example deploy/overlays/ssc/values.env
$EDITOR deploy/overlays/ssc/values.env   # WEB_NODE=ion2110, PORTAL_PUBLIC_IP=<bond0 public IP>
#    선택 키 IDENTITY_SUPPLEMENTARY_GROUPS(true|false, 기본 true) -- 보조 그룹(LDAP gidNumber) 인정의 비상 끄기.
#    계획 시점 전용이라 바꾼 뒤 `kubectl -n dms rollout restart deploy/dms-controller`(덮는 범위는 deploy/README §2c 표).

# 4) 이미지 4종(dms·dms-agent·dms-mpifileutils·buildah)을 이 호스트의 podman/docker 에 준비
#    -- push 는 install.sh 1b 단계가 REGISTRY 로 자동 수행(실패·로컬 이미지 없음은 WARN:
#       노드에 반입된 이미지면 파드 구동 무관, 포탈 레지스트리/릴리스/빌드만 영향).
#       평문 레지스트리면 values.env REGISTRY_TLS_VERIFY=false.
#       「파드 구동 무관」은 포탈로 릴리스하기 전까지만이다 — 그 뒤로는 <태그>@sha256 참조라 모든 노드(잡 노드 포함)가 레지스트리에서 pull 할 수
#       있어야 한다. 첫 포탈 릴리스 전에 노드마다 `crictl pull <REGISTRY>/dms:<태그>` 로 확인한다(2026-12-12).
#    -- 업그레이드(이미지 태그 변경) 재실행은 ALLOW_IMAGE_CHANGE=1 sh install.sh: install.sh 는
#       렌더 이미지가 라이브와 다르면 거부한다(포탈 릴리스를 옛 values.env 로 되돌리는 사고 방지).
#       포탈로 릴리스했으면 values.env 의 DMS_TAG/DMS_AGENT_TAG/MFU_TAG 도 그 태그로 맞춘다.
#       태그가 같으면 포탈 릴리스가 고정한 digest 를 install.sh 가 유지한다(overlays/pin-images.sh — 래퍼 .pinned/ssc-rendered, 2026-12-12).
#       다시 빌드한 같은 태그를 올리려면 포탈에서 재배포한다. 로컬에 남은 같은 이름의 옛 이미지는 1b 가 그 태그를 되돌리니 먼저 지운다.

# 5) 시크릿 · TLS (out-of-band) — 인증서 SAN 에 PORTAL_PUBLIC_IP 를 반드시 포함
kubectl -n dms create secret generic dms-secrets \
  --from-literal=DMS_DATABASE_URL='postgresql://USER:PW@HOST:5432/DB' \
  --from-literal=DMS_SHARED_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=DMS_ADMIN_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=DMS_SESSION_SECRET="$(openssl rand -hex 32)" \
  --from-literal=DMS_LDAP_BIND_PW='<LDAP 검색 계정 비밀번호>'
kubectl -n dms create secret tls dms-portal-tls --cert=tls.crt --key=tls.key   # SAN: <public IP> (+도메인)

# 6) 설치 — dry-run(게이트+렌더+서버검증, 변경 없음) 후 실제
sh deploy/overlays/ssc/install.sh --dry-run
sh deploy/overlays/ssc/install.sh

# 7) 검증 — PASS/FAIL 한 줄씩 (사용자 접속: https://<public IP>)
PORTAL_PUBLIC_IP=<public IP> PORTAL_DOMAIN=<도메인> CACERT=<사내CA> sh deploy/overlays/ssc/verify.sh
```

`install.sh` 가 apply 전에 막아주는 것(전부 한 줄 사유): Volcano/ingress-nginx 미설치,
**웹 노드 라벨 없음**, **ingress-nginx 가 hostNetwork 가 아니거나 웹 노드에 없음**,
`dms-secrets`/`dms-portal-tls` 부재·자리표시자, `values.env` 미치환. 그리고 렌더
산출물에 MetalLB 리소스가 남지 않았는지(삭제 패치 정상)도 확인한다.

---

## prod(MetalLB) 대비 차이

| | overlays/prod | overlays/ssc (이 모드) |
|---|---|---|
| public IP 소유 | MetalLB VIP → ingress svc(LoadBalancer) | 웹 노드 호스트 NIC(직접) → ingress hostNetwork |
| 선행 애드온 | Volcano + MetalLB + ingress-nginx | Volcano + ingress-nginx |
| ingress-nginx | Deployment(replicas 2), Service LoadBalancer | Deployment(replicas 1), hostNetwork, 웹 노드 고정 |
| 값 | PORTAL_VIP + PORTAL_DOMAIN | PORTAL_PUBLIC_IP + WEB_NODE + PORTAL_DOMAIN (+PORTAL_PORT, 기본 443) |
| 접속 | https://VIP (443) | https://public IP (443) |
| 페일오버 | VIP 재광고(노드 죽어도 자동, ~11s) | **없음 — 웹 노드가 단일 장애점** |

## 트레이드오프 (정직히)

- **웹 노드 = 단일 장애점.** public IP 가 그 호스트에 묶여 있어 노드가 죽으면 포탈
  접근이 끊긴다(페일오버 없음). 제어면·데이터 잡은 계속 돌아 잡 실행에는 영향이
  없다. 포탈 접근 이중화가 필요해지면 웹 노드 2대 + VIP(MetalLB/keepalived)로,
  즉 overlays/prod(MetalLB) 경로로 되돌아가면 된다.
- 웹 노드 호스트의 **80/443 이 비어 있어야** 한다(다른 웹서버 금지).
- 웹 노드를 포탈 전용으로 비우려면 taint(`dms.io/web-node=true:NoSchedule`) — 애드온
  values 에 대응 toleration 이 이미 있다. 필수는 아니다.
- hostNetwork nginx 는 호스트의 모든 IP 에서 리슨한다. 내부 IP 노출이 싫으면
  ingress-nginx `bind-address` 로 public IP 만 바인딩(애드온 values 주석 참조).

## 선행조건 (오버레이 적용 전에 클러스터에 있어야 함)

| 항목 | 확인 |
|---|---|
| Kubernetes 1.3x / CNI 임의(Cilium OK) | `kubectl version` |
| Volcano | `kubectl get crd jobs.batch.volcano.sh` |
| ingress-nginx (hostNetwork, 웹 노드) | `kubectl -n ingress-nginx get pod -l app.kubernetes.io/component=controller -o wide` |
| 웹 노드 라벨 | `kubectl get node -l dms.io/web-node=true` |
| PSA | `dms` 네임스페이스 `enforce: privileged`(00-namespace.yaml) |
| PostgreSQL / LDAP / 공유 FS | prod 와 동일(deploy/overlays/prod/README.md 표) |

세부(공유 FS·인증서·HTTPS 원리)는 `deploy/README.md §10` 과 prod README 를 공유한다.
