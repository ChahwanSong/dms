#!/bin/sh
# DMS 설치 후 검증 — PASS/WARN/FAIL 한 줄씩(2026-08-30, preflight-cluster.sh 문법 미러 → 2026-11-03 ⑦ 설계 v6 8-1 S12 로 넓힘).
# 설치 에이전트가 kubectl 을 여러 번 탐색하는 대신 한 번 돌려 컴팩트한 판정을 읽게 한다. rc 는 FAIL 0 일 때만 0. install.sh 의 S12 가 부른다.
#
# 사용:  sh deploy/verify.sh --context <ctx> [--rendered deploy/.rendered/<site>] [--no-probes]
#        env PORTAL_DOMAIN(포탈 FQDN) · PORTAL_VIP(Avi VIP-A — 있으면 `curl --resolve <FQDN>:443:<VIP>`) · CACERT(사내 CA)
#   --context 는 필수다(2026-11-03 ⑦ — --context <ctx> / --context=<ctx> / env KUBE_CONTEXT, 플래그가 이긴다; 둘 다 없으면 exit 2).
#   --rendered 를 주면 render.env(PORTAL_DOMAIN·PORTAL_VIP·INGRESS_CLASS·레지스트리)를 읽고, PG 경로 대조(pg-path-probe.py contrast — S10 과 같은
#   검사)와 애드온 감지 요약(install-detect.py detect)을 더 한다.
#   --no-probes 는 파드를 띄우는 검사(PG 경로 대조 DaemonSet)를 건너뛴다 — 순수 읽기(get·logs·서비스 프록시 GET)만. ingress-probe.sh 는 파드를
#   띄우지 않는 HTTPS GET(설치 호스트 → 노드 :443)이라 그대로 돈다.
#   PORTAL_DOMAIN 이 없으면 Traefik·VIP 경유 HTTPS 검사는 건너뛴다(앱·DB 의 readyz 는 apiserver 서비스 프록시로 늘 본다).
# 검사(S12): 마이그레이션·워크로드 · 이미지 · CNPG(readyInstances·dms-pg-rw) · Available 여분 PV · PG 경로 대조 · CronJob 마지막 성공 ·
#   레지스트리 Ready·태그·고정한 digest(2026-12-12 — 포탈 릴리스가 digest 로 고정한 워크로드가 있을 때만, port-forward 로 HEAD) ·
#   입구(2026-11-16 — 클러스터의 Traefik: Ingress dms/dms-portal-traefik 존재·class, ingress-probe.sh = Traefik 이 도는
#   노드마다 :443 readyz·인증서 — UNKNOWN(설치 호스트가 노드 :443 에 못 닿음)은 WARN) · 애드온 요약 ·
#   readyz(apiserver 서비스 프록시 = 앱·DB 판정 · `--resolve <FQDN>:443:<VIP>` = 입구 — 응답 없음(000)은 Avi VS-443 미개통일 수 있어 WARN, 다른 코드는
#   FAIL — 2026-11-03 ⑦ 리뷰 1) · http 80(404 = Traefik web 진입점에 DMS 라우터 없음 — 정상 INFO, 200 = 평문 노출 WARN — router.entrypoints 어노테이션).
#   FAIL 이 있고 api·controller 로그에 EACCES·Permission denied 가 보이면 SELinux 노드 프로브(S2b)부터 다시 돌리라고 안내한다(설계 2-3 — enforcing
#   이면 DMS 사유가 엉뚱하게 나온다).
set -u
CTX="${KUBE_CONTEXT:-}"
RDIR=""
PROBES=1
usage() { echo "usage: $0 --context <ctx> [--rendered <렌더 디렉터리>] [--no-probes]" >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --context) [ $# -ge 2 ] && [ -n "$2" ] || usage; CTX="$2"; shift ;;
    --context=*) CTX="${1#--context=}"; [ -n "$CTX" ] || usage ;;
    --rendered) [ $# -ge 2 ] && [ -n "$2" ] || usage; RDIR="$2"; shift ;;
    --rendered=*) RDIR="${1#*=}" ;;
    --no-probes) PROBES=0 ;;
    *) usage ;;
  esac
  shift
