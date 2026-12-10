#!/usr/bin/env python3
"""과목 폴더의 subject.json + weeks/*.json 을 읽어 시험 대비 PDF 두 개를 만든다.

    python build_study_pdf.py <과목폴더> [--weeks 13 12] [--font-scale 1.0] [--no-stars] [--strict]

만들어지는 파일 (과목폴더/out/):
  <이름>_정리_기본.pdf        A4 가로, 한 면에 1쪽
  <이름>_정리_모아찍기.pdf    A4 세로, 한 면에 가로 2쪽(복사 용지 절약). 프린터 설정은 '세로, 기본 인쇄'
  <이름>_정리.html            확인용

글자는 .body 영역에 맞춰 고정돼 있어서, 내용이 넘치면 쪽 번호와 넘친 양을 알려 준다.
그러면 해당 쪽을 둘로 나누거나 문장을 줄여 다시 만든다. JSON 형식은 references/content-schema.md.
"""
import argparse
import html
import json
import math
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(HERE))
from fetch_fonts import ensure_fonts  # noqa: E402

PALETTES = {  # 한성대 파란 템플릿. 과목마다 파랑의 진하기만 달라진다. 별표 색(노랑, 빨강, 주황)은 모든 과목이 같다.
    "royal":  dict(BLUE="#2563d9", BLUED="#0c1a45", BLUEL="#e8f0fd", CARD="#f4f7fc", G1="#0c1a45", G2="#1d44b0", G3="#3f74ea"),
    "indigo": dict(BLUE="#3b4fd6", BLUED="#10163f", BLUEL="#eaedfd", CARD="#f5f6fc", G1="#10163f", G2="#2a38a8", G3="#5566ea"),
    "ocean":  dict(BLUE="#0b6bb5", BLUED="#06223d", BLUEL="#e6f2fb", CARD="#f2f7fb", G1="#06223d", G2="#0d4f8a", G3="#2a8fd6"),
    "cobalt": dict(BLUE="#1e40af", BLUED="#0b1a4a", BLUEL="#e7ecfa", CARD="#f3f5fb", G1="#0b1a4a", G2="#1b3a9a", G3="#3b64d4"),
    "azure":  dict(BLUE="#0a84d6", BLUED="#082b4a", BLUEL="#e5f3fc", CARD="#f2f8fc", G1="#082b4a", G2="#0b66a8", G3="#38a6ee"),
}

AGENDA_PER_PAGE = 6
QUIZ_ROWS_PER_PAGE = 9

MARK_RE = re.compile(r"^\s*\[([=*!x]{1,5})\]\s*")  # [=] 정의, [*] 중요, [**] 출제 유력, [!] 암기 주의, [x] 외우지 않아도 됨. 섞어 쓸 수 있다: [=**]
SOURCE_ORDER = ["online", "material", "offline", "memo"]  # 온라인 강의 → 강의 자료 → 오프라인 녹음 → 내 메모
SOURCE_LABEL = {"online": "① 온라인 강의", "material": "② 강의 자료", "offline": "③ 오프라인 녹음", "memo": "④ 내 메모"}
REF_TAGS = ("필기", "녹음", "전사", "메모", "참고", "오프라인")  # 노란 꼬리표
TAG_RE = re.compile(r"\s*\{([^{}]+)\}\s*$")


# ---------- 글자 처리 ----------
def esc(s):
    return html.escape(str(s), quote=False)


def inline(s):
    """**굵게**  ==노란 형광펜(참고)==  ++빨강(중요)++  __파랑(정의어)__"""
    s = esc(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"==(.+?)==", r"<mark>\1</mark>", s)
    s = re.sub(r"\+\+(.+?)\+\+", r'<em class="r">\1</em>', s)
    s = re.sub(r"__(.+?)__", r'<em class="d">\1</em>', s)
    s = re.sub(r"(\d+-\d+(?:번째)?)", r'<span class="nb">\1</span>', s)  # 2-5 처럼 숫자 범위는 줄바꿈하지 않는다
    return s.replace("\n", "<br>")


def parse_text(s):
    """맨 앞 [*] [**] [!] 표시와 맨 뒤 {출처} 꼬리표를 떼어 낸다."""
    marks, tags = [], []
    m = MARK_RE.match(s)
    if m:
        code = m.group(1)
        if "=" in code:
            marks.append("=")
        if code.count("*") >= 2:
            marks.append("**")
        elif "*" in code:
            marks.append("*")
        if "!" in code:
            marks.append("!")
        if "x" in code:
            marks.append("x")  # 교수님이 외우지 않아도 된다고 한 내용
        s = s[m.end():]
    while True:
        t = TAG_RE.search(s)
        if not t:
            break
        tags.insert(0, t.group(1))
        s = s[:t.start()]
    return marks, s.strip(), tags


