import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, test } from "vitest";
import { PolicyDialog } from "./PolicyDialog";
import type { Policy } from "../../lib/types";

// 정책 수정 창의 타임아웃 묶음 문구(2026-12-10 dms-k8s 7434e1c5 #5 이식). 사전 점검·실행 직전 재점검 파드는 정책과 무관한 고정
// 시한(stepper.PREFLIGHT_DEADLINE_SECONDS)이라, 미리보기 타임아웃은 미리보기에만 걸리고 scan(미리보기 없음)에는 쓰이지 않는다.
// scan 칸은 숨기지 않는다(사용자 승인 「권고대로」 -- 문구로만 말한다). 캡션의 「10분」과 상수의 짝은 백엔드
// tests/test_timeout_enforcement.py 가 묶는다.

const policy = (tool: string, preview: number | null): Policy => ({
  tool, max_nodes: 4, procs_per_node: 8, queue: "dms-data", default_priority: "mid", max_priority: "high",
  preview_timeout_seconds: preview, execution_timeout_seconds: 86400,
  enabled: 1, updated_at: "2026-12-10T00:00:00Z", updated_by: "admin",
});

async function openDialog(p: Policy) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><PolicyDialog policy={p} trigger={<button type="button">수정</button>} /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("button", { name: "수정" }));
  return screen.findByRole("group", { name: "타임아웃" });
}

test("타임아웃 캡션: 미리보기 타임아웃은 미리보기에만, scan 은 쓰지 않음, 사전 점검·재점검은 고정 10분", async () => {
  const group = await openDialog(policy("rm", 43200));
  const caption = within(group).getByText(/단계별 제한 시간/);
  expect(caption.textContent).toBe(
    "단계별 제한 시간(초)입니다 — 넘기면 작업이 TimedOut 으로 끝납니다. 미리보기 타임아웃은 미리보기에만 걸립니다(scan 은 미리보기가 "
    + "없어 쓰지 않습니다). 사전 점검·실행 직전 재점검은 이 값과 무관하게 10분입니다.");
});

test("scan 정책도 미리보기 타임아웃 칸을 숨기지 않는다(문구로만 안 쓰인다고 말한다)", async () => {
  const group = await openDialog(policy("scan", null));
  expect(within(group).getByRole("spinbutton", { name: "미리보기 타임아웃(초)" })).toHaveValue(null);
  expect(within(group).getByRole("spinbutton", { name: "실행 타임아웃(초)" })).toHaveValue(86400);
  expect(within(group).getByText(/scan 은 미리보기가 없어 쓰지 않습니다/)).toBeInTheDocument();
});
