#!/usr/bin/env python3
"""
Ghép khung hình của các video trong 1 layer thành ảnh để duyệt bằng mắt. Chỉ ĐỌC project.

    python duyet_hinh.py                    # layer trên cùng, 1 khung giữa mỗi cảnh
    python duyet_hinh.py --layer 15
    python duyet_hinh.py --video 3 --frames 3   # xem kỹ video thứ 3: đầu, giữa, cuối mỗi cảnh

Ảnh thường: mỗi HÀNG là 1 video, mỗi CỘT là 1 cảnh (1..6), tối đa 5 video/ảnh.
Với --frames 3: mỗi hàng là 2 cảnh liền nhau, mỗi cảnh 3 khung (đầu, giữa, cuối); 1 video chiếm 3 hàng, 2 video/ảnh.
Hình đã áp LUT Delog nhưng CHƯA có bù sáng (Adjust2), chữ và logo, nên tối hơn trong CapCut một chút.
"""
import argparse
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import audit
import cau_hinh

OUT_DIR = cau_hinh.REVIEW_DIR


def grab(clip: Path, sec: float, out: Path, w: int, h: int, use_lut: bool = True) -> None:
    vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    if use_lut:
        vf += "," + cau_hinh.lut_filter()
    r = subprocess.run([cau_hinh.FFMPEG, "-y", "-v", "error", "-ss", f"{max(0, sec):.2f}", "-i", str(clip), "-frames:v", "1", "-vf", vf, "-q:v", "3", str(out)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not out.exists():
        raise RuntimeError(f"Không lấy được khung hình {clip.name} @ {sec:.2f}s: {r.stderr[-200:]}")


def grid(jobs: list[tuple[Path, float]], cols: int, out: Path, w: int = 250, h: int = 444, use_lut: bool = True) -> None:
    """Xếp các (clip, giây) thành lưới `cols` cột."""
    with tempfile.TemporaryDirectory() as tmp:
        files = [Path(tmp) / f"{i:03d}.jpg" for i in range(len(jobs))]
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(lambda a: grab(a[0][0], a[0][1], a[1], w, h, use_lut), zip(jobs, files)))
        layout = "|".join(f"{(i % cols) * w}_{(i // cols) * h}" for i in range(len(files)))
        cmd = [cau_hinh.FFMPEG, "-y", "-v", "error"] + [x for f in files for x in ("-i", str(f))]
        if len(files) > 1:
            cmd += ["-filter_complex", "".join(f"[{i}:v]" for i in range(len(files))) + f"xstack=inputs={len(files)}:layout={layout}:fill=black"]
        subprocess.run(cmd + ["-frames:v", "1", "-q:v", "3", str(out)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Ghép ảnh duyệt hình cho 1 layer (chỉ đọc)")
    ap.add_argument("--draft-dir", type=Path, default=audit.DRAFT_ROOT / audit.DEFAULT_DRAFT_NAME)
    ap.add_argument("--layer", type=int, help="Mặc định: layer trên cùng")
    ap.add_argument("--video", type=int, action="append", help="Chỉ xem video thứ N trong layer (dùng được nhiều lần)")
    ap.add_argument("--frames", type=int, choices=(1, 3), default=1)
    args = ap.parse_args()

    tl = audit.load_json(audit.main_timeline_path(args.draft_dir))
    layer = args.layer or len(tl["tracks"])
    drafts = {d["id"]: d for d in tl["materials"].get("drafts", [])}
    marks = (0.5,) if args.frames == 1 else (0.05, 0.5, 0.95)
    rows = []
    for n, seg in enumerate(tl["tracks"][layer - 1]["segments"], 1):
        comp = audit.compound_of(seg, drafts)
        if (args.video and n not in args.video) or not comp:
            continue
        sub = audit.unwrap(comp, drafts)["draft"]
        vids = {m["id"]: m for m in sub["materials"]["videos"]}
        texts = {m["id"]: m for m in sub["materials"].get("texts", [])}
        words = [audit.json.loads(texts[s["material_id"]]["content"])["text"].splitlines()[0]
                 for t in sub["tracks"] if t["type"] == "text" for s in t["segments"]]
        cells = []
        print(f"[{n}] {sub.get('name')}")
        for i, shot in enumerate(sub["tracks"][0]["segments"], 1):
            name = Path(audit.cau_hinh.json_path(vids[shot["material_id"]]["path"])).name
            a, b = audit.span(shot, "source_timerange")
            cells += [(args.draft_dir / "Resources" / name, (a + (b - a) * k) / 1e6) for k in marks]
            fk = audit.CLIP_FOLDER.get(name)
            tags = audit.btc.CLIP_CATALOG[fk][name][1] if fk else ["?"]
            print(f"    cảnh {i}: chữ '{words[(i - 1) // 2] if len(words) == 3 else '?'}' | {name} | {'/'.join(tags)}")
        rows.append(cells)
    if not rows:
        print("Không có video nào để duyệt.")
        return 1
    OUT_DIR.mkdir(exist_ok=True)
    per = 5 if args.frames == 1 else 2
    for p in range(0, len(rows), per):
        part = rows[p : p + per]
        only = "_video" + "-".join(map(str, args.video)) if args.video else ""
        out = OUT_DIR / f"layer{layer}{only}_{p // per + 1}.jpg"
        width = max(len(r) for r in part)
        # video thiếu cảnh vẫn giữ đúng cột: lặp khung cuối
        grid([c for r in part for c in r + [r[-1]] * (width - len(r))], 6, out)
        print("Ảnh:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
