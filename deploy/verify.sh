#!/bin/sh
# DMS 설치 후 검증 — PASS/FAIL 한 줄씩(2026-08-30, preflight-cluster.sh 문법 미러).
# 설치 에이전트가 kubectl 을 여러 번 탐색하는 대신 한 번 돌려 컴팩트한 판정을
# 읽게 한다. rc 는 FAIL 0 일 때만 0.
#
# 사용:  PORTAL_DOMAIN=dms.corp.example CACERT=/path/ca.crt sh deploy/verify.sh
#   PORTAL_DOMAIN 없으면 HTTPS 검사는 건너뛴다(클러스터 워크로드만 검증).
set -u
NS="${DMS_NS:-dms}"
PORTAL="${PORTAL_DOMAIN:-}"
CACERT="${CACERT:-}"
p=0; f=0
P(){ printf '  [PASS] %s\n' "$1"; p=$((p+1)); }
F(){ printf '  [FAIL] %s\n' "$1"; f=$((f+1)); }
I(){ printf '  [INFO] %s\n' "$1"; }
H(){ printf '\n== %s ==\n' "$1"; }
ACCEPT='application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'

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

H "2. 이미지 드리프트 (live == manifest)"
# live 워크로드 이미지가 배포 매니페스트 태그와 같은지 -- 다르면 롤아웃이
# 반쪽만 됐거나 apply 가 덜 됐다는 신호(포탈 대시보드 드리프트 배지와 같은 사실).
drift=0
for kind_name in "deploy/dms-api" "deploy/dms-controller" "daemonset/dms-agent"; do
  img=$(kubectl -n "$NS" get "$kind_name" -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || echo "?")
  I "$kind_name → $img"
  # 포탈 릴리스가 digest 로 고정한 이미지(<reg>/<repo>:<tag>@sha256:…, 2026-12-12): 같은 태그를 다시 빌드한 뒤 레지스트리 GC 를 하면 고정한 옛
  # digest 가 사라질 수 있다 -- 새 노드·재스케줄이 pull 하지 못한다. 「없다」는 v2 레지스트리 자신의 404 뿐이고, 못 물어봤으면 모름(INFO)이다.
  case "$img" in
    *[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/:@-]*) ;;       # 이미지 참조 문법 밖 -- URL 에 넣지 않는다
    */*:*@sha256:*)
      d=${img#*@}; r=${img%%@*}; h=${r%%/*}; t=${r##*/}; r=${r#*/}; r=${r%:*}
      st=$(curl --noproxy '*' -s -m5 -I -w 'http_code: %{http_code}\n' -H "Accept: $ACCEPT" "http://$h/v2/$r/manifests/$d" 2>/dev/null | tr -d '\r' \
        | awk 'tolower($1) == "docker-distribution-api-version:" { v = 1 } $1 == "http_code:" { c = $2 } END { print (c == "" ? "000" : c) "/" (v ? 1 : 0) }')
      case "$st" in
        200/*) P "레지스트리에 고정 digest 있음 -- $t@$(printf '%.19s' "$d")…" ;;
        404/1) F "라이브 $t 가 고정한 digest $(printf '%.19s' "$d")… 가 레지스트리에 없다 -- 새 노드·재스케줄이 pull 하지 못한다: 포탈 관리 → 릴리스에서 같은 태그를 재배포" ;;
        *) I "라이브 $t 가 고정한 digest 가 레지스트리에 있는지 모른다(HTTP ${st%/*} -- $h 에 평문 HTTP 로 닿는 호스트에서 다시)" ;;
      esac ;;
  esac
done

H "3. 포탈 (HTTPS · readyz 는 DB 까지 확인)"
if [ -n "$PORTAL" ]; then
  cc=""; [ -n "$CACERT" ] && cc="--cacert $CACERT"
  # /readyz 는 DB 쿼리까지 하는 실검사다. /healthz·임의 경로는 SPA 폴백으로 200 이
  # 떠 거짓 통과가 되므로(구 README §6 의 함정) readyz 로 검증한다.
  code=$(curl -s $cc -m5 -o /dev/null -w '%{http_code}' "https://$PORTAL/readyz" 2>/dev/null || echo 000)
  [ "$code" = "200" ] && P "readyz 200 (DB 도달)" || F "readyz $code (PORTAL_DOMAIN/CACERT/DB 확인)"
  rc=$(curl -s $cc -m5 -o /dev/null -w '%{http_code}' "http://$PORTAL/readyz" 2>/dev/null || echo 000)
  case "$rc" in 301|302|307|308) P "http→https 리다이렉트 ($rc)";; *) I "http readyz $rc (리다이렉트 미확인)";; esac
else
  I "PORTAL_DOMAIN 미설정 — HTTPS 검증 건너뜀 (포트포워드로 /readyz 를 직접 확인 가능)"
fi

printf '\n== 요약 ==  PASS=%d  FAIL=%d\n' "$p" "$f"
[ "$f" -eq 0 ]
