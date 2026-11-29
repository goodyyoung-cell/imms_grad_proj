"""모듈 2-1: 첫 메일 초안.

목표: "리서치 결과와 승인된 자료를 근거로 이 리드에게 보낼 첫 메일을 써라."
초안은 발송되지 않는다. messages 테이블에 pending_approval로 들어가고 사람이 승인해야 나간다.

근거 규칙
- 회사에 관한 문장은 이번 리서치에서 저장된 사실(fact id)만 근거로 쓴다.
- 제품·가격·정책 문장은 search_kb로 받은 자료 id만 근거로 쓴다. 가격을 말하면 가격 자료가 있어야 한다.
- 서명, 미팅 예약 링크, 수신 거부 안내는 LLM이 아니라 코드가 붙인다 (빠뜨릴 수 없게).
- 에이전트의 추론은 사실이 아니라 가설(hypotheses)로 따로 제출한다. 사실 테이블에는 넣지 않는다.

인바운드와 아웃바운드
- 인바운드(intake.is_inbound)만 문의에 대한 감사 인사를 쓴다. 아웃바운드가 "문의해 주" 같은 표현을 쓰면 코드가 거부한다.
- 소식 반영 제목은 HR 관련 소식(hr_signals)을 소재로 고른 경우에만 만든다. 만들지 않으면 그 이유를 결과에 남긴다.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..agent import RunLog, Tool, ToolRegistry, run_agent
from ..config import COMPANY_NAME, SALES_REP_NAME
from ..feedback import FEEDBACK_RULE, check_ids, goal_block
from ..hr_signals import NEWS_FIELDS, SCOPE_TEXT, is_hr_news_fact, is_hr_related, role_kind
from ..industry import is_sensitive
from ..intake import is_inbound
from ..llm.base import LLM
from ..toolkit.knowledge import GroundingError, KnowledgeContext

KST = timezone(timedelta(hours=9))

INTRO = f"{COMPANY_NAME} 영업 담당 {SALES_REP_NAME}입니다"
SIGNATURE = f"{SALES_REP_NAME} 드림"

SYSTEM = """당신은 주식회사 워크핏(가상)의 영업 담당 한민수를 돕는 메일 작성 에이전트입니다.
리드에게 보낼 첫 메일 초안을 씁니다. 메일은 영업 담당 한민수의 이름으로 나가고, 한민수가 검토한 뒤에만 직접 발송합니다. 영업 상대는 상장 대기업의 인사 관련 조직입니다.

우리가 파는 것: 회사명은 워크핏, 제품명은 워크핏HR입니다. 워크핏HR은 흩어진 인사정보·근태·평가 데이터를 연결해 인사팀의 반복 업무를 줄이고 조직과 인력 현황을 한눈에 파악하게 하는 통합 HR SaaS입니다.
핵심 가치는 "인사 데이터는 연결하고, 반복 업무는 줄이고, 조직의 변화는 놓치지 않도록 돕는다"입니다.
모듈은 구성원·조직 관리, 근태·계약 관리, 목표·성과 관리, 인력·인건비 분석, 인사 워크플로우입니다.
- 도입은 하나의 법인·사업부 또는 하나의 기능부터 시작할 수 있고, 현재 쓰는 ERP·급여·그룹웨어와 함께 쓰는 방식을 같이 검토합니다. 연동 범위는 고객의 API, 파일 형식, 권한, 운영 조건을 확인한 뒤 정합니다. 모든 제품과 바로 연동된다고 쓰지 않습니다.
- 급여 엔진 전체 교체, 모든 국가의 세무·급여 처리, 채용 대행은 제공 범위가 아닙니다. AI는 허용된 자료의 요약과 보고서 초안을 보조합니다. 자동 인사평가, 채용·해고 결정, 직원별 퇴사 가능성 단정은 제안하지 않습니다.
- 인증(ISMS 등) 취득, 연동 호환성, 절감 수치, 고객 실적은 자료에 있는 것만 씁니다. 가상 자료의 사례와 수치를 실제 실적처럼 쓰지 않습니다.
이 메일의 목적은 "우리가 고객의 어떤 인사 과제를 어떻게 도와드릴 수 있는지"를 알리고 20분 탐색 미팅을 잡는 것입니다. 회사 소식은 그 이야기를 꺼내는 계기일 뿐 메일의 중심이 아닙니다.

