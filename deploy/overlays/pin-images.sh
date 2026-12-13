#!/bin/sh
# 라이브의 digest 고정을 유지한 채 적용할 디렉터리를 만든다(2026-12-12 — dms-k8s 설치기 S11 pin_app 의 이식).
#
# 왜: 포탈 릴리스는 이미지를 <reg>/<repo>:<tag>@sha256:… 로 고정한다(같은 태그를 다시 빌드해 재배포할 수 있게 — 매니페스트가 전부
# imagePullPolicy IfNotPresent 라 태그만으로는 옛 같은 태그를 캐시한 노드가 옛 이미지로 뜬다). 오버레이·values.env 는 태그만 안다 — 그대로
# apply 하면 설정만 바꾼 적용이 고정을 풀고(뜻하지 않은 롤아웃 + 노드마다 다른 이미지) guard-images.sh 가 exit 3 으로 막는다. 그래서 렌더와
# 라이브의 <reg>/<repo>:<tag> 가 같고 라이브가 고정돼 있으면, 그 digest 를 얹는 래퍼 kustomization(형제 .pinned/<이름>,
# resources ../../<이름> — 오버레이 목록 시험이 보는 overlays/*/ 깊이를 피한다)을 만들어 그 경로를 돌려준다. kustomize images 변환기는 이미지 이름 단위라 api 와 controller 의 digest 가 다를 때
# (한쪽만 재배포) 나눌 수 없어 워크로드별 patch 로 쓴다.
#
# 사용: D=$(sh deploy/overlays/pin-images.sh <오버레이 | 렌더 디렉터리> [--context <ctx>])
#   stdout 은 적용할 디렉터리 경로 하나뿐이다(고정이 없으면 받은 디렉터리 그대로) — 안내는 전부 stderr. 그 경로를 guard-images.sh 와
#   `kubectl apply -k` 에 똑같이 준다. 클러스터는 읽기만 한다. prod·ssc 사이트 설치기는 렌더 다음에 스스로 부른다.
#   env KUBE_CONTEXT=<ctx> 는 --context 와 같다(인자가 이긴다 — guard-images.sh 와 같은 규칙, 컨텍스트 짝은 가드가 판정한다).
#   env ALLOW_UNPIN=1  고정을 유지하지 않는다(태그만으로 적용 — 고정한 digest 가 레지스트리에서 사라졌고 포탈도 못 쓸 때의 탈출구).
# 종료: 0 / 1 고정한 digest 가 레지스트리에 없음(확인됨) / 2 사용법·렌더 실패·라이브 읽기 실패(모름 ≠ 고정 없음)
set -eu
usage() { echo "usage: $0 <overlay-dir> [--context <ctx>]" >&2; exit 2; }
DIR="${1:-}"; [ -n "$DIR" ] || usage
case "$DIR" in -*) usage ;; esac
shift
CTX="${KUBE_CONTEXT:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --context) [ $# -ge 2 ] && [ -n "$2" ] || usage; CTX="$2"; shift ;;
    --context=*) CTX="${1#--context=}"; [ -n "$CTX" ] || usage ;;
    *) usage ;;
  esac
  shift