def mark_spans(marks):
    cls = {"=": "m0", "*": "m1", "**": "m2", "!": "m3", "x": "m4"}
    text = {"=": "정의", "x": "X"}
    return "".join(f'<span class="mk {cls[m]}">{esc(text.get(m, m))}</span>' for m in marks)


def tag_spans(tags):
    out = ""
    for t in tags:
        c = "src note" if t.startswith(REF_TAGS) else "src"  # 필기, 녹음 전사, 메모, 참고 = 노랑
        out += f'<span class="{c}">{esc(t)}</span>'
    return out


def plain(s):
    return re.sub(r"<[^>]+>", "", s)


# ---------- 블록 ----------
class Ctx:
    """쪽을 그리는 동안 별표 항목을 모으고 그림 파일을 만든다."""

    def __init__(self, subject_dir, out_dir, dry=False, images=False):
        self.images = images    # False 이면 image 블록을 건너뛴다(글만 쓰는 기본값)
        self.subject_dir = subject_dir
        self.out_dir = out_dir
        self.dry = dry          # True 이면 그림 파일을 만들지 않고 글자 양만 센다
        self.stars = []     # (week_no, page_no, label, marks, html)
        self.img_n = 0
        self.warnings = []

    def image(self, src, crop):
        if self.dry:
            return "dry.png"
        from PIL import Image
        p = Path(src)
        if not p.is_absolute():
            for base in (self.subject_dir, Path.cwd()):
                if (base / p).exists():
                    p = base / p
                    break
        if not p.exists():
            self.warnings.append(f"그림 파일 없음: {src}")
            return None
        im = Image.open(p).convert("RGB")
        if crop:
            w, h = im.size
            x0, y0, x1, y1 = crop
            im = im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        self.img_n += 1
        d = self.out_dir / "img"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{self.img_n:03d}.png"
        im.save(f)
        return f"img/{f.name}"


def render_item(it, ctx, week_no, page_no, label, depth=0):
    sub = []
    if isinstance(it, dict):
        text, sub = it.get("t", ""), it.get("sub", [])
    else:
        text = it
    marks, body, tags = parse_text(text)
    cl = ["mki"] if marks else []  # 배지(.mk)와 이름이 겹치지 않게
    if "x" in marks:
        cl.append("skip")
    cls = f' class="{" ".join(cl)}"' if cl else ""
    inner = inline(body) + tag_spans(tags)
    if sub:
        inner += '<ul class="li">' + "".join(render_item(s, ctx, week_no, page_no, label, depth + 1) for s in sub) + "</ul>"
    if marks:
        h = f'<li{cls}><span class="mks">{mark_spans(marks)}</span><span class="tx">{inner}</span></li>'
    else:
        h = f"<li>{inner}</li>"
    if depth == 0 and ("**" in marks or "*" in marks or "!" in marks):
        ctx.stars.append((week_no, page_no, label, marks, inline(body)))
    return h


def render_cell(text, ctx, week_no, page_no, label):
    """셀 안은 줄마다 [*] 표시와 {꼬리표}를 따로 읽는다."""
    out = []
    for line in str(text).split("\n"):
        marks, body, tags = parse_text(line)
        out.append((mark_spans(marks) if marks else "") + inline(body) + tag_spans(tags))
        if body and ("**" in marks or "*" in marks or "!" in marks):
            ctx.stars.append((week_no, page_no, label, marks, inline(body)))
    return "<br>".join(out)


