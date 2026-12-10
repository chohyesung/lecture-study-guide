#!/usr/bin/env python3
"""한글 문서(.hwp, .hwpx)에서 본문 글자를 뽑는다.

    python hwp_text.py <파일.hwp|파일.hwpx>   → 표준 출력으로 글자

- .hwpx : 압축 파일 안의 Contents/section*.xml 에서 글자(<hp:t>)를 읽는다.
- .hwp  : HWP 5 문서의 BodyText/Section* 레코드에서 문단 글자(PARA_TEXT)를 읽는다. olefile 이 필요하다(pip install olefile).
- 배포용(암호화) 문서, HWP 3 이하 문서는 읽지 못한다. 이때는 한글에서 PDF로 저장해 올려 달라고 안내한다.
표, 글상자 안의 글자도 문단으로 들어 있어서 대부분 나오지만, 표의 칸 구분은 사라진다. 그림 속 글자는 나오지 않는다.
"""
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

PARA_TEXT = 67
# 8글자(16바이트)를 차지하는 확장, 인라인 제어 문자
WIDE_CTRL = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}


def para_text(data):
    out, i = [], 0
    while i + 1 < len(data):
        c = struct.unpack_from("<H", data, i)[0]
        if c in WIDE_CTRL:
            if c == 9:
                out.append("\t")
            i += 16
            continue
        if c in (10, 13):
            out.append("\n")
        elif c >= 32:
            out.append(chr(c))
        i += 2
    return "".join(out)


def records_text(stream):
    """BodyText 섹션 하나(압축을 푼 바이트)에서 문단 글자를 모은다."""
    lines, i = [], 0
    while i + 4 <= len(stream):
        head = struct.unpack_from("<I", stream, i)[0]
        tag, size = head & 0x3FF, (head >> 20) & 0xFFF
        i += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", stream, i)[0]
            i += 4
        if tag == PARA_TEXT:
            t = para_text(stream[i:i + size]).strip()
            if t:
                lines.append(t)
        i += size
    return "\n".join(lines)


def hwp_text(path):
    import olefile
    ole = olefile.OleFileIO(str(path))
    header = ole.openstream("FileHeader").read()
    flags = struct.unpack_from("<I", header, 36)[0]
    compressed, encrypted, distributed = flags & 1, flags & 2, flags & 4
    if encrypted or distributed:
        raise ValueError("암호가 걸렸거나 배포용 문서라 읽을 수 없음")
    secs = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
                  key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
    parts = []
    for e in secs:
        raw = ole.openstream(e).read()
        if compressed:
            raw = zlib.decompress(raw, -15)
        parts.append(records_text(raw))
    return "\n\n".join(p for p in parts if p)


def hwpx_text(path):
    parts = []
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
                       key=lambda n: int(re.sub(r"\D", "", n)))
        for n in names:
            xml = z.read(n).decode("utf-8", "ignore")
            paras = re.findall(r"<hp:p\b.*?</hp:p>", xml, re.S) or [xml]
            for p in paras:
                t = "".join(re.findall(r"<hp:t\b[^>]*>(.*?)</hp:t>", p, re.S))
                t = re.sub(r"<[^>]+>", "", t)
                t = t.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").strip()
                if t:
                    parts.append(t)
    return "\n".join(parts)


def extract(path):
    p = Path(path)
    if p.suffix.lower() == ".hwpx":
        return hwpx_text(p)
    return hwp_text(p)


if __name__ == "__main__":
    print(extract(sys.argv[1]))