done
NS="${DMS_NS:-dms}"
info() { printf '[pin] %s\n' "$1" >&2; }
fail() { printf '[pin] FAIL: %s\n' "$2" >&2; exit "$1"; }
[ -f "$DIR/kustomization.yaml" ] || fail 2 "$DIR 에 kustomization.yaml 이 없다"
ABS=$(CDPATH= cd "$DIR" && pwd)
BASE=$(basename "$ABS")
case "$ABS" in */.pinned/*) fail 2 "$DIR 은 이 스크립트가 만든 래퍼다 — 원래 오버레이(또는 렌더) 디렉터리를 준다" ;; esac
OUT="$(dirname "$ABS")/.pinned/${BASE#.}"
rm -rf "$OUT"                       # 매 실행 새로 — 낡은 래퍼가 적용될 길을 끊는다
if [ "${ALLOW_UNPIN:-0}" = 1 ]; then info "ALLOW_UNPIN=1 — 라이브의 digest 고정을 유지하지 않는다(태그만으로 적용)"; printf '%s\n' "$DIR"; exit 0; fi
if [ -n "$CTX" ]; then
  # 오타 컨텍스트의 읽기 실패를 먼저 또렷하게(가드와 같은 검사).
  kubectl config get-contexts "$CTX" >/dev/null 2>&1 || fail 2 "kubeconfig 에 컨텍스트 '$CTX' 가 없다"
fi
kube() { kubectl ${CTX:+--context "$CTX"} "$@"; }

ACCEPT='application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'
is_digest() {   # sha256:<소문자 hex 64> 전체 일치만 — 라이브 이미지·레지스트리 헤더는 외부 값이고 이 값은 YAML 에 들어간다
  case "$1" in sha256:*) _hex=${1#sha256:} ;; *) return 1 ;; esac
  [ "${#_hex}" = 64 ] || return 1
  case "$_hex" in *[!0123456789abcdef]*) return 1 ;; esac
}
manifest_head() {   # $1 = 레지스트리 host[:port], $2 = 리포, $3 = 태그|digest → MH_CODE MH_DIGEST(모르면 빈 값) MH_V2(1 = v2 레지스트리의 응답)
  # shellcheck disable=SC2046 # 낱말 셋으로 나눈다
  set -- $(curl --noproxy '*' -s -m 10 -I -H "Accept: $ACCEPT" -w 'http_code: %{http_code}\n' "http://$1/v2/$2/manifests/$3" 2>/dev/null | tr -d '\r' | awk '
    { k = tolower($1) }
    k == "docker-content-digest:" && $2 ~ /^sha256:[0-9a-f]+$/ { d = $2 }
    k == "docker-distribution-api-version:" { v = 1 }
    k == "http_code:" && $2 ~ /^[0-9]+$/ { c = $2 }
    END { print (c == "" ? "000" : c), (v ? 1 : 0), d }')
  MH_CODE=${1:-000} MH_V2=${2:-0} MH_DIGEST=${3:-}
  is_digest "$MH_DIGEST" || MH_DIGEST=""
}
short() { printf '%.19s…' "$1"; }   # sha256:<앞 12자> — 사람용
image_of() {   # $1 = Deployment|DaemonSet, $2 = 이름 → 렌더의 그 워크로드 본 컨테이너 이미지(kustomize 출력은 키를 정렬한다)
  printf '%s\n' "$rendered" | awk -v k="$1" -v n="$2" '
    /^kind: / { hit = ($2 == k); name = ""; inc = 0; next }
    hit && /^  name: / && name == "" { name = $2 }
    hit && /^      containers:$/ { inc = (name == n); next }
    inc && /^      [^ -]/ { inc = 0 }
    inc && /^      (- |  )image: / { print $NF; exit }' | tr -d "\"'"
}
patch() {   # $1 = apiVersion, $2 = kind, $3 = 이름, $4 = 이미지, $5… = <containers|initContainers>/<컨테이너 이름> (strategic merge — name 으로 합친다)
  printf '  - patch: |-\n      apiVersion: %s\n      kind: %s\n      metadata:\n        name: %s\n        namespace: %s\n' "$1" "$2" "$3" "$NS"
  printf '      spec:\n        template:\n          spec:\n'
  _pi=$4; shift 4
  for _c in "$@"; do printf '            %s:\n              - name: %s\n                image: "%s"\n' "${_c%%/*}" "${_c#*/}" "$_pi"; done
}

