// 백엔드 없이 화면을 시험하고 시연하기 위한 모의 서버. `?mock=1`로 켠다.
// 데이터는 실제 배포 서버의 응답 일부(회사는 상장사, 담당자·이메일은 가상)에 가상 상태 몇 건을 더한 것이다.
import type {
  Approval, ChatAction, ChatContext, ChatReply, ChatSession, ChatTurn, FeedbackInput, FeedbackNote, FeedbackPatch, FeedbackScope, KbDoc, ReplyRow, SubjectOption, SystemStatus,
  CallOutcomeInput, CallTask, DecisionInput, Handoff, LeadDetail, LeadStatus, Message, Reply, ReplyClass,
  Run, RunDetail, Summary,
} from "../types";
import fixtures from "./fixtures.json";
import { ApiError } from "./errors";
import { INDUSTRIES, OMIT_NO_HR_NEWS, SEED_NOTES, decorateMessages } from "./chatFixtures";
import { isInboundSource, SOURCE_TYPE } from "../lib/labels";
import { BASELINE_TASKS, baselineOf, metricsOf, seedTimings, type Timing } from "./metricsFixtures";
import { detectIntent, inferKind, inferScope, rewriteDirection, rewritePart, ruleFromText, shortenBody, shortenSubject } from "./mockChat";

type Fixtures = {
  total: number;
  leads: LeadDetail["lead"][];
  details: Record<string, LeadDetail>;
  runs: Run[];
  runDetails: Record<string, RunDetail>;
};

function freshDb(): Fixtures {
  const d = structuredClone(fixtures) as unknown as Fixtures;
  decorateMessages(d.details);
  return d;
}

let db: Fixtures = freshDb();
let seq = 1000;
const uid = (p: string) => `${p}-${++seq}`;
const nowIso = () => new Date().toISOString();
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

let approvals: Approval[] = [];
let notes: FeedbackNote[] = structuredClone(SEED_NOTES);
let chatSessions = new Map<string, ChatTurn[]>();
let timings: Timing[] = seedTimings();
/** 챗 답변이 오기까지의 지연(ms). 처리 지연 180ms를 더해 0.6~1.2초로 보이게 한다. 시험에서는 0으로 바꾼다 */
let chatDelay: () => number = () => 420 + Math.random() * 600;
export function setMockChatDelay(fn: () => number) { chatDelay = fn; }

function seedApprovals() {
  const sent = Object.values(db.details).flatMap((d) => d.messages).filter((m) => m.status === "sent");
  approvals = sent.map((m, i) => ({
    id: "appr-seed-${i}", message_id: m.id, decision: i === 0 ? "edited" : "approved", decided_by: i === 0 ? "민수" : "영훈",
    decided_at: m.sent_at ?? m.created_at, note: null, reason_code: null,
    original_body: i === 0 ? m.body.replace(/\n.*$/s, "") : null, review_seconds: i === 0 ? 94 : 41, channel: i === 0 ? "slack" : "admin",
    message: { id: m.id, lead_id: m.lead_id, kind: m.kind, subject: m.subject, body: m.body, status: m.status }, lead: brief(m.lead_id),
  }));
}

export function resetMock() {
  db = freshDb(); seq = 1000; seedApprovals();
  notes = structuredClone(SEED_NOTES); chatSessions = new Map(); timings = seedTimings();
}

function kbFromRuns(): KbDoc[] {
  const docs = new Map<string, KbDoc>();
  for (const rd of Object.values(db.runDetails)) {
    for (const s of rd.steps) {
      const results = (s.output as { results?: { id: string; doc: string; heading: string; text: string }[] } | null)?.results;
      if (s.tool_name !== "search_kb" || !results) continue;
      for (const r of results) {
        const key = r.id.split("#")[0];
        const d = docs.get(key) ?? { id: key, title: r.doc, sections: [] };
        if (!d.sections.some((x) => x.id === r.id)) d.sections.push({ id: r.id, heading: r.heading, text: r.text });
        docs.set(key, d);
      }
    }
  }
  return [...docs.values()].sort((a, b) => a.id.localeCompare(b.id));
}

seedApprovals();

function brief(id: string) {
  const l = db.leads.find((x) => x.id === id) ?? db.details[id]?.lead;
  if (!l) return null;
  return { id: l.id, name: l.name, company_name: l.company_name, title: l.title, status: l.status, email: l.email, phone: l.phone };
}

function setStatus(id: string, status: LeadStatus) {
  const l = db.leads.find((x) => x.id === id);
  if (l) { l.status = status; l.updated_at = nowIso(); }
  const d = db.details[id];
  if (d) { d.lead.status = status; d.lead.updated_at = nowIso(); }
}

function detailOf(id: string): LeadDetail {
  const existing = db.details[id];
  if (existing) return existing;
  const lead = db.leads.find((x) => x.id === id);
  if (!lead) throw new ApiError(404, "리드를 찾을 수 없습니다");
  const d: LeadDetail = {
    lead, merged_leads: [], facts: [], score: lead.score != null ? { score: lead.score, tags: lead.tags ?? [], breakdown: {} } : null,
    messages: [], replies: [], calls: [], handoffs: [], runs: [],
  };
  db.details[id] = d;
  return d;
}

