import type { FullConfig, Reporter, Suite, TestCase } from "@playwright/test/reporter";

// 실패한 시나리오가 있었는지를 globalTeardown 에 넘긴다(2026-12-25). teardown 은 결과를 인자로 받지 못해, 프로세스 둘이 살아 있으면
// 시나리오가 실패했어도 서버 로그를 지웠다 -- 간헐 500 의 원인을 세 번 놓쳤다(12-09·12-15·12-25). 리포터는 globalTeardown 과 같은
// 러너 프로세스에서 돌고 teardown 보다 먼저 불려 process.env 로 충분하다.
// DMS_E2E_FAILURES = 실패 수. "0" 은 **모든 시나리오가 끝났고 실패가 없다**는 뜻일 때만 싣는다. 값이 없으면 「모름」이고 teardown 은
// 지우지 않는다: 도중에 멈춘 실행(SIGINT -- Playwright 는 실패로 세지 않는다), 시나리오를 읽다가 난 오류(onBegin 전에 teardown 이
// 돈다), `--reporter=…` 로 이 리포터가 빠진 실행.
export default class FailureFlagReporter implements Reporter {
  private suite: Suite | undefined;
  private failures = 0;

  onBegin(_config: FullConfig, suite: Suite): void { this.suite = suite; this.publish(); }

  onTestEnd(test: TestCase): void {
    if (test.outcome() === "unexpected") this.failures += 1;
    this.publish();
  }

  // 시나리오 밖의 오류(워커 정리 실패 등) -- 이것도 러너를 비0 으로 끝낸다.
  onError(): void { this.failures += 1; this.publish(); }

  printsToStdio(): boolean { return false; }

  private publish(): void {
    const finished = this.suite?.allTests().every((t) => {
      const last = t.results[t.results.length - 1];
      return last !== undefined && last.status !== "interrupted";
    }) === true;
    if (this.failures > 0 || finished) process.env.DMS_E2E_FAILURES = String(this.failures);
    else delete process.env.DMS_E2E_FAILURES;
  }
}
