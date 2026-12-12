"""
server.py
ECOS 금융지표 보고서 에이전트가 사용할 MCP 서버 (1일차: 기본 골격)

MCP 서버란?
- AI 에이전트가 쓸 수 있는 "도구(tool)"를 모아서 표준 방식(MCP)으로 제공하는 프로그램입니다.
- 에이전트는 이 서버에 접속해서 "어떤 도구가 있는지" 목록을 받고,
  필요할 때 도구 이름과 입력값을 보내 실행 결과를 받아갑니다.
- 오늘은 ECOS 연결 전이라, 보고서에 꼭 필요한 '증감률 계산' 도구 하나만 만듭니다.
"""

# MCP 공식 SDK v2의 고수준 서버 클래스
# (v1에서는 FastMCP라는 이름이었지만 v2에서 MCPServer로 바뀌었습니다)
from mcp.server import MCPServer

# 서버 객체 생성
# 괄호 안의 이름은 에이전트(클라이언트)가 접속했을 때 보이는 서버 이름입니다
mcp = MCPServer("ecos-report-server")

# @mcp.tool() 을 함수 위에 붙이면 그 함수가 MCP 도구로 등록됩니다.
# - 함수 이름        → 도구 이름 (에이전트가 이 이름으로 호출)
# - 함수의 docstring → 도구 설명 (LLM이 이걸 읽고 언제 쓸지 판단하므로 구체적으로 쓰는 게 중요)
# - 타입 힌트(float)  → 입력값 형식 (SDK가 자동으로 검증 규칙을 만들어 줌)
@mcp.tool()
def calc_change_rate(previous: float, current: float) -> dict:
    """두 시점 값의 증감폭과 증감률(%)을 계산합니다.

    전월 대비, 전년 동월 대비 같은 보고서 수치를 만들 때 사용합니다.
    금리처럼 단위가 %인 지표는 증감률보다 증감폭(%p)으로 표현하는 것이 일반적입니다.

    Args:
        previous: 비교 기준 시점의 값 (예: 전월 값)
        current: 현재 시점의 값 (예: 당월 값)
    """
    # 기준값이 0이면 나눗셈을 할 수 없으므로, 오류 대신 이유를 담아 돌려줍니다.
    # (도구에서 예외를 던지는 것보다, 에이전트가 읽고 판단할 수 있는 형태로 주는 게 다루기 쉽습니다)
    if previous == 0:
        return {
            "error": "기준값(previous)이 0이라 증감률을 계산할 수 없습니다.",
            "previous": previous,
            "current": current,
        }

    # 증감폭: 단순 차이 (금리 지표라면 이 값이 곧 %p 변화)
    diff = current - previous

    # 증감률: 기준값 대비 몇 % 변했는지
    # abs()를 쓴 이유: 기준값이 음수일 때도 '증가면 +, 감소면 -' 부호가 맞게 나오도록
    change_rate_pct = diff / abs(previous) * 100

    # 보고서에 바로 쓸 수 있게 반올림해서 돌려줍니다
    return {
        "previous": previous,
        "current": current,
        "diff": round(diff, 4),
        "change_rate_pct": round(change_rate_pct, 2),
    }