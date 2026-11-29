// 모의 서버의 AI 에이전트가 쓰는 문장 규칙. 키워드로 의도를 가려 정해진 답을 만든다 (실제 에이전트는 LLM이 한다).
import type { FeedbackKind, FeedbackScope } from "../types";

export type ChatIntent = "remember" | "forget" | "send" | "rewrite" | "pending" | "help";

/** 순서가 중요하다. "앞으로 제목은 짧게"는 다시 쓰기가 아니라 기억하라는 뜻이다. */
export function detectIntent(text: string): ChatIntent {
  const t = text.replace(/\s+/g, " ");
  if (/(메모리|기억|규칙).*(지워|삭제|잊)|(지워|삭제|잊).*(메모리|기억|규칙)/.test(t)) return "forget";
  if (/기억|앞으로|다음부터|항상|늘 /.test(t)) return "remember";
  if (/발송|보내|승인해|승인하고/.test(t)) return "send";
  if (/다시 ?써|다시 ?작성|고쳐|짧|줄여|간결|간단|요약|길게|늘려|자세|풀어|바꿔/.test(t)) return "rewrite";
  if (/대기|승인 ?(목록|요청|건)|목록|보여/.test(t)) return "pending";
  return "help";
}

export type RewritePart = "subject" | "body" | "both";
export type RewriteDirection = "shorter" | "longer" | "other";

/** 고칠 곳. "제목"만 말하면 제목, "본문"이나 그냥 "메일"이면 본문, 둘 다 말하면 둘 다다 */
export function rewritePart(text: string): RewritePart {
  const subject = /제목/.test(text);
  const body = /본문|내용|문장|문단/.test(text);
  if (subject && body) return "both";
  return subject ? "subject" : "body";
}

export function rewriteDirection(text: string): RewriteDirection {
  if (/짧|줄여|간결|간단|요약/.test(text)) return "shorter";
  if (/길게|늘려|자세|풀어/.test(text)) return "longer";
  return "other";
}

const KEEP = /가설|VAT|가상 설정|\d[\d,]*만?\s*원/;

/** 문장 단위로 쪼갠다. 숫자의 소수점이나 쉼표에서는 끊지 않는다 */
const sentencesOf = (p: string): string[] => (p.match(/.+?(?:[.?!]+(?=\s|$)|$)\s*/gs) ?? [p]).map((s) => s.trim()).filter(Boolean);

export interface ShortenedBody { body: string; dropped: string[]; before: number; after: number }

/**
 * 본문을 줄인다. 인사와 소개, 메일을 보낸 이유(둘째 문단), 마지막의 미팅 요청, 서명, 법정 고지는 그대로 두고,
 * 가설 표시와 가격 문장도 뺄 수 없는 문장으로 지킨다. 나머지 중 긴 문장부터 빼서 글자 수가 약 25% 줄 때까지 뺀다.
 */
export function shortenBody(body: string): ShortenedBody {
  const cut = body.indexOf("\n\n---\n");
  const main = cut >= 0 ? body.slice(0, cut) : body;
  const foot = cut >= 0 ? body.slice(cut) : "";
  const at = main.lastIndexOf("\n\n");
  const hasSign = at >= 0 && main.length - at < 30;
  const text = hasSign ? main.slice(0, at) : main;
  const sign = hasSign ? main.slice(at) : "";

  const paras = text.split("\n").map(sentencesOf);
  const last = paras.length - 1;
  const units: { p: number; s: number; len: number; group: number }[] = [];
  paras.forEach((ss, p) => ss.forEach((s, i) => {
    if (p < 2 || KEEP.test(s) || (p === last && i === ss.length - 1)) return;
    units.push({ p, s: i, len: s.length, group: i === 0 && p !== last ? 1 : 0 });
  }));
  units.sort((a, b) => a.group - b.group || b.len - a.len);

  const before = text.length;
  const goal = Math.ceil(before * 0.75);
  const gone = new Set<string>();
  const dropped: string[] = [];
  let size = before;
  for (const u of units) {
    if (size <= goal) break;
    gone.add(`${u.p}:${u.s}`);
    dropped.push(paras[u.p][u.s]);
    size -= u.len + 1;
  }
  if (dropped.length === 0) return { body, dropped, before, after: before };
  const kept = paras
    .map((ss, p) => ss.filter((_, i) => !gone.has(`${p}:${i}`)).join(" "))
    .filter(Boolean).join("\n");
  return { body: kept + sign + foot, dropped, before, after: kept.length };
}