def render_block(b, ctx, week_no, page_no):
    t = b.get("type", "list")
    col_attr = f' style="grid-column:{b["col"]}"' if b.get("col") else ""
    label = b.get("label", "")
    if t == "list":
        # 정의 = 파랑, 중요 = 빨강, 참고/녹음 전사 = 노랑. 그 밖은 무채색
        tone = {"def": " t-def", "blue": " t-def", "imp": " t-imp", "red": " t-imp",
                "ref": " t-ref", "gold": " t-ref", "yellow": " t-ref"}.get(b.get("tone"), "")
        h = f'<div class="card{tone}">'
        if label:
            h += f'<div class="lab">{esc(label)}</div>'
        h += '<ul class="li">' + "".join(render_item(i, ctx, week_no, page_no, label) for i in b["items"]) + "</ul></div>"
    elif t == "table":
        h = ""
        if label:
            h += f'<div class="tl">{esc(label)}</div>'
        widths = b.get("widths")
        h += '<table class="tb">'
        if widths:
            h += "<colgroup>" + "".join(f'<col style="width:{w}%">' for w in widths) + "</colgroup>"
        h += "<thead><tr>" + "".join(f"<th>{inline(x)}</th>" for x in b["headers"]) + "</tr></thead><tbody>"
        for r in b["rows"]:
            row_lab = plain(inline(str(r[0]))).replace("\n", " ") if r else label
            cells = ""
            for j, c in enumerate(r):
                lab = f"{row_lab} ({plain(inline(b['headers'][j]))})" if len(b["headers"]) > 2 and j >= 1 else row_lab
                cells += f"<td>{render_cell(c, ctx, week_no, page_no, lab)}</td>"
            h += "<tr>" + cells + "</tr>"
        h += "</tbody></table>"
    elif t == "callout":
        kind = {"imp": "exam", "ref": "memo"}.get(b.get("kind", "exam"), b.get("kind", "exam"))
        default = {"def": "정의", "exam": "시험 포인트", "memo": "강의 중 필기", "warn": "혼동 주의", "key": "핵심 정리"}.get(kind, "")
        lab = label or default
        h = f'<div class="co {kind}"><div class="lab">{esc(lab)}</div>'
        if "items" in b:
            h += '<ul class="li">' + "".join(render_item(i, ctx, week_no, page_no, lab) for i in b["items"]) + "</ul>"
        else:
            mk, body, tags = parse_text(b.get("text", ""))
            h += f"<p>{mark_spans(mk)}{inline(body)}{tag_spans(tags)}</p>"
        h += "</div>"
    elif t == "para":
        h = f'<p style="margin:0 0 3.4mm">{inline(b["text"])}</p>'
    elif t == "image":
        if not ctx.images:
            return ""
        rel = ctx.image(b["src"], b.get("crop"))
        if not rel:
            h = f'<div class="co warn"><div class="lab">그림 없음</div>{esc(b["src"])}</div>'
        else:
            mh = f'max-height:{b["max_h"]}mm;' if b.get("max_h") else ""
            cap = f'<figcaption>{inline(b["caption"])}</figcaption>' if b.get("caption") else ""
            h = f'<figure class="fg"><img src="{rel}" style="{mh}">{cap}</figure>'
    else:
        raise ValueError(f"알 수 없는 블록 type: {t}")
    if col_attr and t != "image":
        pass
    return h


def render_blocks(page, ctx, week_no, page_no):
    cols = page.get("cols", 2)
    blocks = page["blocks"]
    if isinstance(cols, str):  # 예: "3fr 2fr"  → 블록마다 col(1 또는 2)로 칸을 정한다
        widths = cols.split()
        stacks = [[] for _ in widths]
        for b in blocks:
            h = render_block(b, ctx, week_no, page_no)
            if h:
                stacks[int(b.get("col", 1)) - 1].append(h)
        keep = [(w, st) for w, st in zip(widths, stacks) if st]
        if len(keep) == 1:  # 그림을 빼서 한 칸만 남았으면 두 단 흐름으로 바꾼다
            inner = "".join(keep[0][1])
            return f'<div class="body fit c2">{inner}</div>'
        inner = "".join(f'<div class="stack">{"".join(st)}</div>' for _, st in keep)
        return f'<div class="body fit grid" style="grid-template-columns:{" ".join(w for w, _ in keep)}">{inner}</div>'
    inner = "".join(render_block(b, ctx, week_no, page_no) for b in blocks)
    cls = "c2" if cols == 2 else ""
    return f'<div class="body fit {cls}">{inner}</div>'


# ---------- 쪽 틀 ----------
LEGEND = ('<span class="lg"><span><span class="mk m0">정의</span>파랑</span>'
          '<span><span class="mk m1">*</span><span class="mk m2">**</span><span class="mk m3">!</span>빨강 중요</span>'
          '<span><span class="src note">녹음·필기</span>노랑 참고</span>'
          '<span><span class="mk m4">X</span>외우지 않아도 됨</span></span>')


def sec_of(pg):
    """쪽의 구간 이름. section 이 없으면 source(online, material, offline, memo)에서 만든다."""
    return pg.get("section") or SOURCE_LABEL.get(pg.get("source", ""), "")


def sections_of(wk):
    seen = []
    for pg in wk.get("pages", []):
        s = sec_of(pg)
        if s and s not in seen:
            seen.append(s)
    return seen


def pills_html(sections, current):
    """위쪽 단계 표시. current 가 sections 에 없으면 모두 보통, "__done__" 이면 모두 지난 것으로 칠한다."""
    if not sections:
        return ""
    idx = sections.index(current) if current in sections else (len(sections) if current == "__done__" else -1)
    out = ""
    for i in range(len(sections)):
        cls = "on" if i == idx else ("done" if i < idx else "")
        out += f'<span class="pill {cls}">{i + 1}</span>'
    return f'<div class="pills">{out}</div>'


def chrome(title, pills, inner, subj, wk_label, pno, total):
    foot_l = " · ".join(x for x in [subj["name"], subj.get("professor", ""), wk_label] if x)
    return (f'<section class="page" id="p{pno}"><header class="ph"><div class="ht">{esc(plain(inline(title)))}</div>{pills}</header>'
            f'<div class="in">{inner}</div>'
            f'<footer class="pf"><span>{esc(foot_l)}</span>{LEGEND}<span>{pno} / {total}</span></footer></section>')


