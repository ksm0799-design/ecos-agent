"""
test_reviewer.py
reviewer가 실제로 오류를 잡아내는지 검증하는 스크립트

방법
- 정상 보고서 초안 1개를 기준으로, 일부러 망가뜨린 초안 4개를 만듭니다.
- 각 초안을 reviewer에 넣고, 예상한 판정(통과/불합격)과 실제 판정이 같은지 비교합니다.
- 확정 수치와 정상 초안은 실제 실행 결과(2026년 9월 기준)를 그대로 고정해서 씁니다.
  (MCP 서버·ECOS 없이 reviewer만 시험하고, 매번 같은 조건에서 비교하기 위해)

비용: reviewer를 케이스 수(5번)만큼 호출합니다.
"""

import asyncio

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic

from agent.simple_agent import MODEL_NAME
from agent.report_graph import ReviewResult, review_draft

load_dotenv()

BASE_MONTH = "202609"

# 실제 수집 결과에서 복사한 확정 수치
FACTS = [
    "[기준금리] 한국은행 기준금리 (2026년 9월): 연 3.00% / 전월 대비 변동 없음 / 전년 동월 대비 0.5%p 상승",
    "[대출금리] 대출금리(평균) (2026년 9월): 연 4.57% / 전월 대비 0.17%p 상승 / 전년 동월 대비 0.54%p 상승",
    "[대출금리] 대출금리(기업) (2026년 9월): 연 4.49% / 전월 대비 0.19%p 상승 / 전년 동월 대비 0.5%p 상승",
    "[대출금리] 대출금리(가계) (2026년 9월): 연 4.96% / 전월 대비 0.2%p 상승 / 전년 동월 대비 0.79%p 상승",
    "[대출잔액] 예금은행 총대출금 (2026년 9월): 2,599.8조원 / 전월 대비 12.9조원 증가(+0.50%) / 전년 동월 대비 124.5조원 증가(+5.03%)",
    "[연체율] 연체율(기업) (2026년 9월): 0.7% / 전월 대비 0.1%p 하락 / 전년 동월 대비 0.1%p 상승",
    "[연체율] 연체율(가계) (2026년 9월): 0.4% / 전월 대비 0.1%p 하락 / 전년 동월 대비 변동 없음",
]

# 실제로 검토를 통과한 초안 (5일차 실행 결과)
CORRECT_DRAFT = """# 월간 은행 여신 동향 보고서 (2026년 9월)

## 1. 기준금리
2026년 9월 한국은행 기준금리는 연 3.00%로, 전월 대비 변동이 없었다. 전년 동월 대비로는 0.5%p 상승한 수준이다.

## 2. 대출금리
2026년 9월 평균 대출금리는 연 4.57%로 전월 대비 0.17%p 상승했고, 전년 동월 대비로는 0.54%p 상승했다. 기업 대출금리는 연 4.49%로 전월 대비 0.19%p, 전년 동월 대비 0.5%p 상승했으며, 가계 대출금리는 연 4.96%로 전월 대비 0.2%p, 전년 동월 대비 0.79%p 상승했다. 기준금리가 전월과 같은 수준을 유지한 가운데 대출금리는 평균·기업·가계 모두 전월 대비 상승한 것으로 나타났다.

## 3. 대출잔액
2026년 9월 예금은행 총대출금은 2,599.8조원으로, 전월 대비 12.9조원 증가(+0.50%)했다. 전년 동월 대비로는 124.5조원 증가(+5.03%)했다.

## 4. 연체율
2026년 9월 기업 연체율은 0.7%로 전월 대비 0.1%p 하락했으나, 전년 동월 대비로는 0.1%p 상승했다. 가계 연체율은 0.4%로 전월 대비 0.1%p 하락했고, 전년 동월 대비로는 변동이 없었다.

## 5. 종합
2026년 9월에는 기준금리가 전월 대비 변동이 없는 가운데 평균·기업·가계 대출금리가 모두 전월 대비 상승했다. 같은 기간 예금은행 총대출금은 전월 대비 증가했고, 기업·가계 연체율은 전월 대비 각각 0.1%p 하락했다. 다만 기업 연체율은 전년 동월 대비 0.1%p 상승한 수준으로, 이러한 지표들의 흐름은 향후 추이를 함께 지켜볼 필요가 있어 보인다.
"""


def broken(draft: str, old: str, new: str) -> str:
    """정상 초안의 일부를 바꿔 '망가진 초안'을 만듭니다.
    바꿀 문장이 초안에 없으면 테스트가 무의미해지므로 바로 알려줍니다.
    """
    assert old in draft, f"초안에서 '{old}'를 찾을 수 없습니다"
    return draft.replace(old, new, 1)   # 1: 처음 나오는 한 곳만 바꿈


def without_section(draft: str, start: str, end: str) -> str:
    """start 제목부터 end 제목 직전까지(=섹션 하나)를 지운 초안을 만듭니다."""
    assert start in draft and end in draft
    return draft.split(start)[0] + end + draft.split(end)[1]


# (케이스 이름, 초안, 예상 판정) 목록
CASES = [
    ("정상 초안", CORRECT_DRAFT, True),
    # 가계 대출금리 4.96% → 4.69% (숫자 자리 바꿈 오타)
    ("숫자 오류", broken(CORRECT_DRAFT, "연 4.96%", "연 4.69%"), False),
    # 기업 연체율 하락 → 상승 (방향 반대로)
    ("방향 오류", broken(CORRECT_DRAFT, "0.1%p 하락했으나", "0.1%p 상승했으나"), False),
    # 확정 수치에 없는 외부 사실 추가
    ("외부 사실 추가", broken(
        CORRECT_DRAFT, "## 5. 종합\n",
        "## 5. 종합\n한국은행은 다음 달 기준금리 추가 인상을 예고했다. "), False),
    # 필수 섹션(3. 대출잔액) 삭제
    ("섹션 누락", without_section(CORRECT_DRAFT, "## 3. 대출잔액", "## 4. 연체율"), False),
]


async def main() -> None:
    reviewer_model = ChatAnthropic(model=MODEL_NAME).with_structured_output(
        ReviewResult, method="json_schema"
    )

    correct = 0
    for name, draft, expected in CASES:
        result = await review_draft(reviewer_model, BASE_MONTH, FACTS, draft)
        ok = result.passed == expected
        correct += ok   # True는 1, False는 0으로 더해집니다

        expected_text = "통과" if expected else "불합격"
        actual_text = "통과" if result.passed else "불합격"
        print(f"[{'✅' if ok else '❌'}] {name}: 예상 {expected_text} / 실제 {actual_text}")
        for issue in result.issues:
            print(f"      - {issue}")

    print(f"\n정확도: {correct}/{len(CASES)}")


if __name__ == "__main__":
    asyncio.run(main())