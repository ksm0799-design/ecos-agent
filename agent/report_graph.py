"""
report_graph.py
월간 은행 여신 동향 보고서를 만드는 LangGraph 워크플로 (5일차)

설계 원칙
- 꼭 지켜야 할 큰 흐름(수집 → 작성 → 검토 → 재작성)은 그래프로 '고정'합니다.
  4일차 agent.py처럼 LLM이 흐름을 정하면 도구를 빠뜨리거나 순서를 바꿀 수 있기 때문입니다.
- 계산과 단위 변환은 코드가, 글쓰기와 검토만 LLM이 합니다.
- 데이터는 여전히 MCP 서버(server.py)의 도구를 통해 가져옵니다.

그래프 구조
  START → collect_data → generate → check_numbers ─(통과)→ review ─(통과)→ END
                              ▲             │(불합격)          │(불합격)
                              └─────────────┴──────────────────┘   (최대 MAX_REVISIONS번 재작성)
"""

import asyncio
import json
import sys
import time
from typing import TypedDict

from dotenv import load_dotenv
from langchain.mcp import MCPAdapter
from langchain_anthropic import ChatAnthropic
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

# 4일차에 만든 MCP 서버 실행 설정을 그대로 재사용합니다
from agent.simple_agent import MODEL_NAME, build_mcp_config
from agent.fact_check import check_figures

load_dotenv()

# reviewer가 불합격을 줄 때 다시 쓰게 하는 최대 횟수 (무한 반복과 비용 폭주 방지)
MAX_REVISIONS = 2


# ─────────────────────────────────────────────
# 1. 그래프 상태(State): 노드들이 함께 읽고 쓰는 공용 데이터
# ─────────────────────────────────────────────
# total=False: 처음에는 비어 있다가 노드가 실행되면서 하나씩 채워지는 항목들이라 모두 선택 사항으로 둡니다
class ReportState(TypedDict, total=False):
    base_month: str            # 보고서 기준월 (예: "202609")
    facts: list[str]           # 코드가 계산·정리한 확정 수치 문장들 (LLM은 이것만 사용)
    draft: str                 # generator가 쓴 보고서 초안
    review_passed: bool        # reviewer 판정 결과
    review_issues: list[str]   # reviewer가 지적한 문제 목록 (재작성할 때 generator에 전달)
    revision_count: int        # 불합격 받은 횟수
    numbers_passed: bool       # 코드 기반 숫자 검증 결과
    coverage: float            # 확정 수치 중 초안에 들어간 숫자 비율 (0.0 ~ 1.0)    
    

# reviewer의 답을 정해진 형식(합격 여부 + 지적 목록)으로 받기 위한 틀
# 자유 문장으로 받으면 "통과인지 아닌지"를 코드가 판단하기 어려워서, 구조화된 출력으로 받습니다
class ReviewResult(BaseModel):
    passed: bool = Field(description="지적 사항이 하나도 없으면 true, 하나라도 있으면 false")
    issues: list[str] = Field(
        default_factory=list,
        description="발견한 문제. 각 항목에 문제가 된 문장을 인용하고 무엇이 틀렸는지 구체적으로 적는다",
    )


# ─────────────────────────────────────────────
# 2. 도우미 함수: MCP 결과 해석, 숫자 표기
# ─────────────────────────────────────────────
def parse_tool_result(result):
    """MCP 도구 결과를 파이썬 딕셔너리/리스트로 바꿉니다.

    4일차 실행 결과를 보면 도구 결과가 [{'type': 'text', 'text': '{JSON 문자열}'}, ...] 형태로 왔습니다.
    - 결과가 dict 하나면 text 블록 1개
    - 결과가 리스트(예: list_indicators)면 항목마다 text 블록이 1개씩
    혹시 다른 형태로 와도 처리되도록 몇 가지 경우를 함께 다룹니다.
    """
    # (내용, 부가정보) 튜플로 오는 경우 → 내용만 사용
    if isinstance(result, tuple):
        result = result[0]
    # JSON 문자열 하나로 오는 경우
    if isinstance(result, str):
        return json.loads(result)
    # text 블록 리스트로 오는 경우 (4일차에 확인한 형태)
    if isinstance(result, list) and result and isinstance(result[0], dict) and result[0].get("type") == "text":
        parsed = [json.loads(block["text"]) for block in result]
        return parsed[0] if len(parsed) == 1 else parsed
    # 이미 파이썬 객체인 경우
    return result


