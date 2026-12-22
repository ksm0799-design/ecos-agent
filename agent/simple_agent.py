"""
agent.py
MCP 서버(server.py)의 도구를 사용하는 Claude 에이전트 (4일차: 연결 확인용 기본 에이전트)

전체 흐름:
  1) 에이전트가 MCP 서버를 실행하고 연결 (stdio 방식: 같은 PC에서 표준 입출력으로 통신)
  2) 서버에 도구 목록을 요청 (tools/list)
  3) Claude에게 질문 + 도구 목록 전달
  4) Claude가 필요한 도구를 고르면, 에이전트가 서버에 실행 요청 (tools/call)
  5) 결과를 다시 Claude에 전달 → Claude가 최종 답변 작성

오늘은 LangChain이 제공하는 기본 에이전트(create_agent)로 '연결'만 확인합니다.
generator / reviewer 흐름은 5일차에 LangGraph로 직접 설계합니다.
"""

import asyncio
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.mcp import MCPAdapter
from langchain_anthropic import ChatAnthropic

# .env 파일에서 ANTHROPIC_API_KEY를 읽어 환경변수로 등록
# (ChatAnthropic이 이 이름의 환경변수에서 자동으로 키를 찾습니다)
load_dotenv()

# 프로젝트 폴더 (= ecos-agent). 이 파일은 agent 폴더 안에 있으므로 한 단계 위
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 사용할 Claude 모델
# Sonnet: 성능과 비용의 균형이 좋아서 개발·테스트용으로 적당합니다
MODEL_NAME = "claude-sonnet-5-5"


def build_mcp_config() -> dict:
    """에이전트가 MCP 서버에 어떻게 연결할지 정하는 설정을 만듭니다.

    두 가지 방식을 환경변수로 고릅니다.
    1) HTTP 방식: MCP_SERVER_URL이 있으면, 이미 떠 있는 MCP 서버(로컬 또는 Docker)에 주소로 접속
       예) MCP_SERVER_URL=http://127.0.0.1:8000/mcp
    2) stdio 방식: 없으면, 에이전트가 MCP 서버를 하위 프로세스로 직접 실행 (4일차부터 쓰던 방식)
    """
    server_url = os.getenv("MCP_SERVER_URL")
    if server_url:
        # url이 있으면 HTTP 방식으로 판단합니다
        return {"mcpServers": {"ecos": {"url": server_url}}}

    # ── stdio 방식 (기존) ──
    # mcp 명령어는 가상환경(.venv\Scripts)에 설치된 것을 찾아 씁니다
    mcp_cli = shutil.which("mcp")
    if mcp_cli is None:
        raise SystemExit("mcp 명령어를 찾지 못했습니다. 가상환경(.venv)이 켜져 있는지 확인하세요.")

    return {
        "mcpServers": {
            "ecos": {
                "command": mcp_cli,
                "args": ["run", str(PROJECT_ROOT / "mcp_server" / "server.py")],
            }
        }
    }


async def show_tools() -> None:
    """[모드 1] Claude 없이 MCP 서버 연결과 도구 목록만 확인합니다. (API 비용 없음)"""
    async with MCPAdapter(build_mcp_config()) as adapter:
        tools = await adapter.list_tools()
        print(f"MCP 서버 연결 성공! 도구 {len(tools)}개를 불러왔습니다.\n")
        for tool in tools:
            # LangChain 도구로 변환된 결과: 이름과 설명(=server.py의 docstring)을 확인
            first_line = (tool.description or "").strip().splitlines()[0]
            print(f"- {tool.name}: {first_line}")


async def run_agent(question: str) -> None:
    """[모드 2] Claude가 질문을 받고 스스로 도구를 골라 호출해서 답변합니다."""
    async with MCPAdapter(build_mcp_config()) as adapter:
        tools = await adapter.list_tools()

        # LLM(두뇌) 준비
        # 참고: 최신 모델은 temperature를 바꿀 수 없어 기본값을 그대로 씁니다.
        #       보고서 수치의 일관성은 LLM이 아니라 MCP 도구의 계산으로 보장합니다.
        model = ChatAnthropic(model=MODEL_NAME)

        # 기본 에이전트 생성: "LLM 판단 → 도구 실행 → 결과를 LLM에 전달"을 답이 나올 때까지 반복
        agent = create_agent(model, tools)

        result = await agent.ainvoke(
            {"messages": [{"role": "user", "content": question}]}
        )

    # ── 실행 과정 출력: Claude가 어떤 도구를 어떤 순서로 불렀는지 확인 ──
    print("=" * 60)
    print("[실행 과정]")
    for msg in result["messages"]:
        # Claude가 도구 호출을 요청한 메시지
        for call in getattr(msg, "tool_calls", None) or []:
            print(f"  → 도구 호출: {call['name']}({call['args']})")
        # 도구 실행 결과 메시지 (길면 앞부분만)
        if msg.type == "tool":
            content = str(msg.content)
            print(f"  ← 결과({msg.name}): {content[:150]}{'…' if len(content) > 150 else ''}")

    # 마지막 메시지 = Claude의 최종 답변
    print("=" * 60)
    print("[최종 답변]")
    print(result["messages"][-1].content)


if __name__ == "__main__":
    # 실행 예)
    #   python -m agent.simple_agent tools   → 도구 목록만 확인
    #   python -m agent.simple_agent         → 기본 질문으로 에이전트 실행
    if len(sys.argv) > 1 and sys.argv[1] == "tools":
        asyncio.run(show_tools())
    else:
        question = (
            "보고서 기준월을 먼저 확인한 뒤, 그 기준월의 가계대출 금리와 가계 연체율을 "
            "전월 대비 변화와 함께 3문장으로 요약해줘."
        )
        asyncio.run(run_agent(question))