done
[ -n "$CTX" ] || { echo "verify: --context <ctx> 가 필요하다(current-context 에 기대지 않는다 — 2026-11-03 ⑦)" >&2; usage; }
command kubectl config get-contexts "$CTX" >/dev/null 2>&1 \
  || { echo "컨텍스트 '$CTX' 가 kubeconfig 에 없습니다" >&2; exit 2; }
# 이 스크립트의 모든 kubectl 호출이 그 컨텍스트로 간다(호출 지점은 그대로).
kubectl() { command kubectl --context "$CTX" "$@"; }
HERE=$(CDPATH= cd "$(dirname "$0")" && pwd)

NS=dms
RENV=""
[ -z "$RDIR" ] || { RENV="$RDIR/render.env"; [ -f "$RENV" ] || { echo "render.env 없음: $RENV" >&2; exit 2; }; }
_rv() { [ -n "$RENV" ] && sed -n "s/^$1=//p" "$RENV" | head -n 1 | tr -d '"'; }
PORTAL="${PORTAL_DOMAIN:-$(_rv PORTAL_DOMAIN)}"
VIP="${PORTAL_VIP:-$(_rv PORTAL_VIP)}"
CACERT="${CACERT:-}"
p=0; w=0; f=0
P(){ printf '  [PASS] %s\n' "$1"; p=$((p+1)); }
W(){ printf '  [WARN] %s\n' "$1"; w=$((w+1)); }
F(){ printf '  [FAIL] %s\n' "$1"; f=$((f+1)); }
I(){ printf '  [INFO] %s\n' "$1"; }
H(){ printf '\n== %s ==\n' "$1"; }
ACCEPT='application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'
py_ok() { command -v python3 >/dev/null 2>&1 && [ -n "$RDIR" ]; }

H "1. 마이그레이션 / 워크로드"
mig=$(kubectl -n "$NS" get job dms-migrate -o jsonpath='{.status.succeeded}' 2>/dev/null || echo 0)
[ "${mig:-0}" = "1" ] && P "migrate 완료" || F "migrate 미완료 (succeeded=${mig:-0})"
for d in dms-api dms-controller; do
  ready=$(kubectl -n "$NS" get deploy "$d" -o jsonpath='{.status.readyReplicas}' 2>/dev/null || echo 0)
  want=$(kubectl -n "$NS" get deploy "$d" -o jsonpath='{.spec.replicas}' 2>/dev/null || echo 0)
  [ -n "${ready:-}" ] && [ "${ready:-0}" = "${want:-0}" ] && [ "${want:-0}" != "0" ] \
    && P "$d 롤아웃 ${ready}/${want}" || F "$d 롤아웃 ${ready:-0}/${want:-0}"
done
ar=$(kubectl -n "$NS" get ds dms-agent -o jsonpath='{.status.numberReady}' 2>/dev/null || echo 0)
aw=$(kubectl -n "$NS" get ds dms-agent -o jsonpath='{.status.desiredNumberScheduled}' 2>/dev/null || echo 0)
[ -n "${ar:-}" ] && [ "${ar:-0}" = "${aw:-0}" ] && [ "${aw:-0}" != "0" ] \
  && P "dms-agent ${ar}/${aw}" || F "dms-agent ${ar:-0}/${aw:-0}"

H "2. 이미지 (live)"
PINNED=""            # 포탈 릴리스가 digest 로 고정한 이미지(<reg>/<repo>:<tag>@sha256:…) — 4절이 레지스트리에 남아 있는지 본다
for kind_name in "deploy/dms-api" "deploy/dms-controller" "daemonset/dms-agent"; do
  img=$(kubectl -n "$NS" get "$kind_name" -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || echo "?")
  I "$kind_name → ${img:-?}"
  case "$img" in
    *[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/:@-]*) ;;       # 이미지 참조 문법 밖 — 아래에서 낱말로 나누고 URL 에 넣지 않는다
    *@sha256:*) case " $PINNED " in *" $img "*) ;; *) PINNED="$PINNED $img" ;; esac ;;
  esac
