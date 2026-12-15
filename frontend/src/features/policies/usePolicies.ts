import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiSend } from "../../lib/api";
import type { Policy } from "../../lib/types";
// enabled: 관리자 전용 API 라 비관리자 화면(단일 작업의 사용자 폼)에선 끈다 -- 켜 두면 사용자가 화면을
// 열 때마다 403 이 콘솔·서버 로그에 남는다(표시는 같다: 미조회 = 정책 숫자 없이 늘 참인 문장만). 배치 실행 설정 변경 창은
// 열릴 때만 켠다(usePolicies(open) -- 닫힌 창이 상세 화면마다 조회하지 않게).
export const usePolicies = (enabled = true) =>
  useQuery({ queryKey: ["policies"], queryFn: () => apiGet<Policy[]>("/api/admin/policies"), enabled });
// 배치 지정 상한 두 칸은 **필수 키**다(2026-12-15): 서버 PUT 은 이 두 칸만 「키 부재 = 지금 값 유지」(롤링 배포 중 옛 포탈 탭의
// 저장이 상한을 지우지 않게)라, 빈칸을 키 생략으로 보내면 지우기가 200 과 함께 조용히 무시된다 -- 늘 싣고 비움은 null 로 명시한다.
export interface PolicyBody {
  max_nodes: number; procs_per_node: number; queue: string;
  default_priority: string; max_priority: string;
  preview_timeout_seconds: number | null; execution_timeout_seconds: number;
  enabled: boolean;
  override_max_nodes: number | null; override_max_procs_per_node: number | null;
}
export const useUpsertPolicy = () => {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (v: { tool: string; body: PolicyBody }) =>
    apiSend<Policy>("PUT", `/api/admin/policies/${v.tool}`, v.body),
    // 저장 응답이 보낸 값과 달라도(배포 중 옛 서버 — PolicyDialog 가 창을 닫지 않고 말한다) 목록은 서버 진실로 다시 읽는다.
    onSuccess: () => qc.invalidateQueries({ queryKey: ["policies"] }) });
};
