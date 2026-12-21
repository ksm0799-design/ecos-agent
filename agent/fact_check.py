"""
agent/fact_check.py
보고서 초안의 숫자를 확정 수치와 코드로 대조하는 검증 모듈 (LLM 없음)

2단 검증 구조의 첫 번째 단계입니다.
  1단계(이 모듈): 숫자가 확정 수치에 있는지 코드로 확인 → 빠르고, 공짜이고, 항상 같은 결과
  2단계(reviewer): 방향, 문맥, 근거 없는 주장 등 코드로 판단하기 어려운 것을 LLM이 확인

비교 방법
- 초안과 확정 수치에서 '숫자 + 단위' 묶음(예: 0.25%p, 4.96%, 2,599.8조원)을 모두 뽑습니다.
- 글자가 아니라 (값, 단위)로 비교합니다.
  · '0.2%p'와 '0.20%p'는 같은 숫자로 봅니다 (표기만 다름)
  · '0.25%p'와 '0.25%'는 다른 숫자로 봅니다 (단위가 다름 → %p와 % 혼동을 잡아냄)
- 부호(+/-)는 비교에서 뺍니다. 방향은 '상승/하락' 같은 단어로 표현되고, 그 판단은 reviewer가 맡습니다.

알려진 한계
- 확정 수치에 있는 숫자를 '다른 지표'에 잘못 붙인 경우(예: 기업과 가계 금리를 뒤바꿈)는
  두 숫자 모두 확정 수치에 있어서 이 검증으로는 잡히지 않습니다. → reviewer가 담당
"""

import re

# '숫자 + 단위' 패턴
# - 숫자: 1,234.5 처럼 쉼표와 소수점 허용, 앞에 +/- 부호가 붙을 수 있음
# - 단위: %p, %, 조원 (%p를 %보다 먼저 써야 '0.25%p'가 '0.25%'로 잘리지 않음)
FIGURE_PATTERN = re.compile(r"[+-]?(\d[\d,]*(?:\.\d+)?)\s*(%p|%|조원)")


def extract_figures(text: str) -> list[tuple[str, tuple[float, str]]]:
    """글에서 '숫자 + 단위'를 모두 뽑습니다.

    Returns:
        [(원래 표기, (값, 단위)), ...]
        예) "2,599.8조원으로 0.20%p 상승" → [("2,599.8조원", (2599.8, "조원")), ("0.20%p", (0.2, "%p"))]
    """
    figures = []
    for match in FIGURE_PATTERN.finditer(text):
        number, unit = match.group(1), match.group(2)
        value = float(number.replace(",", ""))     # 쉼표 제거 후 숫자로
        original = match.group(0).strip()           # 메시지에 보여줄 원래 표기
        figures.append((original, (value, unit)))
    return figures


def check_figures(draft: str, facts: list[str]) -> dict:
    """초안의 숫자를 확정 수치와 대조합니다.

    Returns:
        passed:   확정 수치에 없는 숫자가 하나도 없으면 True
        unknown:  확정 수치에 없는 숫자의 원래 표기 목록 (중복 제거, 등장 순서 유지)
        coverage: 확정 수치의 서로 다른 숫자 중 초안에 등장한 비율 (0.0 ~ 1.0)
        issues:   generator에게 그대로 전달할 수 있는 지적 문장 목록
    """
    # 확정 수치에 있는 (값, 단위) 집합
    allowed = {key for fact in facts for _, key in extract_figures(fact)}

    draft_figures = extract_figures(draft)
    used = {key for _, key in draft_figures}

    # 확정 수치에 없는 숫자 (같은 표기가 여러 번 나와도 한 번만)
    unknown: list[str] = []
    for original, key in draft_figures:
        if key not in allowed and original not in unknown:
            unknown.append(original)

    coverage = len(allowed & used) / len(allowed) if allowed else 1.0

    issues = [
        f"'{fig}'는 확정 수치에 없는 숫자입니다. 확정 수치의 값과 단위(%, %p, 조원)를 그대로 사용하세요."
        for fig in unknown
    ]

    return {
        "passed": not unknown,
        "unknown": unknown,
        "coverage": round(coverage, 3),
        "issues": issues,
    }