done
API_IMG=$(kubectl -n "$NS" get deploy dms-api -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null)

H "3. DB (CloudNativePG — 설계 6·S10)"
want=$(kubectl -n "$NS" get clusters.postgresql.cnpg.io dms-pg -o jsonpath='{.spec.instances}' 2>/dev/null)
if [ -n "$want" ]; then
  rdy=$(kubectl -n "$NS" get clusters.postgresql.cnpg.io dms-pg -o jsonpath='{.status.readyInstances}' 2>/dev/null)
  phase=$(kubectl -n "$NS" get clusters.postgresql.cnpg.io dms-pg -o jsonpath='{.status.phase}' 2>/dev/null)
  if [ "${rdy:-0}" = "$want" ]; then P "Cluster dms-pg readyInstances ${rdy}/${want} ($phase)"
  elif [ "${rdy:-0}" -ge 1 ] 2>/dev/null; then W "Cluster dms-pg readyInstances ${rdy}/${want} ($phase) — 쓰기는 된다(모름 ≠ 실패)"
  else F "Cluster dms-pg readyInstances 0 ($phase) — kubectl --context $CTX -n $NS describe cluster dms-pg"; fi
  eps=$(kubectl -n "$NS" get endpoints dms-pg-rw -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null)
  [ -n "$eps" ] && P "dms-pg-rw Endpoints $eps" || F "dms-pg-rw Endpoints 없음(primary 없음)"
  pvs=$(kubectl get pv -o 'jsonpath={range .items[*]}{.metadata.name} {.status.phase}{"\n"}{end}' 2>/dev/null | grep '^dms-pgdata-')
  avail=$(printf '%s\n' "$pvs" | grep -c ' Available$')
  rel=$(printf '%s\n' "$pvs" | grep ' Released$' | cut -d' ' -f1 | tr '\n' ' ')
  [ "${avail:-0}" -ge 1 ] && P "Available 여분 PV ${avail}개" || W "Available 여분 PV 0개 — 인스턴스 재생성이 Pending 이 된다(데이터 위험 없음, Released 재활용 런북 deploy/README §2f-5)"
  [ -z "$rel" ] || W "Released PV: $rel— 건드리지 않았다(재활용 런북 §2f-5)"
  last=$(kubectl -n "$NS" get cronjob dms-pg-dump -o jsonpath='{.status.lastSuccessfulTime}' 2>/dev/null)
  if kubectl -n "$NS" get cronjob dms-pg-dump >/dev/null 2>&1; then
    [ -n "$last" ] && P "CronJob dms-pg-dump 마지막 성공 $last" || W "CronJob dms-pg-dump 에 성공 기록이 아직 없다(첫 정시 전이면 정상 — install.sh S10 의 첫 덤프 Job 을 본다)"
  else F "CronJob dms-pg-dump 없음(S10)"; fi
  if [ "$PROBES" = 0 ]; then I "PG 경로 대조 건너뜀(--no-probes)"
  elif py_ok; then
    out=$(python3 "$HERE/pg-path-probe.py" --context "$CTX" --namespace "$NS" --rendered "$RDIR/platform/db-probe" --mode contrast 2>&1)
    prc=$?
    printf '%s\n' "$out" | grep -E '^(RESULT|FAIL|WARN|UNKNOWN)' | head -n 8 | sed 's/^/    /'
    case "$prc" in
      0) P "PG 경로 대조(contrast — S10 과 같은 검사)" ;;
      3) W "PG 경로 대조 WARN(위 줄)" ;;
      1) F "PG 경로 대조 FAIL — PG 가 공용 경로가 아닌 곳에 쓴다(위 줄)" ;;
      *) W "PG 경로 대조 모름(rc=$prc — 초기화 중인 PVC·프로브 미기동)" ;;
    esac
  else I "PG 경로 대조는 --rendered 를 줄 때만(python3 deploy/pg-path-probe.py --mode contrast)"; fi
