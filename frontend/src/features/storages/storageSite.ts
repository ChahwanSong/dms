import type { Storage } from "../../lib/types";

// 스토리지 Site(위치, 2026-12-22 사용자 요청 「스토리지를 등록할 때, Site (위치) 를 필수적으로 같이 등록하게 할것」). 서버 정규화·검증
// (repositories/storages.normalize_site)의 즉답용 미러다 -- 진짜 판정은 서버 422(storage_site_required · invalid_storage_site).
// 대소문자는 구별한다(서버와 같다): 화면이 「거의 같은 Site 가 이미 있다」고 알려 줄 뿐 조용히 바꾸지 않는다.

/** 서버 상한(글자 수 = 코드 포인트 -- Python len 과 같게 센다). */
export const SITE_MAX = 64;

/** 앞뒤 공백 제거 · 안쪽 연속 공백은 한 칸 · 유니코드 NFC. 바디에는 이 값을 싣는다(화면이 보여 준 것과 저장되는 것이 같게). */
export const normalizeSite = (raw: string): string => raw.normalize("NFC").trim().replace(/\s+/gu, " ");

// 유니코드 분류 C*(제어·서식 -- 폭 없는 문자 포함)와 줄·문단 구분자. 눈에 안 보이는 글자가 섞이면 같아 보이는 Site 둘이 생긴다.
const HIDDEN = /[\p{C}\p{Zl}\p{Zp}]/u;

/** 저장할 수 없는 까닭(서버 사유 코드 그대로 -- 문구는 REASON_MESSAGES 한 벌). null = 저장할 수 있다. */
export function siteProblem(raw: string): "storage_site_required" | "invalid_storage_site" | null {
  const trimmed = raw.normalize("NFC").trim();
  if (trimmed === "") return "storage_site_required";
  // 숨은 글자는 공백을 접기 **전에** 본다 -- 안쪽 탭·줄바꿈을 말없이 한 칸으로 바꿔 통과시키지 않는다(서버도 공백 문자 Zs 만 접는다).
  if (HIDDEN.test(trimmed) || [...normalizeSite(raw)].length > SITE_MAX) return "invalid_storage_site";
  return null;
}

/** 행의 Site. null = 「미지정」(이 칸 이전에 등록된 행의 NULL·옛 서버의 키 없음·빈칸) -- 서버도 그 행에는 Site 쌍 한도를 찾지 않는다. */
export function siteOf(s: Pick<Storage, "site">): string | null {
  return typeof s.site === "string" && s.site.trim() !== "" ? s.site : null;
}

/** 등록된 Site 이름(중복 없이, 가나다·ABC 순). */
export const knownSites = (storages: readonly Pick<Storage, "site">[]): string[] =>
  [...new Set(storages.map(siteOf).filter((v): v is string => v !== null))].sort((a, b) => a.localeCompare(b, "ko"));

const loose = (v: string) => normalizeSite(v).toLowerCase().replace(/ /g, "");

/** 대소문자·공백만 다른 기존 Site(오타로 같은 곳이 둘이 되는 것을 막는 안내용 -- 저장은 막지 않는다). 똑같은 이름이 이미 있으면 그것을
 *  쓰는 것이라 null. */
export function similarSite(raw: string, sites: readonly string[]): string | null {
  const v = normalizeSite(raw);
  if (v === "" || sites.includes(v)) return null;
  return sites.find((s) => loose(s) === loose(v)) ?? null;
}