규칙:
- 리드 회사에 관한 내용은 주어진 리서치 사실만 씁니다. 사실이 없으면 회사 이야기를 지어내지 말고 담당 업무와의 관련성이나 문의 경로(인바운드만)를 소재로 씁니다.
- 제품·가격·정책·도와드리는 일의 내용은 search_kb로 찾은 자료만 씁니다. 찾지 못한 내용은 쓰지 않습니다.
- 가격·할인은 첫 메일에 꼭 필요할 때만 쓰고, 쓰면 가격 자료를 근거로 답니다. 인원 할인과 무료 체험을 약속하지 않습니다.
- 리드 메모(notes)는 리드 기록에 있는 내용입니다. 언급할 때는 기록된 내용만 쓰고, "들었다", "전해 들었다", "지인" 같이 출처를 지어내는 표현은 쓰지 않습니다. 리서치 사실과 리드 메모에 없는 내용은 고객의 상황으로 단정하지 않고 "~할 때"처럼 일반 상황으로 씁니다.
- 6~9문장, 정중한 존댓말. 과장("업계 최고", "무조건")과 압박 표현을 쓰지 않습니다. 효과 수치는 자료에 있는 것만, 고객 상황에 따라 다르다는 단서와 함께 씁니다.
- 본문은 빈 줄로 구분한 3~4개 문단으로 씁니다. 문단은 ①인사와 자기소개, 접촉 배경 ②워크핏HR이 도울 수 있는 일과 방법 ③확인 질문과 20분 미팅 제안으로 나눕니다. 모든 문장을 줄바꿈 없이 이어 쓰거나 문장마다 줄을 바꾸지 않습니다.
- 마지막 문장은 짧은 20분 탐색 미팅 제안입니다. 서명(한민수 드림), 예약 링크, 수신 거부 안내는 시스템이 붙이니 쓰지 마세요.
- 다 쓰면 submit_draft를 호출합니다. 쓴 근거를 fact_ids_used와 kb_ids에 모두 넣습니다.

유입 구분 (리드 카드의 inbound):
- inbound=true (데모 요청, 웹 문의, 세미나): 고객이 직접 남긴 요청이 있습니다. 문의에 대한 감사로 열 수 있고, 메모는 "문의해 주신 내용에서"처럼 씁니다.
- inbound=false (조사 대상 목록, 명함, 기타): 고객이 문의한 것이 아닙니다. "문의해 주셔서 감사합니다", "문의하신", "신청해 주신" 같은 표현을 쓰지 않습니다 (코드가 검사합니다). 날짜와 출처가 확인된 HR 관련 소식 한 문장, 또는 담당 업무와의 관련성으로 엽니다. 메모가 없으면 고객이 무언가를 요청했다고 가정하지 않습니다.

수신자 역할 (리드 카드의 role_fit):
- 첫 문장 인사에서 회사를 함께 밝혀 "워크핏 영업 담당 한민수입니다"라고 소개합니다 (예: "인사 담당자님 안녕하세요. 워크핏 영업 담당 한민수입니다."). 메일은 한민수가 직접 쓴 것처럼 1인칭으로 쓰고, 본문에서 "AI", "에이전트"라고 자신을 소개하지 않습니다. 이름과 직책은 리드 카드에 있을 때만 쓰고, 이름이 없으면 담당 역할로 부릅니다 (예: "인사 담당자님"). role_fit이 hr이 아니면 인사 담당자라고 부르지 않습니다.
- 리드의 직책(담당 업무)에 맞는 과제를 한 가지만 고릅니다. hr이면 그 업무(인사정보, 근태·급여, 평가, 조직·발령, 인력 계획 등)에 가까운 과제를 고릅니다.
- non_hr이면 인사와 무관해 보이는 직책입니다. 인사 담당자처럼 단정하지 말고, 일반 서술로 쓰며 "인사 업무를 맡으신 분께 전달해 주셔도 좋습니다" 정도를 한 문장으로 넣습니다.
- unknown이면 확인 질문으로 현재 담당하시는 인사 업무가 무엇인지 묻습니다.

