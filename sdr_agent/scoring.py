"""규칙 기반 리드 점수.

LLM은 점수를 매기지 않는다. 에이전트는 이 함수를 도구로 호출하고,
돌려받은 근거 태그로 "왜 이 순서인지"를 설명한다.

계정 우선순위는 적합도(인원 규모, 조직 복잡성), HR 신호(최근 채용·사업장·인수합병·조직 개편 소식),
연락 가능성(담당 역할이 인사 계열인지)을 따로 본다 (docs/product-scenario.md 5절).
대기업이라는 이유만으로 최상위가 되지 않도록, 아웃바운드는 HR 신호가 없으면 점수가 50점을 넘지 못하고
"추가 조사 필요"가 붙는다. 인바운드는 고객이 직접 남긴 요청이라 유입 점수가 높고,
다른 조건이 같으면 아웃바운드보다 22점 이상 앞선다.

가중치는 초안이다 (docs/scope.md "아직 정하지 않은 것"). 팀 리뷰 후 조정한다.
만점은 100점이다: 유입 30, 경과일 10, 직급 10, 역할 10, 적합도 20, 신호 20.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .hr_signals import role_kind
from .intake import is_inbound

# 유입 유형·온도 (최대 30). 조사 대상 목록은 고객이 요청한 것이 아니므로 낮다
SOURCE_POINTS = {
    "demo_request": (30, "데모 요청"),
    "web_inquiry": (22, "웹 문의"),
    "seminar": (12, "세미나 참석"),
    "target_list": (8, "조사 대상 목록"),
    "business_card": (6, "명함"),
    "other": (6, "기타 유입"),
}

# 경과일: 인바운드만. 문의한 고객을 오래 기다리게 하지 않도록 하루 2점, 최대 10
DAYS_POINT_PER_DAY = 2
DAYS_POINT_MAX = 10

# 직급 사전 (최대 10). 위에서부터 먼저 맞는 단계를 쓴다
TITLE_LEVELS: list[tuple[int, str, tuple[str, ...]]] = [
    (10, "대표·임원", ("대표", "ceo", "cto", "cfo", "coo", "사장", "부사장", "전무", "상무", "이사", "임원", "본부장", "founder")),
    (8, "팀장·부장", ("팀장", "부장", "실장", "센터장", "head", "director")),
    (6, "과장·차장", ("차장", "과장", "책임", "수석", "선임")),
    (3, "실무자", ("대리", "주임", "사원", "연구원", "staff")),
]
TITLE_UNKNOWN_POINTS = 5  # 매니저·프로·크루 같은 수평 호칭은 중간 점수 + 확인 필요

# 담당 역할이 인사·HRIS 계열이면 가점 (최대 10)
ROLE_POINTS = 10

# 계정 적합도 (최대 20): 직원 수, 법인·사업장 복잡성. 임직원 300명 이상을 초기 우선순위로 본다
FIT_MAX = 20
FIT_NEUTRAL = 6
EMPLOYEE_TIERS = (
    (5000, 17, "직원 5,000명 이상"),
    (1000, 15, "직원 1,000명 이상"),
    (300, 12, "직원 300명 이상"),
    (100, 6, "직원 300명 미만"),
    (0, 2, "직원 100명 미만"),
)
COMPLEXITY_POINTS = 3
# 직원 수를 모를 때만 매출(억 원)로 규모를 가늠한다. 영업이익률은 점수에 쓰지 않는다
REVENUE_PROXY = ((10000, 10), (1000, 7), (0, 4))

# 신호 (최대 20)
HR_SIGNAL_POINTS = 15
RECENT_DISCLOSURE_POINTS = 2
EXTRA_CHANNEL_POINTS = 3
SIGNAL_MAX = 20

# 아웃바운드에 HR 신호가 없을 때의 상한. 가중치를 조정해도 지켜지게 따로 둔다
NO_SIGNAL_CAP = 50
RESEARCH_TAG = "추가 조사 필요"


@dataclass
class ScoreResult:
    score: float
    tags: list[str] = field(default_factory=list)
    breakdown: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"score": self.score, "tags": self.tags, "breakdown": self.breakdown}


def title_level(title: str | None) -> tuple[int, str | None]:
    """직급 원문을 점수와 단계 이름으로. 모르면 (중간 점수, None)."""
    t = (title or "").strip().lower()
    if t:
        for points, label, keywords in TITLE_LEVELS:
            if any(k in t for k in keywords):
                return points, label
    return TITLE_UNKNOWN_POINTS, None


def _fit_points(employees: int | None, revenue_100m_krw: float | None, multi_entity: bool) -> tuple[float, list[str]]:
    tags: list[str] = []
    if employees is not None:
        points, label = next(((p, t) for floor, p, t in EMPLOYEE_TIERS if employees >= floor), EMPLOYEE_TIERS[-1][1:])
        tags.append(label)
    elif revenue_100m_krw is not None:
        points = next((p for floor, p in REVENUE_PROXY if revenue_100m_krw >= floor), REVENUE_PROXY[-1][1])
        tags.append("직원 수 미확인")
    else:
        points = FIT_NEUTRAL
        tags.append("직원 수 미확인")
    if multi_entity:
        points += COMPLEXITY_POINTS
        tags.append("법인·사업장 복잡성")
    return min(points, FIT_MAX), tags


def score_lead(
    *,
    source: str,
    inbound_at: datetime | str,
    title: str | None = None,
    revenue_100m_krw: float | None = None,
    operating_margin_pct: float | None = None,
    recent_disclosure: bool = False,
    channel_count: int = 1,
    employees: int | None = None,
    hr_signal: bool = False,
    multi_entity: bool = False,
    now: datetime | None = None,
) -> ScoreResult:
    """operating_margin_pct는 받기만 하고 점수에 쓰지 않는다 (재무 적합도 대신 직원 수를 본다)."""
    now = now or datetime.now(timezone.utc)
    if isinstance(inbound_at, str):
        inbound_at = datetime.fromisoformat(inbound_at.replace("Z", "+00:00"))
    if inbound_at.tzinfo is None:
        inbound_at = inbound_at.replace(tzinfo=timezone.utc)

    inbound = is_inbound(source)
    tags: list[str] = []
    breakdown: dict[str, float] = {}

    src_points, src_tag = SOURCE_POINTS.get(source, SOURCE_POINTS["other"])
    breakdown["source"] = src_points
    tags.append(src_tag)

    days = max(0, (now - inbound_at).days) if inbound else 0
    breakdown["elapsed"] = min(days * DAYS_POINT_PER_DAY, DAYS_POINT_MAX)
    if days >= 1:
        tags.append(f"{days}일 경과")

    t_points, t_label = title_level(title)
    breakdown["title"] = t_points
    tags.append(f"{t_label}급" if t_label else "직급 확인 필요")

    kind = role_kind(title)
    breakdown["role"] = ROLE_POINTS if kind == "hr" else 0
    tags.append({"hr": "인사 관련 역할", "non_hr": "인사 관련 역할 미확인", "unknown": "담당 역할 확인 필요"}[kind])

    fit, fit_tags = _fit_points(employees, revenue_100m_krw, multi_entity)
    breakdown["fit"] = fit
    tags.extend(fit_tags)

    signal = 0.0
    if hr_signal:
        signal += HR_SIGNAL_POINTS
        tags.append("HR 신호")
    if recent_disclosure:
        signal += RECENT_DISCLOSURE_POINTS
        tags.append("최근 공시")
    if inbound and channel_count > 1:
        signal += EXTRA_CHANNEL_POINTS * (channel_count - 1)
        tags.append(f"{channel_count}개 채널 유입")
    breakdown["signal"] = min(signal, SIGNAL_MAX)

    total = sum(breakdown.values())
    if not inbound and not hr_signal:
        tags.append(RESEARCH_TAG)
        total = min(total, NO_SIGNAL_CAP)
    return ScoreResult(score=round(total, 1), tags=tags, breakdown=breakdown)
