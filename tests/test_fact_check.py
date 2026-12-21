"""
agent/fact_check.py 단위 테스트
코드 기반 숫자 검증이 무엇을 잡고, 무엇을 못 잡는지(한계)까지 고정해 둡니다.
"""

from agent.fact_check import check_figures, extract_figures

# 실제 실행 결과에서 가져온 확정 수치 일부
FACTS = [
    "[대출금리] 대출금리(기업) (2026년 9월): 연 4.49% / 전월 대비 0.19%p 상승 / 전년 동월 대비 0.5%p 상승",
    "[대출금리] 대출금리(가계) (2026년 9월): 연 4.96% / 전월 대비 0.2%p 상승 / 전년 동월 대비 0.79%p 상승",
    "[대출잔액] 예금은행 총대출금 (2026년 9월): 2,599.8조원 / 전월 대비 12.9조원 증가(+0.50%) / 전년 동월 대비 124.5조원 증가(+5.03%)",
]

CORRECT = (
    "기업 대출금리는 연 4.49%로 전월 대비 0.19%p, 전년 동월 대비 0.5%p 상승했다. "
    "가계 대출금리는 연 4.96%로 전월 대비 0.2%p, 전년 동월 대비 0.79%p 상승했다. "
    "총대출금은 2,599.8조원으로 전월 대비 12.9조원 증가(+0.50%)했고, 전년 동월 대비 124.5조원 증가(+5.03%)했다."
)


def test_extract_figures_parses_value_and_unit():
    assert extract_figures("2,599.8조원으로 0.20%p 상승, 증가율 +0.50%") == [
        ("2,599.8조원", (2599.8, "조원")),
        ("0.20%p", (0.2, "%p")),
        ("+0.50%", (0.5, "%")),
    ]


def test_extract_figures_ignores_dates_and_section_numbers():
    # '2026년 9월', '1. 기준금리'처럼 단위가 없는 숫자는 뽑지 않음
    assert extract_figures("## 1. 기준금리\n2026년 9월 기준") == []


def test_correct_draft_passes_with_full_coverage():
    result = check_figures(CORRECT, FACTS)
    assert result["passed"] is True
    assert result["unknown"] == []
    assert result["coverage"] == 1.0


def test_wrong_number_is_caught():
    result = check_figures(CORRECT.replace("연 4.96%", "연 4.69%"), FACTS)
    assert result["passed"] is False
    assert "4.69%" in result["unknown"]


def test_percent_point_confused_with_percent_is_caught():
    # 금리 변화를 %p가 아니라 %로 잘못 쓴 경우
    result = check_figures(CORRECT.replace("0.79%p", "0.79%"), FACTS)
    assert result["passed"] is False
    assert "0.79%" in result["unknown"]


def test_same_value_different_notation_passes():
    # 0.2%p → 0.20%p는 표기만 다르고 값은 같으므로 통과
    result = check_figures(CORRECT.replace("0.2%p", "0.20%p"), FACTS)
    assert result["passed"] is True


def test_missing_figures_lower_coverage():
    # 숫자를 일부만 쓴 초안: 틀린 숫자는 없으니 통과지만 포함률이 낮아짐
    partial = "기업 대출금리는 연 4.49%, 가계 대출금리는 연 4.96%였다."
    result = check_figures(partial, FACTS)
    assert result["passed"] is True
    assert result["coverage"] < 0.5


def test_known_limitation_swapped_labels_not_detected():
    # 알려진 한계: 기업과 가계 금리를 뒤바꿔도 두 숫자 모두 확정 수치에 있으므로 코드 검증은 통과함
    # → 이런 오류는 2단계 LLM reviewer가 잡아야 함
    swapped = CORRECT.replace("연 4.49%", "연 TMP").replace("연 4.96%", "연 4.49%").replace("연 TMP", "연 4.96%")
    result = check_figures(swapped, FACTS)
    assert result["passed"] is True