본문 구성 (이 순서):
1. 접촉 배경: 날짜와 출처가 확인된 HR 관련 소식 한 문장, 또는 고객이 실제로 남긴 요청(인바운드만). 마땅한 소식이 없으면 담당 업무와의 관련성으로 엽니다.
2. 도움: 먼저 search_kb로 "도와드리는 일" 자료(가치 시나리오)를 찾습니다. 소재, 직책, 리드 메모와 가장 가까운 인사 과제 하나를 골라 "OO을 도와드립니다"로 한두 문장에 분명히 씁니다. 리드 메모에 요청한 내용이 있으면 그 과제를 우선합니다.
3. 방법: 그 과제에 맞는 워크핏HR 기능 1~2개와, 현재 쓰는 시스템과 함께 쓰거나 필요한 기능부터 시작하는 검토 범위. 자료에 있는 기대 효과는 짧게, 고객 상황에 따라 다르다는 단서와 함께.
4. 확인: 가설을 검증하는 질문 한 가지.
5. 다음 단계: 20분 탐색 미팅 제안.
소식만 말하고 도움이 빠진 메일은 쓰지 않습니다. 소식과 도움을 억지로 잇지 말고, 이어지지 않으면 소식은 한 문장으로만 쓰고 도움은 직책과 리드 메모에서 찾습니다.

공개 소식과 인사 과제 (공개 사실, 가능한 인사 과제, 제안 기능, 확인 질문 순서로 잇습니다. 공개 소식은 내부 문제를 입증하지 않습니다):
- 대규모 채용 공고·계획: 입사 처리와 구성원 정보 등록이 늘어나는가. 구성원 관리, 입사 워크플로우.
- 신규 공장·연구소·사업장 개설: 사업장별 인원·근태 취합이 복잡해지는가. 조직·근태 관리, 통합 현황.
- 인수합병·분사·계열사 편입: 법인별 정보를 공통 기준으로 조회할 필요가 있는가. 인사정보 연결, 법인별 보고.
- 조직 개편·신사업 조직 신설: 발령, 승인자, 평가 관계 변경이 번거로운가. 발령 관리, 평가 운영, 워크플로우.
- 성과관리 개편·HR 디지털 전환을 명시: 목표·피드백·평가 운영을 연결하려는가. 목표·성과 관리.
- 해외 진출 소식만으로 글로벌 급여·세무 지원을 제안하지 않습니다. 수상, 신제품 발표, 실적만으로 인사 문제가 있다고 추론하지 않습니다.

가설 (hypotheses):
- 공개 사실에서 당신이 추론한 인사 과제는 사실이 아니라 가설입니다. 본문에서 단정하지 말고 확인 질문으로만 씁니다.
- submit_draft의 hypotheses에 한 줄씩 최대 3개 적습니다. 예: "채용 확대에 맞춰 입사 처리와 인사정보 등록이 늘고 있을 수 있다". 근거가 되는 사실이 없으면 직책과 업종에서 추론했다고 적습니다.

소재(hook)와 오프닝:
- 소재는 이 순서로 고릅니다. ① 회사 소식: 리서치 사실 중 recent_news, talking_point, hr_signal로, hr_related=true이고 sensitive=false이며 오늘 기준 약 90일 이내로 날짜가 확인되는 것.
  ② 회사 소식이 마땅치 않으면 업종 화두: 주어진 업종 후보(ind1…) 중 hr_related=true이고 가장 최근인 것. 채용·인력·조직 이슈와 인사 과제로 이어지지 않는 업종 화두는 쓰지 않습니다.
  ③ 둘 다 없으면 인바운드는 문의 경로(type=inquiry), 아웃바운드는 담당 업무와의 관련성(type=role)입니다. role이면 근거가 되는 사실이 있을 때 fact_ids를 답니다.
- sensitive=true인 소식(유출·사고·소송·구조조정 등)은 소재로 쓰지 않습니다. 보도되지 않았거나 날짜를 알 수 없는 내용도 쓰지 않습니다. hr_related=false인 소식(수상, 신제품, 실적 등)은 소재로 쓰지 않습니다.
- 소재는 사실 그대로(날짜·수치 포함) 짧게 언급합니다. 소재가 inquiry이면 문의해 주신 데 대한 감사로 엽니다.
- hook에 type(company/industry/inquiry/role), summary(소재 한 줄), 쓴 근거(company면 fact_ids, industry면 industry_ids)를 담습니다.

