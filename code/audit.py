#!/usr/bin/env python3
"""
Kiểm định project CapCut Beemi. Chỉ ĐỌC, không sửa gì.

    python audit.py                      # kiểm tra layer trên cùng
    python audit.py --layer 12           # kiểm tra 1 layer
    python audit.py --all                # kiểm tra mọi layer
    python audit.py --baseline <bản sao lưu>   # so thêm: layer cũ có còn nguyên không

LỖI  = phải khôi phục / dựng lại.   CẢNH BÁO = nên xem lại bằng mắt.
create_capcut_draft.py tự gọi audit này TRƯỚC khi mở lại CapCut.
"""
import argparse
import collections
import json
import math
import sys
import unicodedata
from pathlib import Path

import beemi_text_and_catalog as btc
import cau_hinh
from music_level import MUSIC_TARGET_LUFS, MUSIC_TOLERANCE_DB, measure_lufs

DRAFT_ROOT = cau_hinh.DRAFT_ROOT
DEFAULT_DRAFT_NAME = cau_hinh.PROJECT_NAME
MAIN = cau_hinh.MAIN_FILE
TRACK_TYPES = ["video", "adjust", "adjust", "video", "text", "audio"]
LUT_NAME = cau_hinh.LUT.name
FRAME_US = 33_334
GAP_US = 2_000_000


def nfc(s) -> str:
    return unicodedata.normalize("NFC", str(s))


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main_timeline_path(draft_dir: Path) -> Path:
    pj = draft_dir / "Timelines" / "project.json"
    if pj.exists():
        p = draft_dir / "Timelines" / load_json(pj).get("main_timeline_id", "") / MAIN
        if p.exists():
            return p
    return draft_dir / MAIN


def bucket(meta: dict, kind: int) -> list:
    return next((b.get("value", []) for b in meta.get("draft_materials", []) if b.get("type") == kind), [])


def span(seg: dict, key: str) -> tuple[int, int]:
    r = seg.get(key) or {}
    st = int(r.get("start", 0))
    return st, st + int(r.get("duration", 0))