def _num(x: float) -> str:
    """소수점 끝의 불필요한 0을 지웁니다. 예) 0.10 → '0.1', 0.25 → '0.25', 0.50 → '0.5'"""
    return f"{abs(x):.2f}".rstrip("0").rstrip(".")


def _fmt_month(yyyymm: str) -> str:
    """'202609' → '2026년 9월'"""
    return f"{yyyymm[:4]}년 {int(yyyymm[4:])}월"


def _fmt_value(value: float, unit: str) -> str:
    """지표 값을 보고서 표기로 바꿉니다. 단위 변환도 여기서 코드로 처리합니다."""
    if unit == "십억원":
        return f"{value / 1000:,.1f}조원"   # 2599783.5십억원 → 2,599.8조원
    if unit == "연%":
        return f"연 {value:.2f}%"
    return f"{value}%"


def _fmt_change(change: dict | None, unit: str, kind: str) -> str:
    """전월/전년 대비 변화를 문장 조각으로 만듭니다. (방향 단어까지 코드가 정함)"""
    if change is None:
        return "비교 불가(과거 데이터 없음)"
    diff = change["diff"]
    if diff == 0:
        return "변동 없음"
    if kind == "rate":
        # 비율 지표: %p 차이로 표현
        return f"{_num(diff)}%p {'상승' if diff > 0 else '하락'}"
    # 금액 지표: 금액 차이(조원) + 증감률(%)
    amount = diff / 1000 if unit == "십억원" else diff
    word = "증가" if diff > 0 else "감소"
    return f"{abs(amount):,.1f}조원 {word}({change['change_rate_pct']:+.2f}%)"


def format_fact(snap: dict) -> str:
    """스냅샷 하나를 LLM에 넘길 '확정 수치' 한 줄로 만듭니다."""
    head = f"[{snap['group']}] {snap['name']}"
    if snap.get("value") is None:
        return f"{head}: {_fmt_month(snap['base_month'])} 데이터 없음"
    return (
        f"{head} ({_fmt_month(snap['base_month'])}): {_fmt_value(snap['value'], snap['unit'])}"
        f" / 전월 대비 {_fmt_change(snap['mom'], snap['unit'], snap['kind'])}"
        f" / 전년 동월 대비 {_fmt_change(snap['yoy'], snap['unit'], snap['kind'])}"
    )


def _message_text(message) -> str:
    """LLM 응답에서 글자만 꺼냅니다. (응답 내용이 문자열이 아니라 블록 리스트로 오는 경우 대비)"""
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content if isinstance(block, dict))


