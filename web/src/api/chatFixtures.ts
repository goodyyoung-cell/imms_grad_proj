// 소식 기반 초안과 피드백 메모리용 모의 데이터. fixtures.json(실제 응답 일부)의 승인 대기 메일에 후보 제목, 소재, 가설, 반영한 피드백을 덧붙인다.
// 회사는 fixtures.json과 같은 상장사, 담당자·연락처는 가상이다. HR 관련 소식이 없는 메일은 소식 반영 제목을 만들지 않는다.
import type { FeedbackApplied, FeedbackNote, Hook, Industry, LeadDetail, Message, SubjectChoice, SubjectOption } from "../types";

export const INDUSTRIES: Industry[] = [
  { key: "semiconductor", label: "반도체" },
  { key: "battery", label: "2차전지" },
  { key: "bio_pharma", label: "바이오·제약" },
  { key: "auto_mobility", label: "자동차·모빌리티" },
  { key: "finance", label: "금융" },
  { key: "retail_commerce", label: "유통·커머스" },
  { key: "game_entertainment", label: "게임·엔터" },
  { key: "software_it", label: "소프트웨어·IT" },
  { key: "manufacturing", label: "제조" },
  { key: "construction_realestate", label: "건설·부동산" },
  { key: "food_consumer", label: "식품·소비재" },
  { key: "energy_chemical", label: "에너지·화학" },
  { key: "telecom", label: "통신" },
];

const LEAD = {
  alteogen: "4bec9642-a776-40b9-9e78-e3bf01f51861",
  ecopro: "76d081b3-969b-41fb-8863-0c9c4b568378",
};

export const SEED_NOTES: FeedbackNote[] = [
  { id: "fb-seed-1", scope: "global", scope_key: null, scope_label: "전체", kind: "tone", text: "존댓말을 쓰고 과장된 표현은 쓰지 않는다.",
    source: "manual", created_by: "민수", status: "active", applied_count: 14, created_at: "2026-11-20T01:20:00+00:00" },
  { id: "fb-seed-2", scope: "global", scope_key: null, scope_label: "전체", kind: "length", text: "제목은 30자 안으로 쓴다.",
    source: "chat_web", created_by: "영훈", status: "active", applied_count: 9, created_at: "2026-11-24T05:42:00+00:00" },
  { id: "fb-seed-3", scope: "industry", scope_key: "semiconductor", scope_label: "반도체", kind: "topic", text: "반도체 기업에는 신규 공장·연구소 투자 소식을 오프닝 소재로 쓴다.",
    source: "chat_slack", created_by: "지민", status: "active", applied_count: 4, created_at: "2026-11-25T02:10:00+00:00" },
  { id: "fb-seed-4", scope: "industry", scope_key: "battery", scope_label: "2차전지", kind: "avoid", text: "2차전지 기업에는 화재와 리콜 관련 보도를 언급하지 않는다.",
    source: "chat_web", created_by: "영훈", status: "active", applied_count: 3, created_at: "2026-11-25T07:35:00+00:00" },
  { id: "fb-seed-5", scope: "lead", scope_key: LEAD.alteogen, scope_label: "알테오젠", kind: "length", text: "첫 문단은 소식 한 문장과 도움 한 문장으로 짧게 쓴다.",
    source: "chat_web", created_by: "민수", status: "active", applied_count: 2, created_at: "2026-11-26T04:05:00+00:00" },
  { id: "fb-seed-6", scope: "lead", scope_key: LEAD.ecopro, scope_label: "에코프로비엠", kind: "avoid", text: "헝가리 사업장 제조 중단 보도는 메일에 쓰지 않는다.",
    source: "manual", created_by: "지민", status: "active", applied_count: 1, created_at: "2026-11-26T08:50:00+00:00" },
  { id: "fb-seed-7", scope: "industry", scope_key: "food_consumer", scope_label: "식품·소비재", kind: "topic", text: "식품 기업에는 공장 증설 소식을 오프닝 소재로 쓴다.",
    source: "manual", created_by: "민수", status: "archived", applied_count: 5, created_at: "2026-11-18T03:00:00+00:00" },
];

