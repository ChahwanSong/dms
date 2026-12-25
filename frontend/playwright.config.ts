import { defineConfig } from "@playwright/test";

// e2e 러너 설정.
export default defineConfig({
  testDir: "./e2e",
  // 풀스택 부팅·시드. setup 이 throw 하면 스위트는 한 건도 돌지 않고 러너가
  // 비0 으로 죽는다 -- 부팅 실패를 skip 으로 눙치지 않기 위한 배선이다.
  globalSetup: "./e2e/harness/global-setup.ts",
  globalTeardown: "./e2e/harness/global-teardown.ts",
  workers: 1,
  fullyParallel: false, // 단일 sqlite 상태를 공유하므로 병렬 금지
  retries: 0, // 플레이크를 재시도로 숨기지 않는다
  // CI 가 없어 `npm run test:e2e` 수기 실행이 유일한 게이트다 --
  // 남겨진 test.only 하나가 스위트를 1건으로 줄이고도 초록이 되는 걸 막는다.
  forbidOnly: true,
  timeout: 60_000,
  // failure-flag: 실패한 시나리오가 있으면 teardown 이 서버 로그를 지우지 않게 알린다(그 파일 머리 주석).
  reporter: [["list"], ["./e2e/harness/failure-flag.ts"]],
  outputDir: "./test-results",
  use: {
    baseURL: "http://127.0.0.1:8093",
    // 시스템 크롬을 쓴다 -- 브라우저 다운로드 0 이 이 슬라이스의 계약이다.
    channel: process.env.DMS_E2E_BROWSER_CHANNEL ?? "chrome",
    headless: true, // 이 개발 환경은 헤드리스다
    viewport: { width: 1280, height: 800 },
    trace: "retain-on-failure",
  },
});
