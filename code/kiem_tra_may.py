#!/usr/bin/env python3
"""
Chạy ĐẦU TIÊN trên máy mới. Báo cái gì đã có, cái gì thiếu, và việc tiếp theo.

    python kiem_tra_may.py
    python kiem_tra_may.py --source "D:/Video ke go"          # khai báo thư mục source (dùng nhiều lần được)
    python kiem_tra_may.py --project-name "Kệ Bàn Beemi (AI)"
    python kiem_tra_may.py --projects "E:/CapCut Drafts/com.lveditor.draft"   # khi CapCut lưu project ở chỗ khác

Không bao giờ sửa project CapCut nào. Chỉ ghi cau_hinh.json và thư mục mau/ cạnh file này.
"""
import argparse
import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Can Python 3.10 tro len. Dang dung " + sys.version.split()[0])

import cau_hinh

SAMPLE_DIR = cau_hinh.CODE / "mau"
AUX = ["draft_agency_config.json", "attachment_editing.json", "attachment_pc_common.json", "performance_opt_info.json"]
STEPS_SAMPLE = f"""Tạo project mẫu trong CapCut (làm một lần, khoảng 3 phút):
     a. Tạo project mới, đặt tên đúng: {cau_hinh.SAMPLE_NAME}
     b. Kéo 1 clip dọc bất kỳ vào timeline.
     c. Thêm 1 chữ (Text), để font mặc định.
     d. Mở Adjustment, thêm 1 lớp Custom adjustment lên timeline.
     e. Trong lớp đó: đổi Brightness và Contrast khác 0.
     f. Cũng trong lớp đó: bật LUT, Import file {cau_hinh.LUT}
     g. Quay về màn hình chính của CapCut rồi TẮT hẳn CapCut.
     h. Chạy lại: python kiem_tra_may.py"""

ok_all = True
todo: list[str] = []


def line(state: bool | None, text: str, fix: str = "") -> bool:
    global ok_all
    print({True: "[OK]     ", False: "[THIẾU]  ", None: "[CHÚ Ý]  "}[state] + text)
    if state is False:
        ok_all = False
    if fix:
        todo.append(fix)
    return bool(state)


def read_timeline(project: Path) -> tuple[Path | None, dict | None, str]:
    """(file timeline chính, nội dung, lỗi)."""
    names = ("draft_content.json", "draft_info.json")
    folders = []
    pj = project / "Timelines" / "project.json"
    if pj.exists():
        try:
            folders.append(project / "Timelines" / json.loads(pj.read_text(encoding="utf-8"))["main_timeline_id"])
        except Exception:
            pass
    folders.append(project)
    found = [f / n for f in folders for n in names if (f / n).is_file()]
    if not found:
        return None, None, "không có file timeline (CapCut chưa lưu project?)"
    for f in found:
        try:
            return f, json.loads(f.read_text(encoding="utf-8")), ""
        except Exception:
            continue
    return found[0], None, "file timeline không đọc được: bản CapCut này khóa (mã hóa) project, bộ công cụ không dùng được với bản này"


def learn_sample(project: Path) -> tuple[dict | None, list[str]]:
    f, data, err = read_timeline(project)
    if data is None:
        return None, [err]
    mats, miss = data.get("materials", {}), []
    effects = {}
    for e in mats.get("effects", []):
        effects.setdefault(e.get("type"), e)
    lut = effects.get("lut")
    bright = effects.get("brightness") or effects.get("contrast")
    text = next(iter(mats.get("texts", [])), None)
    if not mats.get("videos"):
        miss.append("chưa có clip video")
    if not text:
        miss.append("chưa có chữ (Text)")
    if not bright:
        miss.append("lớp Adjustment chưa đổi Brightness/Contrast")
    if not lut or not lut.get("path"):
        miss.append("lớp Adjustment chưa gắn LUT")
    if not (project / "draft_meta_info.json").exists():
        miss.append("thiếu draft_meta_info.json")
    if miss:
        return None, miss
    cube = lut["path"].split(";")[0]
    if Path(cube).name != cau_hinh.LUT.name:
        return None, [f"LUT trong project mẫu là '{Path(cube).name}', cần đúng file {cau_hinh.LUT}"]

    font = text.get("font_path") or ""
    if not font:
        try:
            font = json.loads(text["content"])["styles"][0]["font"]["path"]
        except Exception:
            font = ""
    plat = data.get("last_modified_platform") or data.get("platform") or {}
    keep = {k: v for k, v in effects.items() if k in ("brightness", "contrast", "saturation", "sharpen", "highlight", "temperature", "lut")}
    learned = {
        "main_file": f.name,
        "app_version": plat.get("app_version", ""),
        "co_timelines": (project / "Timelines" / "project.json").exists(),
        "adjust_resource_id": bright.get("resource_id", ""),
        "adjust_path": bright.get("path", ""),
        "adjust_lumi_hub_path": bright.get("lumi_hub_path", ""),
        "lut_json_path": lut["path"],
        "font_path": font,
        "effects": keep,
    }
    SAMPLE_DIR.mkdir(exist_ok=True)
    skeleton = {**data, "tracks": [], "materials": {}}
    (SAMPLE_DIR / "timeline.json").write_text(json.dumps(skeleton, ensure_ascii=False), encoding="utf-8")
    shutil.copyfile(project / "draft_meta_info.json", SAMPLE_DIR / "meta.json")
    for a in AUX:
        if (project / a).is_file():
            shutil.copyfile(project / a, SAMPLE_DIR / a)
    return learned, []


