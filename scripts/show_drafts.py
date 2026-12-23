"""평가 결과 JSON에서 보고서 초안(draft)을 꺼내 읽기 좋게 출력하는 스크립트.

사용법: python -m scripts.show_drafts evals\\results\\파일이름.json
"""
import json
import sys


def find_drafts(node, path="root"):
    """JSON 안을 끝까지 따라 내려가며 'draft' 키를 모두 찾는다.

    결과 파일의 구조(리스트인지, 딕셔너리 안에 있는지)를 몰라도
    동작하도록, 딕셔너리와 리스트를 재귀적으로 탐색한다.
    찾을 때마다 (위치, 보고서 문자열)을 하나씩 돌려준다.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            # draft 키이면서 값이 문자열인 경우만 보고서로 본다
            if key == "draft" and isinstance(value, str):
                yield f"{path}.{key}", value
            else:
                # 다른 키는 그 안쪽을 계속 탐색
                yield from find_drafts(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, item in enumerate(node):
            # 리스트는 몇 번째 항목인지 위치에 기록
            yield from find_drafts(item, f"{path}[{i}]")


def main():
    if len(sys.argv) < 2:
        print("JSON 파일 경로를 넣어 주세요.")
        return

    # 한글이 깨지지 않도록 utf-8로 읽는다
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)

    drafts = list(find_drafts(data))
    if not drafts:
        print("draft 항목을 찾지 못했습니다.")
        return

    # 반복 평가라면 보고서가 여러 개이므로 위치와 함께 차례로 출력
    # json.load가 \n을 실제 줄바꿈으로 바꿔 주므로 그대로 print하면 된다
    for location, draft in drafts:
        print("=" * 60)
        print(f"[위치] {location}")
        print("=" * 60)
        print(draft)
        print()


if __name__ == "__main__":
    main()