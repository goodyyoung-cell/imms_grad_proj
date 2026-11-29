// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, mockMode } from "../api/client";
import { mockRequest, resetMock } from "../api/mock";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { CallPanel } from "../components/CallPanel";
import { MetricsPanel } from "../components/MetricsPanel";
import { ToastProvider } from "../toast";
import type { CallTask, Message } from "../types";

beforeEach(() => { mockMode.set(true); resetMock(); });
afterEach(() => cleanup());

const wrap = (ui: React.ReactElement) => render(<MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter>);

describe("승인 패널", () => {
  it("근거를 보여 주고 승인 버튼으로 승인한다", async () => {
    const [m] = (await mockRequest<{ messages: Message[] }>("GET", "/admin/messages")).messages;
    const done = vi.fn();
    wrap(<ApprovalPanel message={m} onDecided={done} />);
    await screen.findByText("이 메일의 근거");
    expect(screen.getAllByText("AI 초안").length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: /승인·발송/ }));
    await waitFor(() => expect(done).toHaveBeenCalledWith("approved"));
  });

  it("본문을 고치면 수정본으로 승인한다", async () => {
    const [m] = (await mockRequest<{ messages: Message[] }>("GET", "/admin/messages")).messages;
    const done = vi.fn();
    wrap(<ApprovalPanel message={m} onDecided={done} />);
    await userEvent.click(screen.getByRole("button", { name: "수정" }));
    await userEvent.type(screen.getByLabelText("메일 본문 수정"), " 추가 문장");
    await userEvent.click(screen.getByRole("button", { name: /수정본으로 승인/ }));
    await waitFor(() => expect(done).toHaveBeenCalledWith("edited"));
  });

  it("반려는 사유를 골라야 확정할 수 있다", async () => {
    const [m] = (await mockRequest<{ messages: Message[] }>("GET", "/admin/messages")).messages;
    const done = vi.fn();
    wrap(<ApprovalPanel message={m} onDecided={done} />);
    await userEvent.click(screen.getByRole("button", { name: "반려" }));
    const confirm = screen.getByRole("button", { name: "반려 확정" });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    await userEvent.selectOptions(screen.getByRole("combobox"), "tone");
    await userEvent.click(confirm);
    await waitFor(() => expect(done).toHaveBeenCalledWith("rejected"));
  });
});

describe("승인 패널의 가설과 소식 반영", () => {
  const pending = async (company: string) =>
    (await mockRequest<{ messages: Message[] }>("GET", "/admin/messages")).messages.find((m) => m.lead?.company_name === company)!;
  const BOX = "에이전트의 가설(출처로 확인되지 않음)";
  const SKIPPED = /HR 관련 소식이 없어 생략했습니다/;

  it("가설이 있으면 사실과 따로 박스로 보이고, 소식 반영 제목이 없으면 생략 이유를 알린다. 옛 초안에는 아무것도 덧붙지 않는다", async () => {
    wrap(<ApprovalPanel message={await pending("알테오젠")} />);
    await screen.findByText("이 메일의 근거");
    expect(screen.getByText(BOX)).toBeTruthy();
    expect(screen.getByText(/합병 이후 법인별로 나뉜 인사정보/)).toBeTruthy();
    expect(screen.queryByText(SKIPPED)).toBeNull();
    cleanup();

    wrap(<ApprovalPanel message={await pending("에코프로비엠")} />);
    await screen.findByText("이 메일의 근거");
    expect(screen.getByText(BOX)).toBeTruthy();
    expect(screen.getByText(SKIPPED)).toBeTruthy();
    cleanup();

    wrap(<ApprovalPanel message={await pending("삼양식품")} />);
    await screen.findByText("이 메일의 근거");
    expect(screen.getByText(/소식 반영 제목을 만들지 않았습니다/)).toBeTruthy();
    expect(screen.queryByText(SKIPPED)).toBeNull();
    cleanup();

    wrap(<ApprovalPanel message={await pending("LG에너지솔루션")} />);
    await screen.findByText("이 메일의 근거");
    expect(screen.queryByText(BOX)).toBeNull();
    expect(screen.queryByText(SKIPPED)).toBeNull();
  });
});

describe("전화 패널", () => {
  it("결과를 고르면 다음에 일어날 일을 알려 주고 기록한다", async () => {
    const [c] = (await mockRequest<{ calls: CallTask[] }>("GET", "/admin/calls")).calls;
    const done = vi.fn();
    wrap(<CallPanel call={c} onDone={done} />);
    const submit = screen.getByRole("button", { name: "결과 기록" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByRole("radio", { name: "관심 있음" }));
    expect(screen.getByText(/인계 요약이 만들어집니다/)).toBeTruthy();
    await userEvent.click(submit);
    await waitFor(() => expect(done).toHaveBeenCalled());
  });

  it("연락 거부는 한 번 더 확인한다", async () => {
    const [c] = (await mockRequest<{ calls: CallTask[] }>("GET", "/admin/calls")).calls;
    const done = vi.fn();
    wrap(<CallPanel call={c} onDone={done} />);
    await userEvent.click(screen.getByRole("radio", { name: "연락 거부" }));
    await userEvent.click(screen.getByRole("button", { name: "기록" }));
    expect(done).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /연락 거부로 기록하고 중단/ }));
    await waitFor(() => expect(done).toHaveBeenCalled());
  });
});

describe("평가 지표 화면", () => {
  it("시간 절감 요약과 과제별 절감률을 보여 주고 가상 추정임을 알린다", async () => {
    wrap(<MetricsPanel />);
    await screen.findByText("AI 에이전트의 시간 절감");
    expect(screen.getByText(/사람 수작업 시간은 가상 추정입니다\. 실측으로 교체 예정/)).toBeTruthy();
    expect(screen.getAllByText("리드 100건당 절감 시간").length).toBeGreaterThan(0);
    const table = document.querySelector(".saving-table") as HTMLElement;
    const row = within(table).getByText("기업 리서치", { selector: "td" }).closest("tr")!;
    expect(row.textContent).toContain("%");
    expect(screen.getByText("사람 수작업 (가상 추정)")).toBeTruthy();
  });

  it("옛 백엔드 응답(절감 필드 없음)이면 요약 카드 없이 기존 표만 보여 준다", async () => {
    vi.spyOn(api, "metrics").mockResolvedValue({ rows: [["승인", "결정 수", 4]] as unknown as string[][] });
    wrap(<MetricsPanel />);
    await screen.findByText("결정 수");
    expect(screen.queryByText("AI 에이전트의 시간 절감")).toBeNull();
    vi.restoreAllMocks();
  });
});
