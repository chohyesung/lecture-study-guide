#!/usr/bin/env python3
"""한글 글꼴(Noto Sans KR)을 내려받아 캐시한다. PDF 빌더가 자동으로 호출한다.

캐시 위치: ~/.cache/lecture-study-guide/fonts  (LECTURE_STUDY_FONTS 로 바꿀 수 있음)
내려받기가 막혀 있으면 빈 딕셔너리를 돌려주고, 빌더는 시스템 글꼴 → 구글 글꼴 링크 순으로 대신한다.
"""
import os
import re
import urllib.request
from pathlib import Path

WEIGHTS = (400, 500, 700, 900)
CSS_URL = "https://fonts.googleapis.com/css2?family=Noto+Sans+KR:wght@" + ";".join(map(str, WEIGHTS)) + "&display=swap"


def cache_dir():
    d = Path(os.environ.get("LECTURE_STUDY_FONTS") or Path.home() / ".cache" / "lecture-study-guide" / "fonts")
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_fonts():
    """{weight: Path} 를 돌려준다. 실패하면 {}."""
    d = cache_dir()
    have = {w: d / f"NotoSansKR-{w}.ttf" for w in WEIGHTS}
    if all(p.exists() and p.stat().st_size > 100_000 for p in have.values()):
        return have
    try:
        # 오래된 User-Agent 를 보내야 woff2 가 아니라 ttf 주소를 준다.
        req = urllib.request.Request(CSS_URL, headers={"User-Agent": "Mozilla/5.0"})
        css = urllib.request.urlopen(req, timeout=30).read().decode()
        blocks = re.findall(r"font-weight:\s*(\d+);.*?url\((https://[^)]+\.ttf)\)", css, re.S)
        for w, url in blocks:
            w = int(w)
            if w in have and not have[w].exists():
                data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                              timeout=120).read()
                have[w].write_bytes(data)
    except Exception as e:  # 네트워크 차단 등
        print(f"[fonts] 내려받기 실패: {type(e).__name__}: {e}")
        return {}
    ok = {w: p for w, p in have.items() if p.exists() and p.stat().st_size > 100_000}
    return ok if len(ok) == len(WEIGHTS) else ok


if __name__ == "__main__":
    f = ensure_fonts()
    print({w: str(p) for w, p in f.items()} or "글꼴을 받지 못했습니다")