# ─────────────────────────────────────────────
# 2-1. 데이터 수집 (그래프 밖의 독립 함수)
# ─────────────────────────────────────────────
# 그래프 노드 안에 두지 않고 따로 뺀 이유:
#   - LLM 없이 수집만 실행해서 속도를 측정하거나 테스트할 수 있게 하려고
#   - 그래프 노드(collect_data)는 이 함수를 호출만 합니다
async def collect_facts(
    tools: dict,
    concurrent: bool = True,
    base_month: str | None = None,
) -> dict:
    """MCP 도구로 기준월과 지표 스냅샷을 모아 '확정 수치' 문장으로 만듭니다.

    Args:
        tools: {도구 이름: MCP 도구}
        concurrent: True면 서로 독립적인 조회를 동시에(asyncio.gather), False면 하나씩 순서대로
        base_month: 기준월을 직접 지정할 때 'YYYYMM'. 생략하면 공통 기준월을 자동으로 찾습니다.
                    (평가에서 여러 기준월로 보고서를 만들어 볼 때 사용)

    Returns:
        {"base_month": 기준월, "facts": 확정 수치 문장 리스트, "elapsed": 걸린 시간(초)}
    """
    start = time.perf_counter()  # 시간 측정 시작

    # ── 1단계: 기준월과 지표 목록 ──
    if base_month is None:
        # 기준월을 자동으로 찾는 경우: 두 조회는 서로 독립적이라 동시에 요청 가능
        if concurrent:
            base_raw, indicators_raw = await asyncio.gather(
                tools["find_common_base_month"].ainvoke({}),
                tools["list_indicators"].ainvoke({}),
            )
        else:
            base_raw = await tools["find_common_base_month"].ainvoke({})
            indicators_raw = await tools["list_indicators"].ainvoke({})

        base = parse_tool_result(base_raw)
        if "error" in base:
            raise RuntimeError(f"기준월을 정할 수 없습니다: {base}")
        base_month = base["base_month"]
    else:
        # 기준월을 직접 지정한 경우: 기준월 찾기를 건너뛰고 지표 목록만 조회
        indicators_raw = await tools["list_indicators"].ainvoke({})

    indicators = parse_tool_result(indicators_raw)

    # ── 2단계: 지표별 스냅샷 ──
    # 기준월이 있어야 조회할 수 있으므로 1단계가 끝난 뒤에 실행합니다 (의존 관계는 순서대로)
    async def fetch_snapshot(ind: dict) -> dict:
        raw = await tools["get_indicator_snapshot"].ainvoke(
            {"indicator_id": ind["indicator_id"], "base_month": base_month}
        )
        return parse_tool_result(raw)

    if concurrent:
        # 7개 조회는 서로 독립적이므로 동시에 요청
        # gather는 결과를 '요청한 순서대로' 돌려주므로 지표 순서가 섞이지 않습니다
        snapshots = await asyncio.gather(*(fetch_snapshot(ind) for ind in indicators))
    else:
        snapshots = [await fetch_snapshot(ind) for ind in indicators]

    # 조회 자체가 실패한 지표가 있으면 보고서를 만들지 않고 멈춥니다
    # (일부 지표가 빠진 보고서를 모르고 내보내는 것보다 명확히 실패하는 편이 안전)
    # 참고: '데이터 없음'은 실패가 아니라 정상 결과라서 error_type이 없습니다
    failed = [snap for snap in snapshots if "error_type" in snap]
    if failed:
        raise RuntimeError(f"지표 조회에 실패했습니다: {[snap['error'] for snap in failed]}")

    return {
        "base_month": base_month,
        "facts": [format_fact(snap) for snap in snapshots],
        "elapsed": time.perf_counter() - start,  # 시간 측정 끝
    }


# ─────────────────────────────────────────────
# 3. 프롬프트
# ─────────────────────────────────────────────
GENERATOR_SYSTEM = """당신은 은행 여신 동향 월간 보고서를 쓰는 애널리스트입니다.

[작성 규칙]
1. 숫자는 [확정 수치]에 있는 것만, 표기 그대로 사용한다. 새로 계산하거나 반올림하거나 추정하지 않는다.
2. 상승/하락/증가/감소/변동 없음 같은 방향도 [확정 수치]에 적힌 그대로 쓴다.
3. [확정 수치]에 없는 외부 사실(정책 발표, 경제 뉴스 등)은 쓰지 않는다.
4. 지표 사이의 관계는 "~로 보인다", "~와 함께 나타났다" 수준으로만 쓰고, 원인을 단정하지 않는다.
5. 구성은 아래 순서를 지킨다. 각 섹션은 2~3문장.
   # 월간 은행 여신 동향 보고서 (기준월)
   ## 1. 기준금리
   ## 2. 대출금리
   ## 3. 대출잔액
   ## 4. 연체율
   ## 5. 종합
6. 이전 검토 지적 사항이 주어지면 모두 반영해서 다시 쓴다."""

REVIEWER_SYSTEM = """당신은 은행 보고서 검토자입니다. [보고서 초안]을 [확정 수치]와 대조해 점검합니다.

[점검 항목]
1. 초안의 모든 숫자가 [확정 수치]와 정확히 같은가 (값, 단위, %p와 % 구분)
2. 상승/하락/증가/감소 방향이 [확정 수치]와 같은가
3. [확정 수치]에 없는 숫자나 외부 사실이 들어가 있지 않은가
4. 원인을 근거 없이 단정한 문장이 없는가
5. 필수 섹션(1. 기준금리 ~ 5. 종합)이 모두 있는가
6. 기준월이 맞게 적혀 있는가

문제가 하나도 없을 때만 passed를 true로 한다.
issues에는 문제가 된 문장을 인용하고, 무엇이 왜 틀렸는지 구체적으로 적는다.
문체나 표현 취향은 지적하지 않는다. 사실과 규칙 위반만 지적한다."""


