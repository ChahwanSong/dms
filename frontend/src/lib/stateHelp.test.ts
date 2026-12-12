// 단계·상태 설명 문구 규칙(2026-10-12). 키가 서버 상태 목록과 같은지는 백엔드 tests/test_state_help_contract.py 가 고정한다.
import { expect, test } from "vitest";
import { STATE_HELP, batchStateHelp, jobStateHelp, requestStateHelp, stageHelp, stoppedChildHelp } from "./stateHelp";

const STATE_NAMES = ["Pending", "Planned", "Running", "Succeeded", "Failed", "Rejected", "Cancelled", "Conflict",
  "Preflight", "PreviewRunning", "ConfirmPending", "Executing", "TimedOut", "PreviewExpired", "Previewing",
  "PreviewReady", "Completed", "Queued", "Materialized", "Cancelling", "Deleting", "Pausing", "Paused", "Stopped"];

const allTexts = (): string[] => Object.values(STATE_HELP).flatMap((t) => Object.values(t as Record<string, string>));

test("문구: 비어 있지 않은 한 줄, 길이 상한, 영문 상태명 없음(e2e 정확 일치·행 수렴 단언 보호)", () => {
  for (const text of allTexts()) {
    expect(text.trim().length).toBeGreaterThan(0);
    expect(text).not.toMatch(/\n/);
    expect(text.length).toBeLessThanOrEqual(110);
    for (const name of STATE_NAMES) expect(text).not.toMatch(new RegExp(`\\b${name}\\b`));
  }
});

test("모르는 상태는 null(설명을 지어내지 않는다), 배치 자식의 컨펌 대기는 배치 확인 문구", () => {
  expect(requestStateHelp("Weird")).toBeNull();
  expect(jobStateHelp("Weird")).toBeNull();
  expect(batchStateHelp("Weird")).toBeNull();
  expect(jobStateHelp("ConfirmPending")).toMatch(/「컨펌하기」/);
  expect(jobStateHelp("ConfirmPending", { batchChild: true })).toMatch(/「배치 확인」/);
  expect(jobStateHelp("Executing", { batchChild: true })).toBe(jobStateHelp("Executing"));   // 나머지는 같다
});

test("일시중단(2026-12-12): 배치 두 상태의 설명이 있고, 꺼진 자식은 취소와 다른 말을 한다", () => {
  expect(batchStateHelp("Pausing")).toMatch(/진행 중이던 항목의 작업을 종료/);
  expect(batchStateHelp("Paused")).toMatch(/「재시작」하기 전에는/);
  for (const k of ["request", "job"] as const) {
    expect(stoppedChildHelp(k)).toMatch(/배치를 일시중단해/);
    expect(stoppedChildHelp(k)).not.toMatch(/취소/);
    expect(stoppedChildHelp(k)).toMatch(/일부 변경이 이미 반영됐을 수 있/);
  }
});

test("단계 설명은 흐름을 따른다(scan 은 미리보기 언급 없음)", () => {
  expect(stageHelp("pre", "scan")).not.toMatch(/미리보기/);
  expect(stageHelp("pre", "previewed")).toMatch(/미리보기/);
  expect(stageHelp("exec", "scan")).toMatch(/사용량/);
  // 소요가 스케줄 대기를 포함한다는 안내는 sync·rm 실행에도(2026-11-11 -- 예전엔 scan 에만 있었다)
  expect(stageHelp("exec", "scan")).toMatch(/스케줄 대기/);
  expect(stageHelp("exec", "previewed")).toMatch(/스케줄 대기/);
  expect(stageHelp("gate", "previewed", { batchChild: true })).toMatch(/배치 확인/);
  // 미리보기 생략 승인 잡(d54 실증 nit ③): 구획 ① 은 사전 점검만 -- 「미리보기를 계산합니다」가 아니라 건너뛴다고 말한다
  expect(stageHelp("pre", "previewed", { previewOmitted: true })).toMatch(/미리보기 생략 배치의 항목이라 미리보기\(dry-run\)와 작업 컨펌 없이/);
  expect(stageHelp("pre", "previewed", { previewOmitted: true })).not.toMatch(/계산합니다/);
  expect(stageHelp("pre", "scan", { previewOmitted: true })).toBe(stageHelp("pre", "scan"));
});
