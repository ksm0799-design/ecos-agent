"""
report_graph.py의 숫자 표기·결과 해석 함수 단위 테스트
LLM이 받는 '확정 수치' 문장이 정확해야 보고서도 정확하므로, 표기 규칙을 고정해 둡니다.
"""

import json

import pytest

from agent.report_graph import _fmt_change, _fmt_value, _num, format_fact, parse_tool_result


@pytest.mark.parametrize("value, expected", [(0.10, "0.1"), (0.25, "0.25"), (0.50, "0.5"), (-0.2, "0.2")])
def test_num_strips_trailing_zeros(value, expected):
    assert _num(value) == expected


@pytest.mark.parametrize(
    "value, unit, expected",
    [
        (2599783.5, "십억원", "2,599.8조원"),   # 단위 변환 (십억원 → 조원)
        (4.96, "연%", "연 4.96%"),
        (3.0, "연%", "연 3.00%"),
        (0.4, "%", "0.4%"),
    ],
)
def test_fmt_value(value, unit, expected):
    assert _fmt_value(value, unit) == expected


@pytest.mark.parametrize(
    "change, unit, kind, expected",
    [
        (None, "연%", "rate", "비교 불가(과거 데이터 없음)"),
        ({"diff": 0}, "연%", "rate", "변동 없음"),
        ({"diff": 0.25}, "연%", "rate", "0.25%p 상승"),
        ({"diff": -0.1}, "%", "rate", "0.1%p 하락"),
        ({"diff": 12883.7, "change_rate_pct": 0.5}, "십억원", "amount", "12.9조원 증가(+0.50%)"),
        ({"diff": -5000.0, "change_rate_pct": -0.19}, "십억원", "amount", "5.0조원 감소(-0.19%)"),
    ],
)
def test_fmt_change(change, unit, kind, expected):
    assert _fmt_change(change, unit, kind) == expected


def test_format_fact_full_sentence():
    # 실제 실행에서 나온 가계 연체율 문장과 똑같이 만들어지는지
    snap = {
        "group": "연체율", "name": "연체율(가계)", "unit": "%", "kind": "rate",
        "base_month": "202609", "value": 0.4,
        "mom": {"diff": -0.1}, "yoy": {"diff": 0},
    }
    assert format_fact(snap) == (
        "[연체율] 연체율(가계) (2026년 9월): 0.4% / 전월 대비 0.1%p 하락 / 전년 동월 대비 변동 없음"
    )


def test_format_fact_no_data():
    snap = {"group": "연체율", "name": "연체율(가계)", "base_month": "202610", "value": None}
    assert format_fact(snap) == "[연체율] 연체율(가계): 2026년 10월 데이터 없음"


def test_parse_tool_result_shapes():
    # 4일차에 확인한 MCP 결과 형태: text 블록 리스트
    single = [{"type": "text", "text": json.dumps({"a": 1})}]
    multi = [{"type": "text", "text": json.dumps({"a": 1})}, {"type": "text", "text": json.dumps({"b": 2})}]
    assert parse_tool_result(single) == {"a": 1}             # 블록 1개 → dict
    assert parse_tool_result(multi) == [{"a": 1}, {"b": 2}]  # 블록 여러 개 → list
    assert parse_tool_result(json.dumps({"a": 1})) == {"a": 1}   # JSON 문자열
    assert parse_tool_result((single, None)) == {"a": 1}     # (내용, 부가정보) 튜플