async def review_draft(reviewer_model, base_month: str, facts: list[str], draft: str) -> ReviewResult:
    """보고서 초안을 확정 수치와 대조해 검토합니다. (그래프 밖에서도 테스트할 수 있게 독립 함수로 분리)

    Args:
        reviewer_model: ReviewResult 형식으로 답하도록 묶인 LLM
        base_month: 기준월 'YYYYMM'
        facts: 확정 수치 문장 리스트
        draft: 검토할 보고서 초안
    """
    user_msg = (
        f"[기준월] {_fmt_month(base_month)}\n\n"
        f"[확정 수치]\n" + "\n".join(facts) +
        f"\n\n[보고서 초안]\n{draft}"
    )
    return await reviewer_model.ainvoke([("system", REVIEWER_SYSTEM), ("human", user_msg)])


# ─────────────────────────────────────────────
# 4. 그래프 만들기
# ─────────────────────────────────────────────
def build_graph(tools: dict, model: ChatAnthropic):
    """노드 함수들을 정의하고 연결해서 실행 가능한 그래프를 만듭니다.

    tools: {도구 이름: MCP 도구} 딕셔너리
    model: generator와 reviewer가 함께 쓰는 LLM
    """
    # reviewer는 ReviewResult 형식으로만 답하도록 묶어둡니다
    # method="json_schema": 답변 형식을 JSON 스키마로 지정하는 방식
    #   (최신 모델은 기본 방식인 '강제 도구 호출'을 지원하지 않아서, 경고 메시지가 권한 방식으로 변경)
    reviewer_model = model.with_structured_output(ReviewResult, method="json_schema")

    # ── 노드 1: 데이터 수집 (LLM 없음) ──
    # 실제 수집은 collect_facts가 하고, 노드는 결과를 상태에 넣기만 합니다
    async def collect_data(state: ReportState) -> ReportState:
        # 그래프를 시작할 때 base_month를 넣어주면 그 달로, 없으면 공통 기준월을 자동으로
        result = await collect_facts(tools, concurrent=True, base_month=state.get("base_month"))
        return {
            "base_month": result["base_month"],
            "facts": result["facts"],
            "revision_count": 0,
            "review_issues": [],
        }
    
    # ── 노드 2: 보고서 작성 (generator) ──
    async def generate(state: ReportState) -> ReportState:
        user_msg = (
            f"[기준월] {_fmt_month(state['base_month'])}\n\n"
            f"[확정 수치]\n" + "\n".join(state["facts"])
        )
        # 재작성인 경우: 이전 검토 지적 사항을 함께 전달
        if state.get("review_issues"):
            user_msg += "\n\n[이전 검토 지적 사항 - 모두 반영할 것]\n" + "\n".join(
                f"- {issue}" for issue in state["review_issues"]
            )
        response = await model.ainvoke([("system", GENERATOR_SYSTEM), ("human", user_msg)])
        return {"draft": _message_text(response)}

    # ── 노드 2-1: 숫자 검증 (LLM 없음, 코드로 대조) ──
    # 확정 수치에 없는 숫자가 있으면 LLM 검토까지 가지 않고 바로 재작성으로 돌려보냅니다
    async def check_numbers(state: ReportState) -> ReportState:
        result = check_figures(state["draft"], state["facts"])
        update: ReportState = {
            "numbers_passed": result["passed"],
            "coverage": result["coverage"],
        }
        if not result["passed"]:
            # 지적 사항은 reviewer와 같은 자리(review_issues)에 넣어서 generator가 그대로 받게 함
            update["review_issues"] = result["issues"]
            update["revision_count"] = state["revision_count"] + 1
        return update

    # ── 분기: 숫자 검증 결과에 따라 LLM 검토로 갈지, 다시 쓸지 결정 ──
    def route_after_numbers(state: ReportState) -> str:
        if state["numbers_passed"]:
            return "review"
        if state["revision_count"] > MAX_REVISIONS:
            return "end"
        return "revise"    
    
    # ── 노드 3: 검토 (reviewer) ──
    # 실제 검토는 review_draft가 하고, 노드는 결과를 상태에 반영만 합니다
    async def review(state: ReportState) -> ReportState:
        result = await review_draft(
            reviewer_model, state["base_month"], state["facts"], state["draft"]
        )
        return {
            "review_passed": result.passed,
            "review_issues": result.issues,
            # 불합격일 때만 횟수를 늘립니다
            "revision_count": state["revision_count"] + (0 if result.passed else 1),
        }

    # ── 분기: 검토 결과에 따라 끝낼지, 다시 쓸지 결정 ──
    def route_after_review(state: ReportState) -> str:
        if state["review_passed"]:
            return "end"
        if state["revision_count"] > MAX_REVISIONS:
            return "end"  # 재작성 한도 초과: 마지막 초안과 지적 사항을 그대로 남기고 종료
        return "revise"

    # ── 노드와 연결선 등록 ──
    graph = StateGraph(ReportState)
    graph.add_node("collect_data", collect_data)
    graph.add_node("generate", generate)
    graph.add_node("check_numbers", check_numbers)
    graph.add_node("review", review)

    graph.add_edge(START, "collect_data")
    graph.add_edge("collect_data", "generate")
    graph.add_edge("generate", "check_numbers")      # 작성 후 먼저 코드로 숫자 검증
    graph.add_conditional_edges(
        "check_numbers", route_after_numbers,
        {"review": "review", "revise": "generate", "end": END},
    )
    graph.add_conditional_edges(
        "review", route_after_review,
        {"revise": "generate", "end": END},
    )

    return graph.compile()