else
  F "Cluster dms-pg 없음(CNPG — S9·S10)"
fi

H "4. 레지스트리 (클러스터 내 — 설계 7)"
RCIP=$(_rv REGISTRY_CLUSTER_IP)
if kubectl -n "$NS" get svc dms-registry >/dev/null 2>&1 || [ -n "$RCIP" ]; then
  rr=$(kubectl -n "$NS" get deploy dms-registry -o jsonpath='{.status.readyReplicas}' 2>/dev/null)
  [ "${rr:-0}" -ge 1 ] 2>/dev/null && P "dms-registry Ready(${rr})" || F "dms-registry Ready 아님 — deploy/README §2e-3 표(FailedMount·센티널)"
  svcip=$(kubectl -n "$NS" get svc dms-registry -o jsonpath='{.spec.clusterIP}' 2>/dev/null)
  if [ -n "$RCIP" ]; then [ "$svcip" = "$RCIP" ] && P "Service clusterIP $svcip == REGISTRY_CLUSTER_IP" || F "Service clusterIP ${svcip:-없음} != REGISTRY_CLUSTER_IP $RCIP"; fi
  # 태그 — apiserver 서비스 프록시(읽기 GET, port-forward 없이). 라이브 dms 이미지 태그가 레지스트리에 있어야 새 노드·재스케줄이 받는다.
  tags=$(kubectl get --raw "/api/v1/namespaces/$NS/services/http:dms-registry:http/proxy/v2/dms/tags/list" 2>/dev/null)
  _i=${API_IMG%%@*}; live_tag=${_i##*:}          # digest 고정(@sha256:…)이면 떼고 태그를 본다 — 떼지 않으면 hex 를 태그로 읽어 늘 FAIL 이다
  case "$tags" in
    *"\"$live_tag\""*) P "레지스트리에 dms:$live_tag 있음(라이브 dms-api 태그)" ;;
    *'"tags"'*)
      if [ "$_i" = "$API_IMG" ]; then F "레지스트리 dms 태그 목록에 라이브 태그 $live_tag 가 없다 — 새 노드·재스케줄이 pull 하지 못한다"
      # digest 로 고정한 이미지는 pull 이 digest 로 간다 — 태그가 없어도 받는지는 아래 digest 판정이 본다.
      else W "레지스트리 dms 태그 목록에 라이브 태그 $live_tag 가 없다 — 라이브는 digest 로 고정돼 있다(받을 수 있는지는 아래 digest 줄, install.sh S5·S11 은 이 태그에서 멈춘다)"; fi ;;
    *) W "레지스트리 태그를 읽지 못했다(apiserver 서비스 프록시) — install.sh --only S5 로 대조" ;;
  esac
  # 고정한 digest(2026-12-12): 같은 태그를 다시 빌드하면 태그는 새 digest 를 가리키므로 위 태그 판정이 PASS 여도 라이브가 고정한 옛 digest 는 GC 로
  # 사라졌을 수 있다 — 그러면 새 노드·재스케줄이 pull 하지 못한다. 서비스 프록시(--raw)는 Accept 헤더를 못 실어 OCI 매니페스트에 404 를 내므로
  # port-forward 로 HEAD 한다. 고정한 워크로드가 없으면 아무것도 하지 않는다.
  _pins="" _port=""
  for _im in $PINNED; do
    case "$_im" in "${svcip:-?}":*/*) _pins="$_pins $_im"; _port=${_im#*:}; _port=${_port%%/*} ;; esac
  done
  if [ -n "$_pins" ]; then
    _pflog=$(mktemp); _pfpid=""
    trap '[ -z "$_pfpid" ] || kill "$_pfpid" 2>/dev/null; rm -f "$_pflog"' EXIT
    trap 'exit 130' INT TERM
    ( exec kubectl --context "$CTX" -n "$NS" port-forward svc/dms-registry ":$_port" ) > "$_pflog" 2>&1 &
    _pfpid=$!; _lp=""; _n=0
    while [ "$_n" -lt 15 ]; do
      _lp=$(sed -n 's/^Forwarding from 127\.0\.0\.1:\([0-9][0-9]*\) .*/\1/p' "$_pflog" | head -n 1)
      [ -z "$_lp" ] && kill -0 "$_pfpid" 2>/dev/null || break
      sleep 1; _n=$((_n+1))
    done
    for _im in $_pins; do
      _d=${_im#*@}; _r=${_im%%@*}; _t=${_r##*/}; _r=${_r#*/}; _r=${_r%:*}
      code=000
      [ -z "$_lp" ] || code=$(curl --noproxy '*' -s -m 10 -I -o /dev/null -w '%{http_code}' -H "Accept: $ACCEPT" "http://127.0.0.1:$_lp/v2/$_r/manifests/$_d" 2>/dev/null || true)
      case "$code" in
        200) P "레지스트리에 고정 digest 있음 — $_t@$(printf '%.19s' "$_d")…" ;;
        404) F "라이브 $_t 가 고정한 digest $(printf '%.19s' "$_d")… 가 레지스트리에 없다 — 새 노드·재스케줄이 pull 하지 못한다: 포탈 관리 → 릴리스에서 같은 태그를 재배포(deploy/README §9-3)" ;;
        *) W "라이브 $_t 가 고정한 digest $(printf '%.19s' "$_d")… 가 레지스트리에 있는지 모른다(HTTP ${code:-000} — port-forward·레지스트리 확인)" ;;
      esac
    done
    kill "$_pfpid" 2>/dev/null; wait "$_pfpid" 2>/dev/null; _pfpid=""; rm -f "$_pflog"
  fi