def check_ffmpeg() -> None:
    hint = ("Cài ffmpeg. Windows: mở PowerShell chạy `winget install Gyan.FFmpeg`, rồi mở lại cửa sổ lệnh. "
            f"Hoặc chép ffmpeg.exe và ffprobe.exe vào {cau_hinh.KIT / 'ffmpeg'}."
            if cau_hinh.OS == "windows" else "Cài ffmpeg: `brew install ffmpeg` (chưa có Homebrew thì cài từ brew.sh).")
    if not cau_hinh.FFMPEG or not cau_hinh.FFPROBE:
        line(False, "ffmpeg / ffprobe", hint)
        return
    out = subprocess.run([cau_hinh.FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    names = {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 2}
    lack = [x for x in ("lut3d", "signalstats", "ebur128", "xstack", "boxblur") if x not in names]
    line(not lack, f"ffmpeg: {cau_hinh.FFMPEG}" + (f" (thiếu bộ lọc {', '.join(lack)})" if lack else ""), hint if lack else "")


def main() -> int:
    ap = argparse.ArgumentParser(description="Kiểm tra và thiết lập máy")
    ap.add_argument("--source", action="append", help="Thư mục chứa source video. Thay danh sách cũ")
    ap.add_argument("--music", help="Thư mục nhạc .mp3, nếu nằm ngoài thư mục source")
    ap.add_argument("--logo", help="File logo .png, nếu source có nhiều logo hoặc logo nằm ngoài source")
    ap.add_argument("--project-name", help="Tên project CapCut sẽ chứa video")
    ap.add_argument("--projects", help="Thư mục com.lveditor.draft nếu CapCut lưu ở chỗ khác")
    ap.add_argument("--lut", help="File .cube khác, nếu source không phải DJI Pocket 3 D-Log M")
    ap.add_argument("--moi-may-quay", action="store_true", help="Nhận cả clip không phải của DJI (nhớ đổi --lut cho đúng)")
    a = ap.parse_args()

    cfg = cau_hinh.load()
    for key, val in (("music_dir", a.music), ("logo", a.logo), ("project_name", a.project_name), ("projects_dir", a.projects), ("lut", a.lut)):
        if val:
            cfg[key] = val if key == "project_name" else cau_hinh.json_path(Path(val).expanduser().resolve())
    if a.source:
        cfg["sources"] = [cau_hinh.json_path(Path(p).expanduser().resolve()) for p in a.source]
    if a.moi_may_quay:
        cfg["only_dji"] = False
    if a.lut:
        cfg.pop("mau", None)  # LUT đổi thì phải học lại
    if cfg != cau_hinh.load():
        cau_hinh.save(cfg)
    importlib.reload(cau_hinh)

    print(f"KIỂM TRA MÁY ({ {'windows': 'Windows', 'mac': 'macOS'}.get(cau_hinh.OS, sys.platform) }, Python {sys.version.split()[0]})\n")
    if cau_hinh.OS == "khac":
        line(False, "Hệ điều hành: CapCut Desktop chỉ có trên Windows và Mac", "Chạy bộ này trên máy có cài CapCut Desktop.")
    if cau_hinh.DRAFT_ROOT.is_dir():
        line(True, f"Thư mục project CapCut: {cau_hinh.DRAFT_ROOT}")
    else:
        line(False, f"Thư mục project CapCut: không thấy {cau_hinh.DRAFT_ROOT}",
             "Cài CapCut Desktop, mở lên một lần. Nếu đã cài, xem Settings → Draft location trong CapCut rồi chạy lại với --projects \"đường dẫn\".")
    if cau_hinh.capcut_exe() is None:
        line(None, "Không tìm thấy file chạy CapCut. Vẫn dựng được, nhưng phải tự mở CapCut sau khi xong.")
    check_ffmpeg()
    line(cau_hinh.LUT.is_file(), f"LUT: {cau_hinh.LUT}", "" if cau_hinh.LUT.is_file() else "Chép lại thư mục tai_nguyen/lut từ bộ gốc.")

    sample = cau_hinh.DRAFT_ROOT / cau_hinh.SAMPLE_NAME
    if sample.is_dir():
        learned, miss = learn_sample(sample)
        if learned:
            cfg = cau_hinh.load()
            cfg["mau"] = learned
            cau_hinh.save(cfg)
            importlib.reload(cau_hinh)
            line(True, f"Project mẫu: đã học (CapCut {learned['app_version'] or '?'}, file {learned['main_file']})")
        else:
            line(False, "Project mẫu: " + "; ".join(miss), "Mở project mẫu trong CapCut, bổ sung phần còn thiếu, tắt CapCut rồi chạy lại.\n     " + STEPS_SAMPLE.split("\n", 1)[1].strip())
    elif cau_hinh.SAMPLE:
        line(True, f"Project mẫu: đã học từ trước (CapCut {cau_hinh.SAMPLE.get('app_version') or '?'})")
    else:
        line(False, f"Project mẫu '{cau_hinh.SAMPLE_NAME}': chưa có", STEPS_SAMPLE)
    if cau_hinh.SAMPLE:
        ver = cau_hinh.SAMPLE.get("app_version", "")
        if ver and not ver.startswith("9.5"):
            line(None, f"CapCut {ver}: bộ này mới kiểm chứng với 9.5.0. Bắt buộc dựng thử 1 video và mở xem trước.")
        if not cau_hinh.SAMPLE.get("co_timelines"):
            line(None, "Bản CapCut này không có thư mục Timelines (bản cũ). Dựng thử 1 video và kiểm tra kỹ.")

    if not cau_hinh.SOURCES:
        line(False, "Source video: chưa khai báo", 'HỎI USER thư mục source nằm ở đâu (gồm video, nhạc .mp3 và logo), rồi chạy: python kiem_tra_may.py --source "đường dẫn"')
    else:
        for p in cau_hinh.SOURCES:
            if not p.is_dir():
                line(False, f"Source video: không thấy {p}", "Cắm ổ chứa source, hoặc khai báo lại bằng --source.")
        n = len(cau_hinh.songs())
        line(n > 0, f"Nhạc trong source: {n} file .mp3", "" if n else "Nhờ user chép nhạc .mp3 vào thư mục source, nên để trong thư mục con tên 'nhạc'.")
        lg, cand = cau_hinh.logo(), cau_hinh.logo_candidates()
        if lg:
            line(True, f"Logo: {lg}")
        elif len(cand) > 1:
            line(False, "Logo: có nhiều file, chưa biết dùng file nào: " + ", ".join(p.name for p in cand), 'HỎI USER dùng logo nào, rồi chạy: python kiem_tra_may.py --logo "đường dẫn"')
        else:
            line(False, "Logo: không thấy trong source", "Nhờ user chép logo .png (nền trong suốt) vào thư mục source, tên file có chữ 'logo', ví dụ logo_beemi_pill.png.")
        ses = cau_hinh.sessions()
        total = sum(len(cau_hinh.clips_in(d)) for d in ses.values())
        if total:
            import beemi_text_and_catalog as btc
            import nguon_moi
            wait = {k: len(nguon_moi.pending(k)) for k in ses}
            ready = sum(cau_hinh.has_clip(k, c) for k, cm in btc.CLIP_CATALOG.items() for c in cm)
            line(True, f"Source video: {total} clip trong {len(ses)} buổi quay")
            left = [k for k, v in wait.items() if v]
            line(ready >= 6, f"Clip đã phân loại, dùng được ngay: {ready}",
                 "" if ready >= 6 else f'Phân loại source theo mục 5 của hướng dẫn, bắt đầu: python nguon_moi.py "{(left or ["?"])[0]}"')
            if left and ready >= 6:
                line(None, f"Còn {sum(wait.values())} clip chưa phân loại ở: {', '.join(left)}")
            if ready >= 6 and cau_hinh.FFMPEG and n:
                try:
                    btc.generate_semantic_video_plans(count=30, start_stt=1, primary_subfolder="", already_used_clips={}, already_used_songs={})
                    print("          Dựng được từ 30 video trở lên trong 1 đợt mà không lặp clip.")
                except btc.NotEnoughSource as e:
                    line(None if e.possible else False, f"Source hiện đủ khoảng {e.possible} video trong 1 đợt mà không lặp clip.",
                         "" if e.possible else "Thêm hoặc phân loại thêm clip: mỗi video cần 6 clip cùng một buổi quay, đủ nhãn toàn cảnh/kệ mở, cận gỗ/thép và đồ bày trên kệ.")
        elif any(p.is_dir() for p in cau_hinh.SOURCES):
            line(False, "Source video: thư mục không có file .mp4/.mov", "Kiểm tra lại đường dẫn --source.")
    if cau_hinh.DRAFT_ROOT.is_dir():
        free = shutil.disk_usage(cau_hinh.DRAFT_ROOT).free / 1e9
        line(None if free < 20 else True, f"Ổ chứa project CapCut còn trống {free:.0f} GB (mỗi video mới có thể cần khoảng 0,5 GB)")

    print()
    if ok_all:
        print("SẴN SÀNG. Lần đầu trên máy này: python create_capcut_draft.py --count 1, rồi mở CapCut xem kỹ trước khi dựng cả đợt.")
        return 0
    print("CHƯA SẴN SÀNG. VIỆC TIẾP THEO:")
    for i, t in enumerate(todo, 1):
        print(f"  {i}. {t}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