const allMessages = () => Object.values(db.details).flatMap((d) => d.messages);
const allCalls = () => Object.values(db.details).flatMap((d) => d.calls);

const MAIL_FOOT = "\n\n---\n더 이상 연락을 원하지 않으시면 이 메일에 \"수신 거부\"라고 답장해 주세요. 즉시 발송을 중단합니다.";
const THANKS: Record<string, string> = {
  demo_request: "워크핏HR 데모를 요청해 주셔서 감사합니다.", web_inquiry: "웹으로 문의해 주셔서 감사합니다.", seminar: "세미나에 참석해 주셔서 감사합니다.",
};

/** 인바운드만 감사 인사로 열고, 아웃바운드는 날짜와 출처가 있는 HR 소식이나 담당 업무와의 관련성으로 연다. HR 소식이 없으면 소식 반영 제목은 만들지 않는다 */
function mockDraft(lead: LeadDetail["lead"], facts: LeadDetail["facts"]): Pick<Message, "subject" | "body" | "citations" | "subject_options" | "subject_choice" | "hook" | "hypotheses" | "subject_hook_omitted_reason"> {
  const hr = facts.find((f) => f.field === "hr_signal");
  const news = hr?.value.split(". ")[0].replace(/\.$/, "");
  const opening = isInboundSource(lead.source)
    ? (THANKS[lead.source] ?? "문의해 주셔서 감사합니다.")
    : news ? `${lead.company_name}의 관련 소식(${news})을 확인해 연락드렸습니다.` : `${lead.title} 업무와 관련된 인사 운영 과제를 도와드릴 수 있을지 여쭙고 싶어 연락드렸습니다.`;
  const body = [`안녕하세요, ${lead.company_name} ${lead.name} ${lead.title}님. 워크핏 영업 담당 한민수입니다.`, opening,
    "워크핏HR은 흩어진 인사정보와 근태·평가 데이터를 연결해 인사팀의 반복 업무를 줄이도록 돕는 통합 HR SaaS입니다. 기존에 쓰시는 인사 시스템은 그대로 두고 필요한 기능부터 검토하는 방식도 가능합니다.",
    "현재 인사정보, 근태, 평가는 어떤 시스템으로 운영하고 계신가요? 괜찮으시다면 20분 정도 현재 운영 방식을 듣고 적용 가능한 범위를 안내드리고 싶습니다.",
  ].join("\n") + "\n\n한민수 드림" + MAIL_FOOT;
  const general = "인사 운영의 반복 업무를 줄이도록 도와드립니다";
  const options: SubjectOption[] = [{ id: "general", label: "일반 제목", subject: general }, { id: "company", label: "회사명 포함", subject: `${lead.company_name} ${general}` }];
  if (hr) options.push({ id: "hook", label: "소식 반영", subject: "최근 소식에 맞춰 인사 운영을 도와드립니다" });
  return {
    subject: general, body, subject_options: options, subject_choice: "general",
    citations: [...(hr ? [{ id: hr.id, type: "fact" as const }] : []), { id: "01_product#한 줄 소개", type: "kb" }, { id: "01_product#도입 범위", type: "kb" }],
    hook: hr ? { type: "company", summary: `${news}. 인사 관련 소식으로 분류했습니다.`, source_url: hr.source_url, source_title: SOURCE_TYPE[hr.source_type] ?? hr.source_type } : null,
    hypotheses: hr ? ["공개 소식만으로는 실제 인사 운영 상황을 알 수 없어, 관련 과제가 있는지 먼저 확인해야 합니다."] : undefined,
    subject_hook_omitted_reason: hr ? null : OMIT_NO_HR_NEWS,
  };
}

function render(script: CallTask["script"], lead: { company_name: string; name: string | null; title: string | null; phone?: string | null }) {
  const L: string[] = [`[콜 팔로업] ${lead.company_name} · ${lead.name ?? ""} (${lead.title ?? ""})`, `전화: ${lead.phone ?? "-"}`, "",
    "■ 시작 전", `- ${script.compliance.permission}`, "", "■ 첫 마디", script.opening, "", "■ 이야기할 것"];
  script.talking_points.forEach((t) => L.push(`- ${t.text}`));
  L.push("", "■ 계기를 묻는 질문");
  script.compelling_questions.forEach((q) => L.push(`- ${q.question}`));
  L.push("", "■ 미팅 제안", script.meeting_ask);
  return L.join("\n");
}

