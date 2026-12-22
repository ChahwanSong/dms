import { expect, test } from "vitest";
import { TOOL_INFO, numText, secondsText } from "./policyText";

test.each([
  [1, "1초"], [59, "59초"], [60, "1분"], [600, "10분"], [3600, "1시간"], [43200, "12시간"], [86400, "1일"],
  [259200, "3일"], [93784, "1일 2시간 3분 4초"], [86401, "1일 1초"],
])("secondsText(%i) = %s (0 인 단위는 뺀다)", (n, text) => { expect(secondsText(n)).toBe(text); });

test("저장 규칙(1 이상) 밖의 값도 빈 글자가 되지 않는다", () => {
  expect(secondsText(0)).toBe("0초");
  expect(secondsText(-5)).toBe("-5초");
});

test("numText 는 천 단위로 끊는다", () => {
  expect(numText(8)).toBe("8");
  expect(numText(2147483647)).toBe("2,147,483,647");
});

test("rm 의 용도는 단건과 배치를 나눠 말한다(배치는 미리보기 생략을 켤 수 있다 -- 2026-12-08)", () => {
  expect(TOOL_INFO.rm.help).toBe("대상 디렉토리를 병렬로 지웁니다 — 단건은 미리보기를 확인한 뒤에만 실행되고, 배치는 자동 실행이나 "
    + "미리보기 생략을 켤 수 있습니다.");
});