def eyebrow(kicker, sub=""):
    sb = f'<span class="sbt">{inline(sub)}</span>' if sub else ""
    return f'<div class="eb">{esc(kicker)}{sb}</div>'


def page_content(subj, wk, pg, ctx, pno, total):
    inner = eyebrow(pg.get("kicker", f"WEEK {wk['no']}"), pg.get("subtitle", ""))
    if pg.get("headline"):
        inner += f'<h2 class="hl">{inline(pg["headline"])}</h2>'
    inner += render_blocks(pg, ctx, wk["no"], pno)
    secs = sections_of(wk)
    title = sec_of(pg) or f"{wk['no']}주차"
    return chrome(title, pills_html(secs, sec_of(pg)), inner, subj, f"{wk['no']}주차", pno, total)


def page_week_cover(subj, wk, pno, total):
    enc = ""
    if wk.get("encounter"):
        cards = "".join(f'<div><div class="a">{esc(e.get("label",""))}</div><div class="b">{inline(e.get("head",""))}</div>'
                        f'<div class="c">{inline(e.get("sub",""))}</div></div>' for e in wk["encounter"][:3])
        enc = f'<div class="encg">{cards}</div>'
    src = f'<div class="srcl"><b>자료</b>  {inline(wk["sources_line"])}</div>' if wk.get("sources_line") else ""
    inner = (eyebrow(f"WEEK {wk['no']}", wk.get("en", "")) + f'<h2 class="hl" style="font-size:30pt;margin-bottom:6mm">{inline(wk["title"])}</h2>'
             f'<div class="fit wkc"><div class="sm">{inline(wk.get("summary",""))}</div>{enc}{src}</div>')
    return chrome(f'{wk["no"]}주차 · {inline(wk["title"])}', "", inner, subj, f"{wk['no']}주차", pno, total)


STAR_LINES = 19        # 별표 쪽 한 칸에 들어가는 줄 수(어림값)
GL_CAP = 14.0          # 용어 찾기 한 칸에 들어가는 행 수(어림값)


def chunk_by_cost(items, cost, cap):
    chunks, cur, used = [], [], 0.0
    for it in items:
        c = cost(it)
        if cur and used + c > cap:
            chunks.append(cur)
            cur, used = [], 0.0
        cur.append(it)
        used += c
    if cur:
        chunks.append(cur)
    return chunks


def star_pages(items):
    """** 와 ! 표시 항목을 칸 크기에 맞춰 쪽으로 나눈다. [(왼쪽, 오른쪽), ...]  ** 가 붙은 항목은 왼쪽에만 둔다."""
    cost = lambda x: max(1, math.ceil((len(plain(x[2])) + len(plain(x[4])) + 7) / 44))
    hot = [x for x in items if "**" in x[3]] + [x for x in items if "*" in x[3] and "**" not in x[3]]  # ** 먼저, 그다음 *
    left = chunk_by_cost(hot, cost, STAR_LINES)
    right = chunk_by_cost([x for x in items if "!" in x[3] and "**" not in x[3] and "*" not in x[3]], cost, STAR_LINES)
    n = max(len(left), len(right))
    left += [[]] * (n - len(left))
    right += [[]] * (n - len(right))
    return list(zip(left, right))


def page_stars(subj, wk, left_items, right_items, part, parts, pno, total):
    """주차별 '한번 더 보기': ** 와 ! 로 표시한 항목만 모은다."""
    def col(sel, title, tone):
        if not sel:
            return ""
        lis, prev = "", None
        for (_, page_no, label, marks, body) in sel:
            ctx_lab = f'<span class="ctx">{esc(label)}</span>' if label and label != prev else ""  # 같은 묶음이 이어지면 한 번만
            prev = label
            lis += (f'<li class="mki"><span class="mks">{mark_spans(marks)}</span>'
                    f'<span class="tx">{ctx_lab}{body}<span class="pgr">p.{page_no}</span></span></li>')
        return f'<div class="card {tone}"><div class="lab">{title}</div><ul class="li">{lis}</ul></div>'
    suffix = f" ({part + 1}/{parts})" if parts > 1 else ""
    inner = (eyebrow(f"REVIEW  {wk['no']}주차", "**, *, !로 표시한 항목 모음") + f'<h2 class="hl">한번 더 <em>보기</em>{suffix}</h2>'
             f'<div class="body fit stars">{col(left_items, "출제 유력 (**), 중요 (*)", "t-imp")}{col(right_items, "암기 주의 (!)", "t-imp")}</div>')
    return chrome("한번 더 보기", pills_html(sections_of(wk), "__done__"), inner, subj, f"{wk['no']}주차", pno, total)


