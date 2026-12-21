"""
evals/eval_reports.py
보고서 생성 파이프라인을 여러 번 실행해 품질 지표를 측정하는 평가 스크립트

왜 여러 번 실행하나
- LLM은 실행할 때마다 다른 문장을 쓰므로, 한 번 통과했다고 '항상 통과한다'고 말할 수 없습니다.
- 여러 번 실행해서 통과율, 재작성 횟수, 숫자 정확도를 통계로 봐야 품질을 말할 수 있습니다.

측정 지표
- 최종 통과율, 1회 통과율, 평균 초안 수
- 숫자 검증(코드) 불합격 횟수, LLM 검토 불합격 횟수
- 평균 포함률(확정 수치가 보고서에 들어간 비율), 평균 소요 시간

결과는 evals/results/ 폴더에 JSON으로 저장합니다. (README의 근거 자료)

실행: python -m evals.eval_reports 3    ← 숫자는 실행 횟수 (생략하면 3)
비용: 실행 1회당 LLM을 최소 2번(작성 1, 검토 1) 호출합니다. 재작성이 생기면 더 늘어납니다.
"""

import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from langchain.mcp import MCPAdapter
from langchain_anthropic import ChatAnthropic

from agent.report_graph import build_graph
from agent.simple_agent import MODEL_NAME, build_mcp_config

load_dotenv()

# 결과 저장 폴더 (이 파일과 같은 evals 폴더 아래 results)
RESULTS_DIR = Path(__file__).resolve().parent / "results"


async def run_once(app) -> dict:
    """그래프를 한 번 실행하면서, 노드가 끝날 때마다 결과를 모아 통계를 만듭니다."""
    stats = {
        "drafts": 0,          # generate가 실행된 횟수 = 쓴 초안 수
        "number_fails": 0,    # 코드 숫자 검증에서 불합격한 횟수
        "review_fails": 0,    # LLM 검토에서 불합격한 횟수
        "coverage": None,     # 마지막 숫자 검증의 포함률
        "passed": False,      # 최종적으로 검토를 통과했는지
        "issues": [],         # 지적된 문제 전체 (어떤 실수가 나오는지 분석용)
    }
    start = time.perf_counter()

    async for update in app.astream({}, stream_mode="updates"):
        for node_name, output in update.items():
            output = output or {}
            if node_name == "generate":
                stats["drafts"] += 1
            elif node_name == "check_numbers":
                stats["coverage"] = output["coverage"]
                if not output["numbers_passed"]:
                    stats["number_fails"] += 1
                    stats["issues"] += [f"[숫자] {i}" for i in output["review_issues"]]
            elif node_name == "review":
                if output["review_passed"]:
                    stats["passed"] = True
                else:
                    stats["review_fails"] += 1
                    stats["issues"] += [f"[검토] {i}" for i in output["review_issues"]]

    stats["seconds"] = round(time.perf_counter() - start, 1)
    stats["first_try_pass"] = stats["passed"] and stats["drafts"] == 1
    return stats


def summarize(runs: list[dict]) -> dict:
    """여러 번 실행한 결과를 요약 지표로 만듭니다."""
    n = len(runs)
    coverages = [r["coverage"] for r in runs if r["coverage"] is not None]
    return {
        "runs": n,
        "final_pass_rate": round(sum(r["passed"] for r in runs) / n, 3),
        "first_try_pass_rate": round(sum(r["first_try_pass"] for r in runs) / n, 3),
        "avg_drafts": round(sum(r["drafts"] for r in runs) / n, 2),
        "total_number_fails": sum(r["number_fails"] for r in runs),
        "total_review_fails": sum(r["review_fails"] for r in runs),
        "avg_coverage": round(sum(coverages) / len(coverages), 3) if coverages else None,
        "avg_seconds": round(sum(r["seconds"] for r in runs) / n, 1),
    }


async def main(n: int) -> None:
    async with MCPAdapter(build_mcp_config()) as adapter:
        tools = {t.name: t for t in await adapter.list_tools()}
        app = build_graph(tools, ChatAnthropic(model=MODEL_NAME))

        runs = []
        # 동시에 돌리지 않고 하나씩 실행: API 호출 한도에 걸리지 않게 하고, 실행 시간도 정확히 재기 위해
        for i in range(1, n + 1):
            stats = await run_once(app)
            runs.append(stats)
            coverage = f"{stats['coverage']:.0%}" if stats["coverage"] is not None else "-"
            print(
                f"[{i}/{n}] 최종 {'통과 ✅' if stats['passed'] else '실패 ❌'} | "
                f"초안 {stats['drafts']}개 | 숫자 불합격 {stats['number_fails']} | "
                f"검토 불합격 {stats['review_fails']} | 포함률 {coverage} | {stats['seconds']}초"
            )
            for issue in stats["issues"]:
                print(f"      - {issue}")

    summary = summarize(runs)
    print("\n===== 요약 =====")
    print(f"최종 통과율:      {summary['final_pass_rate']:.0%}")
    print(f"1회 통과율:       {summary['first_try_pass_rate']:.0%}")
    print(f"평균 초안 수:     {summary['avg_drafts']}")
    print(f"숫자 검증 불합격: {summary['total_number_fails']}회")
    print(f"LLM 검토 불합격:  {summary['total_review_fails']}회")
    if summary["avg_coverage"] is not None:
        print(f"평균 포함률:      {summary['avg_coverage']:.0%}")
    print(f"평균 소요 시간:   {summary['avg_seconds']}초")

    # 결과 저장: 파일 이름에 실행 시각을 넣어 여러 번 평가해도 덮어쓰지 않게 함
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"report_eval_{datetime.now():%Y%m%d_%H%M}.json"
    path.write_text(
        json.dumps({"model": MODEL_NAME, "summary": summary, "runs": runs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n결과 저장: {path}")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 3))