function makeCall(msg: Message): CallTask {
  const template = allCalls()[0];
  const lead = brief(msg.lead_id)!;
  const script = structuredClone(template?.script ?? ({} as CallTask["script"]));
  script.notices = [];
  script.phone = lead.phone ?? undefined;
  script.opening = `안녕하세요, ${lead.name} ${lead.title}님. 워크핏 영업 담당 한민수입니다. 어제 '${msg.subject}' 제목으로 메일을 드렸는데, 잘 받으셨는지 확인차 연락드렸습니다.`;
  script.voicemail = `안녕하세요, ${lead.name} ${lead.title}님. 워크핏 영업 담당 한민수입니다. 보내 드린 메일 관련해서 연락드렸습니다. 편하실 때 메일을 확인해 주시면 감사하겠습니다.`;
  script.email_summary = `어제 '${msg.subject}' 제목으로 메일을 보냈습니다. 메일 본문은 승인 이력에서 확인할 수 있습니다.`;
  script.talking_points = [{ text: "어제 보내 드린 메일, 혹시 보셨을까요?" }, ...(script.talking_points ?? []).filter((t) => t.kb_ids?.length)];
  if (script.compelling_questions?.[0]) script.compelling_questions[0] = { ...script.compelling_questions[0], question: "보내 드린 메일에서 가장 관심이 가신 부분이 있을까요? 어떤 계기로 인사 업무를 살펴보고 계신지도 여쭤봐도 될까요?" };
  const call: CallTask = {
    id: uid("call"), lead_id: msg.lead_id, message_id: msg.id, run_id: null, script, script_text: "", status: "pending",
    due_at: new Date(Date.now() + 3600_000).toISOString(), outcome: null, outcome_notes: null, called_by: null, called_at: null,
    email_received: null, meeting_preference: null, compelling_reason: null,
  };
  call.script_text = render(script, { ...lead, phone: lead.phone });
  return call;
}

function addRun(leadId: string, workflow: Run["workflow"], text: string): Run {
  const run: Run = {
    id: uid("run"), lead_id: leadId, workflow, trigger: "manual", model: "claude:claude-sonnet-5-5", status: "succeeded",
    stop_reason: "terminal_tool", final_text: text, error: null, started_at: new Date(Date.now() - 20_000).toISOString(), finished_at: nowIso(),
  };
  db.runs.unshift(run);
  detailOf(leadId).runs.unshift(run);
  db.runDetails[run.id] = { ...run, steps: [{ step_no: 1, kind: "llm", tool_name: null, text, input: null, output: null, is_error: false, duration_ms: 3200 }] };
  return run;
}

function classify(text: string): { c: ReplyClass; conf: number } {
  if (/거부|연락.*(말|마)|메일.*(말|마)|수신/.test(text)) return { c: "unsubscribe", conf: 0.95 };
  if (/다른 (부서|담당)|제 업무가 아|담당자가 아니/.test(text)) return { c: "not_decision_maker", conf: 0.86 };
  if (/가능|좋습니다|해보고 싶|미팅|데모/.test(text)) return { c: "interested", conf: 0.9 };
  if (/나중|내년|다음 분기|지금은|예산|이미 .*(쓰|사용|있)/.test(text)) return { c: "not_now", conf: 0.88 };
  if (/\?|얼마|어떻게|가격|자료|보안|연동/.test(text)) return { c: "question", conf: 0.8 };
  return { c: "unclear", conf: 0.4 };
}

const industryLabel = (key: string | null) => INDUSTRIES.find((i) => i.key === key)?.label ?? key ?? "";

function scopeLabel(scope: FeedbackScope, key: string | null | undefined): string {
  if (scope === "global") return "전체";
  if (scope === "industry") return industryLabel(key ?? null);
  return brief(key ?? "")?.company_name ?? "";
}

/** 범위와 적용 대상이 맞는지 본다. 틀리면 실제 서버처럼 400 */
function checkScope(scope: FeedbackScope, key: string | null | undefined) {
  if (!["lead", "industry", "global"].includes(scope)) throw new ApiError(400, "범위가 올바르지 않습니다");
  if (scope === "global") return;
  if (!key) throw new ApiError(400, scope === "lead" ? "적용할 고객을 골라 주세요" : "적용할 업종을 골라 주세요");
  if (scope === "lead" && !brief(key)) throw new ApiError(400, "고객을 찾을 수 없습니다");
  if (scope === "industry" && !INDUSTRIES.some((i) => i.key === key)) throw new ApiError(400, "알 수 없는 업종입니다");
}

function addNote(i: FeedbackInput, source: FeedbackNote["source"], by: string): FeedbackNote {
  const text = String(i.text ?? "").trim();
  if (!text) throw new ApiError(400, "내용을 입력해 주세요");
  checkScope(i.scope, i.scope_key);
  const n: FeedbackNote = {
    id: uid("fb"), scope: i.scope, scope_key: i.scope === "global" ? null : (i.scope_key ?? null), scope_label: scopeLabel(i.scope, i.scope_key),
    kind: i.kind ?? "other", text, source, created_by: by, status: "active", applied_count: 0, created_at: nowIso(),
  };
  notes.unshift(n);
  return n;
}