def page_quiz(subj, wk, quiz, rows, part, pno, total):
    trs = "".join(f'<tr><td>{i}</td><td>{inline(r["q"])}</td><td>{inline(r.get("a",""))}</td><td>{inline(r.get("note",""))}</td></tr>'
                  for i, r in rows)
    inner = (eyebrow(f"QUIZ  {wk['no']}주차") + f'<h2 class="hl">{inline(quiz.get("title","강의 중 퀴즈"))}</h2><div class="body fit"><table class="tb">'
             f'<colgroup><col style="width:5%"><col style="width:42%"><col style="width:23%"><col style="width:30%"></colgroup>'
             f'<thead><tr><th>#</th><th>문항</th><th>정답</th><th>해설 포인트</th></tr></thead><tbody>{trs}</tbody></table></div>')
    return chrome("강의 퀴즈", "", inner, subj, f"{wk['no']}주차", pno, total)


def page_cover(subj, weeks, total, mode_text):
    cv = subj.get("cover", {})
    title = cv.get("title") or [subj["name"]]
    h1 = "<br>".join(inline(x) for x in title)
    nums = [w["no"] for w in weeks]
    rng = f"{min(nums)}~{max(nums)}주차" if len(nums) > 1 else f"{nums[0]}주차"
    pills = [x for x in [f'{subj["professor"]} 교수' if subj.get("professor") else "", subj.get("school", ""), subj.get("term", "")] if x]
    pl = "".join(f"<span>{esc(x)}</span>" for x in pills)
    ol = "".join(f"<span>{esc(x)}</span>" for x in [f"{rng} 정리", mode_text] if x)
    sub = cv.get("subtitle") or "주차별 정리"
    en = f'<div class="nm">{esc(subj.get("name_en") or subj["name"])}</div>'
    return (f'<section class="page cover" id="p1"><div class="cv">{en}<h1>{h1}</h1><div class="sub">{esc(sub)}</div>'
            f'<div class="pl">{pl}</div><div class="ol">{ol}</div></div></section>')


def guide_parts(subj):
    """학습목표, 시험 정보, 표시 안내 상자들."""
    cv = subj.get("cover", {})
    parts = ""
    km = cv.get("key_message")
    if km:
        lines = "".join(f"<p>{inline(l)}</p>" for l in km.get("lines", []))
        note = f'<div class="nt">{inline(km["note"])}</div>' if km.get("note") else ""
        parts += f'<div class="co key kmsg"><div class="lab">{esc(km.get("label", "학습목표"))}</div>{lines}{note}</div>'
    ex = subj.get("exam", {})
    exl = " · ".join(x for x in [ex.get("date"), ex.get("scope"), ex.get("rules")] if x)
    if exl:
        parts += f'<div class="co exam"><div class="lab">시험 정보</div><p>{inline(exl)}</p></div>'
    parts += ('<div class="card"><div class="lab">표시 안내</div><div class="lgd">'
              '<div><span class="mk m0">정의</span><em class="d">파랑</em> 정의, 뜻풀이</div>'
              '<div><span class="mk m1">*</span><span class="mk m2">**</span><span class="mk m3">!</span><em class="r">빨강</em> 중요, 출제 유력, 암기 주의</div>'
              '<div><span class="src note">녹음·필기</span><span class="ybg">노랑</span> 참고, 녹음 전사, 필기, 메모</div>'
              '<div><span class="mk m4">X</span>교수님이 외우지 않아도 된다고 한 내용</div>'
              '<div style="grid-column:1/-1;color:#6b7280;font-size:9.5pt">정리 순서: ① 온라인 강의 → ② 강의 자료 → ③ 오프라인 녹음 → ④ 내 메모. 같은 내용은 앞 구간의 쪽 번호만 적고 달라진 점만 더합니다.</div>'
              '</div></div>')
    return parts


def page_guide(subj, weeks, pno, total):
    """주차가 많을 때만 따로 두는 '이 자료 쓰는 법' 쪽. 주차가 적으면 한눈에 보기 쪽 아래에 합친다."""
    cv = subj.get("cover", {})
    how = cv.get("how_to_use") or [
        {"t": "한눈에 보기", "d": "다음 장에서 주차별 핵심과 찾아갈 쪽 번호 확인"},
        {"t": "주차 본문", "d": "자료의 표기 그대로 정리, 슬라이드 필기는 따로 표시"},
        {"t": "부록", "d": "용어 찾기, 자료 출처, 읽다가 걸린 부분"},
    ]
    how_h = "".join(f'<div><div class="n">{i:02d}</div><div class="t">{esc(h["t"])}</div><div class="d">{inline(h["d"])}</div></div>'
                    for i, h in enumerate(how[:3], 1))
    kq = f'<h2 class="hl">{inline(cv["key_question"])}</h2>' if cv.get("key_question") else '<h2 class="hl">이 자료는 이렇게 <em>보세요</em></h2>'
    inner = eyebrow("0 · GUIDE", "이 자료 쓰는 법") + kq + f'<div class="how">{how_h}</div><div class="fit">{guide_parts(subj)}</div>'
    return chrome("이 자료 쓰는 법", "", inner, subj, "안내", pno, total)


