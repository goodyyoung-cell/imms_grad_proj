from datetime import datetime, timedelta, timezone

from sdr_agent.hr_signals import has_complexity, is_hr_related, parse_employees, role_kind
from sdr_agent.intake import is_inbound
from sdr_agent.scoring import FIT_NEUTRAL, NO_SIGNAL_CAP, TITLE_UNKNOWN_POINTS, score_lead, title_level

NOW = datetime(2026, 11, 21, 9, 0, tzinfo=timezone.utc)


def test_demo_request_ceo_outranks_business_card_staff():
    hot = score_lead(source="demo_request", inbound_at=NOW, title="대표이사", now=NOW)
    cold = score_lead(source="business_card", inbound_at=NOW, title="사원", now=NOW)
    assert hot.score > cold.score
    assert "데모 요청" in hot.tags and "대표·임원급" in hot.tags


def test_missing_employee_count_gets_neutral_points_and_tag():
    r = score_lead(source="web_inquiry", inbound_at=NOW, title="팀장", now=NOW)
    assert r.breakdown["fit"] == FIT_NEUTRAL
    assert "직원 수 미확인" in r.tags


def test_flat_titles_are_middle_and_flagged():
    for t in ["매니저", "프로", "크루", "", None]:
        assert title_level(t) == (TITLE_UNKNOWN_POINTS, None)
    r = score_lead(source="seminar", inbound_at=NOW, title="프로", now=NOW)
    assert "직급 확인 필요" in r.tags and "담당 역할 확인 필요" in r.tags


def test_title_levels():
    assert title_level("부사장")[1] == "대표·임원"
    assert title_level("마케팅팀장")[1] == "팀장·부장"
    assert title_level("책임연구원")[1] == "과장·차장"
    assert title_level("대리")[1] == "실무자"


def test_elapsed_days_count_only_for_inbound_and_are_capped():
    inbound = score_lead(source="demo_request", inbound_at=NOW - timedelta(days=30), now=NOW)
    assert inbound.breakdown["elapsed"] == 10 and "30일 경과" in inbound.tags
    outbound = score_lead(source="target_list", inbound_at=NOW - timedelta(days=30), now=NOW)
    assert outbound.breakdown["elapsed"] == 0 and "30일 경과" not in outbound.tags


def test_max_score_is_100():
    r = score_lead(
        source="demo_request", inbound_at=(NOW - timedelta(days=10)).isoformat(), title="인사 담당 임원",
        employees=30000, multi_entity=True, hr_signal=True, recent_disclosure=True, channel_count=4, now=NOW,
    )
    assert r.score == 100
    assert "HR 신호" in r.tags and "최근 공시" in r.tags and "4개 채널 유입" in r.tags


# --- 아웃바운드 계정 우선순위 ---

def test_is_inbound_only_for_customer_requests():
    assert all(is_inbound(s) for s in ("demo_request", "web_inquiry", "seminar"))
    assert not any(is_inbound(s) for s in ("business_card", "other", "target_list", None, ""))


def test_target_list_has_its_own_source_points_and_tag():
    r = score_lead(source="target_list", inbound_at=NOW, title="인사팀장", now=NOW)
    assert r.breakdown["source"] == 8 and "조사 대상 목록" in r.tags


def test_large_company_without_hr_signal_stays_middle_or_below_and_needs_research():
    r = score_lead(source="target_list", inbound_at=NOW, title="인사팀장", employees=50000, multi_entity=True,
                   recent_disclosure=True, channel_count=5, now=NOW)
    assert r.score <= NO_SIGNAL_CAP and "추가 조사 필요" in r.tags and "HR 신호" not in r.tags


def test_hr_signal_lifts_outbound_and_removes_research_tag():
    base = dict(source="target_list", inbound_at=NOW, title="인사팀장", employees=3000, now=NOW)
    without, with_signal = score_lead(**base), score_lead(**base, hr_signal=True)
    assert with_signal.score - without.score >= 15 and "추가 조사 필요" not in with_signal.tags
    assert with_signal.breakdown["signal"] == 15