function patchNote(n: FeedbackNote, p: FeedbackPatch) {
  if (p.text !== undefined) {
    if (!String(p.text).trim()) throw new ApiError(400, "내용을 입력해 주세요");
    n.text = String(p.text).trim();
  }
  const scope = p.scope ?? n.scope;
  const key = scope === "global" ? null : p.scope !== undefined || p.scope_key !== undefined ? (p.scope_key ?? null) : n.scope_key;
  if (p.scope !== undefined || p.scope_key !== undefined) { checkScope(scope, key); n.scope = scope; n.scope_key = key; n.scope_label = scopeLabel(scope, key); }
  if (p.kind) n.kind = p.kind;
  if (p.status) {
    if (!["active", "archived"].includes(p.status)) throw new ApiError(400, "상태가 올바르지 않습니다");
    n.status = p.status;
  }
}

function applySubjectOption(msg: Message, id: string) {
  const opt = msg.subject_options?.find((o) => o.id === id);
  if (!opt) throw new ApiError(400, "그 제목 후보는 없습니다");
  msg.subject = opt.subject;
  msg.subject_choice = opt.id;
}

/** 승인·수정 승인·반려. 관리 화면과 챗(AI 에이전트)이 같은 길을 쓰고, 채널만 다르게 기록한다 */
function decideMessage(msg: Message, d: DecisionInput, channel: string, by = "시연") {
  if (msg.status !== "pending_approval") throw new ApiError(400, "이미 처리된 메일입니다");
  if (d.subject_option && d.decision !== "rejected") applySubjectOption(msg, d.subject_option);
  const original = msg.body;
  const record = (decision: Approval["decision"]) => approvals.unshift({
    id: uid("appr"), message_id: msg.id, decision, decided_by: by, decided_at: nowIso(), note: d.note ?? null, reason_code: d.reason_code ?? null,
    original_body: decision === "edited" ? original : null, review_seconds: d.review_seconds ?? null, channel,
    message: { id: msg.id, lead_id: msg.lead_id, kind: msg.kind, subject: msg.subject, body: d.edited_body ?? msg.body, status: msg.status }, lead: brief(msg.lead_id),
  });
  if (d.decision === "rejected") {
    record("rejected");
    msg.status = "rejected"; setStatus(msg.lead_id, "needs_human");
    return { message_id: msg.id, status: "rejected" };
  }
  if (d.decision === "edited") {
    if (!d.edited_body?.trim()) throw new ApiError(400, "수정한 본문이 필요합니다");
    msg.body = d.edited_body;
  }
  msg.status = "sent"; msg.sent_at = nowIso(); msg.provider_message_id = uid("sandbox"); record(d.decision);
  setStatus(msg.lead_id, "contacted");
  const detail = detailOf(msg.lead_id);
  const call = msg.kind === "initial" ? makeCall(msg) : null;
  if (call) detail.calls.push(call);
  return { message_id: msg.id, status: "sent", call_task_id: call?.id ?? null };
}

const leadLine = (id: string) => { const l = brief(id); return l ? `${l.company_name} ${l.name ?? ""} ${l.title ?? ""}`.replace(/\s+/g, " ").trim() : "고객"; };