else
  I "클러스터 내 레지스트리 없음(external 사이트)"
fi

H "5. 입구 (클러스터의 Traefik — DMS 는 Ingress 하나만 만든다, deploy/README §2g)"
# 2026-11-16(설계 D8): Envoy Gateway·Gateway Programmed·마스터 리스너 포트 검사를 Traefik 경로로 바꿨다. Traefik 자체는 DMS 가 설치·변경하지 않는다.
WANT_IC=$(_rv INGRESS_CLASS); WANT_IC=${WANT_IC:-traefik}
if ing=$(kubectl -n "$NS" get ingress dms-portal-traefik -o 'jsonpath={.spec.ingressClassName}' 2>&1); then
  if [ "$ing" = "$WANT_IC" ]; then P "Ingress $NS/dms-portal-traefik(class $ing)"
  else W "Ingress $NS/dms-portal-traefik 의 class 가 ${ing:-없음} — 렌더는 $WANT_IC(Traefik 이 안 집을 수 있다 — install.sh --only S8 로 다시 적용)"; fi
else
  case "$ing" in
    *NotFound*|*"not found"*) F "Ingress $NS/dms-portal-traefik 없음(S8 — install.sh --only S8)" ;;
    *) W "Ingress $NS/dms-portal-traefik 를 읽지 못했다($(printf '%s' "$ing" | tr '\n' ' ' | cut -c1-120)) — 모름" ;;
  esac
