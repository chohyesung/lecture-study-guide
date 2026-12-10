#!/usr/bin/env python3
"""강의 자료를 읽기 쉬운 형태로 풀어 놓는다.

    python extract_inputs.py <파일...> --out <폴더> [--dpi 110] [--transcribe] [--frame-every 60]

- PDF  : 쪽별 텍스트(pages/NNN.txt)와 쪽 이미지(pages/NNN.png)
         필기·밑줄·그림 속 글자는 텍스트로 안 나오므로 이미지를 직접 보고 읽어야 한다.
- PPTX/DOCX/XLSX/HTML 등 : markitdown 으로 마크다운 변환
- HWP/HWPX(한글) : hwp_text.py 로 본문 글자만 뽑는다. 못 읽으면 PDF로 저장해 올려 달라고 안내한다
- TXT/MD/SRT/VTT : 그대로 복사 (전사문, 메모)
- MP3/M4A/WAV/MP4/MOV : --transcribe 를 주면 ffmpeg + Whisper 로 전사한다 (scripts/transcribe.py 가 처리).
         실패하면 전사문을 직접 올려 달라고 안내한다. MP4는 --frame-every 초마다 화면도 캡처한다.
끝에 <out>/INDEX.md 가 만들어져 어떤 파일이 어디에 풀렸는지 보여 준다.
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"}
VIDEO = {".mp4", ".mov", ".mkv", ".webm"}
TEXT = {".txt", ".md", ".srt", ".vtt"}
OFFICE = {".pptx", ".docx", ".xlsx", ".xls", ".csv", ".html", ".htm", ".epub", ".json", ".xml", ".ppt", ".doc"}


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def do_pdf(src, dst, dpi):
    pages = dst / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    info = run(["pdfinfo", str(src)]).stdout
    n = next((int(l.split()[-1]) for l in info.splitlines() if l.startswith("Pages:")), 0)
    run(["pdftoppm", "-r", str(dpi), "-png", str(src), str(pages / "p")])
    # pdftoppm 은 p-01.png 처럼 자릿수를 맞춰 만든다. 그대로 두고 텍스트만 같은 이름으로 만든다.
    empty = []
    for i in range(1, n + 1):
        txt = run(["pdftotext", "-f", str(i), "-l", str(i), "-layout", str(src), "-"]).stdout
        (pages / f"p-{i:0{len(str(n))}d}.txt").write_text(txt, encoding="utf-8")
        if len(txt.strip()) < 20:
            empty.append(i)
    note = f"{n}쪽"
    if empty:
        note += f", 텍스트가 거의 없는 쪽(이미지로만 된 쪽): {empty}"
    return note


def do_hwp(src, dst):
    """한글 문서. 글자만 뽑는다. 못 읽으면 PDF로 저장해 올려 달라고 안내한다."""
    dst.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from hwp_text import extract
        txt = extract(src)
    except Exception as e:
        return f"한글 문서를 읽지 못함({type(e).__name__}: {str(e)[:120]}). 한글에서 PDF로 저장해 올려 달라고 안내할 것"
    if not txt.strip():
        return "글자가 나오지 않음(그림만 있거나 지원하지 않는 형식). 한글에서 PDF로 저장해 올려 달라고 안내할 것"
    out = dst / (src.stem + ".txt")
    out.write_text(txt, encoding="utf-8")
    return f"{out.name} ({len(txt)}자, 표의 칸 구분은 사라짐)"


def do_office(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    out = dst / (src.stem + ".md")
    r = run(["markitdown", str(src)])
    if r.returncode != 0 or not r.stdout.strip():
        return f"변환 실패: {r.stderr.strip()[:200]}"
    out.write_text(r.stdout, encoding="utf-8")
    return f"{out.name} ({len(r.stdout)}자)"


def do_text(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst / src.name)
    return f"{src.name} 복사"


def do_media(src, dst_root, a):
    """녹음, 영상은 transcribe.py 에 맡긴다 (ffmpeg + Whisper)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from transcribe import transcribe_file
    if not a.transcribe and not (src.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} and (a.scenes or a.frame_every)):
        return "전사하지 않음: 전사문이 있으면 그것을 쓰고, 없으면 --transcribe 로 시도 (--model, --prompt 로 조절)"
    res = transcribe_file(src, dst_root, a.model, "ko", a.prompt, a.frame_every, scenes=a.scenes, do_transcribe=a.transcribe)
    return res["msg"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dpi", type=int, default=110)
    ap.add_argument("--transcribe", action="store_true")
    ap.add_argument("--frame-every", type=int, default=0)
    ap.add_argument("--scenes", action="store_true", help="영상에서 화면이 바뀔 때마다 캡처")
    ap.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium", "large-v3"])
    ap.add_argument("--prompt", default="", help="전공 용어와 이름. 전사 정확도를 높인다")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for f in a.files:
        src = Path(f)
        if not src.exists():
            rows.append((f, "없음"))
            continue
        ext = src.suffix.lower()
        dst = out / src.stem[:40].replace(" ", "_")
        if ext == ".pdf":
            res = do_pdf(src, dst, a.dpi)
        elif ext in (".hwp", ".hwpx"):
            res = do_hwp(src, dst)
        elif ext in OFFICE:
            res = do_office(src, dst)
        elif ext in TEXT:
            res = do_text(src, dst)
        elif ext in AUDIO | VIDEO:
            res = do_media(src, out, a)
        else:
            res = "지원하지 않는 형식"
        rows.append((str(src), f"{dst}  →  {res}"))
    idx = out / "INDEX.md"
    idx.write_text("# 풀어 놓은 자료\n\n" + "\n".join(f"- `{s}`\n  {r}" for s, r in rows) + "\n", encoding="utf-8")
    print(idx.read_text(encoding="utf-8"))


if __name__ == "__main__":
    sys.exit(main())
