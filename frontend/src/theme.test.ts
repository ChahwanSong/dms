import config from "../tailwind.config";
// 슬라이스 31: 화면은 hex 를 모른다(전부 토큰 경유) -- 토큰이 지워지면 tailwind 는
// 클래스를 조용히 생성하지 않아 화면이 무색으로 깨진다. 존재를 여기서 못 박는다.
// 값은 문자열이거나(평면 토큰) 객체다(stage 묶음) -- 존재만 본다.
const colors = (config.theme?.extend?.colors ?? {}) as Record<string, unknown>;
for (const key of ["accent", "accenthover", "navy", "infobg", "panel", "line",
                   "ok", "okbg", "bad", "badbg", "busy", "busybg", "attn", "attnbg", "warn", "warnink", "stopped",
                   "canvas", "surface", "ink", "muted"]) {
  test(`토큰 ${key} 가 팔레트에 있다`, () => expect(colors[key]).toBeTruthy());
}
// 배치 사유 요약(2026-12-09)의 「거부」 채움·아이콘은 값까지 못 박는다: 근거가 대비 수치다(warn 은 dataviz 검증기로 bad 와 정상 시각
// ΔE 22 이상인 노랑 -- attn 의 앰버 #b54708 로 되돌리면 실패 빨강과 갈리지 않는다; warnink 는 흰 바탕 4.77:1 로 비글자 그래픽 3:1 을
// 넘는다 -- warn 자체(2.05:1)를 아이콘에 쓰면 그 하한 아래다). 존재만 보면 색이 바뀌어도 시험이 모른다(2026-12-09 리뷰).
test("토큰 warn·warnink 는 사유 요약의 대비 근거가 된 값 그대로다", () => {
  expect(colors.warn).toBe("#f2a600");
  expect(colors.warnink).toBe("#946c00");
  expect(colors.warn).not.toBe(colors.attn);
});
// 큐 흐름 히어로(2026-10-16) 단계 파스텔 -- 면과 짝 잉크가 함께 있어야 한다(QueueFlowHero 의 SKIN 맵이 둘 다 쓴다).
const stage = colors.stage as Record<string, string>;
for (const key of ["batch", "planning", "pickup", "preflight", "volcano", "running", "done", "confirm"]) {
  test(`단계 토큰 stage-${key}·stage-${key}-ink 가 팔레트에 있다`, () => {
    expect(stage[key]).toBeTruthy();
    expect(stage[`${key}-ink`]).toBeTruthy();
  });
}