def test_hr_role_and_employee_tiers_add_points():
    hr = score_lead(source="target_list", inbound_at=NOW, title="HRBP", now=NOW)
    other = score_lead(source="target_list", inbound_at=NOW, title="마케팅 매니저", now=NOW)
    assert hr.breakdown["role"] == 10 and "인사 관련 역할" in hr.tags
    assert other.breakdown["role"] == 0 and "인사 관련 역할 미확인" in other.tags
    small = score_lead(source="target_list", inbound_at=NOW, employees=200, now=NOW)
    big = score_lead(source="target_list", inbound_at=NOW, employees=1500, now=NOW)
    assert big.breakdown["fit"] > small.breakdown["fit"] and "직원 300명 미만" in small.tags and "직원 1,000명 이상" in big.tags


def test_revenue_is_only_a_fallback_for_missing_employee_count_and_margin_is_ignored():
    with_emp = score_lead(source="target_list", inbound_at=NOW, employees=400, revenue_100m_krw=50000, now=NOW)
    assert "직원 300명 이상" in with_emp.tags and with_emp.breakdown["fit"] == 12
    by_revenue = score_lead(source="target_list", inbound_at=NOW, revenue_100m_krw=50000, now=NOW)
    assert by_revenue.breakdown["fit"] == 10
    a = score_lead(source="target_list", inbound_at=NOW, operating_margin_pct=30, now=NOW)
    b = score_lead(source="target_list", inbound_at=NOW, operating_margin_pct=-30, now=NOW)
    assert a.score == b.score


def test_inbound_demo_request_stays_ahead_of_outbound_with_the_same_attributes():
    attrs = dict(inbound_at=NOW, title="인사팀장", employees=3000, hr_signal=True, now=NOW)
    demo = score_lead(source="demo_request", **attrs)
    outbound = score_lead(source="target_list", **attrs)
    assert demo.score - outbound.score >= 22
    # 근거 없는 대기업 아웃바운드는 인사 담당자가 직접 요청한 데모보다 앞서지 못한다
    plain_demo = score_lead(source="demo_request", inbound_at=NOW, title="인사팀장", now=NOW)
    big_cold = score_lead(source="target_list", inbound_at=NOW, title="인사팀장", employees=90000, multi_entity=True, now=NOW)
    assert plain_demo.score > big_cold.score


def test_extra_channels_count_only_for_inbound():
    inbound = score_lead(source="web_inquiry", inbound_at=NOW, channel_count=3, now=NOW)
    outbound = score_lead(source="target_list", inbound_at=NOW, channel_count=3, now=NOW)
    assert inbound.breakdown["signal"] == 6 and outbound.breakdown["signal"] == 0


# --- 규칙 판정 ---

def test_hr_news_topics_and_non_hr_news():
    assert is_hr_related("2026-11-20 한빛머티리얼즈가 충북 오창에 제2공장을 착공한다")
    assert is_hr_related("올해 하반기 신입·경력 채용을 확대한다")
    assert is_hr_related("계열사 편입에 따른 조직 개편을 단행했다")
    assert is_hr_related("성과관리 제도를 개편하고 HR 시스템을 새로 도입한다")
    assert not is_hr_related("신제품 발표와 해외 전시회 수상 소식")
    assert not is_hr_related("3분기 영업이익이 역대 최대를 기록했다")
    assert not is_hr_related("당뇨 합병증 치료제 임상 결과 발표")


def test_role_kind_reads_hr_roles_and_flags_others():
    assert [role_kind(t) for t in ("인사팀장", "HR 운영 담당", "HRBP", "급여·근태 담당", "구성원경험 담당", "HRIS 담당(IT기획)",
                                   "Chief People Officer")] == ["hr"] * 7
    assert [role_kind(t) for t in ("CS팀장", "경영기획 팀장", "마케팅인사이트팀 과장")] == ["non_hr"] * 3
    assert [role_kind(t) for t in ("팀장", "매니저", "", None)] == ["unknown"] * 4


def test_parse_employees_and_complexity():
    assert parse_employees("임직원 3,200명 (2026-09 기준)") == 3200
    assert parse_employees("임직원 약 3.1만명") == 31000
    assert parse_employees("직원 수는 확인되지 않음") is None
    assert has_complexity("국내 4개 사업장과 해외 법인을 운영") and has_complexity("계열사 12곳") and not has_complexity("서울 본사 1곳")