/** 모의 AI 에이전트. 키워드로 의도를 가려 정해진 일을 하고, 실제로 모의 데이터를 바꾼다 */
function chatAnswer(text: string, ctx: ChatContext): { reply: string; actions: ChatAction[] } {
  const intent = detectIntent(text);
  const actions: ChatAction[] = [];
  const pending = allMessages().filter((m) => m.status === "pending_approval").sort((a, b) => b.created_at.localeCompare(a.created_at));
  const target = ctx.message_id ? allMessages().find((m) => m.id === ctx.message_id)
    : ctx.lead_id ? db.details[ctx.lead_id]?.messages.find((m) => m.status === "pending_approval") : undefined;
  const needTarget = "어느 메일인지 알 수 없습니다. 승인 대기 메일을 열어 둔 채로 다시 말씀해 주세요.";

  if (intent === "pending") {
    if (pending.length === 0) return { reply: "승인을 기다리는 메일이 없습니다.", actions };
    const lines = pending.map((m, i) => `${i + 1}. ${leadLine(m.lead_id)}: ${m.subject}`);
    return { reply: `승인을 기다리는 메일이 ${pending.length}건 있습니다.\n${lines.join("\n")}\n하나를 열어 두고 "이 메일 제목을 더 짧게 다시 써줘"처럼 말씀해 주세요.`, actions };
  }

  if (intent === "rewrite") {
    if (!target) return { reply: needTarget, actions };
    if (target.status !== "pending_approval") return { reply: "이미 처리된 메일이라 고칠 수 없습니다.", actions };
    if (rewriteDirection(text) !== "shorter") {
      return { reply: "시연 데이터의 에이전트는 메일을 \"더 짧게\" 줄이는 일만 할 수 있습니다. 문구를 새로 쓰거나 늘리는 일은 실제 에이전트(LLM)가 합니다.\n시연에서는 \"본문 더 짧게\"나 \"제목 더 짧게\"라고 말씀해 주세요.", actions };
    }
    const part = rewritePart(text);
    const beforeSubject = target.subject;
    const beforeBody = target.body;
    const sub = part === "body" ? null : shortenSubject(beforeSubject);
    const subChanged = sub !== null && sub !== beforeSubject;
    const bod = part === "subject" ? null : shortenBody(beforeBody);
    const bodChanged = bod !== null && bod.dropped.length > 0;
    const lines: string[] = [];
    if (sub !== null) lines.push(subChanged ? `제목을 줄였습니다.\n이전: ${beforeSubject}\n변경: ${sub}` : "제목은 이미 짧아서 그대로 뒀습니다.");
    if (bod !== null) {
      lines.push(bodChanged
        ? `본문을 ${bod.before}자에서 ${bod.after}자로 줄였습니다. 뺀 문장:\n${bod.dropped.map((s) => `- ${s.length > 60 ? `${s.slice(0, 60)}…` : s}`).join("\n")}\n인사와 소개, 메일을 보낸 이유, 가설 표시, 가격 안내, 미팅 요청, 서명, 수신 거부 안내는 그대로 두었습니다.`
        : "본문에서 더 뺄 문장이 없습니다. 남은 문장은 인사와 소개, 메일을 보낸 이유, 가설 표시, 가격 안내, 미팅 요청이라 그대로 두었습니다. 문구를 직접 고치려면 메일 화면의 수정을 써 주세요.");
    }
    if (!subChanged && !bodChanged) return { reply: lines.join("\n"), actions };
    (target.revisions ??= []).push({ at: nowIso(), by: "시연", instruction: text, subject: beforeSubject, body: beforeBody });
    if (subChanged) { target.subject = sub; target.subject_choice = "custom"; }
    if (bodChanged) target.body = bod.body;
    const what = subChanged && bodChanged ? "제목과 본문" : subChanged ? "제목" : "본문";
    actions.push({ type: "message_updated", label: `${what}을 줄였습니다`, message_id: target.id, lead_id: target.lead_id });
    return { reply: `${leadLine(target.lead_id)}님께 보낼 메일을 고쳤습니다.\n${lines.join("\n")}\n이전 버전은 메일 화면의 "이전 버전"에서 볼 수 있습니다.`, actions };
  }

  if (intent === "remember") {
    const leadId = target?.lead_id ?? ctx.lead_id;
    if (/이 (고객|회사)/.test(text) && !leadId) return { reply: "어느 고객인지 알 수 없습니다. 고객이나 메일 화면을 열어 둔 채로 다시 말씀해 주세요.", actions };
    const scope = inferScope(text, !!leadId);
    const n = addNote({ text: ruleFromText(text), scope, scope_key: scope === "lead" ? leadId : null, kind: inferKind(text) }, "chat_web", "시연");
    actions.push({ type: "feedback_saved", label: `메모리에 저장됨: ${n.text}`, feedback_id: n.id, lead_id: scope === "lead" ? leadId : undefined });
    return { reply: `메모리에 저장했습니다.\n범위: ${n.scope_label}\n내용: ${n.text}\n다음 메일, 답장, 통화 스크립트를 만들 때 자동으로 반영합니다. 고객 > 업종 > 전체 순으로 좁은 범위가 우선합니다.`, actions };
  }

  if (intent === "forget") {
    const last = notes.find((n) => n.status === "active" && n.source === "chat_web" && n.created_by === "시연");
    if (!last) return { reply: "방금 챗으로 저장한 메모가 없습니다. 이전 메모는 메모리 화면에서 직접 지울 수 있습니다.", actions };
    notes = notes.filter((n) => n.id !== last.id);
    actions.push({ type: "feedback_deleted", label: "메모리에서 지웠습니다", feedback_id: last.id });
    return { reply: `가장 최근에 저장한 메모를 지웠습니다.\n내용: ${last.text}`, actions };
  }

  if (intent === "send") {
    if (!target) return { reply: needTarget, actions };
    if (target.status !== "pending_approval") return { reply: "이미 처리된 메일입니다.", actions };
    decideMessage(target, { decision: "approved" }, "chat_web");
    actions.push({ type: "message_sent", label: "승인하고 발송함", message_id: target.id, lead_id: target.lead_id });
    return { reply: `승인하고 발송했습니다 (샌드박스). ${leadLine(target.lead_id)}님께 나갔고, 1시간 뒤 전화 과제가 생깁니다.`, actions };
  }

  return {
    reply: "말씀하신 내용을 알아듣지 못했습니다. 시연 데이터의 에이전트는 키워드로만 알아듣고, 아래 일을 합니다.\n- 승인 대기 메일 보기: \"대기 중인 승인 요청 보여줘\"\n- 지금 보는 메일 줄이기: \"메일 본문 더 짧게\" 또는 \"제목 더 짧게\"\n- 피드백을 메모리에 저장: \"앞으로 가격 이야기를 빼줘 (기억해)\"\n- 지금 보는 메일 승인·발송: \"이 메일 발송해\"\n문구를 새로 쓰는 일은 실제 에이전트(LLM)가 합니다.",
    actions,
  };
}

