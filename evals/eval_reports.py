"""
evals/eval_reports.py
보고서 생성 파이프라인을 여러 번 실행해 품질 지표를 측정하는 평가 스크립트

두 가지 모드
1) 반복 평가: 같은 기준월(자동)로 N번 생성 → LLM의 실행마다 차이를 측정
     python -m evals.eval_reports 3
2) 기준월별 평가: 기준월을 바꿔가며 생성 → 상승·하락·변동 없음이 섞인 다양한 상황에서 측정
     python -m evals.eval_reports months                  (기본: 2026년 4~9월)
     python -m evals.eval_reports months 202607 202608    (직접 지정)

측정 지표
- 최종 통과율, 1회 통과율, 평균 초안 수
- 숫자 검증(코드) 불합격 횟수, LLM 검토 불합격 횟수
- 평균 포함률(확정 수치가 보고서에 들어간 비율), 평균 소요 시간

결과는 evals/results/ 폴더에 JSON으로 저장합니다. (README의 근거 자료)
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

# 기준월별 평가의 기본 기준월
# - 7개 지표 모두 데이터가 있는 기간
# - 연체율 월별 데이터가 2023년 12월부터라, 전년 동월(2025년 4~9월) 비교도 빠지지 않는 기간
DEFAULT_MONTHS = ["202604", "202605", "202606", "202607", "202608", "202609"]

# 확정 수치에서 셀 방향 단어 (다양한 상황을 시험했는지 확인하는 근거)
DIRECTION_WORDS = ["상승", "하락", "증가", "감소", "변동 없음"]


async def run_once(app, base_month: str | None = None) -> dict:
    """그래프를 한 번 실행하면서, 노드가 끝날 때마다 결과를 모아 통계를 만듭니다.

    Args:
        base_month: 지정하면 그 달로, None이면 공통 기준월(자동)로 보고서를 만듭니다.
    """
    stats = {
        "base_month": base_month,
        "drafts": 0,            # generate가 실행된 횟수 = 쓴 초안 수
        "number_fails": 0,      # 코드 숫자 검증에서 불합격한 횟수
        "review_fails": 0,      # LLM 검토에서 불합격한 횟수
        "coverage": None,       # 마지막 숫자 검증의 포함률
        "passed": False,        # 최종적으로 검토를 통과했는지
        "issues": [],           # 지적된 문제 전체 (어떤 실수가 나오는지 분석용)
        "directions": {},       # 확정 수치의 방향 단어 개수 (예: {"상승": 6, "하락": 2, ...})
        "draft": "",            # 최종 보고서 (나중에 직접 읽어보기 위해 저장)
    }
    start = time.perf_counter()

    # 그래프 시작 상태: 기준월을 지정한 경우에만 넣음
    initial_state = {"base_month": base_month} if base_month else {}

    async for update in app.astream(initial_state, stream_mode="updates"):
        for node_name, output in update.items():
            output = output or {}
            if node_name == "collect_data":
                stats["base_month"] = output["base_month"]
                facts_text = "\n".join(output["facts"])
                stats["directions"] = {w: facts_text.count(w) for w in DIRECTION_WORDS}
            elif node_name == "generate":
                stats["drafts"] += 1
                stats["draft"] = output.get("draft", "")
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
    # 전체 실행에 걸쳐 방향 단어를 합산 → 어떤 상황들을 시험했는지 한눈에
    total_directions = {w: sum(r["directions"].get(w, 0) for r in runs) for w in DIRECTION_WORDS}
    return {
        "runs": n,
        "final_pass_rate": round(sum(r["passed"] for r in runs) / n, 3),
        "first_try_pass_rate": round(sum(r["first_try_pass"] for r in runs) / n, 3),
        "avg_drafts": round(sum(r["drafts"] for r in runs) / n, 2),
        "total_number_fails": sum(r["number_fails"] for r in runs),
        "total_review_fails": sum(r["review_fails"] for r in runs),
        "avg_coverage": round(sum(coverages) / len(coverages), 3) if coverages else None,
        "avg_seconds": round(sum(r["seconds"] for r in runs) / n, 1),
        "total_directions": total_directions,
    }


async def main(mode: str, months: list[str], repeat: int) -> None:
    # 실행 목록 만들기: 기준월별 평가면 지정한 달들, 반복 평가면 None(자동)을 repeat번
    targets = months if mode == "months" else [None] * repeat

    async with MCPAdapter(build_mcp_config()) as adapter:
        tools = {t.name: t for t in await adapter.list_tools()}
        app = build_graph(tools, ChatAnthropic(model=MODEL_NAME))

        runs = []
        # 동시에 돌리지 않고 하나씩 실행: API 호출 한도에 걸리지 않게 하고, 실행 시간도 정확히 재기 위해
        for i, base_month in enumerate(targets, start=1):
            stats = await run_once(app, base_month)
            runs.append(stats)
            coverage = f"{stats['coverage']:.0%}" if stats["coverage"] is not None else "-"
            print(
                f"[{i}/{len(targets)}] 기준월 {stats['base_month']} | "
                f"최종 {'통과 ✅' if stats['passed'] else '실패 ❌'} | "
                f"초안 {stats['drafts']}개 | 숫자 불합격 {stats['number_fails']} | "
                f"검토 불합격 {stats['review_fails']} | 포함률 {coverage} | {stats['seconds']}초"
            )
            print(f"      방향: {stats['directions']}")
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
    print(f"시험한 방향 분포: {summary['total_directions']}")

    # 결과 저장: 파일 이름에 모드와 실행 시각을 넣어 여러 번 평가해도 덮어쓰지 않게 함
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"report_eval_{mode}_{datetime.now():%Y%m%d_%H%M}.json"
    path.write_text(
        json.dumps(
            {"model": MODEL_NAME, "mode": mode, "summary": summary, "runs": runs},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n결과 저장: {path}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "months":
        # 기준월별 평가: months 뒤에 달을 적으면 그 달들로, 안 적으면 기본 6개월
        asyncio.run(main("months", args[1:] or DEFAULT_MONTHS, repeat=0))
    else:
        # 반복 평가: 숫자를 적으면 그 횟수, 안 적으면 3번
        asyncio.run(main("repeat", [], repeat=int(args[0]) if args else 3))