fi
if [ -n "$PORTAL" ]; then
  # Traefik 이 도는 노드마다 :443 — SNI·Host = PORTAL_DOMAIN(ingress-probe.sh). 파드를 띄우지 않는 HTTPS GET 이라 --no-probes 에서도 돈다.
  set -- --context "$CTX" --domain "$PORTAL" --timeout "${INGRESS_PROBE_TIMEOUT:-5}"
  [ -z "$CACERT" ] || set -- "$@" --cacert "$CACERT"
  out=$(sh "$HERE/ingress-probe.sh" "$@" 2>&1)
  prc=$?
  printf '%s\n' "$out" | sed 's/^/    /'
  case "$prc" in
    0) P "Traefik 경유 readyz 200·인증서 OK — 노드마다 :443(ingress-probe)" ;;
    1) F "Traefik 경유 FAIL(위 NODE 줄 — 404 = Traefik 이 Ingress 를 안 집었다: ingressClassName·router.entrypoints·ns, TRAEFIK DEFAULT CERT = tls 시크릿·SNI, 5xx = dms-api; deploy/README §2g)" ;;
    4) W "Traefik 경유 모름(위 NODE 줄 — 설치 호스트에서 노드 :443 에 닿지 않는다: 방화벽일 수 있다. 6절 VIP 경유가 다시 본다)" ;;
    *) W "ingress-probe 를 돌리지 못했다(rc=$prc — 위 줄)" ;;
  esac
else
  I "PORTAL_DOMAIN 미설정 — Traefik 경유 검사(ingress-probe) 건너뜀(PORTAL_DOMAIN=<FQDN> 로 다시)"
fi

H "6. 포탈 (readyz 는 DB 까지 확인)"
# 앱·DB 판정은 apiserver 서비스 프록시(읽기 GET — VIP·Avi·DNS·CA 와 무관)로 한다. 첫 설치에서는 Avi VS-443 이 S13 몫이라 VIP 가 아직 닿지 않는데,
# VIP 경유 readyz 하나로 FAIL 을 내면 S12 가 늘 멈추고 S13 체크리스트가 나오지 않았다(2026-11-03 ⑦ 리뷰 1 — dmsk8s 실측: 서비스 프록시 200).
# /readyz 는 DB 쿼리까지 하는 실검사다(/healthz·임의 경로는 SPA 폴백으로 200 이 떠 거짓 통과가 되므로 readyz).
if svc_ready=$(kubectl get --raw "/api/v1/namespaces/$NS/services/http:dms-api:http/proxy/readyz" 2>&1); then
  case "$svc_ready" in
    *'"ok"'*) P "readyz ok(apiserver 서비스 프록시 dms-api — 앱·DB 도달)" ;;
    *) F "readyz 가 ok 가 아니다(apiserver 서비스 프록시: $(printf '%s' "$svc_ready" | tr '\n' ' ' | cut -c1-160))" ;;
  esac
else
  F "readyz 실패(apiserver 서비스 프록시 dms-api:http/readyz — $(printf '%s' "$svc_ready" | tr '\n' ' ' | cut -c1-160)) — DB(3절)·kubectl --context $CTX -n $NS logs deploy/dms-api"
