"""인사 관련 신호를 규칙으로 판정한다. 점수, 리서치, 초안이 같은 기준을 쓴다.

- HR 소식: 채용, 사업장 신설, 인수합병, 조직 개편, 성과관리 개편·HR 디지털 전환 (docs/product-scenario.md 6절).
  수상, 신제품, 실적만으로는 인사 신호로 보지 않는다.
- 담당 역할: 직책 원문이 인사·HRIS 계열인지. 직급 단어뿐이면 알 수 없음으로 둔다.
- 규모와 복잡성: 사실 문장에서 직원 수와 다법인·다사업장 단서를 읽는다.
"""

from __future__ import annotations

import re

NEWS_FIELDS = ("recent_news", "talking_point", "hr_signal")
SCOPE_TEXT = "채용, 사업장 신설, 인수합병, 조직 개편, 성과관리 개편, HR 디지털 전환"

HR_TOPICS: dict[str, re.Pattern] = {
    "채용": re.compile(
        r"채용|공채|인력\s*(?:충원|확보|확대|증원)|(?:신규|경력|상시)\s*인력|인재\s*(?:영입|확보)|(?:신입|인턴)\s*(?:사원\s*)?모집"),
    "사업장 신설": re.compile(
        r"(?:공장|연구소|사업장|캠퍼스|R&D\s*센터|연구\s*센터|생산\s*(?:기지|라인)|물류\s*센터|지점|신사옥).{0,12}"
        r"(?:신설|개설|준공|착공|설립|개소|증설|가동|이전|오픈)"
        r"|(?:신설|개설|신규|증설|새로\s*짓).{0,8}(?:공장|연구소|사업장|캠퍼스|센터|지점)"),
    "인수합병": re.compile(
        r"인수\s*합병|합병(?!증)|분사|물적\s*분할|인적\s*분할|계열사\s*편입|자회사\s*(?:편입|설립)|M&A|지분\s*인수"
        r"|인수\s*(?:했|한다|하기로|계약)"),
    "조직 개편": re.compile(
        r"조직\s*(?:개편|재편|신설)|신사업\s*(?:조직|부문|본부)|(?:본부|사업부|부문|사업본부)\s*(?:신설|통합|개편)"),
    "성과관리·HR 전환": re.compile(
        r"성과\s*(?:관리|평가)|인사\s*(?:제도|평가|시스템|혁신)|평가\s*(?:제도|체계)|HR\s*(?:디지털|시스템|플랫폼|혁신|전환)"
        r"|HRIS|직무급|임금\s*체계|근무\s*제도", re.I),
}


def hr_topics(text: str | None) -> list[str]:
    """글에서 읽히는 HR 소식 주제들. 없으면 빈 목록."""
    t = text or ""
    return [name for name, pat in HR_TOPICS.items() if pat.search(t)]


def is_hr_related(text: str | None) -> bool:
    return bool(hr_topics(text))


def is_hr_news_fact(fact: dict) -> bool:
    """소재로 쓸 수 있는 HR 소식 사실인지. 소식 계열 항목이고, HR 주제가 읽히며, 민감하지 않아야 한다."""
    from .industry import is_sensitive

    value = fact.get("value") or ""
    return fact.get("field") in NEWS_FIELDS and is_hr_related(value) and not is_sensitive(value)


def has_hr_signal(facts: list[dict]) -> bool:
    return any(is_hr_news_fact(f) for f in facts)


def _ascii_word(w: str) -> str:
    return rf"(?<![a-z]){w}(?![a-z])"


_HR_ROLE = re.compile(
    r"인사(?!이트|이드)|구성원\s*경험|조직\s*(?:문화|개발)|피플|급여|근태|인재|채용|노무|보상|인력"
    + "|" + "|".join(_ascii_word(w) for w in ("hr", "hrbp", "hris", "chro", "people", "payroll", "talent"))
    + r"|human\s*resources?", re.I)
_SENIORITY = re.compile(
    r"대표이사|대표|부사장|사장|전무|상무|이사|임원|본부장|실장|센터장|팀장|부장|차장|과장|책임|수석|선임|대리|주임|사원"
    r"|매니저|프로|크루|리드|파트장|그룹장|담당자|담당|님|[\s()·/,\-]"
    r"|manager|lead|head|director|staff|senior|junior|ceo|cto|cfo|coo|founder|chief|officer|vp|svp|evp", re.I)


def role_kind(title: str | None) -> str:
    """직책 원문의 담당 업무: hr(인사 계열), non_hr(다른 업무로 보임), unknown(직급만 있거나 비어 있음)."""
    t = (title or "").strip()
    if not t:
        return "unknown"
    if _HR_ROLE.search(t):
        return "hr"
    return "non_hr" if _SENIORITY.sub("", t) else "unknown"


_EMP = re.compile(
    r"(?P<man>\d+(?:\.\d+)?)\s*만\s*(?:(?P<rest>\d[\d,]*)\s*(?P<th>천)?)?\s*(?:여\s*)?명"
    r"|(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>천)?\s*(?:여\s*)?명")


def parse_employees(text: str | None) -> int | None:
    """직원 수 문장에서 첫 인원 수. '임직원 3,200명', '약 3.1만명'을 읽고, 못 읽으면 None."""
    m = _EMP.search(text or "")
    if not m:
        return None
    if m.group("man"):
        total = float(m.group("man")) * 10000
        if m.group("rest"):
            total += float(m.group("rest").replace(",", "")) * (1000 if m.group("th") else 1)
    else:
        total = float(m.group("n").replace(",", "")) * (1000 if m.group("unit") else 1)
    return int(total) if total >= 1 else None


_COMPLEX_WORDS = re.compile(r"계열사|자회사|종속\s*회사|그룹사|(?:국내외|해외)\s*(?:법인|사업장|공장|지사)|(?:여러|다수)\s*(?:법인|사업장|공장)")
_SITE_COUNT = re.compile(r"(\d+)\s*(?:개|곳)\s*(?:의\s*)?(?:사업장|공장|연구소|법인|지사|생산기지)")


def has_complexity(text: str | None) -> bool:
    """여러 법인·사업장을 운영한다는 단서가 문장에 있는지."""
    t = text or ""
    return bool(_COMPLEX_WORDS.search(t)) or any(int(n) >= 2 for n in _SITE_COUNT.findall(t))