def page_agenda(subj, chunk, starts, last_no, pno, total, with_guide=False):
    cards = ""
    for w in chunk:
        terms = w.get("agenda_terms") or [g["term"] for g in w.get("glossary", [])[:8]]
        tm = f'<div class="tm"><b>용어</b>{esc(" · ".join(terms))}</div>' if terms else ""
        cards += (f'<div class="ac"><div class="h"><span>WEEK {w["no"]:02d}</span>'
                  f'<span class="pg">p.{starts[w["no"]]}</span></div><div class="tt">{inline(w["title"])}</div>'
                  f'<div class="sm">{inline(w.get("summary",""))}</div>{tm}</div>')
    inner = (eyebrow("AGENDA", "문제에 나온 주제나 용어를 보고 오른쪽 위 쪽 번호로 바로 가기")
             + '<h2 class="hl">주차별 <em>한눈에</em> 보기</h2>'
             + f'<div class="body fit"><div class="ag">{cards}</div>{"<div style=margin-top:5mm>" + guide_parts(subj) + "</div>" if with_guide else ""}</div>')
    return chrome("주차별 한눈에 보기", "", inner, subj, "안내", pno, total)


def glossary_pages(entries):
    """가나다순 목록을 두 칸짜리 쪽들로 나눈다. [(왼쪽, 오른쪽), ...]"""
    cost = lambda e: 1 + 0.65 * (math.ceil(len(e["def"]) / 22) - 1)
    chunks = chunk_by_cost(entries, cost, GL_CAP)
    if len(chunks) % 2:
        chunks.append([])
    return [(chunks[i], chunks[i + 1]) for i in range(0, len(chunks), 2)]


def page_glossary(subj, left, right, part, parts, pno, total):
    def tbl(rows):
        if not rows:
            return ""
        trs = "".join(f'<tr><td>{esc(e["term"])}</td><td>{inline(e["def"])}</td><td class="pg">{e["pages"]}</td></tr>' for e in rows)
        return f'<table class="tb"><thead><tr><th>용어</th><th>한 줄 뜻</th><th>주차 · 쪽</th></tr></thead><tbody>{trs}</tbody></table>'
    first = (left or right)[0]["term"]
    last = (right or left)[-1]["term"]
    inner = (eyebrow(f"GLOSSARY  {part + 1} / {parts}", "용어 빠른 찾기 (가나다순)")
             + f'<h2 class="hl">{esc(first)} ~ <em>{esc(last)}</em></h2><div class="body fit gl">{tbl(left)}{tbl(right)}</div>')
    return chrome("부록 · 용어 찾기", "", inner, subj, "부록", pno, total)


def page_sources(subj, weeks, pno, total):
    rows = ""
    for w in weeks:
        for s in w.get("sources", []):
            rows += f'<tr><td>{w["no"]}주차</td><td>{inline(s.get("name",""))}</td><td>{inline(s.get("kind",""))}</td><td>{inline(s.get("covers",""))}</td></tr>'
    tbl = ('<table class="tb"><thead><tr><th>주차</th><th>자료</th><th>종류</th><th>이 정리에서 쓴 곳</th></tr></thead>'
           f'<tbody>{rows}</tbody></table>') if rows else ""
    checks = ""
    for w in weeks:
        if w.get("checks"):
            checks += (f'<div class="co exam"><div class="lab">{w["no"]}주차  읽다가 걸린 부분</div><ul class="li">'
                       + "".join(f"<li>{inline(c)}</li>" for c in w["checks"]) + "</ul></div>")
    how = ('<div class="co key"><div class="lab">이 정리를 읽는 법</div><ul class="li">'
           "<li>본문은 강의 자료의 표기를 그대로 따랐습니다. 일반 지식과 다르게 적힌 부분이 있으면 아래에 따로 적었습니다.</li>"
           "<li><span class=\"src note\">필기</span> 꼬리표는 슬라이드 위에 직접 적힌 밑줄, 글씨, 도형을 읽어 옮긴 것입니다.</li>"
           "<li>별표(*, **, !)는 자료에서 밑줄 등으로 강조된 곳과 정의, 수치, 비슷한 이름을 기준으로 붙인 것이라 출제를 보장하지는 않습니다.</li>"
           "</ul></div>")
    inner = (eyebrow("APPENDIX", "자료 출처와 읽기 메모") + '<h2 class="hl">무엇을 <em>어디에</em> 넣었나</h2>'
             f'<div class="body fit c2">{tbl}{how}{checks}</div>')
    return chrome("부록 · 자료 출처", "", inner, subj, "부록", pno, total)