fi
if [ -n "$PORTAL" ]; then
  set --
  [ -z "$CACERT" ] || set -- "$@" --cacert "$CACERT"
  [ -z "$VIP" ] || set -- "$@" --resolve "$PORTAL:443:$VIP"
  code=$(curl --noproxy '*' -s "$@" -m5 -o /dev/null -w '%{http_code}' "https://$PORTAL/readyz" 2>/dev/null || true)
  case "$code" in
    200) P "readyz 200 via https://$PORTAL${VIP:+ (--resolve $PORTAL:443:$VIP)} — 입구(LB·Traefik·TLS)까지" ;;
    000|"") W "VIP 경유 readyz 응답 없음(연결·TLS 실패) — Avi VS-443 미개통이면 정상(S13 — 개통 뒤 install.sh --only S12). 개통했으면 PORTAL_VIP·CACERT(사내 CA)·LB 풀 헬스(멤버 = Traefik 이 도는 노드 :443)·PROXY(LB 가 PROXY v2 를 붙이면 Traefik websecure 의 proxyProtocol.trustedIPs 에 LB 출발지 — 없으면 TLS 가 깨진다) 확인(deploy/README §2g)" ;;
    *) F "VIP 경유 readyz ${code} — 입구는 닿는데 ${code} 로 답한다(404 = Traefik 이 Ingress 를 안 집었다·다른 Traefik, 5xx = dms-api — 5절·deploy/README §2g)" ;;
  esac
  # http 80(2026-11-16 설계 D8): Traefik web(:80) 진입점은 열려 있을 수 있다 — DMS 라우터는 websecure 에만 붙으므로(router.entrypoints 어노테이션)
  # 404 가 정상이다. 200 이면 포탈이 평문으로도 서빙된다(Secure 쿠키 로그인이 소리 없이 깨진다). 응답 없음은 LB 에 80 VS 가 없는 것.
  set --
  [ -z "$VIP" ] || set -- --resolve "$PORTAL:80:$VIP"
  rc=$(curl --noproxy '*' -s "$@" -m5 -o /dev/null -w '%{http_code}' "http://$PORTAL/" 2>/dev/null || true)
  case "$rc" in
    000|"") I "http://$PORTAL/ 응답 없음 — 80 VS 없음(안내는 https://$PORTAL 하나)" ;;
    404) I "http://$PORTAL/ 404 — Traefik web 진입점에 DMS 라우터 없음(정상 — DMS 는 websecure 에만)" ;;
    200) W "http://$PORTAL/ 가 200 — 포탈이 평문(:80)으로도 서빙된다: Ingress dms-portal-traefik 의 router.entrypoints 어노테이션(TRAEFIK_ENTRYPOINT) 확인" ;;
    *) I "http://$PORTAL/ 가 $rc 로 답한다(리다이렉트 등 — LB·Traefik 의 80 설정)" ;;
  esac
else
  I "PORTAL_DOMAIN 미설정 — HTTPS 검증 건너뜀(PORTAL_DOMAIN=<FQDN> PORTAL_VIP=<VIP-A> 로 다시)"
fi

if py_ok; then
  H "7. 애드온 요약 (install-detect.py detect)"
  out=$(python3 "$HERE/install-detect.py" --context "$CTX" --namespace "$NS" detect --rendered "$RDIR" 2>&1)   # env DMS_NS 를 읽지 않게(⑦ 리뷰 1)
  drc=$?
  printf '%s\n' "$out" | grep -E '^(DETECT|RESULT):' | sed 's/^/    /'
  case "$drc" in
    0) P "애드온 판정 PASS" ;;
    3) W "애드온 판정 WARN(C!·D<·D>·U — 남이 설치한 애드온의 EOL·지원 범위는 소유자에게)" ;;
    1) F "애드온 판정 FAIL(python3 deploy/install-detect.py --context $CTX detect --rendered $RDIR 로 사유)" ;;
    *) W "애드온 판정 모름(rc=$drc)" ;;
  esac
fi

if [ "$f" -gt 0 ]; then
  logs=$( { kubectl -n "$NS" logs deploy/dms-api --tail=300 2>/dev/null; kubectl -n "$NS" logs deploy/dms-controller --tail=300 2>/dev/null; } \
    | grep -ciE 'EACCES|Permission denied')
  if [ "${logs:-0}" -gt 0 ]; then
    # --site 를 함께(install.sh 의 기본 사이트는 prod — 다른 사이트에서 그대로 붙여 넣으면 prod 를 렌더해 envfail 이었다, ⑦ 리뷰 1).
    site=$(_rv SITE); site=${site:-<site>}
    printf '\n  [HINT] api·controller 로그에 EACCES·Permission denied 가 %s줄 — SELinux enforcing 노드일 수 있다(설계 2-3). 먼저:\n' "$logs"
    printf '         sh deploy/install.sh --context %s --site %s --only S2b   (RHEL 계열 DMS 노드: getenforce · grep ^SELINUX= /etc/selinux/config)\n' "$CTX" "$site"
  fi
fi

printf '\n== 요약 ==  PASS=%d  WARN=%d  FAIL=%d\n' "$p" "$w" "$f"
[ "$f" -eq 0 ]