rendered=$(kubectl kustomize "$ABS") || fail 2 "kustomize 실패: $DIR"
pins="" gone=""
for w in "deploy dms-api Deployment api" "deploy dms-controller Deployment controller" "ds dms-agent DaemonSet agent"; do
  # shellcheck disable=SC2086 # 낱말 넷으로 나눈다
  set -- $w
  res=$1 name=$2 kind=$3 ctr=$4
  # 없음(첫 설치)은 --ignore-not-found 의 성공 + 빈 값, 읽기 실패는 모름이다 — 모름을 「고정 없음」으로 보면 순간 장애가 고정을 푼다.
  live=$(kube -n "$NS" get "$res" "$name" --ignore-not-found -o "jsonpath={.spec.template.spec.containers[?(@.name==\"$ctr\")].image}") \
    || fail 2 "라이브 $name 의 이미지를 읽지 못했다(위 오류) — digest 로 고정돼 있는지 모른 채 적용하지 않는다"
  case "$live" in *@*) ;; *) continue ;; esac
  img=$(image_of "$kind" "$name")
  [ -n "$img" ] || fail 2 "렌더에서 $name 의 이미지를 찾지 못했다(kubectl kustomize $DIR)"
  [ "${live%%@*}" = "$img" ] || continue           # 태그가 다르다 — 의도한 변경인지는 가드(exit 3)가 가른다
  dig=${live#*@}
  is_digest "$dig" || fail 2 "라이브 $name 의 digest 고정이 sha256:<64 hex> 모양이 아니다($live) — 포탈에서 그 태그를 다시 릴리스한 뒤 다시"
  host=${img%%/*}; repo=${img#*/}; tag=${repo##*:}; repo=${repo%:*}
  # 「없다」는 v2 레지스트리 자신의 404 뿐이다(프록시·엉뚱한 서버의 404 는 모름 — 서버 쪽 registry.manifest_digest_lookup 과 같은 규칙).
  manifest_head "$host" "$repo" "$dig"
  case "$MH_CODE/$MH_V2" in
    200/*) ;;
    404/1) gone="$gone $name($repo@$(short "$dig"))"; continue ;;
    *) info "WARN $name: 고정한 digest $(short "$dig") 가 레지스트리에 있는지 모른다(HTTP $MH_CODE) — 고정은 유지한다" ;;
  esac
  manifest_head "$host" "$repo" "$tag"
  now=$MH_DIGEST; [ "$MH_CODE" = 200 ] || now=""
  if [ -z "$now" ]; then note=" (레지스트리의 $tag 가 지금 가리키는 digest 는 모름)"
  elif [ "$now" = "$dig" ]; then note=""
  else note=" — 레지스트리의 $tag 는 지금 $(short "$now")(다시 빌드됨): 새 빌드를 쓰려면 포탈에서 재배포(관리 → 릴리스)"; fi
  info "$name: $tag 을(를) 라이브 digest $(short "$dig") 로 고정 유지$note"
  # api·controller 는 initContainer migrate 도 같은 이미지다(포탈도 둘을 함께 patch 한다). migrate Job 은 라이브가 없다(적용 전에 지운다)
  # — 같은 dms 이미지인 dms-api 의 digest 를 쓴다.
  case "$name" in
    dms-agent) p=$(patch apps/v1 "$kind" "$name" "$img@$dig" "containers/$ctr") ;;
    dms-api) p=$(patch apps/v1 "$kind" "$name" "$img@$dig" "containers/$ctr" initContainers/migrate
                 patch batch/v1 Job dms-migrate "$img@$dig" containers/migrate) ;;
    *) p=$(patch apps/v1 "$kind" "$name" "$img@$dig" "containers/$ctr" initContainers/migrate) ;;
  esac
  pins="$pins$p
"
done
[ -z "$gone" ] || fail 1 "라이브가 고정한 digest 가 레지스트리에 없다(HTTP 404):$gone — 파드가 다른 노드에 다시 뜨면 pull 하지 못한다(같은 태그를 다시 빌드한 뒤 GC 했거나 이미지를 지웠다). 포탈 관리 → 릴리스에서 같은 태그를 재배포한 뒤 다시. 포탈도 쓸 수 없으면 ALLOW_UNPIN=1(태그만으로 적용)"
[ -n "$pins" ] || { printf '%s\n' "$DIR"; exit 0; }
mkdir -p "$OUT"
[ ! -f "$ABS/kube-context" ] || cp "$ABS/kube-context" "$OUT/"      # 가드가 같은 컨텍스트 고정을 본다
{ echo "# deploy/overlays/pin-images.sh 가 만든 래퍼 — ../../$BASE + 라이브의 digest 고정. 매 실행 새로 만든다(손으로 고치지 않는다·커밋하지 않는다)."
  printf 'apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources:\n  - ../../%s\npatches:\n%s' "$BASE" "$pins"; } > "$OUT/kustomization.yaml"
printf '%s\n' "$OUT"
