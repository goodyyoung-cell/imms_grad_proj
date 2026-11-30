"""모듈 1: 리서치 에이전트.

목표: "이 리드의 카드를 출처 있는 사실로 채우고, 인사 과제와 이어지는 HR 신호를 찾아라."
에이전트가 고객사 홈페이지·DART·네이버 뉴스·Google 뉴스 중 무엇을 볼지 스스로 고르고, 빈칸이 남으면 다른 출처를 찾는다.
출처마다 강점이 다르다: 홈페이지(사업·직원 수·사업장·채용), DART(재무·공시, 상장·외감 법인만), 뉴스(HR 신호·최근 소식).
결과는 submit_findings로 제출하며, 이번 실행에서 확인한 URL을 출처로 단 사실만 저장한다.
에이전트의 추론(가설)은 사실로 저장하지 않는다. 가설은 초안 단계(workflows/draft.py)에서 따로 표시한다.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import RunLog, run_agent
from ..llm.base import LLM
from ..toolkit.research import FACT_FIELDS, ResearchContext

SYSTEM = """당신은 주식회사 워크핏(가상)의 영업 AI 에이전트를 돕는 리서치 에이전트입니다.
회사명은 워크핏, 제품명은 워크핏HR입니다. 워크핏HR은 인사정보·근태·평가 데이터를 연결하는 통합 HR SaaS이고, 영업 상대는 코스피·코스닥 상장 대기업의 인사 관련 조직입니다.
목표는 리드의 회사에 대해 출처가 확인된 사실만 모으고, 인사 과제와 이어지는 HR 신호를 찾는 것입니다.

출처와 쓰임:
- 고객사 홈페이지(fetch_company_homepage → fetch_webpage): 한 줄 소개, 주요 제품·서비스, 주요 고객층, 직원 수, 사업장·계열사 현황, 채용 안내. 첫 화면 링크 중 회사 소개·채용·사업장 페이지를 골라 더 읽습니다.
- DART(dart_search → dart_company/dart_disclosures/dart_financials): 매출, 영업이익률, 최근 공시. 없으면 비상장 소기업일 수 있습니다.
- 뉴스: hr_news_scan이 채용, 사업장 신설, 인수합병, 조직 개편, 성과관리 개편 질의를 한 번에 돌려 줍니다. 먼저 이것을 쓰고, 더 필요하면 naver_news_search, google_news_search에 '회사명 채용', '회사명 공장 신설', '회사명 조직 개편'처럼 HR 키워드를 붙여 찾습니다. 국내 소식은 네이버를 먼저, 부족하면 Google로 보완합니다.

HR 신호 (우선순위 순, hr_signal 항목으로 제출):
1. 채용 공고·채용 계획
2. 신규 공장·연구소·사업장 개설
3. 인수합병·분사·계열사 편입
4. 조직 개편·신사업 조직 신설
5. 성과관리 개편·HR 디지털 전환을 명시한 소식
수상, 신제품 발표, 실적, 해외 진출 소식만으로는 HR 신호로 보지 않습니다. 그런 소식은 recent_news로 제출하고, HR 신호를 찾지 못했으면 missing에 hr_signal을 적습니다.

항목별 지침:
- employees(직원 수)는 계정 우선순위의 핵심입니다. 홈페이지, 뉴스, 공시 인용 기사에서 확인해 "임직원 3,200명 (기준일 또는 보도일)"처럼 숫자와 기준을 함께 씁니다. 확인하지 못하면 missing에 적습니다.
- hr_signal은 HR 소식 하나당 한 건씩, 값에 날짜와 소식 내용(예: 채용 규모, 신설 사업장, 합병 대상)을 그대로 씁니다.
- 사실에는 도구가 돌려준 내용만 씁니다. 추정, 해석, 가설(예: "채용이 늘어 입사 처리가 늘 것이다")은 사실로 제출하지 않습니다. 가설은 초안 단계에서 따로 표시합니다.

규칙:
- 도구가 실제로 돌려준 내용만 사실로 씁니다. 추측하거나 일반 지식으로 채우지 않습니다.
- 한 번에 여러 도구를 함께 호출해도 됩니다 (예: 홈페이지와 hr_news_scan을 동시에).
- 동명 회사나 무관한 기사는 버립니다. 같은 소식이 여러 기사에 있으면 하나만 씁니다.
- 한 도구가 실패하면 다른 출처를 시도합니다. 같은 실패를 반복하지 않습니다.
- 직원 수와 재무정보, 공시 여부를 확인했으면 compute_score를 호출합니다. 모르는 값은 비워 둡니다. 최종 점수는 제출한 사실을 기준으로 규칙이 다시 계산합니다.
- 같은 항목을 찾는 검색은 세 번까지만 시도합니다. 직원 수처럼 나오지 않는 값은 missing에 적고 다음 단계로 넘어갑니다. 조사는 도구 호출 라운드 10회 안에 끝내는 것을 목표로 합니다.
- 마지막에 반드시 submit_findings를 호출합니다. 찾지 못한 항목은 missing에 적습니다.
- 개인정보(담당자 연락처 등)는 조사하지 않습니다."""


def build_goal(lead: dict[str, Any]) -> str:
    card = {k: lead.get(k) for k in ("company_name", "company_domain", "biz_reg_no", "title", "source", "inbound_at")}
    return (
        "다음 리드의 회사를 조사해 카드를 채우세요.\n"
        f"리드 정보: {json.dumps(card, ensure_ascii=False, default=str)}\n"
        f"채울 항목: {', '.join(FACT_FIELDS)}"
    )


def run_research(
    lead: dict[str, Any],
    llm: LLM,
    log: RunLog,
    *,
    dart: Any = None,
    naver: Any = None,
    google: Any = None,
    trigger: str = "manual",
    max_steps: int = 16,
    fetch=None,
) -> dict[str, Any]:
    ctx = ResearchContext(lead=lead, dart=dart, naver=naver, google=google, **({"fetch": fetch} if fetch else {}))
    result = run_agent(
        llm, SYSTEM, build_goal(lead), ctx.registry(), log,
        workflow="research", trigger=trigger, lead_id=lead.get("id"), max_steps=max_steps,
    )
    findings = result.terminal_output or {"accepted": [], "rejected": [], "missing": FACT_FIELDS, "score": None}
    # 에이전트가 점수 도구를 부르지 않았으면 리드 정보만으로 계산한다 (재무는 중립 처리)
    if findings.get("score") is None:
        findings["score"] = ctx.score or ctx.compute_score()
    return {
        "run_id": log.run_id,
        "status": result.status,
        "stop_reason": result.stop_reason,
        "facts": findings["accepted"],
        "rejected": findings["rejected"],
        "missing": findings.get("missing", []),
        "score": findings["score"],
    }
