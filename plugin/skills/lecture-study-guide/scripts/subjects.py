#!/usr/bin/env python3
"""과목 등록부(최근 항목 순) 관리.

과목마다 폴더를 따로 쓰기 때문에, 한 대화에서 여러 과목을 다뤄도 자료가 섞이지 않는다.

    python subjects.py list
    python subjects.py add "인체의 구조와 기능" --professor 홍길동 --school 한성대학교 --exam-mode mcq_subjective
    python subjects.py touch 인체의-구조와-기능
    python subjects.py show 인체의-구조와-기능
    python subjects.py set 인체의-구조와-기능 accent=vermilion exam.date=2026-12-10

저장 위치: --home 또는 환경변수 LECTURE_STUDY_HOME, 둘 다 없으면 현재 폴더의 ./lecture-study
  lecture-study/subjects.json      최근에 쓴 과목이 맨 위
  lecture-study/<slug>/subject.json
  lecture-study/<slug>/weeks/<번호>.json
  lecture-study/<slug>/out/
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

# 한성대 파란 템플릿 안에서 진하기만 바꾼 과목색. 과목마다 하나씩 돌아가며 배정한다.
ACCENTS = ["royal", "indigo", "ocean", "cobalt", "azure"]
EXAM_MODES = ["quiz_bank", "openbook", "topic_given", "mcq_subjective"]


def home_dir(arg):
    p = Path(arg or os.environ.get("LECTURE_STUDY_HOME") or "lecture-study").expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def slugify(name):
    s = re.sub(r"[\\/:*?\"<>|]+", "", name.strip())
    s = re.sub(r"\s+", "-", s)
    return s or "subject"


def load_registry(home):
    f = home / "subjects.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return {"subjects": []}


def save_registry(home, reg):
    (home / "subjects.json").write_text(
        json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def find(reg, key):
    for s in reg["subjects"]:
        if key in (s["slug"], s["name"]):
            return s
    hits = [s for s in reg["subjects"] if key in s["name"]]
    return hits[0] if len(hits) == 1 else None


def move_to_top(reg, entry):
    reg["subjects"] = [entry] + [s for s in reg["subjects"] if s["slug"] != entry["slug"]]


def cmd_list(home, reg, a):
    if not reg["subjects"]:
        print("(등록된 과목 없음)")
        return
    for i, s in enumerate(reg["subjects"], 1):
        weeks = sorted(int(p.stem) for p in (home / s["slug"] / "weeks").glob("*.json")
                       if p.stem.isdigit()) if (home / s["slug"] / "weeks").exists() else []
        print(f"{i}. {s['name']}  [{s['slug']}]  시험유형={s.get('exam_mode') or '미정'}  "
              f"강조색={s['accent']}  주차={weeks or '-'}  마지막 사용={s['last_used']}")


def cmd_add(home, reg, a):
    slug = slugify(a.name)
    existing = find(reg, slug)
    if existing:
        move_to_top(reg, existing)
        existing["last_used"] = now()
        save_registry(home, reg)
        print(f"이미 있는 과목이라 맨 위로 올렸습니다: {existing['slug']}")
        return
    used = [s["accent"] for s in reg["subjects"]]
    accent = a.accent or next((x for x in ACCENTS if x not in used), ACCENTS[len(used) % len(ACCENTS)])
    entry = {"slug": slug, "name": a.name, "accent": accent, "exam_mode": a.exam_mode or "",
             "created": now(), "last_used": now()}
    reg["subjects"].insert(0, entry)
    d = home / slug
    (d / "weeks").mkdir(parents=True, exist_ok=True)
    (d / "out").mkdir(exist_ok=True)
    subject_json = {
        "name": a.name, "name_en": a.name_en or "", "school": a.school or "",
        "professor": a.professor or "", "term": a.term or "", "accent": accent,
        "exam": {"modes": [a.exam_mode] if a.exam_mode else [], "date": "", "scope": "", "rules": ""},
        "cover": {},
    }
    sj = d / "subject.json"
    if not sj.exists():
        sj.write_text(json.dumps(subject_json, ensure_ascii=False, indent=2), encoding="utf-8")
    save_registry(home, reg)
    print(f"추가: {a.name}  → {d}  (강조색 {accent})")


def cmd_touch(home, reg, a):
    s = find(reg, a.key)
    if not s:
        sys.exit(f"과목을 찾을 수 없음: {a.key}")
    s["last_used"] = now()
    move_to_top(reg, s)
    save_registry(home, reg)
    print(f"맨 위로 이동: {s['name']}")


def cmd_show(home, reg, a):
    s = find(reg, a.key)
    if not s:
        sys.exit(f"과목을 찾을 수 없음: {a.key}")
    print(json.dumps({"registry": s,
                      "subject": json.loads((home / s["slug"] / "subject.json").read_text(encoding="utf-8"))},
                     ensure_ascii=False, indent=2))


def cmd_set(home, reg, a):
    s = find(reg, a.key)
    if not s:
        sys.exit(f"과목을 찾을 수 없음: {a.key}")
    sj_path = home / s["slug"] / "subject.json"
    sj = json.loads(sj_path.read_text(encoding="utf-8"))
    for kv in a.pairs:
        k, _, v = kv.partition("=")
        node = sj
        parts = k.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = v
        if k == "accent":
            s["accent"] = v
        if k == "exam_mode":
            s["exam_mode"] = v
    sj_path.write_text(json.dumps(sj, ensure_ascii=False, indent=2), encoding="utf-8")
    save_registry(home, reg)
    print("저장했습니다.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--home")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("add")
    p.add_argument("name")
    p.add_argument("--professor")
    p.add_argument("--school")
    p.add_argument("--term")
    p.add_argument("--name-en", dest="name_en")
    p.add_argument("--exam-mode", choices=EXAM_MODES)
    p.add_argument("--accent", choices=ACCENTS)
    for n in ("touch", "show"):
        p = sub.add_parser(n)
        p.add_argument("key")
    p = sub.add_parser("set")
    p.add_argument("key")
    p.add_argument("pairs", nargs="+")
    a = ap.parse_args()
    home = home_dir(a.home)
    reg = load_registry(home)
    {"list": cmd_list, "add": cmd_add, "touch": cmd_touch, "show": cmd_show, "set": cmd_set}[a.cmd](home, reg, a)


if __name__ == "__main__":
    main()
