#!/usr/bin/env python3
"""강의 녹음(mp3, m4a, wav)과 강의 영상(mp4, mov)을 ffmpeg 와 Whisper(faster-whisper, 없으면 openai-whisper)로 전사한다.

    python transcribe.py <파일...> --out <폴더> [--model small] [--lang ko] [--prompt "전공 용어, 교수님 이름"]
                         [--frame-every 60] [--check]

결과 (<폴더>/<파일이름>/):
  transcript.txt   [mm:ss] 줄 단위 전사문. 정리본의 {녹음 23:40} 꼬리표에 쓰는 시각이 여기서 나온다
  transcript.srt   자막 형식
  frames/          --frame-every 초마다 캡처한 화면 (영상만, 판서가 천천히 쌓일 때 확인용)
  scenes/          --scenes: 화면이 바뀔 때마다 캡처한 화면. 온라인 강의는 이것으로 슬라이드를 빠짐없이 본다
  sheets/          scenes/ 를 4장씩 묶은 모음 이미지. 읽을 때는 이것을 본다
  audio.wav        16kHz 모노로 뽑은 소리 (--keep-audio 일 때만 남김)

모델 고르기 (CPU 기준, 대략의 느낌이며 이 환경에서 실제 강의로 재 본 값은 아니다):
  tiny, base  빠르지만 한국어 전공 용어를 자주 틀린다. 시험 대비 정리에는 권하지 않는다.
  small       기본값. 속도와 정확도의 균형.
  medium      더 정확하지만 느리다. 시간이 있을 때.
처음 쓰는 모델은 내려받아야 한다. 막혀 있으면 사용자에게 전사문을 직접 올려 달라고 안내한다.
전사는 사람이 말한 것과 다를 수 있으므로, 숫자와 전공 용어는 강의 자료와 대조해서 쓴다.
"""
import argparse
from importlib.util import find_spec
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

VIDEO = {".mp4", ".mov", ".mkv", ".webm"}
AUDIO = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus"}