const applied = (...ids: string[]): FeedbackApplied[] => ids.map((id) => {
  const n = SEED_NOTES.find((x) => x.id === id)!;
  return { id: n.id, scope: n.scope, scope_key: n.scope_key, scope_label: n.scope_label, kind: n.kind, text: n.text };
});

export const OMIT_NO_HR_NEWS = "HR 관련 소식(채용, 사업장 신설, 인수합병, 조직 개편, 성과관리 개편, HR 디지털 전환)이 확인되지 않아 소식 반영 제목을 만들지 않았습니다.";

interface Overlay {
  /** 소식 반영 제목(hook)은 HR 관련 소식이 있을 때만 만든다. 없으면 후보에서 빠진다 */
  options: { company: string; hook?: string };
  choice: SubjectChoice;
  hook: Hook | null;
  /** 소식 반영 제목을 만들지 않은 이유(서버가 보내는 경우). 없으면 화면이 기본 문구를 쓴다 */
  omittedReason?: string;
  /** 출처로 확인되지 않은 에이전트의 추정. 없으면 화면에 아무것도 나오지 않는다 */
  hypotheses?: string[];
  feedback: FeedbackApplied[];
  /** 챗으로 다시 쓰기 전의 이전 버전. 본문은 현재 본문을 조금 바꿔 만든다 */
  revision?: { by: string; instruction: string; at: string; replace: [string, string][] };
}

