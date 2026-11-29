import { beforeEach, describe, expect, it } from "vitest";
import { mockRequest, resetMock } from "../api/mock";
import { baselineNotice, fmtCell, fmtHours, fmtPct, fmtSpan, manualHeader, savedOf, timeSaving, VIRTUAL_NOTICE } from "../lib/timeSaving";
import type { Baseline, Metrics } from "../types";

describe("시간 절감 계산", () => {
  it("수작업 대비 절감 초와 비율을 구한다", () => {
    expect(savedOf(600, 150)).toEqual({ savedS: 450, savedPct: 0.75 });
    expect(savedOf(100, 0)).toEqual({ savedS: 100, savedPct: 1 });
  });

  it("AI 보조가 더 느리면 음수이고 비교할 값이 없거나 수작업이 0 이하이면 null이다", () => {
    expect(savedOf(100, 150)).toEqual({ savedS: -50, savedPct: -0.5 });
    expect(savedOf(null, 10)).toEqual({ savedS: null, savedPct: null });
    expect(savedOf(10, null)).toEqual({ savedS: null, savedPct: null });
    expect(savedOf(0, 10)).toEqual({ savedS: null, savedPct: null });
  });

  it("백엔드가 준 값이 있으면 그것을 쓴다", () => {
    expect(savedOf(600, 150, { saved_s: 1, saved_pct: 0.1 })).toEqual({ savedS: 1, savedPct: 0.1 });
    expect(savedOf(600, 150, { saved_s: null, saved_pct: null })).toEqual({ savedS: 450, savedPct: 0.75 });
  });
});

describe("시간 절감 표시", () => {
  it("초, 분, 시간으로 읽기 쉽게 바꾼다", () => {
    expect(fmtSpan(45)).toBe("45초");
    expect(fmtSpan(600)).toBe("10.0분");
    expect(fmtSpan(7200)).toBe("2.0시간");
    expect(fmtSpan(-600)).toBe("-10.0분");
    expect(fmtSpan(null)).toBe("-");
  });

  it("비율은 음수도 그대로 보여 주고 값이 없으면 줄표를 쓴다", () => {
    expect(fmtPct(0.9674)).toBe("97%");
    expect(fmtPct(-0.25)).toBe("-25%");
    expect(fmtPct(null)).toBe("-");
    expect(fmtHours(74.17)).toBe("74.2시간");
    expect(fmtHours(undefined)).toBe("-");
  });

  it("평가 지표 행의 긴 소수는 두 자리로 줄이고 문자열은 그대로 둔다", () => {
    expect(fmtCell(0.96742)).toBe("0.97");
    expect(fmtCell(1500)).toBe("1500");
    expect(fmtCell("38초")).toBe("38초");
    expect(fmtCell(null)).toBe("-");
  });

  it("측정값만 있으면 안내 없이 수작업 열 머리말에 측정이라고 적는다", () => {
    expect(baselineNotice("virtual")).toBe(VIRTUAL_NOTICE);
    expect(VIRTUAL_NOTICE).toContain("사람 수작업 시간은 가상 추정입니다. 실측으로 교체 예정");
    expect(baselineNotice("mixed")).toContain("가상 추정이 섞여");
    expect(baselineNotice("measured")).toBeNull();
    expect(baselineNotice(null)).toBeNull();
    expect(baselineNotice(undefined)).toBeNull();
    expect(manualHeader("virtual")).toContain("가상 추정");
    expect(manualHeader("measured")).toBe("사람 수작업 (측정)");
  });
});

describe("평가 지표 응답에서 절감 값 뽑기", () => {
  const compare = [
    { task: "research", label: "기업 리서치", manual_n: 5, manual_median_s: 1500, agent_median_s: 25, review_median_s: null, ai_assisted_s: 25, speedup: 60 },
    { task: "handoff", label: "인계 요약", manual_n: 0, manual_median_s: null, agent_median_s: null, review_median_s: null, ai_assisted_s: null, speedup: null },
  ];

  it("옛 백엔드 응답(비교 자료 없음)이면 null이라 카드를 그리지 않는다", () => {
    expect(timeSaving({ rows: [["승인", "결정 수", "4"]] })).toBeNull();
    expect(timeSaving(undefined)).toBeNull();
  });

  it("saved 필드가 없는 응답도 수작업과 AI 보조 시간으로 계산해 보여 준다", () => {
    const t = timeSaving({ rows: [], compare, per_lead: { manual_s: 2760, ai_s: 90, manual_per_hour: 1.3, ai_per_hour: 40 } })!;
    expect(t.rows[0].savedS).toBe(1475);
    expect(t.rows[0].savedPct).toBeCloseTo(1 - 25 / 1500);
    expect(t.rows[1].savedPct).toBeNull();
    expect(t.hero!.savedPct).toBeCloseTo(1 - 90 / 2760);
    expect(t.hero!.hoursPer100).toBeCloseTo((2670 * 100) / 3600);
    expect(t.source).toBeNull();
    expect(t.notice).toBeNull();
  });

  it("per_lead가 없으면 요약 값은 비우고 표만 남기며 출처에 따라 안내를 붙인다", () => {
    const m: Metrics = { rows: [], compare, per_lead: null, baseline: { source: "virtual", n: 25 } };
    const t = timeSaving(m)!;
    expect(t.hero).toBeNull();
    expect(t.rows).toHaveLength(2);
    expect(t.notice).toBe(VIRTUAL_NOTICE);
  });
});

describe("모의 서버의 시간 절감 지표", () => {
  beforeEach(() => resetMock());

  it("측정 기준으로 절감 지표를 돌려준다", async () => {
    const m = await mockRequest<Metrics>("GET", "/admin/metrics");
    expect(m.baseline).toEqual({ source: "measured", n: 25 });
    expect(m.per_lead!.manual_s).toBe(2760);
    expect(m.per_lead!.saved_pct!).toBeGreaterThan(0.9);
    expect(m.per_lead!.hours_saved_per_100_leads!).toBeGreaterThan(70);
    const c = Object.fromEntries(m.compare!.map((x) => [x.task, x]));
    expect(c.research.saved_pct!).toBeGreaterThan(0.9);
    expect(c.handoff.saved_pct).toBeNull();
    expect(m.rows.some((r) => r[0] === "수작업 기준" && r[2] === "측정")).toBe(true);
  });

  it("가정한 값 기록을 더하면 출처가 혼합으로 바뀌고 기준 통계도 따라간다", async () => {
    await mockRequest("POST", "/admin/baseline", { task: "draft", minutes: 20, label: "가상 추정 삼양식품 첫 메일" });
    const m = await mockRequest<Metrics>("GET", "/admin/metrics");
    expect(m.baseline).toEqual({ source: "mixed", n: 26 });
    const b = await mockRequest<Baseline>("GET", "/admin/baseline");
    expect(b.stats.draft.n).toBe(6);
    await expect(mockRequest("POST", "/admin/baseline", { task: "nope", minutes: 5 })).rejects.toMatchObject({ status: 400 });
  });
});