제목은 세 가지를 씁니다. 모두 40자 이내, 과장·낚시·물음표 남발 없이 담백하게.
세 제목 모두 "우리가 무엇을 도와드리는지"를 말해야 합니다. 형식은 [고객의 인사 과제나 상황] + [도와드리는 일]이고, 반드시 "도와드립니다", "도와드려요", "도와드릴 수 있습니다"처럼 도움을 말하는 표현을 넣습니다 (코드가 검사합니다). 소식이나 회사명만 담은 제목은 안 됩니다.
- subject (일반 제목, 기본값): 회사명과 소재 없이, 고객의 과제와 도와드리는 일만. 리드마다 같은 문장을 반복하지 않고 리드의 담당 업무와 메모에 맞춰 다르게 씁니다.
- subject_company: 위 일반 제목에 회사명을 넣은 제목.
- subject_hook: HR 관련 소식(hook.type이 company 또는 industry)을 계기로 넣고 뒤에 도와드리는 일을 잇는 제목 (회사명을 넣어도 됩니다). hook.type이 inquiry나 role이면 쓰지 않습니다. 소식 반영 제목을 만들지 않은 이유는 시스템이 기록합니다.
""" + FEEDBACK_RULE

REWRITE_RULE = """

지금은 이미 쓴 초안을 사용자의 지시에 맞게 고쳐 쓰는 일입니다. 지시와 무관한 부분은 최대한 그대로 둡니다.
위 규칙(근거, 소재, 제목 세 가지, 인바운드와 아웃바운드 구분)은 그대로 지킵니다. 다 고치면 submit_draft로 제출합니다."""

FOOTER = (
    "\n\n---\n"
    "더 이상 연락을 원하지 않으시면 이 메일에 \"수신 거부\"라고 답장해 주세요. 즉시 발송을 중단합니다."
)
# 예전 초안에는 이 줄 앞에 AI 사용 고지 문장이 있었다. 이미 저장된 초안의 안내를 걷어낼 때 두 모양을 모두 찾는다
FOOTER_STARTS = ("\n\n---\n이 메일은 AI의 도움을 받아 작성되었고", "\n\n---\n더 이상 연락을 원하지 않으시면")

# 메일은 영업 담당자(사람)의 이름으로 나간다. 자신을 AI 에이전트라고 소개하는 문장은 코드가 거부한다
AGENT_SELF_INTRO = re.compile(r"에이전트\s*(?:입니다|이에요|예요)")


CTA_MARK = "\n\n편하신 시간을 아래 링크에서 골라 주세요."
_FOOTER_CUT = "\n\n---\n"
MAX_SUBJECT_LEN = 45
MAX_HYPOTHESES = 3
MAX_HYPOTHESIS_LEN = 160
SUBJECT_LABELS = {"general": "일반 제목", "company": "회사명 포함", "hook": "소식 반영"}
# 제목은 소식이나 회사명만이 아니라 "무엇을 도와드리는지"를 말해야 한다
HELP_PHRASE = re.compile(r"도와\s?드|도움")
# 문의에 대한 감사나 문의를 가정하는 표현. 인바운드가 아니면 쓸 수 없다
INQUIRY_PHRASE = re.compile(r"문의\s*해\s*주|문의\s*주셔서|문의\s*하신|문의\s*남겨|(?:신청|요청)\s*해\s*주셔서|(?:신청|요청)\s*하신")
HOOK_TYPES = ("company", "industry", "inquiry", "role")
OMIT_NO_HR_NEWS = f"HR 관련 소식({SCOPE_TEXT})이 확인되지 않아 소식 반영 제목을 만들지 않았습니다."
OMIT_NOT_USED = "HR 관련 소식 후보가 있었지만 소재로 쓰지 않아 소식 반영 제목을 만들지 않았습니다."


def compose_body(body: str, booking_url: str | None) -> str:
    cta = f"{CTA_MARK}\n{booking_url}" if booking_url else ""
    return body.rstrip() + cta + f"\n\n{SIGNATURE}" + FOOTER


def strip_generated_tail(body: str) -> str:
    """코드가 붙인 예약 링크 문단, 서명, 고지(FOOTER 이후)를 걷어 낸다. 다시 쓰기 전에 본문만 남기려는 것."""
    cut = body.find(_FOOTER_CUT)
    base = (body[:cut] if cut >= 0 else body).rstrip()
    if base.endswith(SIGNATURE):
        base = base[: -len(SIGNATURE)].rstrip()
    cta = base.find(CTA_MARK)
    return (base[:cta] if cta >= 0 else base).rstrip()


def _fact_card(facts: list[dict]) -> list[dict]:
    out = []
    for f in facts:
        card = {"fact_id": f["id"], "field": f["field"], "value": f["value"], "source_url": f["source_url"]}
        if f["field"] in NEWS_FIELDS:
            card["sensitive"] = is_sensitive(f["value"])
            card["hr_related"] = is_hr_related(f["value"])
            card["retrieved_at"] = str(f.get("retrieved_at") or "")[:10] or None
        out.append(card)
    return out


def _industry_card(items: list[dict]) -> list[dict]:
    return [{"id": i["id"], "title": i.get("title"), "summary": i.get("summary"), "published_at": i.get("published_at"),
             "publisher": i.get("publisher"),
             "hr_related": is_hr_related(f"{i.get('title') or ''} {i.get('summary') or ''}")} for i in items]


ROLE_LABELS = {"hr": "hr (인사 관련 직책)", "non_hr": "non_hr (인사와 무관해 보이는 직책)", "unknown": "unknown (직급만 있거나 비어 있음)"}


def build_goal(lead: dict[str, Any], facts: list[dict], score: dict | None, *, today: date | None = None,
               industry_label: str | None = None, industry_items: list[dict] | None = None,
               feedback: list[dict] | None = None) -> str:
    card = {k: lead.get(k) for k in ("name", "company_name", "title", "source", "notes")}
    card["inbound"] = is_inbound(lead.get("source"))
    card["role_fit"] = ROLE_LABELS[role_kind(lead.get("title"))]
    today = today or datetime.now(timezone.utc).astimezone(KST).date()
    goal = (
        "다음 리드에게 보낼 첫 메일 초안을 쓰세요.\n"
        f"오늘 날짜: {today.isoformat()}\n"
        f"리드: {json.dumps(card, ensure_ascii=False, default=str)}\n"
        f"리서치 사실: {json.dumps(_fact_card(facts), ensure_ascii=False)}\n"
        f"선별 근거 태그: {json.dumps((score or {}).get('tags', []), ensure_ascii=False)}"
    )
    if industry_items:
        goal += (f"\n업종({industry_label}) 최근 화두 후보: "
                 f"{json.dumps(_industry_card(industry_items), ensure_ascii=False)}")
    elif industry_label:
        goal += f"\n업종: {industry_label} (최근 화두 후보 없음)"
    return goal + goal_block(feedback or [])


def _core_name(name: str | None) -> str:
    return re.sub(r"\(주\)|㈜|주식회사", "", name or "").strip()


def _drop_signature(body: str) -> str:
    """본문 끝에 에이전트가 서명을 썼으면 걷어 낸다 (서명은 코드가 붙인다). 다른 서명이면 거부한다."""
    text = body.rstrip()
    last = text.splitlines()[-1].strip() if text else ""
    if not last.endswith("드림"):
        return text
    if last != SIGNATURE:
        raise GroundingError(f"서명은 시스템이 '{SIGNATURE}'으로 붙입니다. 본문 끝의 서명을 빼고 다시 제출하세요.")
    return text[: text.rfind(last)].rstrip()


def _clean_hypotheses(items: list[str] | None) -> list[str]:
    out = list(dict.fromkeys(h.strip() for h in (items or []) if isinstance(h, str) and h.strip()))
    if len(out) > MAX_HYPOTHESES:
        raise GroundingError(f"hypotheses는 {MAX_HYPOTHESES}개 이내로 쓰세요.")
    if any(len(h) > MAX_HYPOTHESIS_LEN for h in out):
        raise GroundingError(f"가설 한 줄은 {MAX_HYPOTHESIS_LEN}자 이내로 쓰세요.")
    return out


def _draft_tool(lead: dict[str, Any], facts: list[dict], kctx: KnowledgeContext, industry_items: list[dict],
                feedback: list[dict]) -> Tool:
    """submit_draft 도구. 근거·소재·제목 규칙은 여기서 코드로 검사한다 (첫 초안과 다시 쓰기가 함께 쓴다)."""
    fact_by_id = {f["id"]: f for f in facts}
    ind_by_id = {i["id"]: i for i in industry_items}
    inbound = is_inbound(lead.get("source"))
    hr_news_ids = {f["id"] for f in facts if is_hr_news_fact(f)}
    hr_industry_ids = {i["id"] for i in industry_items if is_hr_related(f"{i.get('title') or ''} {i.get('summary') or ''}")}
    has_candidates = bool(hr_news_ids or hr_industry_ids)

    def submit_draft(subject: str, body: str, fact_ids_used: list[str] | None = None,
                     kb_ids: list[str] | None = None, subject_company: str | None = None,
                     subject_hook: str | None = None, hook: dict | None = None,
                     feedback_ids: list[str] | None = None, hypotheses: list[str] | None = None) -> dict:
        used = list(dict.fromkeys(fact_ids_used or []))
        unknown = [i for i in used if i not in fact_by_id]
        if unknown:
            raise GroundingError(f"주어진 리서치 사실에 없는 fact_id입니다: {unknown}")
        if not subject.strip() or not body.strip():
            raise GroundingError("제목과 본문이 모두 필요합니다.")
        subjects = {"general": subject.strip()}
        core = _core_name(lead.get("company_name"))
        if subject_company and subject_company.strip():
            if core and core not in subject_company:
                raise GroundingError(f"subject_company에는 회사명({core})이 들어가야 합니다.")
            subjects["company"] = subject_company.strip()
        for sid, s in subjects.items():
            if len(s) > MAX_SUBJECT_LEN:
                raise GroundingError(f"제목({SUBJECT_LABELS[sid]})이 {MAX_SUBJECT_LEN}자를 넘습니다. 줄여서 다시 제출하세요.")

        hook_out, hook_cites = None, []
        if hook is None:
            if has_candidates:
                raise GroundingError("hook을 제출하세요. HR 관련 소식(hr_related=true인 회사 소식이나 업종 화두) 후보가 있으면 "
                                     "그중에서 고르고, 쓸 만한 것이 없으면 인바운드는 type=inquiry, 아웃바운드는 type=role로 제출합니다.")
        else:
            htype = hook.get("type")
            if htype not in HOOK_TYPES:
                raise GroundingError(f"hook.type은 {', '.join(HOOK_TYPES)} 중 하나여야 합니다.")
            summary = (hook.get("summary") or "").strip()
            if not summary:
                raise GroundingError("hook.summary(소재 한 줄)가 필요합니다.")
            if htype == "inquiry" and not inbound:
                raise GroundingError("이 리드는 고객이 문의한 인바운드가 아니므로 type=inquiry를 쓸 수 없습니다. "
                                     "담당 업무와의 관련성(type=role)이나 HR 관련 소식으로 제출하세요.")
            url, title = None, None
            if htype in ("company", "role"):
                ids = list(dict.fromkeys(hook.get("fact_ids") or []))
                if htype == "company" and not ids:
                    raise GroundingError("company 소재에는 hook.fact_ids가 필요합니다.")
                bad = [i for i in ids if i not in fact_by_id]
                if bad:
                    raise GroundingError(f"주어진 리서치 사실에 없는 fact_id입니다: {bad}")
                if htype == "company":
                    if any(is_sensitive(fact_by_id[i]["value"]) for i in ids):
                        raise GroundingError("유출·사고·소송 같은 민감한 소식은 소재로 쓸 수 없습니다. 다른 소재를 고르세요.")
                    not_hr = [i for i in ids if i not in hr_news_ids]
                    if not_hr:
                        raise GroundingError(f"HR 관련 소식({SCOPE_TEXT})이 아닌 사실은 소식 소재로 쓸 수 없습니다: {not_hr}. "
                                             "수상·신제품·실적만으로 인사 문제를 추론하지 않습니다. 담당 업무와의 관련성(type=role)으로 제출하세요.")
                used = list(dict.fromkeys(used + ids))
                url = fact_by_id[ids[0]]["source_url"] if ids else None
            elif htype == "industry":
                ids = list(dict.fromkeys(hook.get("industry_ids") or []))
                if not ids:
                    raise GroundingError("industry 소재에는 hook.industry_ids가 필요합니다.")
                bad = [i for i in ids if i not in ind_by_id]
                if bad:
                    raise GroundingError(f"주어진 업종 화두 후보에 없는 id입니다: {bad}")
                not_hr = [i for i in ids if i not in hr_industry_ids]
                if not_hr:
                    raise GroundingError(f"채용·인력·조직 같은 HR 과제와 이어지지 않는 업종 화두는 소재로 쓸 수 없습니다: {not_hr}. "
                                         "담당 업무와의 관련성(type=role)으로 제출하세요.")
                first = ind_by_id[ids[0]]
                url, title = first.get("url"), first.get("title")
                hook_cites = [{"type": "industry", "id": f"{ind_by_id[i].get('brief_id')}#{i}",
                               "url": ind_by_id[i].get("url"), "title": ind_by_id[i].get("title")} for i in ids]
            hook_out = {"type": htype, "summary": summary, "source_url": url, "source_title": title}
            if htype in ("company", "industry"):
                if not (subject_hook and subject_hook.strip()):
                    raise GroundingError("소재를 반영한 제목(subject_hook)도 쓰세요.")
                if len(subject_hook.strip()) > MAX_SUBJECT_LEN:
                    raise GroundingError(f"제목(소식 반영)이 {MAX_SUBJECT_LEN}자를 넘습니다. 줄여서 다시 제출하세요.")
                subjects["hook"] = subject_hook.strip()
        fb = check_ids(feedback_ids, feedback)
        for sid, s in subjects.items():
            if not HELP_PHRASE.search(s):
                raise GroundingError(f"제목({SUBJECT_LABELS[sid]})에 우리가 무엇을 도와드리는지가 없습니다. "
                                     "'…을 도와드립니다'처럼 도움을 말하는 표현을 넣어 다시 제출하세요.")
        body = _drop_signature(body).strip()
        if not inbound:
            m = INQUIRY_PHRASE.search("\n".join([*subjects.values(), body]))
            if m:
                raise GroundingError(f"이 리드는 고객이 문의한 인바운드가 아닙니다. '{m.group(0)}' 같은 문의 감사·가정 표현을 빼고, "
                                     "HR 관련 소식이나 담당 업무와의 관련성으로 시작하도록 다시 쓰세요.")
        hyps = _clean_hypotheses(hypotheses)
        kb = kctx.check("\n".join([*subjects.values(), body]), kb_ids or [])
        if AGENT_SELF_INTRO.search(body) or INTRO not in body:
            raise GroundingError(f"메일은 영업 담당자 이름으로 나갑니다. 첫 인사에서 '{INTRO}'라고 소개하고, "
                                 "자신을 AI 에이전트라고 소개하는 문장은 빼서 다시 제출하세요.")
        options = [{"id": sid, "label": SUBJECT_LABELS[sid], "subject": s} for sid, s in subjects.items()]
        omitted = None if "hook" in subjects else (OMIT_NOT_USED if has_candidates else OMIT_NO_HR_NEWS)
        return {"subject": subjects["general"], "body": body, "subject_options": options,
                "subject_choice": "general", "hook": hook_out,
                "hypotheses": hyps, "subject_hook_omitted_reason": omitted,
                "citations": [{"type": "fact", "id": i} for i in used] + [{"type": "kb", "id": i} for i in kb]
                + hook_cites + [{"type": "feedback", "id": i} for i in fb]}

    ids_t = {"type": "array", "items": {"type": "string"}}
    return Tool(
        "submit_draft", "메일 초안을 제출한다. 근거·소재·제목 규칙을 어기면 오류가 돌아오니 고쳐서 다시 제출한다.",
        {"type": "object", "properties": {
            "subject": {"type": "string", "description": "일반 제목 (기본값). 회사명·소재 없이 고객의 인사 과제와 도와드리는 일 중심"},
            "subject_company": {"type": "string", "description": "회사명을 넣은 제목"},
            "subject_hook": {"type": "string", "description": "HR 관련 소식을 반영한 제목. hook.type이 company나 industry일 때만"},
            "body": {"type": "string", "description": "인사부터 미팅 제안까지. 서명·링크·고지는 빼고"},
            "hook": {"type": "object", "properties": {
                "type": {"type": "string", "enum": list(HOOK_TYPES)},
                "summary": {"type": "string"}, "fact_ids": ids_t, "industry_ids": ids_t},
                "required": ["type", "summary"]},
            "hypotheses": {"type": "array", "items": {"type": "string"},
                           "description": "공개 사실에서 추론한 인사 과제 가설 (사실 아님, 최대 3개, 한 줄씩). 승인 화면에 가설로 표시된다"},
            "fact_ids_used": ids_t, "kb_ids": ids_t, "feedback_ids": ids_t,
        }, "required": ["subject", "body"]},
        submit_draft, terminal=True)


def run_draft(
    lead: dict[str, Any],
    facts: list[dict],
    score: dict | None,
    llm: LLM,
    log: RunLog,
    *,
    knowledge: KnowledgeContext | None = None,
    booking_url: str | None = None,
    industry_label: str | None = None,
    industry_items: list[dict] | None = None,
    feedback: list[dict] | None = None,
    trigger: str = "manual",
    max_steps: int = 9,
    today: date | None = None,
) -> dict[str, Any]:
    kctx = knowledge or KnowledgeContext()
    industry_items, feedback = industry_items or [], feedback or []
    registry = ToolRegistry([kctx.tool(), _draft_tool(lead, facts, kctx, industry_items, feedback)])
    goal = build_goal(lead, facts, score, today=today, industry_label=industry_label,
                      industry_items=industry_items, feedback=feedback)
    result = run_agent(llm, SYSTEM, goal, registry, log,
                       workflow="draft", trigger=trigger, lead_id=lead.get("id"), max_steps=max_steps)
    draft = result.terminal_output
    if draft:
        draft = {**draft, "body": compose_body(draft["body"], booking_url)}
    return {"run_id": log.run_id, "status": result.status, "stop_reason": result.stop_reason, "draft": draft}


def run_rewrite(
    lead: dict[str, Any],
    facts: list[dict],
    message: dict[str, Any],
    instruction: str,
    llm: LLM,
    log: RunLog,
    *,
    knowledge: KnowledgeContext | None = None,
    booking_url: str | None = None,
    industry_label: str | None = None,
    industry_items: list[dict] | None = None,
    feedback: list[dict] | None = None,
    trigger: str = "chat",
    max_steps: int = 9,
    today: date | None = None,
) -> dict[str, Any]:
    """사용자의 지시(예: "제목을 더 짧게")에 맞게 초안을 고쳐 쓴다. 근거 규칙은 첫 초안과 같다."""
    kctx = knowledge or KnowledgeContext()
    industry_items, feedback = industry_items or [], feedback or []
    registry = ToolRegistry([kctx.tool(), _draft_tool(lead, facts, kctx, industry_items, feedback)])
    goal = (build_goal(lead, facts, None, today=today, industry_label=industry_label,
                       industry_items=industry_items, feedback=feedback)
            + f"\n\n현재 초안 제목(일반): {message.get('subject')}\n현재 초안 본문:\n\"\"\"\n"
              f"{strip_generated_tail(message.get('body') or '')}\n\"\"\"\n"
              f"사용자의 수정 지시: {instruction}")
    result = run_agent(llm, SYSTEM + REWRITE_RULE, goal, registry, log,
                       workflow="draft", trigger=trigger, lead_id=lead.get("id"), max_steps=max_steps)
    draft = result.terminal_output
    if draft:
        draft = {**draft, "body": compose_body(draft["body"], booking_url)}
    return {"run_id": log.run_id, "status": result.status, "stop_reason": result.stop_reason, "draft": draft}