export async function mockRequest<T>(method: string, path: string, body?: unknown): Promise<T> {
  await wait(180);
  const url = new URL(path, "http://mock");
  const p = url.pathname;
  const q = url.searchParams;
  const b = (body ?? {}) as Record<string, unknown>;
  const out = (v: unknown) => structuredClone(v) as T;

  if (method === "POST" && p === "/auth/login") {
    if (!String(b.name ?? "").trim()) throw new ApiError(400, "이름을 1~30자로 입력해 주세요");
    return out({ token: "mock", name: String(b.name), expires_at: new Date(Date.now() + 8 * 3600_000).toISOString() });
  }
  if (p === "/admin/me") return out({ name: "시연", kind: "admin" });

  if (method === "GET" && p === "/admin/summary") {
    const counts: Record<string, number> = {};
    db.leads.forEach((l) => { counts[l.status] = (counts[l.status] ?? 0) + 1; });
    const pend = allCalls().filter((c) => c.status === "pending");
    const s: Summary = {
      lead_status_counts: counts,
      pending_approvals: allMessages().filter((m) => m.status === "pending_approval").length,
      calls_due: pend.filter((c) => new Date(c.due_at).getTime() <= Date.now()).length,
      calls_pending: pend.length,
      recent_runs: db.runs.slice(0, 10).map((r) => ({ ...r, lead: r.lead_id ? brief(r.lead_id) : null })),
    };
    return out(s);
  }

  if (method === "GET" && p === "/admin/leads") {
    let rows = db.leads.slice().sort((a, b2) => b2.updated_at.localeCompare(a.updated_at));
    const st = q.get("status"); if (st) rows = rows.filter((l) => l.status === st);
    const term = q.get("q"); if (term) rows = rows.filter((l) => l.company_name.includes(term));
    const off = Number(q.get("offset") ?? 0), lim = Number(q.get("limit") ?? 50);
    return out({ total: rows.length, leads: rows.slice(off, off + lim) });
  }
  if (method === "GET" && p.startsWith("/admin/leads/")) return out(detailOf(p.split("/")[3]));

  if (method === "GET" && p === "/admin/messages") {
    const st = q.get("status") ?? "pending_approval";
    const rows = allMessages().filter((m) => m.status === st).sort((a, b2) => b2.created_at.localeCompare(a.created_at));
    return out({ messages: rows.map((m) => ({ ...m, lead: brief(m.lead_id) })) });
  }
  if (method === "GET" && p === "/admin/calls") {
    const dueOnly = q.get("due_only") !== "false";
    const rows = allCalls().filter((c) => c.status === "pending" && (!dueOnly || new Date(c.due_at).getTime() <= Date.now()));
    return out({ calls: rows.map((c) => ({ ...c, lead: brief(c.lead_id) })) });
  }
  if (method === "GET" && p === "/admin/runs") {
    let rows = db.runs;
    const lid = q.get("lead_id"); if (lid) rows = rows.filter((r) => r.lead_id === lid);
    const wf = q.get("workflow"); if (wf) rows = rows.filter((r) => r.workflow === wf);
    return out({ runs: rows.slice(0, Number(q.get("limit") ?? 50)).map((r) => ({ ...r, lead: r.lead_id ? brief(r.lead_id) : null })) });
  }
  if (method === "GET" && p.startsWith("/admin/runs/")) {
    const id = p.split("/")[3];
    const d = db.runDetails[id];
    if (d) return out(d);
    const r = db.runs.find((x) => x.id === id);
    if (!r) throw new ApiError(404, "실행 기록을 찾을 수 없습니다");
    return out({ ...r, steps: [{ step_no: 1, kind: "llm", tool_name: null, text: r.final_text ?? "", input: null, output: null, is_error: false, duration_ms: null }] });
  }

  const decision = p.match(/^\/admin\/messages\/([^/]+)\/decision$/);
  if (method === "POST" && decision) {
    const msg = allMessages().find((m) => m.id === decision[1]);
    if (!msg) throw new ApiError(404, "메일을 찾을 수 없습니다");
    return out(decideMessage(msg, b as unknown as DecisionInput, "admin"));
  }

  const subject = p.match(/^\/admin\/messages\/([^/]+)\/subject$/);
  if (method === "POST" && subject) {
    const msg = allMessages().find((m) => m.id === subject[1]);
    if (!msg) throw new ApiError(404, "메일을 찾을 수 없습니다");
    if (msg.status !== "pending_approval") throw new ApiError(400, "승인 대기 중인 메일만 제목을 바꿀 수 있습니다");
    applySubjectOption(msg, String(b.option_id ?? ""));
    return out({ ...msg, lead: brief(msg.lead_id) });
  }

  if (method === "GET" && p === "/admin/feedback") {
    const status = q.get("status") ?? "active", scope = q.get("scope"), lid = q.get("lead_id");
    const rows = notes
      .filter((n) => (status === "all" || n.status === status) && (!scope || n.scope === scope) && (!lid || (n.scope === "lead" && n.scope_key === lid)))
      .sort((a, b2) => b2.created_at.localeCompare(a.created_at))
      .slice(0, Number(q.get("limit") ?? 200));
    return out({ notes: rows });
  }
  if (method === "POST" && p === "/admin/feedback") return out(addNote(b as unknown as FeedbackInput, "manual", "시연"));
  const fb = p.match(/^\/admin\/feedback\/([^/]+)$/);
  if (fb && (method === "PATCH" || method === "DELETE")) {
    const n = notes.find((x) => x.id === fb[1]);
    if (!n) throw new ApiError(404, "메모를 찾을 수 없습니다");
    if (method === "DELETE") { notes = notes.filter((x) => x.id !== n.id); return out({ ok: true }); }
    patchNote(n, b as unknown as FeedbackPatch);
    return out(n);
  }
  if (method === "GET" && p === "/admin/industries") return out({ industries: INDUSTRIES });

  if (method === "POST" && p === "/admin/chat") {
    const text = String(b.message ?? "").trim();
    if (!text) throw new ApiError(400, "메시지를 입력해 주세요");
    await wait(chatDelay());
    const known = b.session_id ? String(b.session_id) : null;
    const sid = known && chatSessions.has(known) ? known : uid("chat");
    const { reply, actions } = chatAnswer(text, (b.context ?? {}) as ChatContext);
    const turns = chatSessions.get(sid) ?? [];
    turns.push({ role: "user", text, actions: [], created_at: nowIso() }, { role: "assistant", text: reply, actions, created_at: nowIso() });
    chatSessions.set(sid, turns);
    return out({ session_id: sid, reply, actions } satisfies ChatReply);
  }
  const chatSession = p.match(/^\/admin\/chat\/sessions\/([^/]+)$/);
  if (method === "GET" && chatSession) {
    const sid = decodeURIComponent(chatSession[1]);
    const turns = chatSessions.get(sid);
    if (!turns) throw new ApiError(404, "대화를 찾을 수 없습니다");
    return out({ session_id: sid, turns } satisfies ChatSession);
  }

  const outcome = p.match(/^\/admin\/calls\/([^/]+)\/outcome$/);
  if (method === "POST" && outcome) {
    const o = b as unknown as CallOutcomeInput;
    const call = allCalls().find((c) => c.id === outcome[1]);
    if (!call) throw new ApiError(404, "콜 과제를 찾을 수 없습니다");
    if (call.status !== "pending") throw new ApiError(400, "이미 기록된 통화입니다");
    Object.assign(call, { status: "done", outcome: o.outcome, outcome_notes: o.notes ?? null, called_by: "시연", called_at: nowIso(),
      email_received: o.email_received ?? null, meeting_preference: o.meeting_preference ?? null, compelling_reason: o.compelling_reason ?? null });
    const next: Partial<Record<string, LeadStatus>> = { interested: "handed_off", not_now: "replied", needs_info: "needs_human", wrong_contact: "needs_human", unsubscribe: "unsubscribed" };
    const st = next[o.outcome]; if (st) setStatus(call.lead_id, st);
    return out({ task_id: call.id, outcome: o.outcome, lead_status: st ?? null });
  }

  const unsub = p.match(/^\/admin\/leads\/([^/]+)\/unsubscribe$/);
  if (method === "POST" && unsub) {
    const d = detailOf(unsub[1]);
    setStatus(unsub[1], "unsubscribed");
    d.messages.filter((m) => m.status === "pending_approval").forEach((m) => { m.status = "cancelled"; });
    d.calls.filter((c) => c.status === "pending").forEach((c) => { c.status = "cancelled"; });
    return out({ lead_id: unsub[1], status: "unsubscribed" });
  }

  if (method === "POST" && p === "/admin/leads/import") {
    const dry = (b as unknown as FormData).get?.("dry_run") !== "false";
    return out({ dry_run: dry, created: 8, merged: 2, skipped: 1, errors: 1, columns: { 이름: "name", 이메일: "email", 회사명: "company_name" }, ignored_columns: ["비고2"],
      details: { created: [], merged: [], skipped: [], errors: [{ row: 11, error: "이메일 형식이 올바르지 않습니다" }] } });
  }

  if (method === "GET" && p === "/admin/replies") {
    const cls = q.get("classification"), by = q.get("handled_by");
    const rows: ReplyRow[] = Object.values(db.details).flatMap((dd) => dd.replies.map((r) => ({ ...r, lead: brief(r.lead_id) })))
      .filter((r) => (!cls || r.classification === cls) && (!by || r.handled_by === by)).sort((a, b2) => b2.received_at.localeCompare(a.received_at));
    return out({ replies: rows });
  }
  if (method === "GET" && p === "/admin/approvals") return out({ approvals });
  if (method === "GET" && p === "/admin/kb") return out({ docs: kbFromRuns() });
  if (method === "GET" && p === "/admin/status") {
    const s: SystemStatus = {
      mode: { send: "sandbox", llm_default: "claude", providers: { claude: true, gemini: false } },
      slack: { configured: false, signing_configured: false, channel: null, approvers: 0, notify_kinds: ["approval", "needs_human", "unsubscribe", "handoff", "followup", "call_due", "reminder"], web_url: null },
      safeguards: { require_consent: false, max_sends_per_day: 50, sent_today: allMessages().filter((m) => m.status === "sent").length, sender_name: "주식회사 워크핏(가상)", sender_contact: "sales@workfit.example" },
      knowledge_docs: kbFromRuns().length,
      chat: { enabled: true, slack_events: false },
      memory: { active_notes: notes.filter((n) => n.status === "active").length },
    };
    return out(s);
  }
  if (method === "POST" && p === "/admin/notify-test") return out({ posted: false, reason: "시연 데이터에서는 Slack으로 보내지 않습니다" });

  if (method === "GET" && p === "/admin/metrics") {
    const t = metricsOf(timings);
    return out({ ...t, rows: [["승인", "승인 대기를 제외한 처리 건수", "4"], ["승인", "그대로 승인 / 수정 승인 / 반려", "2 / 1 / 1"], ["승인", "검토 시간 중앙값", "38초"],
      ["에이전트", "초안 1건당 처리 시간 중앙값", "17초"], ["에이전트", "근거 없는 사실이 걸러진 비율", "0%"], ["답장 분류", "사람 확인으로 넘긴 비율", "25%"], ...t.rows] });
  }
  if (method === "GET" && p === "/admin/baseline") return out(baselineOf(timings));
  if (method === "POST" && p === "/admin/baseline") {
    const task = String(b.task ?? "");
    const seconds = b.seconds != null ? Number(b.seconds) : Number(b.minutes) * 60;
    if (!(task in BASELINE_TASKS) || !(seconds > 0 && seconds <= 8 * 3600)) throw new ApiError(400, "task는 정해진 과제 중 하나이고, 시간은 0보다 크고 8시간 이하여야 합니다");
    timings.push({ task, seconds: Math.round(seconds), label: String(b.label ?? "").trim().slice(0, 100) || null, recorded_by: "시연" });
    return out({ ok: true });
  }

  if (method === "POST" && p === "/jobs/research") {
    const id = (b.lead_ids as string[])[0];
    setStatus(id, "researched");
    detailOf(id).facts.push({ id: uid("fact"), lead_id: id, field: "summary", value: "시연용으로 새로 조사한 기업 개요입니다.", source_type: "dart", source_url: "https://opendart.fss.or.kr/", retrieved_at: nowIso() });
    addRun(id, "research", "홈페이지와 공시에서 확인한 사실을 저장했습니다.");
    return out({ processed: 1, results: [] });
  }
  if (method === "POST" && p === "/jobs/draft") {
    const id = (b.lead_ids as string[])[0];
    const d = detailOf(id);
    const run = addRun(id, "draft", "승인된 자료를 근거로 초안을 제출합니다.");
    const m: Message = {
      id: uid("msg"), lead_id: id, run_id: run.id, kind: "initial", ...mockDraft(d.lead, d.facts), status: "pending_approval", created_at: nowIso(), sent_at: null,
    };
    d.messages.unshift(m);
    setStatus(id, "awaiting_approval");
    return out({ processed: 1, results: [] });
  }
  if (method === "POST" && p === "/webhooks/reply") {
    const id = String(b.lead_id);
    const { c, conf } = classify(String(b.body));
    const reply: Reply = { id: uid("reply"), lead_id: id, message_id: null, body: String(b.body), received_at: nowIso(), classification: c, confidence: conf, handled_by: conf >= 0.8 ? "agent" : "human" };
    detailOf(id).replies.unshift(reply);
    const st: LeadStatus = c === "unsubscribe" ? "unsubscribed" : c === "interested" ? "replied" : conf >= 0.8 ? "replied" : "needs_human";
    setStatus(id, st);
    addRun(id, "reply_triage", `답장을 '${c}'로 분류했습니다 (확신도 ${conf}).`);
    return out({ classification: c, confidence: conf, lead_status: st });
  }
  if (method === "POST" && p === "/jobs/handoff") {
    const id = String(b.lead_id);
    const d = detailOf(id);
    const h: Handoff = {
      id: uid("handoff"), lead_id: id, created_at: nowIso(), sent_to: "sales-lead",
      screening_questions: [{ topic: "purpose", label: "검토 과제", question: "인사정보, 근태, 평가 중 반복 취합이나 수작업이 가장 큰 업무는 무엇인가요?" }],
      summary: { lead: { company_name: d.lead.company_name }, handoff_reason: "담당자 요청",
        research: d.facts.map((f) => ({ field: f.field, value: f.value, source_url: f.source_url })),
        selection: { score: d.score?.score ?? null, tags: d.score?.tags ?? [], breakdown: {}, note: "점수는 규칙 기반이며, 영업기회 등록 여부는 담당자가 결정합니다." },
        contact_history: d.messages.map((m) => ({ at: m.sent_at ?? m.created_at, type: "메일", subject: m.subject })), call_insights: [], interests: [], recommended_actions: ["20분 탐색 미팅 일정을 잡는다."] },
    };
    d.handoffs.unshift(h);
    setStatus(id, "handed_off");
    addRun(id, "handoff", "인계 요약을 만들었습니다.");
    return out({ handoff_id: h.id });
  }
  throw new ApiError(404, `모의 서버에 없는 요청입니다: ${method} ${p}`);
}