class Report:
    def __init__(self):
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.lines: list[str] = []

    def err(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warnings.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors

    def print(self):
        for ln in self.lines:
            print(ln)
        for w in self.warnings:
            print("  CẢNH BÁO:", w)
        for e in self.errors:
            print("  LỖI:", e)
        print(f"KẾT QUẢ: {'ĐẠT' if self.ok else 'KHÔNG ĐẠT'} | {len(self.errors)} lỗi, {len(self.warnings)} cảnh báo")


CLIP_FOLDER = {fn: fk for fk, cm in btc.CLIP_CATALOG.items() for fn in cm}
TEXT_BY_TITLE = {k: {nfc(s[k]["title"]): s[k] for s in btc.PRODUCT_TEXT_SETS} for k in ("b1", "b2", "b3")}


def compound_of(seg: dict, drafts: dict):
    for ref in [seg.get("material_id")] + list(seg.get("extra_material_refs", [])):
        if ref in drafts:
            return drafts[ref]
    return None


def unwrap(comp: dict, drafts: dict) -> dict:
    """User có thể gộp 1 video thành compound lần nữa trong CapCut; lấy video thật bên trong."""
    for _ in range(5):
        inner = [c for tr in comp["draft"]["tracks"] for s in tr.get("segments", []) if (c := compound_of(s, drafts)) and c is not comp]
        if len(inner) != 1 or not inner[0].get("draft"):
            break
        comp = inner[0]
    return comp


def check_refs(tl: dict, label: str, rep: Report):
    ids = {m["id"] for v in tl["materials"].values() if isinstance(v, list) for m in v if isinstance(m, dict) and "id" in m}
    for tr in tl["tracks"]:
        for seg in tr.get("segments", []):
            for ref in [seg.get("material_id")] + list(seg.get("extra_material_refs", [])):
                if ref and ref not in ids:
                    rep.err(f"{label}: liên kết tới tài nguyên không tồn tại ({ref})")


def media_file(path: str, draft_dir: Path, name: str, rep: Report):
    """Media phải nằm trong Resources/ của project để rút ổ cứng rời vẫn mở được."""
    path = cau_hinh.json_path(path)
    if "/Resources/" not in path:
        rep.err(f"{name}: '{Path(path).name}' chưa được chép vào Resources/ (rút ổ rời sẽ Media Lost)")
        return
    p = draft_dir / "Resources" / path.rsplit("/Resources/", 1)[1]
    if not p.exists():
        rep.err(f"{name}: thiếu file {p.name} trong Resources/")
    elif p.stat().st_size == 0:
        rep.err(f"{name}: file {p.name} trong Resources/ bị rỗng")


def check_video(name: str, sub: dict, draft_dir: Path, rep: Report) -> tuple[list[str], str]:
    check_refs(sub, name, rep)
    tracks = sub["tracks"]
    kinds = [t["type"] for t in tracks]
    if kinds != TRACK_TYPES:
        rep.err(f"{name}: cấu trúc track là {kinds}, cần {TRACK_TYPES}")
        return [], ""
    mats = {k: {m["id"]: m for m in sub["materials"].get(k, [])} for k in ("videos", "texts", "audios")}
    shots, total = tracks[0]["segments"], int(sub["duration"])
    if len(shots) != 6:
        rep.err(f"{name}: có {len(shots)} cảnh, cần 6")
    if not 17_000_000 <= total <= 17_400_000:
        rep.warn(f"{name}: dài {total / 1e6:.2f}s, ngoài khoảng 17.1–17.3s")

    clips, tags_of, folders, cursor = [], [], [], 0
    for n, seg in enumerate(shots, 1):
        mat = mats["videos"].get(seg["material_id"])
        if mat is None:
            continue
        fn = Path(mat["path"]).name
        clips.append(fn)
        media_file(mat["path"], draft_dir, name, rep)
        t0, t1 = span(seg, "target_timerange")
        s0, s1 = span(seg, "source_timerange")
        if abs(t0 - cursor) > FRAME_US:
            rep.err(f"{name}: hở hoặc chồng hình trước cảnh {n}")
        cursor = t1
        if s1 > int(mat.get("duration", 0)) + FRAME_US:
            rep.err(f"{name}: cảnh {n} cắt quá độ dài clip {fn}")
        if float(seg.get("volume", 1)) > 0:
            rep.err(f"{name}: cảnh {n} chưa tắt tiếng gốc")
        fk = CLIP_FOLDER.get(fn)
        folders.append(fk)
        if fk is None:
            rep.err(f"{name}: clip {fn} không có trong CLIP_CATALOG")
            tags_of.append(set())
            continue
        dur_s, tags = btc.CLIP_CATALOG[fk][fn]
        tags_of.append(set(tags))
        prof = btc.get_clip_motion_profile(fk, fn, dur_s=dur_s, persist=False)
        moving = btc.evaluate_motion_window(prof.get("mads", []), s0 / 1e6, (s1 - s0) / 1e6)[0]
        if not moving and not seg.get("common_keyframes"):
            rep.err(f"{name}: cảnh {n} ({fn}) đứng im mà không có zoom")
    if abs(cursor - total) > FRAME_US:
        rep.err(f"{name}: 6 cảnh không phủ kín thời lượng video")
    if len(set(clips)) != len(clips):
        rep.err(f"{name}: lặp clip trong cùng 1 video")
    if len(set(folders)) > 1:
        rep.err(f"{name}: trộn nhiều buổi quay {sorted(map(str, set(folders)))} (lệch màu gỗ, ánh sáng)")

    # Lớp chỉnh sáng khớp từng cảnh, LUT / logo / nhạc phủ hết video
    if [span(s, "target_timerange") for s in tracks[1]["segments"]] != [span(s, "target_timerange") for s in shots]:
        rep.err(f"{name}: lớp Adjust2 (bù sáng) không khớp từng cảnh")
    for idx, what in ((2, "LUT Delog"), (3, "logo"), (5, "nhạc")):
        segs = tracks[idx]["segments"]
        if not segs or span(segs[0], "target_timerange")[0] > FRAME_US or span(segs[-1], "target_timerange")[1] < total - FRAME_US:
            rep.err(f"{name}: {what} không phủ hết video")
    if LUT_NAME not in json.dumps(sub["materials"], ensure_ascii=False):
        rep.err(f"{name}: không thấy LUT Delog")
    for seg in tracks[3]["segments"]:
        if seg["material_id"] in mats["videos"]:
            media_file(mats["videos"][seg["material_id"]]["path"], draft_dir, name, rep)

    # Chữ: đúng 3 cụm, khớp hình, không ghép "gỗ sáng" với gỗ tối
    titles, groups = [], set()
    text_segs = tracks[4]["segments"]
    if len(text_segs) != 3:
        rep.err(f"{name}: có {len(text_segs)} cụm chữ, cần 3")
    for i, (key, seg) in enumerate(zip(("b1", "b2", "b3"), text_segs)):
        content = json.loads(mats["texts"][seg["material_id"]]["content"])["text"]
        title = nfc(content.splitlines()[0].strip()) if content.strip() else ""
        titles.append(title)
        block = TEXT_BY_TITLE[key].get(title)
        if block is None:
            rep.warn(f"{name}: chữ '{title}' không có trong bộ text (đã sửa tay?), không kiểm tra được khớp hình")
            continue
        groups.add(block["tag_group"])
        for j, want in enumerate(block["slot_tags"]):
            k = i * 2 + j
            if k < len(tags_of) and tags_of[k] and not tags_of[k] & set(want):
                rep.err(f"{name}: chữ '{title}' không khớp hình cảnh {k + 1} (cần {'/'.join(want)})")
    if groups & set(btc.LIGHT_WOOD_TEXT_GROUPS) and set(folders) & set(btc.DARK_WALNUT_FOLDERS):
        rep.err(f"{name}: chữ nói gỗ sáng nhưng hình là gỗ óc chó tối")

    song = ""
    for seg in tracks[5]["segments"]:
        mat = mats["audios"].get(seg["material_id"])
        if mat is None:
            continue
        song = nfc(Path(mat["path"]).name)
        media_file(mat["path"], draft_dir, name, rep)
        if span(seg, "source_timerange")[1] > int(mat.get("duration", 0)) + FRAME_US:
            rep.err(f"{name}: nhạc {song} hết trước khi video kết thúc")
    folder = next((f for f in folders if f), "?")
    rep.lines.append(f"  {name} | {total / 1e6:.2f}s | quay {folder} | {song} | {' • '.join(titles)}")
    return clips, song


def music_output_lufs(sub: dict, draft_dir: Path) -> float | None:
    """Độ to thật của nhạc sau khi nhân volume. None nếu không có nhạc, đã tắt tiếng hoặc không đo được."""
    audios = {m["id"]: m for m in sub["materials"].get("audios", [])}
    loudest = None
    for tr in sub["tracks"]:
        for seg in tr["segments"] if tr["type"] == "audio" else []:
            path, vol = cau_hinh.json_path(audios.get(seg["material_id"], {}).get("path", "")), float(seg.get("volume", 1))
            if vol <= 0 or "/Resources/" not in path:
                continue
            st, en = span(seg, "source_timerange")
            raw = measure_lufs(draft_dir / "Resources" / path.rsplit("/Resources/", 1)[1], st, en - st)
            if raw is not None:
                out = raw + 20 * math.log10(vol)
                loudest = out if loudest is None else max(loudest, out)
    return loudest


def check_layer(tl: dict, layer: int, meta: dict, draft_dir: Path, rep: Report, strict_new: bool, songs_available: int,
                music_lufs: float = MUSIC_TARGET_LUFS):
    drafts = {d["id"]: d for d in tl["materials"].get("drafts", [])}
    registered = {nfc(x.get("extra_info", "")): x for x in bucket(meta, 18)}
    segs = tl["tracks"][layer - 1].get("segments", [])
    rep.lines.append(f"Layer #{layer}: {len(segs)} video")
    clips, songs, names, prev_end = [], [], [], None
    too_loud = []
    for seg in segs:
        comp = compound_of(seg, drafts)
        if comp is None or not comp.get("draft"):
            rep.warn(f"Layer #{layer}: có đoạn không phải Subproject, bỏ qua")
            continue
        sub = unwrap(comp, drafts)["draft"]
        name = nfc(sub.get("name") or "?")
        names.append(name)
        c, s = check_video(name, sub, draft_dir, rep)
        clips += c
        songs.append(s)
        level = music_output_lufs(sub, draft_dir)
        if level is None and strict_new:
            rep.warn(f"{name}: không đo được độ to của nhạc, cần nghe lại")
        elif level is not None and level > music_lufs + MUSIC_TOLERANCE_DB:
            too_loud.append((name, level))
        start, end = span(seg, "target_timerange")
        if prev_end is not None and start < prev_end:
            rep.err(f"{name}: chồng lên video trước trên timeline")
        if strict_new and prev_end is not None and abs(start - prev_end - GAP_US) > FRAME_US:
            rep.err(f"{name}: không cách video trước 2 giây")
        prev_end = end
        entry = registered.get(name)
        if entry is None:
            (rep.err if strict_new else rep.warn)(f"{name}: chưa có trong Media → Subprojects")
        else:
            cfg = draft_dir / entry.get("file_Path", "")
            for f in ("sub_draft_config.json", "draft_content.json", "draft_cover.jpg"):
                if not (cfg.parent / f).exists():
                    rep.err(f"{name}: thiếu subdraft/{cfg.parent.name}/{f}")
    if strict_new:
        for name, level in too_loud:
            rep.err(f"{name}: nhạc nền quá to ({level:.1f} LUFS, mức chuẩn {music_lufs:g})")
    elif too_loud:
        rep.warn(f"Layer #{layer}: {len(too_loud)} video có nhạc to hơn mức nền {music_lufs:g} LUFS, to nhất {max(x[1] for x in too_loud):.1f}")
    for what, items in (("tên video", names),):
        for v, n in collections.Counter(items).items():
            if n > 1:
                rep.err(f"Layer #{layer}: trùng {what} '{v}'")
    for clip, n in collections.Counter(clips).items():
        if n > 1:
            rep.err(f"Layer #{layer}: clip {clip} dùng {n} lần trong cùng đợt")
    # Nhiều video hơn số bài nhạc thì buộc phải lặp; chỉ báo khi lặp nhiều hơn mức cần thiết.
    allowed = -(-len(songs) // songs_available) if songs_available else 1
    for song, n in collections.Counter(songs).items():
        if n > max(1, allowed):
            rep.err(f"Layer #{layer}: nhạc {song} dùng {n} lần (tối đa {max(1, allowed)})")
        elif n > 1:
            rep.warn(f"Layer #{layer}: nhạc {song} dùng {n} lần vì kho chỉ có {songs_available} bài")
    return names


def check_against_baseline(draft_dir: Path, base: Path, tl: dict, meta: dict, rep: Report):
    """Mọi thứ có từ trước phải còn nguyên từng byte dữ liệu."""
    if not (base / MAIN).exists():
        return 0
    old, old_meta = load_json(main_timeline_path(base)), load_json(base / "draft_meta_info.json")
    n_old = len(old["tracks"])
    if len(tl["tracks"]) != n_old + 1:
        rep.err(f"Trước có {n_old} layer, giờ có {len(tl['tracks'])}; phải tăng đúng 1")
    for i, (a, b) in enumerate(zip(old["tracks"], tl["tracks"]), 1):
        if a != b:
            rep.err(f"Layer cũ #{i} đã bị thay đổi")
    for kind, items in old["materials"].items():
        if isinstance(items, list) and tl["materials"].get(kind, [])[: len(items)] != items:
            rep.err(f"Dữ liệu cũ '{kind}' đã bị thay đổi hoặc mất")
    if bucket(meta, 18)[: len(bucket(old_meta, 18))] != bucket(old_meta, 18):
        rep.err("Danh sách Subprojects cũ đã bị thay đổi hoặc mất")
    # CapCut ghi "./Resources/x", script ghi đường dẫn đầy đủ: cùng một file
    def media_key(path: str) -> str:
        path = cau_hinh.json_path(path)
        return "Resources/" + path.rsplit("/Resources/", 1)[1] if "/Resources/" in path else path

    now_paths = {media_key(x.get("file_Path", "")) for x in bucket(meta, 0)}
    lost = [x["file_Path"] for x in bucket(old_meta, 0) if x.get("file_Path") and media_key(x["file_Path"]) not in now_paths]
    if lost:
        rep.warn(f"{len(lost)} mục trong Media → Import không còn (file gốc không tìm thấy), ví dụ {Path(lost[0]).name}")

    old_pj, new_pj = base / "Timelines" / "project.json", draft_dir / "Timelines" / "project.json"
    if old_pj.exists():
        have = {t["id"] for t in load_json(new_pj).get("timelines", [])}
        for t in load_json(old_pj).get("timelines", []):
            if not t.get("is_marked_delete") and (t["id"] not in have or not (draft_dir / "Timelines" / t["id"]).is_dir()):
                rep.err(f"Mất timeline '{t.get('name')}' đã có từ trước")
    if (base / "subdraft").is_dir():
        gone = [p.name for p in (base / "subdraft").iterdir() if p.is_dir() and not (draft_dir / "subdraft" / p.name).is_dir()]
        if gone:
            rep.err(f"Mất {len(gone)} thư mục subdraft cũ")
    old_end = max((span(s, "target_timerange")[1] for t in old["tracks"] for s in t.get("segments", [])), default=0)
    new_segs = tl["tracks"][-1].get("segments", [])
    if new_segs and span(new_segs[0], "target_timerange")[0] < old_end:
        rep.err("Đợt mới nằm chồng thời gian với video cũ")
    return n_old


def check_copies_in_sync(draft_dir: Path, rep: Report):
    """Ngay sau khi script ghi xong, 6 bản của timeline chính phải giống hệt nhau."""
    ref = main_timeline_path(draft_dir)
    data = ref.read_bytes()
    for folder in {draft_dir, ref.parent}:
        for fn in (MAIN, MAIN + ".bak", "template-2.tmp"):
            if not (folder / fn).exists() or (folder / fn).read_bytes() != data:
                rep.err(f"{folder.name}/{fn} thiếu hoặc không đồng bộ với timeline chính")


def run_audit(draft_dir: Path, layers=None, baseline: Path | None = None, expected_count: int | None = None,
              just_written: bool = False, songs_available: int = 0, music_lufs: float = MUSIC_TARGET_LUFS) -> Report:
    rep = Report()
    try:
        tl, meta = load_json(main_timeline_path(draft_dir)), load_json(draft_dir / "draft_meta_info.json")
        if just_written:
            check_copies_in_sync(draft_dir, rep)
        if baseline is not None:
            data = baseline / "project" if (baseline / "project").is_dir() else baseline
            check_against_baseline(draft_dir, data, tl, meta, rep)
        check_refs(tl, "Timeline chính", rep)
        n = len(tl["tracks"])
        rep.lines.append(f"Tổng: {n} layer, {len(bucket(meta, 18))} Subprojects")
        for layer in layers or [n]:
            if not 1 <= layer <= n:
                rep.err(f"Không có Layer #{layer} (project có {n} layer)")
                continue
            names = check_layer(tl, layer, meta, draft_dir, rep, just_written, songs_available, music_lufs)
            if expected_count is not None and len(names) != expected_count:
                rep.err(f"Layer #{layer} có {len(names)} video, yêu cầu {expected_count}")
    except Exception as e:  # dữ liệu hỏng tới mức không đọc nổi cũng là "không đạt"
        rep.err(f"Không đọc được project: {type(e).__name__}: {e}")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description="Kiểm định project CapCut Beemi (chỉ đọc)")
    ap.add_argument("--draft-dir", type=Path, default=DRAFT_ROOT / DEFAULT_DRAFT_NAME)
    ap.add_argument("--layer", type=int, action="append")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--baseline", type=Path)
    args = ap.parse_args()
    layers = args.layer
    if args.all:
        layers = list(range(1, len(load_json(main_timeline_path(args.draft_dir))["tracks"]) + 1))
    rep = run_audit(args.draft_dir, layers=layers, baseline=args.baseline)
    rep.print()
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