# ---------- 전체 조립 ----------
def build_css(palette, font_scale):
    css = (SKILL / "assets" / "study.css").read_text(encoding="utf-8")
    for k, v in palette.items():
        css = css.replace(f"__{k}__", v)
    css = css.replace("__FS__", str(font_scale))
    fonts = ensure_fonts()
    ff = ""
    if fonts:
        for w, p in fonts.items():
            ff += f'@font-face{{font-family:"NSKR";font-weight:{w};src:url("file://{p}") format("truetype");}}\n'
    else:
        ff = '@import url("https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@400;500;700;900&display=swap");\n'
    return ff + css, bool(fonts)


def make_2up(src, dst):
    from pypdf import PageObject, PdfReader, PdfWriter, Transformation
    r = PdfReader(str(src))
    w = PdfWriter()
    PW, PH = 595.2756, 841.8898  # A4 세로
    n = len(r.pages)
    for i in range(0, n, 2):
        sheet = PageObject.create_blank_page(width=PW, height=PH)
        for k in (0, 1):
            if i + k >= n:
                break
            pg = r.pages[i + k]
            pw, ph = float(pg.mediabox.width), float(pg.mediabox.height)
            s = PW / pw
            ty = PH - ph * s if k == 0 else 0
            sheet.merge_transformed_page(pg, Transformation().scale(s).translate(0, ty))
        w.add_page(sheet)
    with open(dst, "wb") as f:
        w.write(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("subject_dir")
    ap.add_argument("--weeks", nargs="*", type=int)
    ap.add_argument("--font-scale", type=float, default=1.0)
    ap.add_argument("--no-stars", action="store_true", help="'한번 더 보기' 쪽을 만들지 않는다(오픈북 등)")
    ap.add_argument("--mode-text", default="시험 대비")
    ap.add_argument("--with-images", action="store_true", help="image 블록을 넣는다 (기본은 글만)")
    ap.add_argument("--strict", action="store_true", help="넘친 쪽이 있으면 실패 코드로 끝낸다")
    a = ap.parse_args()

    sd = Path(a.subject_dir)
    subj = json.loads((sd / "subject.json").read_text(encoding="utf-8"))
    weeks = []
    for f in sorted((sd / "weeks").glob("*.json"), key=lambda p: int(p.stem) if p.stem.isdigit() else 999):
        w = json.loads(f.read_text(encoding="utf-8"))
        if not a.weeks or w["no"] in a.weeks:
            weeks.append(w)
    if not weeks:
        sys.exit("읽을 주차 파일이 없습니다 (weeks/*.json)")
    # 정리 순서 검사: 온라인 강의 → 강의 자료 → 오프라인 녹음 → 내 메모
    order_warn = []
    for w in weeks:
        last = -1
        for i, pg in enumerate(w.get("pages", []), 1):
            src = pg.get("source")
            if src in SOURCE_ORDER:
                k = SOURCE_ORDER.index(src)
                if k < last:
                    order_warn.append(f"{w['no']}주차 {i}번째 쪽({src})이 앞 구간보다 앞선 순서입니다. 온라인 강의 → 강의 자료 → 오프라인 녹음 → 내 메모 순으로 두세요.")
                last = max(last, k)
    out = sd / "out"
    out.mkdir(exist_ok=True)
    palette = PALETTES.get(subj.get("accent", "royal"), PALETTES["royal"])  # 예전 빨강 계열 이름은 royal 로 본다
    css, fonts_ok = build_css(palette, a.font_scale)

    # 1차: 쪽 번호 없이 한 번 그려서 별표 쪽, 용어 쪽이 몇 장 필요한지 센다
    norm = lambda s: re.sub(r"\s+", "", s)
    star_counts = {}
    if not a.no_stars:
        dry = Ctx(sd, out, dry=True)
        for w in weeks:
            before = len(dry.stars)
            for pg in w.get("pages", []):
                page_content(subj, w, pg, dry, 0, 0)
            n = len(star_pages(dry.stars[before:])) if dry.stars[before:] else 0
            star_counts[w["no"]] = n
    gl_all = sorted(({"term": g["term"], "def": g.get("def", ""), "week": w["no"], "aliases": g.get("aliases", [])}
                     for w in weeks for g in w.get("glossary", [])), key=lambda g: g["term"])
    gl_pages = glossary_pages(gl_all) if gl_all else []

    # 쪽 계획: 번호를 먼저 정한다
    plan = [("cover", None)] + ([("guide", None)] if len(weeks) > 3 else [])
    plan += [("agenda", i) for i in range(math.ceil(len(weeks) / AGENDA_PER_PAGE))]
    starts = {}
    for w in weeks:
        starts[w["no"]] = len(plan) + 1
        plan.append(("wcover", w))
        for pg in w.get("pages", []):
            plan.append(("content", (w, pg)))
        for q in w.get("quizzes", []):
            rows = list(enumerate(q["rows"], 1))
            for part in range(math.ceil(len(rows) / QUIZ_ROWS_PER_PAGE)):
                plan.append(("quiz", (w, q, rows[part * QUIZ_ROWS_PER_PAGE:(part + 1) * QUIZ_ROWS_PER_PAGE], part)))
        for k in range(star_counts.get(w["no"], 0)):
            plan.append(("stars", (w, k)))
    plan += [("glossary", i) for i in range(len(gl_pages))]
    plan.append(("sources", None))
    total = len(plan)

    ctx = Ctx(sd, out, images=a.with_images)
    pages_html = [None] * total
    page_text = {}
    stars_by_week = {}
    # 2차: 본문 쪽을 실제 번호로 그려 별표 항목과 본문 글자를 모은다
    for idx, (kind, data) in enumerate(plan):
        pno = idx + 1
        if kind == "content":
            w, pg = data
            before = len(ctx.stars)
            pages_html[idx] = page_content(subj, w, pg, ctx, pno, total)
            page_text[(w["no"], pno)] = plain(pages_html[idx])
            stars_by_week.setdefault(w["no"], []).extend(ctx.stars[before:])
        elif kind == "wcover":
            pages_html[idx] = page_week_cover(subj, data, pno, total)
        elif kind == "quiz":
            w, q, rows, part = data
            pages_html[idx] = page_quiz(subj, w, q, rows, part, pno, total)
    # 용어 색인: 용어가 나오는 쪽을 찾아 붙인다
    for g in gl_all:
        keys = [norm(g["term"])] + [norm(x) for x in g["aliases"]]
        hits = [pno for (wn, pno), txt in page_text.items() if wn == g["week"] and any(k in norm(txt) for k in keys)]
        shown = hits[:3] or [starts[g["week"]]]
        g["pages"] = " · ".join((f'<b>{g["week"]}</b> p.{p}' if len(weeks) > 1 else f"p.{p}") for p in shown)
    last_no = weeks[-1]["no"]
    star_cache = {}
    for idx, (kind, data) in enumerate(plan):
        pno = idx + 1
        if kind == "cover":
            pages_html[idx] = page_cover(subj, weeks, total, a.mode_text)
        elif kind == "guide":
            pages_html[idx] = page_guide(subj, weeks, pno, total)
        elif kind == "agenda":
            chunk = weeks[data * AGENDA_PER_PAGE:(data + 1) * AGENDA_PER_PAGE]
            pages_html[idx] = page_agenda(subj, chunk, starts, last_no, pno, total, with_guide=len(weeks) <= 3)
        elif kind == "stars":
            w, k = data
            if w["no"] not in star_cache:
                star_cache[w["no"]] = star_pages(stars_by_week.get(w["no"], []))
            sp = star_cache[w["no"]]
            if len(sp) != star_counts[w["no"]]:
                sys.exit("별표 쪽 수 계산이 어긋났습니다. (내부 오류)")
            pages_html[idx] = page_stars(subj, w, sp[k][0], sp[k][1], k, len(sp), pno, total)
        elif kind == "glossary":
            pages_html[idx] = page_glossary(subj, gl_pages[data][0], gl_pages[data][1], data, len(gl_pages), pno, total)
        elif kind == "sources":
            pages_html[idx] = page_sources(subj, weeks, pno, total)

    safe = re.sub(r"[\\/:*?\"<>|\s]+", "", subj["name"])
    tail = f"_{weeks[0]['no']}주차" if len(weeks) == 1 else ""
    html_path = out / f"{safe}_정리{tail}.html"
    doc = (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{esc(subj["name"])} 정리</title>'
           f"<style>{css}</style></head><body>{''.join(pages_html)}</body></html>")
    html_path.write_text(doc, encoding="utf-8")

    pdf1 = out / f"{safe}_정리{tail}_기본.pdf"
    pdf2 = out / f"{safe}_정리{tail}_모아찍기.pdf"
    r = subprocess.run(["node", str(HERE / "render_pdf.cjs"), str(html_path), str(pdf1)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("PDF 변환 실패:\n" + r.stderr[-1500:])
    rep = json.loads(r.stdout.strip().splitlines()[-1])
    make_2up(pdf1, pdf2)

    print(f"총 {rep['pages']}쪽  글꼴 {'내려받은 Noto Sans KR' if fonts_ok else '구글 글꼴 링크(내려받기 실패)'}")
    print(f"  {pdf1}\n  {pdf2}\n  {html_path}")
    for wmsg in ctx.warnings + order_warn:
        print("경고:", wmsg)
    if rep["overflow"]:
        print("\n넘친 쪽이 있습니다. 내용을 줄이거나 쪽을 둘로 나눠 다시 만드세요:")
        for o in rep["overflow"]:
            print(f"  {o['page']}쪽: 세로 {o['dy']}px, 가로 {o['dx']}px 넘침")
        if a.strict:
            sys.exit(3)
    else:
        print("모든 쪽이 영역 안에 들어갑니다.")


if __name__ == "__main__":
    main()