def fmt_time(sec, srt=False):
    sec = max(0.0, sec)
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    if srt:
        ms = int((sec - int(sec)) * 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def check_tools():
    """필요한 도구가 있는지 확인한다. (문제 목록, 상태 목록) 을 돌려준다."""
    problems, ok = [], []
    if shutil.which("ffmpeg"):
        ok.append("ffmpeg 있음")
    else:
        problems.append("ffmpeg 가 없음 (apt-get install -y ffmpeg 또는 사용자에게 전사문 요청)")
    if find_spec("faster_whisper"):
        ok.append("faster-whisper 있음")
    elif find_spec("whisper"):
        ok.append("openai-whisper 있음")
    else:
        problems.append("whisper 가 없음 (pip install openai-whisper 또는 faster-whisper)")
    return problems, ok


def duration_of(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def capture_scenes(src, dst, threshold=0.25):
    """화면이 바뀔 때마다(슬라이드 넘김, 판서 시작) 한 장씩 캡처한다. 파일 이름에 시각이 들어간다: s-0003_12m30s.jpg"""
    fr = dst / "scenes"
    fr.mkdir(exist_ok=True)
    r = subprocess.run(["ffmpeg", "-y", "-i", str(src), "-vf", f"select='eq(n,0)+gt(scene,{threshold})',scale=960:-1,showinfo",
                        "-fps_mode", "vfr", str(fr / "s-%04d.jpg")], capture_output=True, text=True)
    times = [float(t) for t in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
    files = sorted(fr.glob("s-*.jpg"))
    for f, t in zip(files, times):
        m, sec = divmod(int(t), 60)
        f.rename(fr / f"{f.stem}_{m:02d}m{sec:02d}s.jpg")
    return len(files)


def make_sheets(scenes_dir, min_changed=20):
    """캡처를 2x2 모음 이미지로 묶는다. 바로 앞과 사실상 같은 화면만 모음에서 뺀다(원본은 남긴다)."""
    try:
        from PIL import Image, ImageChops, ImageDraw
    except ImportError:
        return "모음 이미지 생략(pip install pillow), scenes/ 를 직접 볼 것"
    kept, prev = [], None
    for f in sorted(scenes_dir.glob("s-*.jpg")):
        small = Image.open(f).convert("L").resize((480, 270))
        # shortcut: 픽셀 차이로만 비교. 압축 잡음이 큰 영상은 거의 안 걸러진다(빠뜨리는 것보다 낫다)
        if prev is None or sum(ImageChops.difference(prev, small).histogram()[31:]) >= min_changed:
            kept.append(f)
            prev = small
    out = scenes_dir.parent / "sheets"
    out.mkdir(exist_ok=True)
    for old in out.glob("sheet-*.jpg"):
        old.unlink()
    for n in range(0, len(kept), 4):
        imgs = [Image.open(f).convert("RGB") for f in kept[n:n + 4]]
        w, h = imgs[0].size
        sheet = Image.new("RGB", (w * 2, (h + 20) * 2), "white")
        draw = ImageDraw.Draw(sheet)
        for i, (im, f) in enumerate(zip(imgs, kept[n:n + 4])):
            x, y = i % 2 * w, i // 2 * (h + 20)
            draw.text((x + 6, y + 4), f.stem, fill="black")
            sheet.paste(im, (x, y + 20))
        sheet.save(out / f"sheet-{n // 4 + 1:03d}.jpg", quality=90)
    total = len(list(scenes_dir.glob("s-*.jpg")))
    return f"모음 {(len(kept) + 3) // 4}장 → sheets/ (같은 화면 {total - len(kept)}장 제외, 원본은 scenes/)"


def transcribe_file(src, out_root, model="small", lang="ko", prompt="", frame_every=0, keep_audio=False,
                    scenes=False, do_transcribe=True):
    src = Path(src)
    dst = Path(out_root) / (src.stem[:40].replace(" ", "_") + "_" + src.suffix.lower().lstrip("."))  # 같은 이름의 mp3와 mp4가 섞이지 않게
    dst.mkdir(parents=True, exist_ok=True)
    notes = []
    dur = duration_of(src)
    wav = dst / "audio.wav"
    # 화면 캡처를 먼저 한다 (소리가 없는 영상이어도 화면은 빠짐없이 남긴다)
    if src.suffix.lower() in VIDEO and frame_every:
        fr = dst / "frames"
        fr.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-i", str(src), "-vf", f"fps=1/{frame_every},scale=960:-1", str(fr / "f-%04d.jpg")],
                       capture_output=True, text=True)
        notes.append(f"화면 캡처 {len(list(fr.glob('*.jpg')))}장 ({frame_every}초 간격, 시각 = 번호 × {frame_every}초)")
    if src.suffix.lower() in VIDEO and scenes:
        n = capture_scenes(src, dst)
        notes.append(f"화면이 바뀐 곳 {n}장 → scenes/ (파일 이름에 시각)")
        notes.append(make_sheets(dst / "scenes"))
    if not do_transcribe:
        return {"ok": True, "dir": dst, "msg": "; ".join(notes + ["전사하지 않음"])}
    r = subprocess.run(["ffmpeg", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)], capture_output=True, text=True)
    if r.returncode != 0 or not wav.exists():
        notes.append("ffmpeg 가 소리를 뽑지 못함(소리가 없는 영상일 수 있음): " + r.stderr.strip()[-160:])
        return {"ok": False, "dir": dst, "msg": "; ".join(notes)}
    try:
        t0 = time.time()
        fast = bool(find_spec("faster_whisper"))
        if fast:
            from faster_whisper import WhisperModel
            m = WhisperModel(model, device="cpu", compute_type="int8")
        else:
            import whisper
            m = whisper.load_model(model, device="cpu")
        print(f"[{src.name}] 모델 {model} 준비 {time.time() - t0:.0f}초, 길이 {fmt_time(dur)}", flush=True)
        # PyAV 버전 충돌을 피하려고 파일 경로 대신 ffmpeg 가 뽑은 소리를 직접 읽어 넘긴다
        import wave
        import numpy as np
        with wave.open(str(wav), "rb") as wf:
            audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if fast:
            segs, _ = m.transcribe(audio, language=lang, vad_filter=True, initial_prompt=prompt or None,
                                   condition_on_previous_text=False)
        else:
            # openai-whisper 는 전부 끝난 뒤 한 번에 돌려줘서 중간 진행 표시가 없다
            res = m.transcribe(audio, language=lang, initial_prompt=prompt or None,
                               condition_on_previous_text=False, fp16=False)
            segs = [SimpleNamespace(**x) for x in res["segments"]]
        lines, srt = [], []
        t1 = time.time()
        for i, s in enumerate(segs, 1):
            text = s.text.strip()
            if not text:
                continue
            lines.append(f"[{fmt_time(s.start)}] {text}")
            srt.append(f"{len(srt) + 1}\n{fmt_time(s.start, True)} --> {fmt_time(s.end, True)}\n{text}\n")
            if i % 20 == 0 and dur:
                print(f"  {fmt_time(s.end)} / {fmt_time(dur)}  (경과 {time.time() - t1:.0f}초)", flush=True)
        (dst / "transcript.txt").write_text("\n".join(lines), encoding="utf-8")
        (dst / "transcript.srt").write_text("\n".join(srt), encoding="utf-8")
        notes.append(f"전사 {len(lines)}줄, 걸린 시간 {time.time() - t1:.0f}초 → transcript.txt")
        if not lines:
            notes.append("들린 말이 없음: 소리가 없는 파일이거나 너무 작을 수 있음")
        ok = True
    except Exception as e:  # 모델 내려받기 차단, 메모리 부족 등
        ok = False
        notes.append(f"전사 실패({type(e).__name__}: {str(e)[:160]}). 전사문 텍스트를 직접 올려 달라고 안내할 것")
    finally:
        if not keep_audio:
            wav.unlink(missing_ok=True)
    return {"ok": ok, "dir": dst, "msg": "; ".join(notes)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--out", default="inputs")
    ap.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium", "large-v3"])
    ap.add_argument("--lang", default="ko")
    ap.add_argument("--prompt", default="", help="자주 나오는 전공 용어와 이름을 적으면 받아쓰기가 좋아진다")
    ap.add_argument("--frame-every", type=int, default=0)
    ap.add_argument("--keep-audio", action="store_true")
    ap.add_argument("--scenes", action="store_true", help="영상에서 화면이 바뀔 때마다 캡처 (슬라이드, 판서를 빠짐없이 보기 위해)")
    ap.add_argument("--no-transcribe", action="store_true", help="화면 캡처만 하고 전사는 하지 않는다")
    ap.add_argument("--check", action="store_true", help="도구가 갖춰져 있는지만 확인한다")
    a = ap.parse_args()

    problems, ok = check_tools()
    print("\n".join(ok + [f"문제: {p}" for p in problems]))
    if a.check or not a.files:
        return 1 if problems else 0
    if problems:
        return 1
    rc = 0
    for f in a.files:
        src = Path(f)
        if not src.exists() or src.suffix.lower() not in VIDEO | AUDIO:
            print(f"건너뜀: {f}")
            continue
        res = transcribe_file(src, a.out, a.model, a.lang, a.prompt, a.frame_every, a.keep_audio,
                              scenes=a.scenes, do_transcribe=not a.no_transcribe)
        print(f"{src.name}: {'완료' if res['ok'] else '실패'}  {res['msg']}  ({res['dir']})")
        rc |= 0 if res["ok"] else 2
    return rc


if __name__ == "__main__":
    sys.exit(main())
