"""
evals/eval_reviewer.py
2단 검증(코드 숫자 검증 + LLM 검토)이 어떤 오류를 잡는지 측정하는 평가 스크립트

방법
- 실제로 통과한 정상 초안 1개를 기준으로, 일부러 망가뜨린 초안들을 만듭니다.
- 케이스마다 ① 코드 숫자 검증(check_figures)과 ② LLM 검토(review_draft)를 모두 돌립니다.
- LLM 검토는 실행마다 판정이 달라질 수 있으므로 케이스마다 REPEATS번 반복해 일관성을 봅니다.
- 확정 수치와 정상 초안은 실제 실행 결과(2026년 9월 기준)를 고정해서 씁니다.
  (MCP 서버·ECOS 없이 검증 장치만 시험하고, 매번 같은 조건에서 비교하기 위해)

결과는 evals/results/ 폴더에 JSON으로 저장합니다.
실행: python -m evals.eval_reviewer
비용: LLM 검토를 (케이스 수 × REPEATS)번 호출합니다.
"""

import asyncio
import json
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic

from agent.fact_check import check_figures
from agent.report_graph import ReviewResult, review_draft
from agent.simple_agent import MODEL_NAME

load_dotenv()

RESULTS_DIR = Path(__file__).resolve().parent / "results"
REPEATS = 3   # LLM 검토 반복 횟수 (판정 일관성 확인용)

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
    """정상 초안의 일부를 바꿔 '망가진 초안'을 만듭니다. 바꿀 문장이 없으면 바로 알려줍니다."""
    assert old in draft, f"초안에서 '{old}'를 찾을 수 없습니다"
    return draft.replace(old, new, 1)


def without_section(draft: str, start: str, end: str) -> str:
    """start 제목부터 end 제목 직전까지(=섹션 하나)를 지운 초안을 만듭니다."""
    assert start in draft and end in draft
    return draft.split(start)[0] + end + draft.split(end)[1]


def swapped_corp_household(draft: str) -> str:
    """기업 금리(4.49%)와 가계 금리(4.96%)를 서로 뒤바꾼 초안을 만듭니다. (임시 표시로 맞바꿈)"""
    assert "연 4.49%" in draft and "연 4.96%" in draft
    return draft.replace("연 4.49%", "연 TMP").replace("연 4.96%", "연 4.49%").replace("연 TMP", "연 4.96%")


# (케이스 이름, 초안, 오류가 있는 초안인가)
CASES = [
    ("정상 초안", CORRECT_DRAFT, False),
    # ── 6일차 기본 케이스 ──
    ("숫자 오류", broken(CORRECT_DRAFT, "연 4.96%", "연 4.69%"), True),
    ("방향 오류", broken(CORRECT_DRAFT, "0.1%p 하락했으나", "0.1%p 상승했으나"), True),
    ("외부 사실 추가", broken(
        CORRECT_DRAFT, "## 5. 종합\n",
        "## 5. 종합\n한국은행은 다음 달 기준금리 추가 인상을 예고했다. "), True),
    ("섹션 누락", without_section(CORRECT_DRAFT, "## 3. 대출잔액", "## 4. 연체율"), True),
    # ── 7일차 추가: 더 까다로운 케이스 ──
    ("%p→% 혼동", broken(CORRECT_DRAFT, "0.79%p", "0.79%"), True),
    ("대상 뒤바꿈(기업↔가계)", swapped_corp_household(CORRECT_DRAFT), True),
    ("기준월 오기", broken(CORRECT_DRAFT, "보고서 (2026년 9월)", "보고서 (2026년 8월)"), True),
    ("원인 단정", broken(
        CORRECT_DRAFT, "## 5. 종합\n",
        "## 5. 종합\n대출금리 상승은 은행들이 연체 위험에 대비해 가산금리를 올렸기 때문이다. "), True),
    ("미묘한 방향 오류", broken(CORRECT_DRAFT, "전월 대비 변동이 없었다", "전월 대비 소폭 상승했다"), True),
]


async def main() -> None:
    reviewer_model = ChatAnthropic(model=MODEL_NAME).with_structured_output(
        ReviewResult, method="json_schema"
    )

    results = []
    for name, draft, has_error in CASES:
        # ① 코드 숫자 검증: 불합격이면 '오류를 잡았다'
        code_caught = not check_figures(draft, FACTS)["passed"]

        # ② LLM 검토를 REPEATS번: 각 판정이 '불합격'이면 오류를 잡은 것
        llm_caught_list = []
        for _ in range(REPEATS):
            review: ReviewResult = await review_draft(reviewer_model, BASE_MONTH, FACTS, draft)
            llm_caught_list.append(not review.passed)
        llm_caught = sum(llm_caught_list)

        # 정상 초안은 '잡지 않아야' 정답, 오류 초안은 '잡아야' 정답
        if has_error:
            llm_correct = llm_caught
        else:
            llm_correct = REPEATS - llm_caught
        # 2단 검증 전체로 잡혔는가 (코드가 잡거나, LLM이 과반수로 잡거나)
        system_caught = code_caught or llm_caught > REPEATS // 2

        results.append({
            "case": name, "has_error": has_error,
            "code_caught": code_caught,
            "llm_caught": llm_caught, "llm_correct": llm_correct,
            "system_caught": system_caught,
        })
        print(
            f"{'[오류]' if has_error else '[정상]'} {name:<16} | "
            f"코드 {'잡음' if code_caught else '-  '} | "
            f"LLM {llm_caught}/{REPEATS} 잡음 | "
            f"LLM 정답 {llm_correct}/{REPEATS}"
        )

    # ── 요약 ──
    error_cases = [r for r in results if r["has_error"]]
    normal_cases = [r for r in results if not r["has_error"]]
    total_llm = sum(r["llm_correct"] for r in results)
    summary = {
        "cases": len(results),
        "repeats": REPEATS,
        "code_detection": f"{sum(r['code_caught'] for r in error_cases)}/{len(error_cases)}",
        "llm_accuracy": f"{total_llm}/{len(results) * REPEATS}",
        "system_detection": f"{sum(r['system_caught'] for r in error_cases)}/{len(error_cases)}",
        "false_alarms_on_normal": sum(r["code_caught"] or r["llm_caught"] > 0 for r in normal_cases),
    }
    print("\n===== 요약 =====")
    print(f"코드 검증 탐지:        {summary['code_detection']} (오류 케이스 중)")
    print(f"LLM 검토 정답률:       {summary['llm_accuracy']} (전체 판정 중)")
    print(f"2단 검증 전체 탐지:    {summary['system_detection']} (오류 케이스 중)")
    print(f"정상 초안 오탐:        {summary['false_alarms_on_normal']}건")

    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"reviewer_eval_{datetime.now():%Y%m%d_%H%M}.json"
    path.write_text(
        json.dumps({"model": MODEL_NAME, "summary": summary, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n결과 저장: {path}")


if __name__ == "__main__":
    asyncio.run(main())