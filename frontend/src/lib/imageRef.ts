// 컨테이너 이미지 글자를 가르는 한 곳(2026-12-12 -- 백엔드 dms/image_ref.py 의 거울). 릴리스가 `<repo>:<tag>@sha256:<64hex>` 로
// 고정되면서 「마지막 콜론 뒤 = 태그」로 읽던 곳들이 digest 를 태그로 읽는다 -- 화면은 여기만 거친다.
export interface ImageRef { repo: string; tag: string | null; digest: string | null }

/** `<reg>:5000/<repo>:<tag>@sha256:<hex>` → 조각. 태그 구분 콜론은 **마지막 `/` 뒤**에서만 찾는다 -- 레지스트리 포트의
 *  콜론(`reg:5000/dms/dms-api`)을 태그로 읽지 않게. 태그·digest 가 없으면 null(빈 문자열 아님 -- 모르는 것을 지어내지 않는다). */
export function splitImageRef(image: string): ImageRef {
  const name = withoutDigest(image);
  const digest = image.slice(name.length + 1) || null;
  const colon = name.indexOf(":", name.lastIndexOf("/") + 1);
  return colon === -1 ? { repo: name, tag: null, digest }
    : { repo: name.slice(0, colon), tag: name.slice(colon + 1) || null, digest };
}

/** digest 를 뗀 글자(`<repo>:<tag>`) -- 71자 digest 가 좁은 칸·문장을 덮지 않게. digest 는 따로(shortDigest) 보인다. */
export function withoutDigest(image: string): string {
  const at = image.indexOf("@");
  return at === -1 ? image : image.slice(0, at);
}

/** 드리프트 비교용: 같은 repo:tag 인가. 동봉 매니페스트엔 digest 가 없어 글자 그대로 비교하면 고정된 배포본이 늘 드리프트다.
 *  태그가 없는 쪽이 있으면 같다고 하지 않고 글자 그대로 비교한다(태그 없는 두 참조가 digest 만 다른 경우를 같다고 하지 않게). */
export function sameRepoTag(a: string, b: string): boolean {
  const x = splitImageRef(a);
  const y = splitImageRef(b);
  if (x.tag === null || y.tag === null) return a === b;
  return x.repo === y.repo && x.tag === y.tag;
}

/** 화면에 보일 짧은 digest -- `sha256:` + 앞 12자(docker·kubectl 관례). sha256 이 아니면 원문(잘라 속이지 않는다). */
export function shortDigest(digest: string): string {
  return /^sha256:[0-9a-f]{64}$/.test(digest) ? digest.slice(0, "sha256:".length + 12) : digest;
}
