import { describe, expect, test } from "vitest";
import { knownSites, normalizeSite, similarSite, siteOf, siteProblem } from "./storageSite";

describe("Site(위치) 규칙 -- 서버 normalize_site 의 화면 미러", () => {
  test("정규화: 앞뒤 공백 제거 · 안쪽 연속 공백 한 칸 · NFC(자모 분리 입력도 같은 이름)", () => {
    expect(normalizeSite("  본사   3층 ")).toBe("본사 3층");
    expect(normalizeSite("본사\u3000A동")).toBe("본사 A동");            // 전각 공백
    expect(normalizeSite("본사".normalize("NFD"))).toBe("본사");
    expect(normalizeSite("DC1")).not.toBe(normalizeSite("dc1"));        // 대소문자는 그대로
  });

  test("저장할 수 없는 까닭: 빈칸 · 64자 초과 · 숨은 글자", () => {
    for (const v of ["", "   ", "\u3000"]) expect(siteProblem(v)).toBe("storage_site_required");
    expect(siteProblem("가".repeat(64))).toBeNull();
    expect(siteProblem("가".repeat(65))).toBe("invalid_storage_site");
    expect(siteProblem("😀".repeat(64))).toBeNull();                    // 코드 포인트로 센다(UTF-16 단위가 아니다)
    expect(siteProblem(`  ${"a".repeat(64)}  `)).toBeNull();            // 앞뒤 공백은 저장되지 않는다
    for (const v of ["DC\n1", "DC\t1", "DC\u200b1", "DC\u20281", "DC\u0000"]) expect(siteProblem(v)).toBe("invalid_storage_site");
    for (const v of ["본사", "DC1/A동", "서울 (본관)", "us-east-1"]) expect(siteProblem(v)).toBeNull();
  });

  test("행의 Site: null·부재·빈칸은 미지정(null)", () => {
    expect(siteOf({ site: "본사" })).toBe("본사");
    for (const s of [{}, { site: null }, { site: "" }, { site: "  " }]) expect(siteOf(s)).toBeNull();
  });

  test("등록된 Site 는 중복·미지정 없이 정렬, 대소문자만 다른 것은 따로 센다", () => {
    expect(knownSites([{ site: "본사" }, { site: "DC2" }, { site: null }, { site: "본사" }, { site: "dc2" }]))
      .toHaveLength(3);
    expect(knownSites([{ site: "본사" }, { site: "가산" }, {}])).toEqual(["가산", "본사"]);
  });

  test("대소문자·공백만 다른 기존 Site 를 찾는다 — 똑같으면(정규화 뒤) 안내 없음", () => {
    const sites = ["DC1", "본사 A동"];
    expect(similarSite("dc1", sites)).toBe("DC1");
    expect(similarSite("DC 1", sites)).toBe("DC1");
    expect(similarSite("본사A동", sites)).toBe("본사 A동");
    for (const v of ["DC1", " DC1 ", "본사  A동", "DC2", "", "  "]) expect(similarSite(v, sites)).toBeNull();
  });
});
