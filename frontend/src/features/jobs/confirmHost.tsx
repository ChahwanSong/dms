import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import type { DataJob } from "../../lib/types";
import { Button } from "../../components/ui/Button";
import { ConfirmDialog } from "./ConfirmDialog";

// 요청 상세의 컨펌 창 한 자리(2026-12-09 사용자 요청 -- 「「컨펌하러 가기」가 왜 필요한지 모르겠다, 맨 위에 「컨펌하기」 하나면
// 된다」). 예전엔 배너가 관문 줄로 스크롤만 하고(「컨펌하러 가기」) 창은 관문 줄의 「작업 컨펌」에만 있었다 -- 창을 배너에 두면
// 폴링으로 다른 잡이 실패해 배너 초점이 옮겨 갈 때 열어 둔 창이 통째로 사라졌기 때문이다(리뷰 N5).
//
// 지금은 창을 **트리거와 떼어** 페이지에 하나만 그린다: 「컨펌하기」(배너든 관문 줄이든)는 잡 id 를 여기 맡길 뿐이고, 창은 그
// 잡이 컨펌 대기(비배치)인 동안 이 자리에 머문다 -- 트리거가 배너에서 관문 줄로 옮겨 가거나 사라져도(초점 변경) 열린 창은 그대로다.
// 잡이 컨펌 대기를 떠나면(컨펌 성공·다른 탭의 컨펌·만료·취소) 창이 닫힌다(예전 관문 줄의 창과 같다).
//
// 배치 자식은 단건 컨펌을 못 한다(서버 409 batch_child_confirm_via_batch) -- 트리거도 없지만(requestOutcome.confirmOwner 가 "none")
// 여기서도 한 번 더 막는다.

type OpenConfirm = (jobId: string, opener: HTMLElement | null) => void;
const ConfirmHostContext = createContext<OpenConfirm | null>(null);

export function ConfirmHostProvider({ jobs, batchChild, resultOwner = null, children }: {
  jobs: DataJob[] | null; batchChild: boolean;
  /** sync 결과 소유 한 줄(요청 상세 「목적지 소유」와 같은 값 -- requestSpec.ownership). null = 모름(창에서 줄 생략). */
  resultOwner?: string | null;
  children: ReactNode;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  // 창을 연 버튼. 닫힐 때 포커스를 돌려줄 곳이다 -- 창에 Radix 트리거가 없어(트리거와 떼었다) Radix 가 스스로 돌려주지 못한다.
  const opener = useRef<HTMLElement | null>(null);
  const job = openId !== null && !batchChild
    ? (jobs ?? []).find((j) => j.job_id === openId && j.state === "ConfirmPending") ?? null
    : null;
  // 잡이 컨펌 대기를 떠나 창이 사라졌으면 낡은 id 도 비운다.
  useEffect(() => { if (openId !== null && job === null) setOpenId(null); }, [openId, job]);
  const open = useCallback<OpenConfirm>((jobId, el) => { opener.current = el; setOpenId(jobId); }, []);
  return (
    <ConfirmHostContext.Provider value={open}>
      {children}
      {job && (
        <ConfirmDialog job={job} resultOwner={resultOwner} open
                       onOpenChange={(o) => { if (!o) setOpenId(null); }}
                       onCloseAutoFocus={(e) => {
                         // 연 버튼이 아직 화면에 있으면 그리로. 초점이 바뀌어 버튼이 배너에서 관문 줄로 옮겨 갔으면(잡이 여럿인
                         // 요청 -- 픽스처·변조에서만) 같은 잡의 지금 「컨펌하기」로, 그것도 없으면 브라우저 기본값. 컨펌 성공 뒤엔
                         // 잡이 실행으로 넘어가며 그 버튼도 곧 사라진다.
                         e.preventDefault();
                         const el = opener.current;
                         const target = el && el.isConnected ? el
                           : Array.from(document.querySelectorAll<HTMLElement>("[data-confirm-job]"))
                             .find((b) => b.dataset.confirmJob === job.job_id);
                         target?.focus();
                       }} />
      )}
    </ConfirmHostContext.Provider>
  );
}

/** 「컨펌하기」 -- 그 잡의 컨펌 창을 연다. ConfirmHostProvider 밖(JobStages 단독 렌더)에선 그리지 않는다(창을 열 자리가 없다). */
export function ConfirmButton({ jobId, variant = "primary" }: { jobId: string; variant?: "primary" | "ghost" }) {
  const open = useContext(ConfirmHostContext);
  if (open === null) return null;
  // aria-haspopup: Radix 트리거가 주던 「창을 연다」 신호를 그대로 둔다(창과 떼며 트리거가 아니게 됐다).
  return (
    <Button variant={variant} aria-haspopup="dialog" data-confirm-job={jobId}
            onClick={(e) => open(jobId, e.currentTarget)}>컨펌하기</Button>
  );
}
