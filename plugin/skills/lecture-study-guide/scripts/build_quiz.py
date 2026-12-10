#!/usr/bin/env python3
"""문제은행 JSON 을 풀이 화면(HTML 조각)으로 바꾼다. Artifact 로 올리면 매번 풀어 볼 수 있다.

    python build_quiz.py <quiz.json> --out <결과.html> [--preview]

quiz.json 형식:
{
  "id": "인체구조-중간",                 # 채점 기록을 저장하는 이름 (과목, 시험별로 다르게)
  "title": "인체의 구조와 기능 중간고사 문제은행",
  "subtitle": "공개된 문항 120개 · 자료 기준 정답과 해설",
  "parts": {"1": ["파트 1 · 4지선다", "1~23번", "파트 1"], "2": [...]},   # [제목, 설명, 칩 이름(생략 가능)]
  "items": [
    {"n": 1, "part": 1, "topic": "뉴턴의 운동 법칙", "week": "2주차 1차시",
     "questions": [
        {"q": "문제 글", "options": ["보기1", "보기2"], "answer": [2], "explain": "해설",
         "source": "class",          # 수업 퀴즈 원문이면 "class"
         "guess": false}             # 정답이 공개되지 않아 자료에서 찾은 답이면 true ('추정 정답' 표시)
        # 서술형은 options 를 빼고 explain 에 풀이를 넣는다
     ]}
  ]
}
--preview 를 주면 <html> 뼈대를 씌워 브라우저에서 바로 열 수 있는 파일로 만든다 (Artifact 에는 조각을 그대로 올린다).
"""
import argparse
import json
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("quiz_json")
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", action="store_true")
    a = ap.parse_args()

    q = json.loads(Path(a.quiz_json).read_text(encoding="utf-8"))
    items, total, problems = [], 0, []
    for it in q["items"]:
        qs = []
        for k, x in enumerate(it["questions"], 1):
            opts = x.get("options", [])
            ans = x.get("answer", [])
            if opts and not ans:
                problems.append(f"{it['n']}번 {k}째 문제: 정답이 비어 있음")
            if any(not (1 <= v <= len(opts)) for v in ans):
                problems.append(f"{it['n']}번 {k}째 문제: 정답 번호가 보기 범위를 벗어남")
            qs.append([1 if x.get("source") == "class" else 0, x["q"], opts, ans, x.get("explain", ""), 1 if x.get("guess") else 0])
            total += 1
        items.append({"n": it["n"], "p": it.get("part", 1), "t": it.get("topic", ""), "w": it.get("week", ""), "qs": qs})
    if problems:
        print("확인 필요:\n  " + "\n  ".join(problems))
    parts = {str(k): v for k, v in q.get("parts", {}).items()} or {"1": ["문제", "", "전체"]}
    for it in items:  # parts 에 없는 파트 번호 방지
        parts.setdefault(str(it["p"]), [f"파트 {it['p']}", ""])
    tpl = (SKILL / "assets" / "quiz_template.html").read_text(encoding="utf-8")
    rep = {
        "__TITLE__": q.get("title", "문제은행"),
        "__SUBTITLE__": q.get("subtitle", f"문항 {total}개"),
        "__QID__": q.get("id", "quiz"),
        "__TOTAL__": str(total),
        "__ITEMS__": json.dumps(items, ensure_ascii=False),
        "__PARTS__": json.dumps(parts, ensure_ascii=False),
    }
    for k, v in rep.items():
        tpl = tpl.replace(k, v)
    if a.preview:
        tpl = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
               '<meta name="viewport" content="width=device-width,initial-scale=1"></head><body>' + tpl + "</body></html>")
    Path(a.out).write_text(tpl, encoding="utf-8")
    print(f"문항 {total}개 → {a.out}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