// 키는 fixtures.json의 승인 대기 메일 id
const OVERLAYS: Record<string, Overlay> = {
  // 리노공업: 웹 문의(인바운드). 신공장 투자는 사업장 신설 소식이라 소식 반영 제목이 있다. 가설은 없다
  "589e0a77-9255-4317-b758-15eaf2f00f93": {
    options: { company: "리노공업 문의 워크핏HR 가격 안내로 도와드립니다", hook: "신공장 인사 운영과 가격 안내를 도와드립니다" },
    choice: "general",
    hook: { type: "company", summary: "2026-11-10 신규시설투자 공시와 1,717억 원 규모 신공장 투자 보도(2026-11-24). 사업장 신설 소식으로 분류했습니다.",
      source_url: "http://www.thevaluenews.co.kr/news/view.php?idx=203595", source_title: "더밸류뉴스 보도 (2026-11-24)" },
    feedback: applied("fb-seed-1", "fb-seed-2", "fb-seed-3"),
  },
  // 알테오젠: 조사 대상 목록(아웃바운드). 합병 소식으로 열고, 소식 반영 제목을 골랐고 챗으로 한 번 다시 썼다
  "de414eb5-c537-4e39-be97-2743e98f3554": {
    options: { company: "알테오젠 합병 이후 인사정보 통합을 도와드립니다", hook: "합병 후 법인별 인원 현황 집계를 도와드립니다" },
    choice: "hook",
    hook: { type: "company", summary: "2026-10-06 이사회에서 자회사 알테오젠바이오로직스와의 소규모합병을 결정했습니다. 인수합병·계열사 편입 소식으로 분류했습니다.",
      source_url: "https://alteogen.com", source_title: "알테오젠 홈페이지 (2026-10-06 이사회 결정)" },
    hypotheses: ["합병 이후 법인별로 나뉜 인사정보를 하나의 기준으로 집계해야 할 수 있습니다.", "영업·마케팅 역량을 내재화하면서 해당 조직의 입사 처리와 인원 이동이 늘 수 있습니다."],
    feedback: applied("fb-seed-1", "fb-seed-2", "fb-seed-5"),
    revision: { by: "영훈", instruction: "문장을 더 짧게, 소식 한 문장으로 열어서 다시 써줘", at: "2026-11-27T00:12:00+00:00",
      replace: [["지금 쓰시는 인사 시스템은 그대로 두고 필요한 기능부터 검토하는 방식도 가능합니다.", "지금 쓰시는 인사 시스템이 있더라도 그대로 두고, 필요한 기능부터 하나씩 검토하는 방식도 가능합니다."],
        ["합병 이후 법인별 인사 현황을 공통 기준으로 조회하는 일이 필요하시다면", "합병 이후 법인별 인사 현황을 공통 기준으로 조회하는 일이 앞으로 필요하시다면"]] },
  },
  // 에코프로비엠: 데모 요청(인바운드). HR 관련 소식이 없어 소식 반영 제목이 없고, 소재는 문의 사유
  "65ba39fe-4485-48c9-8bd6-eccdfba77f77": {
    options: { company: "에코프로비엠 평가 진행 현황 관리를 도와드립니다" },
    choice: "general",
    hook: { type: "inquiry", summary: "데모 요청 메모: 평가 시즌의 진행 현황을 수작업으로 관리하는 부담을 줄이고 싶습니다.", source_url: null, source_title: null },
    hypotheses: ["제조 사업장이 여러 곳이면 평가 대상 구성원을 사업장별로 취합하는 단계가 늘 수 있습니다."],
    feedback: applied("fb-seed-1", "fb-seed-4", "fb-seed-6"),
  },
  // 삼양식품: 웹 문의(인바운드). 해외 판매 소식만으로는 인사 문제를 추론하지 않아 소식 반영 제목이 없다
  "c93f03db-e682-48b3-8ad6-2a9b4bdf43f3": {
    options: { company: "삼양식품 문의 워크핏HR 가격 안내로 도와드립니다" },
    choice: "general",
    hook: { type: "inquiry", summary: "웹 문의: 워크핏HR 가격이 궁금합니다.", source_url: null, source_title: null },
    omittedReason: OMIT_NO_HR_NEWS,
    hypotheses: ["국내 공장과 해외 현지 법인이 함께 있어 법인·사업장별 인원 현황을 취합하는 작업이 번거로울 수 있습니다.", "이미 쓰는 인사 시스템이 있을 수 있어, 보완하려는 업무가 있는지 먼저 확인해야 합니다."],
    feedback: applied("fb-seed-1", "fb-seed-2"),
  },
  // 나노신소재: 웨비나 문의(인바운드). 소재는 문의 사유
  "13cc01d7-f287-42eb-952c-929587a7aab3": {
    options: { company: "나노신소재 웨비나 문의 평가 운영을 도와드립니다" },
    choice: "general",
    hook: { type: "inquiry", summary: "웨비나 참석. 평가 운영 사례를 질문하셨습니다.", source_url: null, source_title: null },
    hypotheses: ["평가 양식과 진행 현황을 파일로 관리하고 계실 수 있습니다."],
    feedback: applied("fb-seed-1", "fb-seed-4"),
  },
  // LG에너지솔루션(3b4c9395...)은 일부러 비워 둔다: 후보 제목이 없는 오래된 초안 (화면에 아무것도 덧붙지 않아야 한다)
};

/** 승인 대기 메일에 후보 제목, 소재, 가설, 반영한 피드백, 이전 버전을 붙인다 */
export function decorateMessages(details: Record<string, LeadDetail>) {
  for (const d of Object.values(details)) {
    for (const m of d.messages as Message[]) {
      const o = OVERLAYS[m.id];
      if (!o) continue;
      const general = m.subject;
      const options: SubjectOption[] = [
        { id: "general", label: "일반 제목", subject: general },
        { id: "company", label: "회사명 포함", subject: o.options.company },
        ...(o.options.hook ? [{ id: "hook" as const, label: "소식 반영", subject: o.options.hook }] : []),
      ];
      const original = m.body;
      m.subject_options = options;
      m.subject_choice = o.choice;
      m.subject = options.find((x) => x.id === o.choice)!.subject;
      m.hook = o.hook;
      if (o.hypotheses) m.hypotheses = o.hypotheses;
      if (o.omittedReason) m.subject_hook_omitted_reason = o.omittedReason;
      m.feedback_applied = o.feedback;
      m.revisions = [];
      if (o.revision) {
        const before = o.revision.replace.reduce((acc, [from, to]) => acc.replace(from, to), original);
        m.revisions.push({ at: o.revision.at, by: o.revision.by, instruction: o.revision.instruction, subject: general, body: before });
      }
    }
  }
}