/** 제목을 더 짧게. 말머리, 군더더기 어미를 떼고 28자 안으로 줄인다. 제목 규칙이라 "도와드립니다"는 남긴다 */
export function shortenSubject(subject: string): string {
  const src = subject.trim();
  let s = src
    .replace(/^\s*\[[^\]]*\]\s*/, "")
    .replace(/\s*관련(하여)?\s*/g, " ")
    .replace(/\s*(안내|소개|공유|말씀)\s*드립니다\s*$/, "")
    .replace(/\s*(건|회신)\s*$/, "")
    .replace(/\s+/g, " ")
    .trim();
  if (s === src) s = s.replace(/\s*(을|를|으로|로)\s*(도와\s?드립니다)$/, " $2");
  if (s.length > 28) {
    const words = s.split(" ");
    const tail = /도와\s?드|도움/.test(words[words.length - 1]) ? words.pop()! : "";
    const room = 28 - (tail ? tail.length + 1 : 0);
    let head = words.join(" ");
    if (head.length > room) {
      const cut = head.slice(0, room);
      const at = cut.lastIndexOf(" ");
      head = (at > 6 ? cut.slice(0, at) : cut).trim();
    }
    s = [head, tail].filter(Boolean).join(" ");
  }
  return s || src;
}

/** 사용자가 한 말에서 한 줄 규칙을 뽑는다. 예: "이 고객은 앞으로 가격 이야기를 빼줘" -> "가격 이야기를 뺀다." */
export function ruleFromText(text: string): string {
  let s = text
    .replace(/\(.*?\)/g, " ")
    .replace(/(기억해 ?줘|기억해 ?주세요|기억해|메모해 ?줘|저장해 ?줘)/g, " ")
    .replace(/(앞으로|다음부터|항상)\s*/g, "")
    .replace(/^\s*이 (고객|회사|담당자)(은|는|에게는|에는|한테는)?\s*/, "")
    .replace(/[.!\s]+$/, "")
    .replace(/\s+/g, " ")
    .trim();
  const endings: [RegExp, string][] = [
    [/빼 ?(줘|주세요)?$/, "뺀다"],
    [/(쓰지|하지|넣지|언급하지) ?(마|말아) ?(줘|주세요)?$/, "$1 않는다"],
    [/(써|해|작성해) ?(줘|주세요)$/, "쓴다"],
  ];
  for (const [re, to] of endings) if (re.test(s)) { s = s.replace(re, to); break; }
  if (!s) s = text.trim();
  return s.endsWith(".") ? s : `${s}.`;
}

export function inferKind(text: string): FeedbackKind {
  if (/제목|짧|길이|줄여|문장/.test(text)) return "length";
  if (/어조|톤|존댓말|부드|딱딱/.test(text)) return "tone";
  if (/소식|소재|오프닝|보도|공시/.test(text)) return "topic";
  if (/미팅|제안|데모|링크/.test(text)) return "cta";
  if (/가격|빼|말고|금지|쓰지|언급|이야기/.test(text)) return "avoid";
  return "other";
}

/** 말에서 범위를 짐작한다. 특정 고객을 가리키면 고객, 업종이면 업종, 아니면 전체 */
export function inferScope(text: string, hasLead: boolean): FeedbackScope {
  if (hasLead && /이 (고객|회사|담당자|메일)|이 분/.test(text)) return "lead";
  if (/업종|이 산업/.test(text)) return "industry";
  return "global";
}