# ─────────────────────────────────────────────
# 5. 실행
# ─────────────────────────────────────────────
async def main(mode: str) -> None:
    async with MCPAdapter(build_mcp_config()) as adapter:
        tool_list = await adapter.list_tools()
        tools = {t.name: t for t in tool_list}   # 이름으로 바로 꺼내 쓰기 위해 딕셔너리로
        model = ChatAnthropic(model=MODEL_NAME)
        app = build_graph(tools, model)

        # [모드 1] 그래프 구조만 출력 (LLM 호출 없음, 비용 0원)
        # Mermaid 형식이라 나중에 README의 아키텍처 그림으로 쓸 수 있습니다
        if mode == "graph":
            print(app.get_graph().draw_mermaid())
            return

        # [모드 2] 수집 속도 비교 (LLM 호출 없음, 비용 0원)
        # 같은 데이터를 순차 방식과 동시 방식으로 각각 수집해서 시간과 결과를 비교합니다
        if mode == "collect":
            sequential = await collect_facts(tools, concurrent=False)
            concurrent = await collect_facts(tools, concurrent=True)
            print(f"순차 수집: {sequential['elapsed']:.1f}초")
            print(f"동시 수집: {concurrent['elapsed']:.1f}초")
            print(f"단축률:   {(1 - concurrent['elapsed'] / sequential['elapsed']) * 100:.0f}%")
            # 속도만 빨라지고 결과는 같아야 의미가 있으므로 결과도 비교합니다
            same = sequential["facts"] == concurrent["facts"]
            print(f"결과 동일: {'예 ✅' if same else '아니요 ❌'}")
            return

        # [모드 3] 실제 실행: 노드가 하나 끝날 때마다 진행 상황을 출력
        final: ReportState = {}
        async for update in app.astream({}, stream_mode="updates"):
            for node_name, output in update.items():
                final.update(output or {})
                if node_name == "collect_data":
                    print(f"[수집 완료] 기준월 {output['base_month']}, 확정 수치 {len(output['facts'])}개")
                    for fact in output["facts"]:
                        print(f"   {fact}")
                elif node_name == "generate":
                    print(f"\n[작성 완료] 초안 {final.get('revision_count', 0) + 1}번째")
                elif node_name == "check_numbers":
                    if output["numbers_passed"]:
                        print(f"[숫자 검증] 통과 ✅ (확정 수치 포함률 {output['coverage']:.0%})")
                    else:
                        print(f"[숫자 검증] 불합격 ❌ 지적 {len(output['review_issues'])}건")
                        for issue in output["review_issues"]:
                            print(f"   - {issue}")
                elif node_name == "review":
                    if output["review_passed"]:
                        print("[검토] 통과 ✅")
                    else:
                        print(f"[검토] 불합격 ❌ 지적 {len(output['review_issues'])}건")
                        for issue in output["review_issues"]:
                            print(f"   - {issue}")

    print("\n" + "=" * 60)
    print(final.get("draft", "(초안 없음)"))
    if not final.get("review_passed"):
        print("\n⚠️ 재작성 한도를 넘겨 검토를 통과하지 못한 초안입니다.")


if __name__ == "__main__":
    # python -m agent.report_graph graph   → 그래프 구조만 확인 (비용 없음)
    # python -m agent.report_graph collect → 수집 속도 비교 (비용 없음)
    # python -m agent.report_graph         → 보고서 생성 실행
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "run"))