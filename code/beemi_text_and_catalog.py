#!/usr/bin/env python3
"""
Bộ dữ liệu 10 Kịch bản Text Công năng & Kho phân loại hình ảnh Source quay (Beemi - Kệ Gỗ Khung Sắt)
- 10 bộ text ngắn gọn, súc tích, đúng thông số thật của sản phẩm (gỗ dày 2.5cm, sâu 40cm, cao tầng 37cm, chịu tải 100kg/tầng, khung thép chống gỉ, giằng chéo chữ X, kệ mở 4 mặt, rổ lưới kéo trượt...).
- Cơ chế "xào đi xào lại" (Remix Engine): từ video thứ 11 trở đi tự động trộn chéo (Hook + Kết cấu + Công năng) giữa 10 bộ, chống trùng lặp với video liền trước.
- Kho 127 phân cảnh đã kiểm duyệt trực quan theo 12 nhãn hình ảnh (visual tags) để đảm bảo text nói gì thì cảnh video bên dưới mô tả đúng ý đó 100%.
"""

import concurrent.futures
import json
from pathlib import Path
import subprocess

import cau_hinh


MOTION_CACHE_PATH = Path(__file__).resolve().parent / "motion_cache.json"
_MOTION_CACHE: dict[str, dict] | None = None
_WINDOW_MEMO: dict[tuple[str, int, int], tuple[int, float, bool, float]] = {}
_MOTION_FPS = 4
_MOTION_W = 96
_MOTION_H = 170
_MOTION_STEP_ACTIVE = 1.7   # MAD >= 1.7 per 0.25s = real camera movement (tripod noise is ~0.08-0.55)
_MOTION_STEP_FROZEN = 1.1   # MAD < 1.1 per 0.25s = camera standing still


def _load_motion_cache() -> dict[str, dict]:
    global _MOTION_CACHE
    if _MOTION_CACHE is None:
        if MOTION_CACHE_PATH.exists():
            try:
                _MOTION_CACHE = json.loads(MOTION_CACHE_PATH.read_text(encoding="utf-8"))
            except Exception:
                _MOTION_CACHE = {}
        else:
            _MOTION_CACHE = {}
    return _MOTION_CACHE


def _save_motion_cache() -> None:
    if _MOTION_CACHE is not None:
        try:
            MOTION_CACHE_PATH.write_text(json.dumps(_MOTION_CACHE, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def evaluate_motion_window(mads: list[float], start_s: float, src_dur_s: float) -> tuple[bool, float, float, int]:
    """
    Đánh giá chuyển động thực tế trong cửa sổ [start_s, start_s + src_dur_s]:
    Trả về (is_moving, mean_mad, active_frac, max_frozen_run).
    - is_moving = True khi >= 78% thời lượng đang di chuyển rõ (mad >= 1.7),
      biên độ trung bình >= 2.2, và KHÔNG có đoạn đứng im liên tiếp >= 0.75s (max_frozen_run <= 2).
    """
    if not mads:
        return False, 0.0, 0.0, 99
    start_i = max(0, min(len(mads) - 1, int(round(start_s * _MOTION_FPS))))
    win_len = max(4, int(round(src_dur_s * _MOTION_FPS)))
    end_i = min(len(mads), start_i + win_len)
    if end_i - start_i < 3:
        start_i = max(0, len(mads) - 3)
        end_i = len(mads)
    sub = mads[start_i:end_i]
    if not sub:
        return False, 0.0, 0.0, 99
    mean_m = sum(sub) / len(sub)
    active_frac = sum(1 for x in sub if x >= _MOTION_STEP_ACTIVE) / len(sub)
    cur_frozen = 0
    max_frozen = 0
    for x in sub:
        if x < _MOTION_STEP_FROZEN:
            cur_frozen += 1
            if cur_frozen > max_frozen:
                max_frozen = cur_frozen
        else:
            cur_frozen = 0
    is_moving = (active_frac >= 0.78 and mean_m >= 2.2 and max_frozen <= 2)
    return is_moving, round(mean_m, 2), round(active_frac, 2), max_frozen


def get_clip_motion_profile(
    folder_or_path: str | Path,
    clip_name: str,
    dur_s: float = 0.0,
    persist: bool = True,
) -> dict:
    """
    Lấy (hoặc đo tự động bằng ffmpeg VideoToolbox rồi lưu cache) hồ sơ chuyển động 4fps của clip.
    """
    cache = _load_motion_cache()
    existing = cache.get(clip_name)
    if existing and isinstance(existing.get("mads"), list) and len(existing["mads"]) >= 3:
        return existing

    if isinstance(folder_or_path, Path) and folder_or_path.is_file():
        mp4 = folder_or_path
    else:
        staged = cau_hinh.resources_dir() / clip_name
        mp4 = staged if staged.exists() else cau_hinh.raw_clip(str(folder_or_path), clip_name)
        if mp4 is None:
            return {"dur_s": dur_s, "best_start_s": 0.0, "best_mean": 0.0, "best_active": 0.0, "is_moving": False, "mads": []}

    if not mp4.exists():
        return {"dur_s": dur_s, "best_start_s": 0.0, "best_mean": 0.0, "best_active": 0.0, "is_moving": False, "mads": []}

    frame_bytes = _MOTION_W * _MOTION_H
    cmd = [
        cau_hinh.FFMPEG,
        "-v",
        "error",
        *(("-hwaccel", "videotoolbox") if cau_hinh.OS == "mac" else ()),
        "-t",
        "12.0",
        "-i",
        str(mp4),
        "-vf",
        f"fps={_MOTION_FPS},scale={_MOTION_W}:{_MOTION_H},boxblur=2:1,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    raw = subprocess.run(cmd, capture_output=True).stdout
    if len(raw) // frame_bytes < 3:  # máy không có VideoToolbox (Linux) hoặc giải mã phần cứng lỗi
        raw = subprocess.run([c for c in cmd if c not in ("-hwaccel", "videotoolbox")], capture_output=True).stdout
    n_frames = len(raw) // frame_bytes
    if n_frames < 3:
        prof = {"dur_s": dur_s, "best_start_s": 0.0, "best_mean": 0.0, "best_active": 0.0, "is_moving": False, "mads": []}
        cache[clip_name] = prof
        if persist:
            _save_motion_cache()
        return prof

    frames = [raw[i * frame_bytes : (i + 1) * frame_bytes] for i in range(n_frames)]
    mads = []
    for i in range(n_frames - 1):
        f1, f2 = frames[i], frames[i + 1]
        mads.append(round(sum(abs(a - b) for a, b in zip(f1, f2)) / frame_bytes, 2))

    eff_dur = dur_s if dur_s > 0 else round(n_frames / _MOTION_FPS, 2)
    is_mov, best_mean, best_act, _ = evaluate_motion_window(mads, 0.0, min(eff_dur, 3.2))
    best_start_s = 0.0
    best_score = -1e9
    win_s = min(eff_dur, 3.2)
    max_start_i = max(0, len(mads) - max(3, int(round(win_s * _MOTION_FPS))))
    for si in range(0, max_start_i + 1):
        st_s = si / _MOTION_FPS
        mv, mm, af, mf = evaluate_motion_window(mads, st_s, win_s)
        sc = (1000.0 if mv else 0.0) + af * 20.0 + min(mm, 14.0) - mf * 15.0
        if sc > best_score:
            best_score = sc
            best_start_s = round(st_s, 2)
            is_mov, best_mean, best_act = mv, mm, af

    prof = {
        "dur_s": eff_dur,
        "best_start_s": best_start_s,
        "best_mean": best_mean,
        "best_active": best_act,
        "is_moving": is_mov,
        "mads": mads,
    }
    cache[clip_name] = prof
    if persist:
        _save_motion_cache()
    return prof


def find_best_motion_window(
    profile: dict,
    dur_s: float,
    tgt_s: float,
    variant_idx: int = 0,
) -> tuple[int, float, bool, float]:
    """
    Tìm (src_start_us, spd, is_moving, score) tối ưu nhất cho độ dài hiển thị `tgt_s` giây:
    - Tự động né đoạn đầu/cuối bị khựng tay máy để lấy đúng đoạn lia máy mượt nhất.
    - Khi `variant_idx >= 1` (clip dài được xoay vòng ở chu kỳ sau), ưu tiên chọn một đoạn lia máy khác
      cách đoạn gốc >= 0.75s (nếu vẫn đảm bảo `is_moving == True`) để khung hình luôn mới mẻ.
    - Nếu toàn bộ clip đều đứng im trên tripod thì trả về is_moving=False để tự gắn Zoom In / Zoom Out.
    """
    if dur_s >= 5.2:
        pref_speeds = [1.30, 1.20, 1.10, 1.00]
    elif dur_s >= 4.0:
        pref_speeds = [1.20, 1.10, 1.00]
    elif dur_s >= 3.3:
        pref_speeds = [1.10, 1.00]
    else:
        pref_speeds = [1.00]

    mads = profile.get("mads") or []
    if not mads:
        fallback_spd = pref_speeds[0]
        if tgt_s * fallback_spd > dur_s - 0.08:
            fallback_spd = max(1.0, round((dur_s - 0.10) / tgt_s, 2))
        return 80_000, fallback_spd, False, -999.0

    best_choice = None
    best_score = -1e9
    moving_candidates: list[tuple[float, float, float]] = []  # (score, st_s, spd)

    for idx_spd, spd in enumerate(pref_speeds):
        src_dur_s = tgt_s * spd
        if src_dur_s > dur_s - 0.05:
            if idx_spd == len(pref_speeds) - 1:
                spd = max(1.0, round((dur_s - 0.10) / tgt_s, 2))
                src_dur_s = tgt_s * spd
            else:
                continue
        max_start_s = max(0.0, dur_s - src_dur_s - 0.05)
        n_steps = int(max_start_s * _MOTION_FPS) + 1
        for step_i in range(n_steps + 1):
            st_s = min(max_start_s, round(step_i / _MOTION_FPS, 3))
            is_mov, mean_m, act_f, max_frz = evaluate_motion_window(mads, st_s, src_dur_s)
            score = (
                (1000.0 if is_mov else 0.0)
                + act_f * 25.0
                + min(mean_m, 14.0)
                - max_frz * 18.0
                - idx_spd * 0.4
            )
            if is_mov:
                moving_candidates.append((score, st_s, spd))
            if score > best_score:
                best_score = score
                best_choice = (int(round(st_s * 1_000_000)), spd, is_mov, round(score, 2))

    if best_choice is None:
        spd = max(1.0, round((dur_s - 0.10) / tgt_s, 2))
        is_mov, _, _, _ = evaluate_motion_window(mads, 0.05, tgt_s * spd)
        return 50_000, spd, is_mov, 0.0

    if variant_idx >= 1 and moving_candidates:
        moving_candidates.sort(key=lambda x: x[0], reverse=True)
        distinct_starts = []
        for sc, st_s, spd in moving_candidates:
            if all(abs(st_s - prev_st) >= 0.75 for _, prev_st, _ in distinct_starts):
                distinct_starts.append((sc, st_s, spd))
        if len(distinct_starts) >= 2:
            pick_sc, pick_st, pick_spd = distinct_starts[variant_idx % len(distinct_starts)]
            return int(round(pick_st * 1_000_000)), pick_spd, True, round(pick_sc, 2)

    return best_choice


TAGS = ("WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF", "DEEP_OPEN", "WOOD_BOARD", "STEEL_POST", "STEEL_BRACKET",
        "CROSS_BRACE", "WIRE_BASKET", "STORAGE_BOX", "BOOKS_STUDY", "DECOR_DISPLAY")

# 12 Nhãn hình ảnh trực quan (Visual Semantic Tags):
# - WIDE_MODULAR   : Toàn cảnh hệ kệ (ghép đôi 3+4 tầng hoặc toàn cảnh góc phòng sáng thoáng)
# - SINGLE_COMPACT : Kệ đơn 3–4 tầng gọn gàng cho góc nhỏ / cạnh rèm / cây xanh
# - OPEN_SHELF     : Góc trung/nghiêng thấy rõ thiết kế kệ mở 4 mặt thoáng đãng nhiều tầng
# - DEEP_OPEN      : Góc dọc theo chiều sâu lòng kệ 40cm & khoảng cách tầng thoáng 37cm
# - WOOD_BOARD     : Cận cảnh ván gỗ dày 2.5cm, mép gỗ, mặt gỗ sáng mịn hoặc tay cầm test độ dày gỗ
# - STEEL_POST     : Cận cảnh ống trụ thép mạ crom sáng bóng chống gỉ sét
# - STEEL_BRACKET  : Cận cảnh chốt gài hợp kim, khớp nối góc kim loại & rãnh trụ thép
# - CROSS_BRACE    : Cận cảnh thanh giằng chéo chữ X gia cố chống rung lắc sau lưng kệ
# - WIRE_BASKET    : Cận cảnh rổ lưới sắt kéo trượt dưới gầm tầng kệ
# - STORAGE_BOX    : Cận cảnh hộp lưu trữ trắng / giỏ mây đan phân loại đồ gọn gàng
# - BOOKS_STUDY    : Cận cảnh dàn sách dày, tạp chí, lịch bàn, góc học tập/làm việc
# - DECOR_DISPLAY  : Cận cảnh đồ decor (mô hình hươu, khung tranh, bình bông lau, hoa xanh, đèn bàn, cây xanh)

# Buổi quay kệ màu óc chó tối. Thêm buổi quay gỗ tối mới CHỈ cần thêm vào đây (script dựng và audit dùng chung).
DARK_WALNUT_FOLDERS = ("14-10-2026", "13-10-2026", "9-10-2026", "6-10-2026", "2-10-2026", "2-10-26", "29-9-2026")
# Nhóm chữ nói về gỗ sáng, không được ghép với các buổi quay trên.
LIGHT_WOOD_TEXT_GROUPS = ("hook_minimal", "warm_wood_steel")


CLIP_CATALOG = {
    # Kệ óc chó 3 tầng trống + kệ 5 tầng bày đồ phía sau. Bỏ 0010 (tay che, lắp dở), 0011/0012 (trùng 0013), 0015 (người đi ngang).
    "2-10-26": {
        "DJI_20261002151414_0001_D.MP4": (3.82, ["STEEL_BRACKET", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261002151430_0002_D.MP4": (5.96, ["STEEL_POST", "STEEL_BRACKET", "CROSS_BRACE"]),
        "DJI_20261002151444_0003_D.MP4": (6.69, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261002151509_0004_D.MP4": (7.34, ["WOOD_BOARD"]),
        "DJI_20261002151542_0005_D.MP4": (5.55, ["STEEL_POST"]),
        "DJI_20261002151555_0006_D.MP4": (6.29, ["OPEN_SHELF", "CROSS_BRACE", "BOOKS_STUDY"]),
        "DJI_20261002151744_0007_D.MP4": (6.08, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261002151801_0008_D.MP4": (4.95, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20261002151815_0009_D.MP4": (3.9, ["OPEN_SHELF", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261002151950_0013_D.MP4": (5.66, ["CROSS_BRACE", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261002152443_0014_D.MP4": (13.31, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
    },
    "17-11-2026": {
        "DJI_20261117094309_0127_D.MP4": (6.21, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261117094321_0128_D.MP4": (4.89, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261117094429_0129_D.MP4": (6.09, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261117094443_0130_D.MP4": (5.26, ["OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20261117094456_0131_D.MP4": (4.24, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261117094509_0132_D.MP4": (2.94, ["BOOKS_STUDY", "WIRE_BASKET"]),
        "DJI_20261117094527_0133_D.MP4": (6.49, ["WIDE_MODULAR"]),
        "DJI_20261117094603_0136_D.MP4": (5.31, ["WOOD_BOARD", "BOOKS_STUDY"]),
        "DJI_20261117094619_0137_D.MP4": (4.50, ["WOOD_BOARD", "DEEP_OPEN", "DECOR_DISPLAY"]),
        "DJI_20261117094939_0138_D.MP4": (6.49, ["STEEL_BRACKET", "WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20261117094952_0139_D.MP4": (6.09, ["DEEP_OPEN", "WIRE_BASKET", "OPEN_SHELF"]),
        "DJI_20261117095005_0140_D.MP4": (5.11, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261117095020_0141_D.MP4": (5.74, ["CROSS_BRACE", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20261117095029_0142_D.MP4": (3.49, ["STORAGE_BOX", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261117095052_0143_D.MP4": (4.57, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261117095103_0144_D.MP4": (5.19, ["STEEL_POST"]),
        "DJI_20261117095127_0145_D.MP4": (6.77, ["CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20261117095208_0146_D.MP4": (4.35, ["OPEN_SHELF", "WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20261117095222_0147_D.MP4": (4.82, ["WIDE_MODULAR"]),
        "DJI_20261117095238_0148_D.MP4": (3.12, ["WIDE_MODULAR"]),
        "DJI_20261117095257_0149_D.MP4": (3.82, ["WIDE_MODULAR"]),
        "DJI_20261117095310_0150_D.MP4": (6.31, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261117095404_0151_D.MP4": (5.76, ["WIDE_MODULAR"]),
        "DJI_20261117095415_0152_D.MP4": (3.39, ["WIDE_MODULAR"]),
        "DJI_20261117095508_0153_D.MP4": (5.72, ["WIDE_MODULAR"]),
        "DJI_20261117095524_0154_D.MP4": (4.32, ["WOOD_BOARD", "DEEP_OPEN", "WIRE_BASKET"]),
        "DJI_20261117095534_0155_D.MP4": (4.32, ["OPEN_SHELF", "DEEP_OPEN"]),
        "DJI_20261117095829_0156_D.MP4": (5.99, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261117095846_0157_D.MP4": (3.77, ["OPEN_SHELF", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261117095859_0158_D.MP4": (3.77, ["WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261117095912_0159_D.MP4": (11.51, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20261117095945_0160_D.MP4": (7.44, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261117100003_0161_D.MP4": (6.49, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261117100014_0162_D.MP4": (6.14, ["DECOR_DISPLAY"]),
        "DJI_20261117100027_0163_D.MP4": (5.14, ["WOOD_BOARD", "DEEP_OPEN", "DECOR_DISPLAY"]),
        "DJI_20261117100039_0164_D.MP4": (4.42, ["WOOD_BOARD", "BOOKS_STUDY"]),
        "DJI_20261117100049_0165_D.MP4": (5.34, ["BOOKS_STUDY", "STEEL_BRACKET"]),
        "DJI_20261117100102_0166_D.MP4": (2.84, ["BOOKS_STUDY", "WIRE_BASKET", "OPEN_SHELF"]),
        "DJI_20261117100108_0167_D.MP4": (5.57, ["STEEL_BRACKET", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20261117100122_0168_D.MP4": (4.62, ["OPEN_SHELF", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261117100137_0169_D.MP4": (4.15, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261117100146_0170_D.MP4": (7.16, ["WIDE_MODULAR"]),
        "DJI_20261117100523_0171_D.MP4": (4.19, ["WIDE_MODULAR", "CROSS_BRACE", "OPEN_SHELF"]),
        "DJI_20261117100534_0172_D.MP4": (3.89, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261117100543_0173_D.MP4": (4.50, ["DEEP_OPEN", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261117100555_0174_D.MP4": (5.77, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261117100606_0175_D.MP4": (5.53, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261117100616_0176_D.MP4": (4.19, ["STEEL_POST", "CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20261117100636_0177_D.MP4": (4.00, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261117100650_0178_D.MP4": (4.84, ["WIDE_MODULAR", "CROSS_BRACE"]),
        "DJI_20261117100705_0179_D.MP4": (4.95, ["OPEN_SHELF", "DEEP_OPEN", "WIDE_MODULAR"]),
        "DJI_20261117100934_0181_D.MP4": (4.20, ["DECOR_DISPLAY"]),
        "DJI_20261117100944_0182_D.MP4": (7.02, ["DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261117104531_0183_D.MP4": (5.32, ["DECOR_DISPLAY", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261117104542_0184_D.MP4": (4.00, ["BOOKS_STUDY", "WIRE_BASKET", "OPEN_SHELF"]),
        "DJI_20261117104551_0185_D.MP4": (6.41, ["STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20261117104601_0186_D.MP4": (3.82, ["STEEL_BRACKET", "DECOR_DISPLAY"]),
        "DJI_20261117104608_0187_D.MP4": (3.82, ["DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261117105310_0189_D.MP4": (3.45, ["DECOR_DISPLAY"]),
        "DJI_20261117105318_0190_D.MP4": (3.44, ["BOOKS_STUDY", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261117105324_0191_D.MP4": (3.54, ["DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261117105337_0193_D.MP4": (3.95, ["WIRE_BASKET", "STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20261117105419_0196_D.MP4": (3.99, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261117105427_0197_D.MP4": (5.37, ["STORAGE_BOX", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261117105435_0198_D.MP4": (3.97, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20261117105448_0199_D.MP4": (3.31, ["WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261117105453_0200_D.MP4": (3.89, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261117105509_0201_D.MP4": (4.50, ["WIDE_MODULAR"]),
        "DJI_20261117105517_0202_D.MP4": (3.09, ["WIDE_MODULAR"]),
        "DJI_20261117105523_0203_D.MP4": (4.04, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261117105534_0204_D.MP4": (4.37, ["WIDE_MODULAR", "STORAGE_BOX"]),
    },
    "6-11-2026": {
        "DJI_20261106091425_0079_D.MP4": (3.82, ["SINGLE_COMPACT", "OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20261106091730_0080_D.MP4": (6.32, ["SINGLE_COMPACT", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261106092401_0081_D.MP4": (3.84, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20261106092830_0082_D.MP4": (3.74, ["WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261106092844_0083_D.MP4": (4.14, ["WIDE_MODULAR"]),
        "DJI_20261106092901_0084_D.MP4": (3.34, ["WIDE_MODULAR"]),
        "DJI_20261106092918_0085_D.MP4": (3.79, ["OPEN_SHELF", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261106092938_0086_D.MP4": (3.69, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261106092949_0087_D.MP4": (4.15, ["WIDE_MODULAR"]),
        "DJI_20261106092956_0088_D.MP4": (7.37, ["WIDE_MODULAR"]),
        "DJI_20261106093012_0089_D.MP4": (3.84, ["SINGLE_COMPACT", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261106093022_0090_D.MP4": (4.48, ["WIDE_MODULAR"]),
        "DJI_20261106093154_0091_D.MP4": (3.87, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261106093215_0092_D.MP4": (3.92, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261106093234_0093_D.MP4": (5.62, ["WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261106093443_0094_D.MP4": (5.29, ["WOOD_BOARD", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261106093457_0095_D.MP4": (4.07, ["BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261106093507_0096_D.MP4": (5.42, ["STEEL_BRACKET", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261106093516_0097_D.MP4": (5.19, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261106093526_0098_D.MP4": (5.31, ["WOOD_BOARD", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261106093536_0099_D.MP4": (4.37, ["CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20261106093547_0100_D.MP4": (4.54, ["WOOD_BOARD"]),
        "DJI_20261106093558_0101_D.MP4": (5.22, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261106093611_0102_D.MP4": (4.05, ["STEEL_POST"]),
        "DJI_20261106093627_0103_D.MP4": (3.35, ["WOOD_BOARD", "DECOR_DISPLAY", "WIRE_BASKET"]),
        "DJI_20261106093638_0104_D.MP4": (5.36, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261106093716_0105_D.MP4": (4.85, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261106093745_0106_D.MP4": (4.50, ["DECOR_DISPLAY", "WIRE_BASKET", "WOOD_BOARD"]),
        "DJI_20261106103105_0113_D.MP4": (4.82, ["WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261106103203_0114_D.MP4": (4.50, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261106103214_0115_D.MP4": (4.19, ["OPEN_SHELF", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261106103223_0116_D.MP4": (4.44, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261106103233_0117_D.MP4": (4.64, ["STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20261106103244_0118_D.MP4": (5.46, ["BOOKS_STUDY", "STEEL_BRACKET"]),
        "DJI_20261106103254_0119_D.MP4": (5.96, ["WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20261106103311_0120_D.MP4": (4.49, ["BOOKS_STUDY", "WIRE_BASKET", "STORAGE_BOX"]),
        "DJI_20261106103322_0121_D.MP4": (3.34, ["STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261106103334_0122_D.MP4": (6.19, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261106103355_0123_D.MP4": (5.34, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261106103409_0124_D.MP4": (5.99, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261106103422_0125_D.MP4": (6.14, ["DECOR_DISPLAY"]),
        "DJI_20261106103528_0126_D.MP4": (5.34, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
    },
    "3-11-2026": {
        "DJI_20261103090427_0001_D.MP4": (6.24, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261103090436_0002_D.MP4": (7.19, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261103090450_0003_D.MP4": (6.34, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261103090635_0005_D.MP4": (4.55, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261103090652_0006_D.MP4": (3.42, ["WIDE_MODULAR"]),
        "DJI_20261103090813_0007_D.MP4": (6.72, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261103090830_0008_D.MP4": (5.23, ["STEEL_BRACKET", "STEEL_POST", "STORAGE_BOX"]),
        "DJI_20261103090841_0009_D.MP4": (3.34, ["WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261103090851_0010_D.MP4": (7.81, ["OPEN_SHELF", "CROSS_BRACE", "BOOKS_STUDY"]),
        "DJI_20261103090904_0011_D.MP4": (5.51, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261103090917_0012_D.MP4": (4.90, ["STORAGE_BOX"]),
        "DJI_20261103090928_0013_D.MP4": (4.82, ["WOOD_BOARD", "STEEL_BRACKET", "DEEP_OPEN"]),
        "DJI_20261103090943_0014_D.MP4": (7.97, ["DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261103090954_0015_D.MP4": (4.20, ["DECOR_DISPLAY"]),
        "DJI_20261103091003_0016_D.MP4": (5.00, ["STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20261103091015_0017_D.MP4": (6.34, ["DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261103091132_0018_D.MP4": (2.92, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261103093418_0019_D.MP4": (9.31, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261103093441_0020_D.MP4": (4.57, ["OPEN_SHELF", "DEEP_OPEN", "CROSS_BRACE"]),
        "DJI_20261103093450_0021_D.MP4": (3.60, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261103093512_0022_D.MP4": (4.49, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261103093523_0023_D.MP4": (2.89, ["WOOD_BOARD"]),
        "DJI_20261103093536_0024_D.MP4": (5.37, ["WOOD_BOARD"]),
        "DJI_20261103093555_0026_D.MP4": (3.10, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261103093612_0027_D.MP4": (6.81, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261103093632_0028_D.MP4": (3.24, ["SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261103093640_0029_D.MP4": (8.32, ["STORAGE_BOX", "BOOKS_STUDY", "OPEN_SHELF"]),
        "DJI_20261103093652_0030_D.MP4": (8.51, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261103093710_0031_D.MP4": (6.04, ["BOOKS_STUDY"]),
        "DJI_20261103093724_0032_D.MP4": (8.89, ["BOOKS_STUDY"]),
        "DJI_20261103093857_0033_D.MP4": (9.76, ["DECOR_DISPLAY", "WIDE_MODULAR"]),
        "DJI_20261103094154_0034_D.MP4": (8.54, ["STORAGE_BOX", "WIDE_MODULAR"]),
        "DJI_20261103094215_0035_D.MP4": (5.19, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261103094225_0036_D.MP4": (8.09, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261103094240_0037_D.MP4": (3.49, ["STEEL_POST", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261103094248_0038_D.MP4": (3.70, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261103094258_0039_D.MP4": (4.87, ["DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261103094309_0040_D.MP4": (3.52, ["STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261103094317_0041_D.MP4": (2.92, ["STORAGE_BOX", "DEEP_OPEN", "CROSS_BRACE"]),
        "DJI_20261103094326_0042_D.MP4": (5.97, ["STEEL_POST"]),
        "DJI_20261103094343_0043_D.MP4": (3.37, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261103094937_0044_D.MP4": (4.42, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261103095413_0049_D.MP4": (7.46, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261103095846_0050_D.MP4": (6.81, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261103100003_0051_D.MP4": (5.17, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261103100035_0052_D.MP4": (5.53, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261103100055_0053_D.MP4": (3.90, ["SINGLE_COMPACT", "WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261103100104_0054_D.MP4": (4.30, ["OPEN_SHELF", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261103100114_0055_D.MP4": (3.02, ["OPEN_SHELF", "CROSS_BRACE", "WIRE_BASKET"]),
        "DJI_20261103100123_0056_D.MP4": (3.24, ["SINGLE_COMPACT", "OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20261103100131_0057_D.MP4": (3.67, ["BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20261103100138_0058_D.MP4": (2.95, ["CROSS_BRACE", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261103100145_0059_D.MP4": (2.99, ["WIRE_BASKET", "STORAGE_BOX"]),
        "DJI_20261103100201_0060_D.MP4": (4.65, ["STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261103100212_0061_D.MP4": (4.22, ["WOOD_BOARD", "WIRE_BASKET"]),
        "DJI_20261103100356_0064_D.MP4": (7.62, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261103100427_0065_D.MP4": (2.92, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261103100451_0066_D.MP4": (4.40, ["OPEN_SHELF", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261103102605_0074_D.MP4": (4.27, ["WIDE_MODULAR", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261103102635_0076_D.MP4": (3.52, ["OPEN_SHELF", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20261103102647_0078_D.MP4": (4.24, ["BOOKS_STUDY", "WOOD_BOARD", "OPEN_SHELF"]),
    },
    "26-10-2026": {
        "DJI_20261026142601_0001_D.MP4": (5.21, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261026142710_0002_D.MP4": (6.01, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261026144227_0003_D.MP4": (8.69, ["OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20261026144240_0004_D.MP4": (5.31, ["SINGLE_COMPACT", "WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261026144311_0005_D.MP4": (3.89, ["SINGLE_COMPACT", "WIDE_MODULAR"]),
        "DJI_20261026144318_0006_D.MP4": (4.67, ["WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261026144335_0007_D.MP4": (3.85, ["BOOKS_STUDY"]),
        "DJI_20261026144344_0008_D.MP4": (3.57, ["DECOR_DISPLAY", "CROSS_BRACE", "WOOD_BOARD"]),
        "DJI_20261026144352_0009_D.MP4": (3.37, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261026144359_0010_D.MP4": (3.64, ["DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261026144410_0011_D.MP4": (2.86, ["BOOKS_STUDY", "OPEN_SHELF"]),
        "DJI_20261026144436_0013_D.MP4": (4.40, ["STEEL_POST"]),
        "DJI_20261026144454_0014_D.MP4": (4.00, ["SINGLE_COMPACT", "WIDE_MODULAR"]),
        "DJI_20261026145006_0015_D.MP4": (4.35, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261026145024_0016_D.MP4": (5.49, ["OPEN_SHELF", "DEEP_OPEN", "CROSS_BRACE"]),
        "DJI_20261026145857_0017_D.MP4": (4.14, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261026145913_0018_D.MP4": (6.64, ["WOOD_BOARD"]),
        "DJI_20261026145929_0019_D.MP4": (3.24, ["WOOD_BOARD"]),
        "DJI_20261026150150_0020_D.MP4": (3.30, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261026150208_0021_D.MP4": (3.99, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261026150836_0027_D.MP4": (5.76, ["WIDE_MODULAR", "CROSS_BRACE"]),
        "DJI_20261026150926_0028_D.MP4": (7.44, ["OPEN_SHELF", "CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20261026151005_0029_D.MP4": (4.10, ["WIRE_BASKET"]),
        "DJI_20261026151031_0030_D.MP4": (3.22, ["WIRE_BASKET"]),
        "DJI_20261026151047_0031_D.MP4": (4.24, ["WIRE_BASKET", "STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261026151059_0032_D.MP4": (4.60, ["OPEN_SHELF", "WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20261026151108_0033_D.MP4": (4.70, ["OPEN_SHELF", "CROSS_BRACE", "WIRE_BASKET"]),
        "DJI_20261026151124_0034_D.MP4": (2.95, ["WIDE_MODULAR"]),
        "DJI_20261026151130_0035_D.MP4": (5.42, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261026151143_0036_D.MP4": (3.55, ["WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261026151152_0037_D.MP4": (4.20, ["STORAGE_BOX", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20261026151203_0038_D.MP4": (4.12, ["STORAGE_BOX", "DEEP_OPEN", "STEEL_BRACKET"]),
        "DJI_20261026151650_0039_D.MP4": (4.72, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261026151702_0040_D.MP4": (5.26, ["BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261026151720_0041_D.MP4": (5.69, ["BOOKS_STUDY", "WIRE_BASKET", "DECOR_DISPLAY"]),
        "DJI_20261026151734_0042_D.MP4": (4.09, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261026151806_0043_D.MP4": (4.35, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261026151815_0044_D.MP4": (3.75, ["WIRE_BASKET", "DECOR_DISPLAY"]),
        "DJI_20261026151824_0045_D.MP4": (4.55, ["WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20261026151839_0046_D.MP4": (3.50, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261026151846_0047_D.MP4": (3.60, ["DEEP_OPEN", "STEEL_POST", "OPEN_SHELF"]),
        "DJI_20261026151854_0048_D.MP4": (5.26, ["STORAGE_BOX", "DEEP_OPEN", "STEEL_POST"]),
        "DJI_20261026152110_0049_D.MP4": (4.02, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261026152120_0050_D.MP4": (5.18, ["STEEL_BRACKET", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261026152131_0051_D.MP4": (5.34, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261026152140_0052_D.MP4": (3.85, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261026152148_0053_D.MP4": (5.56, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261026152157_0054_D.MP4": (5.62, ["WIRE_BASKET", "CROSS_BRACE"]),
        "DJI_20261026152210_0055_D.MP4": (3.49, ["DECOR_DISPLAY"]),
        "DJI_20261026152218_0056_D.MP4": (3.67, ["STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261026152229_0057_D.MP4": (4.34, ["DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261026152242_0058_D.MP4": (7.57, ["WIDE_MODULAR"]),
        "DJI_20261026152254_0059_D.MP4": (3.72, ["WIDE_MODULAR"]),
        "DJI_20261026152311_0061_D.MP4": (5.07, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261026154045_0062_D.MP4": (4.50, ["BOOKS_STUDY", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261026154055_0063_D.MP4": (5.29, ["DEEP_OPEN", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261026154108_0064_D.MP4": (5.34, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261026154119_0065_D.MP4": (4.75, ["WIRE_BASKET", "DECOR_DISPLAY"]),
        "DJI_20261026154128_0066_D.MP4": (4.62, ["DECOR_DISPLAY", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261026154135_0067_D.MP4": (4.52, ["STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261026154159_0069_D.MP4": (6.44, ["WIDE_MODULAR"]),
        "DJI_20261026154208_0070_D.MP4": (5.71, ["WIDE_MODULAR"]),
        "DJI_20261026154415_0071_D.MP4": (5.34, ["WIDE_MODULAR", "CROSS_BRACE"]),
        "DJI_20261026154423_0072_D.MP4": (5.11, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261026154435_0073_D.MP4": (3.97, ["DEEP_OPEN", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261026154445_0074_D.MP4": (6.01, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261026154459_0075_D.MP4": (3.39, ["OPEN_SHELF", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20261026154505_0076_D.MP4": (4.70, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261026154524_0079_D.MP4": (3.74, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261026154535_0080_D.MP4": (3.54, ["STEEL_BRACKET", "WOOD_BOARD", "DEEP_OPEN"]),
    },
    "17-10-2026": {
        "DJI_20261017090250_0001_D.MP4": (6.51, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261017091357_0003_D.MP4": (6.38, ["OPEN_SHELF", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261017092458_0004_D.MP4": (6.04, ["SINGLE_COMPACT", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20261017092546_0005_D.MP4": (4.76, ["SINGLE_COMPACT", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261017094139_0006_D.MP4": (5.99, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261017094150_0007_D.MP4": (3.50, ["WIDE_MODULAR"]),
        "DJI_20261017094159_0008_D.MP4": (3.58, ["BOOKS_STUDY", "STEEL_BRACKET"]),
        "DJI_20261017094207_0009_D.MP4": (4.10, ["CROSS_BRACE", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261017094215_0010_D.MP4": (3.90, ["STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261017094225_0011_D.MP4": (6.14, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261017094236_0012_D.MP4": (5.16, ["CROSS_BRACE", "BOOKS_STUDY", "DEEP_OPEN"]),
        "DJI_20261017094249_0013_D.MP4": (7.13, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261017094301_0014_D.MP4": (5.97, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261017094313_0015_D.MP4": (3.07, ["WOOD_BOARD"]),
        "DJI_20261017094323_0016_D.MP4": (4.78, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261017095215_0019_D.MP4": (2.94, ["BOOKS_STUDY", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20261017095259_0022_D.MP4": (4.25, ["WOOD_BOARD", "DEEP_OPEN", "DECOR_DISPLAY"]),
        "DJI_20261017095337_0023_D.MP4": (3.35, ["BOOKS_STUDY", "STEEL_BRACKET"]),
        "DJI_20261017095351_0024_D.MP4": (6.71, ["OPEN_SHELF", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261017141844_0027_D.MP4": (5.74, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261017142802_0028_D.MP4": (6.59, ["WIDE_MODULAR"]),
        "DJI_20261017143640_0029_D.MP4": (6.93, ["SINGLE_COMPACT", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261017143651_0030_D.MP4": (4.91, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261017144632_0036_D.MP4": (4.67, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261017144641_0037_D.MP4": (3.60, ["OPEN_SHELF", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261017144649_0038_D.MP4": (3.59, ["STEEL_BRACKET", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261017144657_0039_D.MP4": (3.19, ["CROSS_BRACE", "BOOKS_STUDY", "DEEP_OPEN"]),
        "DJI_20261017144706_0040_D.MP4": (3.32, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261017144846_0041_D.MP4": (4.48, ["WIDE_MODULAR", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261017144913_0042_D.MP4": (6.11, ["STEEL_POST"]),
        "DJI_20261017150016_0047_D.MP4": (4.74, ["DECOR_DISPLAY", "BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20261017150149_0049_D.MP4": (2.87, ["DECOR_DISPLAY", "STEEL_BRACKET"]),
        "DJI_20261017150156_0050_D.MP4": (6.21, ["DECOR_DISPLAY", "OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20261017150218_0051_D.MP4": (3.94, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261017150229_0052_D.MP4": (6.09, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261017150514_0054_D.MP4": (4.27, ["SINGLE_COMPACT", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261017150525_0055_D.MP4": (4.72, ["WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261017151329_0058_D.MP4": (4.16, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261017151346_0059_D.MP4": (7.45, ["SINGLE_COMPACT", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261017151358_0060_D.MP4": (6.11, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261017151411_0061_D.MP4": (4.62, ["SINGLE_COMPACT", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261017151421_0062_D.MP4": (5.29, ["OPEN_SHELF", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261017151626_0063_D.MP4": (4.90, ["WIDE_MODULAR"]),
        "DJI_20261017151642_0064_D.MP4": (4.82, ["WIDE_MODULAR"]),
        "DJI_20261017151657_0065_D.MP4": (5.61, ["WIDE_MODULAR"]),
        "DJI_20261017151725_0066_D.MP4": (4.45, ["WIDE_MODULAR"]),
        "DJI_20261017151740_0067_D.MP4": (4.89, ["WIDE_MODULAR"]),
        "DJI_20261017151757_0068_D.MP4": (5.72, ["WIDE_MODULAR"]),
        "DJI_20261017152022_0069_D.MP4": (3.72, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261017152030_0070_D.MP4": (2.92, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261017152037_0071_D.MP4": (3.62, ["WIDE_MODULAR", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261017152045_0072_D.MP4": (2.94, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261017152051_0073_D.MP4": (3.62, ["WIDE_MODULAR"]),
        "DJI_20261017152101_0074_D.MP4": (4.76, ["BOOKS_STUDY", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261017152111_0075_D.MP4": (3.89, ["BOOKS_STUDY", "STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261017152118_0076_D.MP4": (3.77, ["CROSS_BRACE", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261017152130_0077_D.MP4": (4.85, ["BOOKS_STUDY", "WOOD_BOARD", "WIRE_BASKET"]),
        "DJI_20261017152138_0078_D.MP4": (3.27, ["STORAGE_BOX", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261017152150_0079_D.MP4": (3.32, ["STORAGE_BOX", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261017152200_0080_D.MP4": (5.53, ["DECOR_DISPLAY", "BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20261017152213_0081_D.MP4": (7.76, ["OPEN_SHELF", "CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20261017152941_0082_D.MP4": (6.02, ["WIDE_MODULAR"]),
        "DJI_20261017153002_0083_D.MP4": (5.89, ["WIDE_MODULAR"]),
        "DJI_20261017153020_0084_D.MP4": (5.44, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261017153043_0085_D.MP4": (5.74, ["WIDE_MODULAR"]),
        "DJI_20261017153101_0086_D.MP4": (5.16, ["WIDE_MODULAR"]),
        "DJI_20261017153305_0087_D.MP4": (3.75, ["SINGLE_COMPACT", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261017153315_0088_D.MP4": (5.71, ["OPEN_SHELF", "DEEP_OPEN", "DECOR_DISPLAY"]),
        "DJI_20261017153329_0089_D.MP4": (3.46, ["OPEN_SHELF", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261017153340_0090_D.MP4": (4.72, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261017153350_0091_D.MP4": (3.67, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261017153359_0092_D.MP4": (3.82, ["WOOD_BOARD", "BOOKS_STUDY", "DEEP_OPEN"]),
        "DJI_20261017153407_0093_D.MP4": (3.45, ["WOOD_BOARD", "CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20261017153424_0095_D.MP4": (3.30, ["STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261017153431_0096_D.MP4": (3.42, ["DEEP_OPEN", "WOOD_BOARD", "STEEL_POST"]),
        "DJI_20261017153439_0097_D.MP4": (6.06, ["DECOR_DISPLAY", "BOOKS_STUDY", "CROSS_BRACE"]),
        "DJI_20261017153450_0098_D.MP4": (3.39, ["STEEL_BRACKET", "STEEL_POST", "STORAGE_BOX"]),
        "DJI_20261017153458_0099_D.MP4": (3.14, ["STEEL_BRACKET", "STEEL_POST", "STORAGE_BOX"]),
        "DJI_20261017153521_0101_D.MP4": (8.21, ["DECOR_DISPLAY", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261017153548_0102_D.MP4": (6.86, ["WIDE_MODULAR"]),
        "DJI_20261017153608_0103_D.MP4": (7.74, ["WIDE_MODULAR"]),
        "DJI_20261017153626_0104_D.MP4": (5.91, ["WIDE_MODULAR"]),
        "DJI_20261017153642_0105_D.MP4": (5.49, ["WIDE_MODULAR"]),
        "DJI_20261017153705_0106_D.MP4": (4.90, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261017153723_0107_D.MP4": (3.47, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
    },
    "14-10-2026": {
        "DJI_20261014144638_0110_D.MP4": (5.40, ["SINGLE_COMPACT", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261014144700_0112_D.MP4": (4.78, ["STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261014144716_0113_D.MP4": (5.91, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261014144741_0114_D.MP4": (3.41, ["WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20261014144747_0115_D.MP4": (4.57, ["WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20261014144758_0116_D.MP4": (6.95, ["STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261014144827_0117_D.MP4": (4.72, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261014144843_0118_D.MP4": (4.89, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261014144914_0119_D.MP4": (4.05, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261014144926_0120_D.MP4": (4.48, ["SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261014144940_0121_D.MP4": (3.86, ["SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261014144954_0122_D.MP4": (3.65, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014145420_0123_D.MP4": (7.81, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261014145436_0124_D.MP4": (10.07, ["DEEP_OPEN", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261014145451_0125_D.MP4": (5.38, ["OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261014145507_0126_D.MP4": (6.42, ["STEEL_BRACKET", "DEEP_OPEN"]),
        "DJI_20261014145518_0127_D.MP4": (6.63, ["STORAGE_BOX", "STEEL_BRACKET", "DEEP_OPEN"]),
        "DJI_20261014145532_0128_D.MP4": (5.91, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261014145555_0129_D.MP4": (5.40, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261014145614_0130_D.MP4": (5.38, ["DEEP_OPEN", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261014145626_0131_D.MP4": (5.46, ["OPEN_SHELF", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261014145639_0132_D.MP4": (4.31, ["DEEP_OPEN", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261014145653_0133_D.MP4": (6.36, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014145706_0134_D.MP4": (3.90, ["WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261014145718_0135_D.MP4": (4.82, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014145949_0136_D.MP4": (4.52, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261014150025_0137_D.MP4": (3.42, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261014150040_0138_D.MP4": (4.72, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261014150058_0139_D.MP4": (3.71, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261014150114_0140_D.MP4": (4.39, ["WOOD_BOARD", "STEEL_BRACKET", "DECOR_DISPLAY"]),
        "DJI_20261014150339_0141_D.MP4": (5.41, ["DECOR_DISPLAY", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261014150404_0143_D.MP4": (4.50, ["STEEL_POST", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261014150414_0144_D.MP4": (4.97, ["WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261014150424_0145_D.MP4": (5.66, ["WOOD_BOARD", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261014150439_0146_D.MP4": (4.65, ["STORAGE_BOX", "WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20261014150516_0147_D.MP4": (4.74, ["STEEL_POST", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261014150532_0148_D.MP4": (5.19, ["DECOR_DISPLAY", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261014150542_0149_D.MP4": (5.67, ["DECOR_DISPLAY", "OPEN_SHELF", "SINGLE_COMPACT"]),
        "DJI_20261014150553_0150_D.MP4": (3.56, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014150605_0151_D.MP4": (4.59, ["OPEN_SHELF", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261014150613_0152_D.MP4": (6.51, ["WOOD_BOARD", "STEEL_BRACKET", "DECOR_DISPLAY"]),
        "DJI_20261014150626_0153_D.MP4": (5.62, ["OPEN_SHELF", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261014150645_0154_D.MP4": (7.06, ["DEEP_OPEN", "STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20261014150723_0155_D.MP4": (4.48, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014150759_0156_D.MP4": (3.31, ["WIDE_MODULAR", "SINGLE_COMPACT"]),
        "DJI_20261014150814_0157_D.MP4": (5.23, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261014150837_0158_D.MP4": (5.61, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014150900_0159_D.MP4": (4.05, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014150918_0160_D.MP4": (3.99, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014154439_0165_D.MP4": (4.25, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014154456_0166_D.MP4": (4.44, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20261014154620_0167_D.MP4": (3.29, ["STORAGE_BOX", "BOOKS_STUDY", "OPEN_SHELF"]),
        "DJI_20261014154632_0168_D.MP4": (3.54, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261014154641_0169_D.MP4": (3.40, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261014154701_0171_D.MP4": (3.37, ["BOOKS_STUDY", "STORAGE_BOX", "STEEL_BRACKET"]),
        "DJI_20261014154709_0172_D.MP4": (2.94, ["BOOKS_STUDY", "STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261014154716_0173_D.MP4": (4.22, ["STORAGE_BOX", "STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261014154723_0174_D.MP4": (6.96, ["BOOKS_STUDY", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261014154817_0175_D.MP4": (4.12, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261014154839_0177_D.MP4": (3.18, ["WIDE_MODULAR", "CROSS_BRACE", "OPEN_SHELF"]),
        "DJI_20261014154959_0184_D.MP4": (3.39, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014155244_0189_D.MP4": (3.70, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261014155257_0190_D.MP4": (3.88, ["OPEN_SHELF", "DEEP_OPEN", "CROSS_BRACE"]),
        "DJI_20261014155309_0191_D.MP4": (5.93, ["WOOD_BOARD", "STEEL_BRACKET", "CROSS_BRACE"]),
        "DJI_20261014155319_0192_D.MP4": (3.82, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261014155345_0194_D.MP4": (6.53, ["DEEP_OPEN", "WOOD_BOARD", "STEEL_POST"]),
        "DJI_20261014150349_0142_D.MP4": (4.87, ["DECOR_DISPLAY", "WOOD_BOARD", "DEEP_OPEN"]),
    },
    "13-10-2026": {
        "DJI_20261013144355_0057_D.MP4": (3.39, ["SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261013144401_0058_D.MP4": (4.42, ["SINGLE_COMPACT", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20261013144409_0059_D.MP4": (4.42, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261013144419_0060_D.MP4": (4.54, ["OPEN_SHELF", "DEEP_OPEN"]),
        "DJI_20261013144427_0061_D.MP4": (5.32, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261013144459_0062_D.MP4": (8.11, ["WOOD_BOARD"]),
        "DJI_20261013144520_0063_D.MP4": (4.67, ["WOOD_BOARD"]),
        "DJI_20261013144535_0064_D.MP4": (7.13, ["WOOD_BOARD"]),
        "DJI_20261013150412_0066_D.MP4": (4.93, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261013150518_0067_D.MP4": (10.11, ["WOOD_BOARD"]),
        "DJI_20261013151321_0068_D.MP4": (6.46, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261013151411_0071_D.MP4": (4.74, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261013151821_0072_D.MP4": (5.03, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261013151831_0073_D.MP4": (3.71, ["STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20261013152529_0074_D.MP4": (4.25, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261013152634_0076_D.MP4": (5.89, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261013152650_0077_D.MP4": (6.63, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261013154027_0080_D.MP4": (4.50, ["BOOKS_STUDY", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261013154036_0081_D.MP4": (4.34, ["BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261013154046_0082_D.MP4": (4.50, ["DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261013154054_0083_D.MP4": (3.82, ["BOOKS_STUDY", "OPEN_SHELF"]),
        "DJI_20261013154101_0084_D.MP4": (4.48, ["BOOKS_STUDY"]),
        "DJI_20261013154110_0085_D.MP4": (2.88, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261013154116_0086_D.MP4": (5.16, ["BOOKS_STUDY", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261013154136_0087_D.MP4": (5.94, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261013160122_0088_D.MP4": (4.62, ["DECOR_DISPLAY", "WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20261013160141_0090_D.MP4": (3.87, ["DECOR_DISPLAY", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261013160149_0091_D.MP4": (3.90, ["DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20261013160156_0092_D.MP4": (6.95, ["BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20261013160316_0095_D.MP4": (7.34, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261013163509_0098_D.MP4": (4.54, ["WIDE_MODULAR", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261013163517_0099_D.MP4": (5.99, ["DEEP_OPEN", "STORAGE_BOX", "STEEL_POST"]),
        "DJI_20261013163527_0100_D.MP4": (5.38, ["STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261013163536_0101_D.MP4": (3.56, ["WOOD_BOARD", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261013163552_0103_D.MP4": (3.47, ["STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261013163609_0104_D.MP4": (5.97, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261013160129_0089_D.MP4": (6.74, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261013163544_0102_D.MP4": (4.57, ["STORAGE_BOX", "DECOR_DISPLAY", "DEEP_OPEN"]),
    },
    "12-10-2026": {
        "DJI_20261012105037_0003_D.MP4": (3.37, ["WIDE_MODULAR", "SINGLE_COMPACT", "CROSS_BRACE"]),
        "DJI_20261012105108_0004_D.MP4": (4.65, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261012105121_0005_D.MP4": (6.29, ["WIDE_MODULAR", "DECOR_DISPLAY", "CROSS_BRACE"]),
        "DJI_20261012105152_0006_D.MP4": (7.08, ["WIDE_MODULAR", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261012105210_0007_D.MP4": (5.23, ["STEEL_POST", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261012105219_0008_D.MP4": (5.51, ["WOOD_BOARD", "STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261012105229_0009_D.MP4": (4.67, ["STEEL_BRACKET", "CROSS_BRACE", "STORAGE_BOX"]),
        "DJI_20261012105240_0010_D.MP4": (3.52, ["STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261012105250_0011_D.MP4": (6.49, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261012160711_0012_D.MP4": (3.65, ["DECOR_DISPLAY", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261012160719_0013_D.MP4": (3.67, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261012160729_0014_D.MP4": (3.49, ["STEEL_BRACKET", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261012160734_0015_D.MP4": (5.66, ["STEEL_POST"]),
        "DJI_20261012160743_0016_D.MP4": (4.95, ["DECOR_DISPLAY", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261012160752_0017_D.MP4": (3.82, ["SINGLE_COMPACT", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261012160810_0018_D.MP4": (4.48, ["OPEN_SHELF", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261012160935_0019_D.MP4": (4.10, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261012160951_0020_D.MP4": (5.66, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261012161005_0021_D.MP4": (8.70, ["WIDE_MODULAR", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261012161042_0023_D.MP4": (6.42, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261012162331_0024_D.MP4": (6.38, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261012162344_0025_D.MP4": (6.38, ["BOOKS_STUDY", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261012162354_0026_D.MP4": (4.07, ["STEEL_BRACKET", "BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20261012162402_0027_D.MP4": (3.22, ["STEEL_POST", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261012162409_0028_D.MP4": (3.54, ["BOOKS_STUDY", "DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261012162417_0029_D.MP4": (8.06, ["BOOKS_STUDY", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261012162430_0030_D.MP4": (3.61, ["BOOKS_STUDY", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261012162436_0031_D.MP4": (4.07, ["BOOKS_STUDY", "STORAGE_BOX", "STEEL_POST"]),
        "DJI_20261012162521_0033_D.MP4": (3.84, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261012162533_0034_D.MP4": (5.76, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261012162626_0037_D.MP4": (5.03, ["WIDE_MODULAR", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261012162645_0038_D.MP4": (6.53, ["WIDE_MODULAR", "BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261012162700_0039_D.MP4": (9.00, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
    },
    "9-10-2026": {
        "DJI_20261009101510_0001_D.MP4": (7.71, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261009101621_0002_D.MP4": (5.85, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261009101633_0003_D.MP4": (9.19, ["SINGLE_COMPACT", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261009101656_0004_D.MP4": (8.96, ["OPEN_SHELF", "STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261009101732_0005_D.MP4": (6.98, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009101748_0006_D.MP4": (6.19, ["STEEL_BRACKET", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261009101800_0007_D.MP4": (6.57, ["WOOD_BOARD", "STORAGE_BOX", "DEEP_OPEN"]),
        "DJI_20261009101825_0008_D.MP4": (9.00, ["BOOKS_STUDY", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261009101841_0009_D.MP4": (6.76, ["DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261009101852_0010_D.MP4": (8.68, ["DECOR_DISPLAY"]),
        "DJI_20261009101907_0011_D.MP4": (9.17, ["DECOR_DISPLAY", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261009101923_0012_D.MP4": (7.04, ["DECOR_DISPLAY", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20261009101936_0013_D.MP4": (5.53, ["STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20261009101949_0014_D.MP4": (7.00, ["BOOKS_STUDY", "STEEL_BRACKET", "OPEN_SHELF"]),
        "DJI_20261009102052_0015_D.MP4": (5.67, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20261009102105_0016_D.MP4": (6.71, ["WIDE_MODULAR", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261009102117_0017_D.MP4": (8.64, ["OPEN_SHELF", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009102131_0018_D.MP4": (8.81, ["WOOD_BOARD", "STORAGE_BOX", "STEEL_BRACKET"]),
        "DJI_20261009102155_0019_D.MP4": (6.34, ["BOOKS_STUDY", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009102205_0020_D.MP4": (7.27, ["BOOKS_STUDY"]),
        "DJI_20261009102216_0021_D.MP4": (4.84, ["BOOKS_STUDY", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20261009102225_0022_D.MP4": (7.53, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261009153211_0023_D.MP4": (4.74, ["DEEP_OPEN", "WOOD_BOARD", "OPEN_SHELF"]),
        "DJI_20261009153230_0024_D.MP4": (6.78, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261009153249_0025_D.MP4": (4.34, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261009153300_0026_D.MP4": (5.38, ["WOOD_BOARD", "DEEP_OPEN", "STEEL_BRACKET"]),
        "DJI_20261009153316_0027_D.MP4": (5.24, ["OPEN_SHELF", "DEEP_OPEN", "CROSS_BRACE"]),
        "DJI_20261009153330_0028_D.MP4": (6.61, ["WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20261009153344_0029_D.MP4": (3.70, ["DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261009153401_0030_D.MP4": (6.81, ["DEEP_OPEN", "OPEN_SHELF", "WOOD_BOARD"]),
        "DJI_20261009153423_0031_D.MP4": (5.16, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261009153439_0032_D.MP4": (6.36, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261009153454_0033_D.MP4": (6.86, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261009153609_0034_D.MP4": (5.48, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20261009153619_0035_D.MP4": (5.57, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261009153634_0036_D.MP4": (5.74, ["WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261009153653_0037_D.MP4": (4.79, ["WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261009154613_0038_D.MP4": (6.14, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009154630_0039_D.MP4": (7.32, ["STORAGE_BOX", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20261009154648_0040_D.MP4": (4.84, ["STEEL_POST", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261009154701_0041_D.MP4": (4.46, ["WOOD_BOARD", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009154715_0042_D.MP4": (6.42, ["STORAGE_BOX", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261009154728_0043_D.MP4": (5.85, ["STORAGE_BOX", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20261009154742_0044_D.MP4": (6.63, ["DECOR_DISPLAY", "WOOD_BOARD", "STORAGE_BOX"]),
        "DJI_20261009154754_0045_D.MP4": (7.36, ["DECOR_DISPLAY", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20261009154828_0046_D.MP4": (6.25, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20261009154840_0047_D.MP4": (8.55, ["WIDE_MODULAR", "DEEP_OPEN", "STORAGE_BOX"]),
        "DJI_20261009154858_0048_D.MP4": (7.38, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20261009154911_0049_D.MP4": (7.27, ["STORAGE_BOX", "WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20261009154928_0050_D.MP4": (10.38, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009154949_0051_D.MP4": (6.89, ["DECOR_DISPLAY", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261009155003_0052_D.MP4": (6.94, ["STEEL_POST", "STEEL_BRACKET", "CROSS_BRACE"]),
    },
    "9-10-2026#oak": {
        "DJI_20261009162133_0053_D.MP4": (6.87, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261009162148_0054_D.MP4": (3.14, ["STEEL_POST", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20261009162221_0056_D.MP4": (8.28, ["STEEL_BRACKET", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20261009162253_0057_D.MP4": (4.72, ["CROSS_BRACE", "OPEN_SHELF", "STEEL_POST"]),
        "DJI_20261009162311_0058_D.MP4": (5.72, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261009162329_0059_D.MP4": (5.78, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261009162343_0060_D.MP4": (4.63, ["WOOD_BOARD", "CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20261009162354_0061_D.MP4": (5.46, ["OPEN_SHELF", "STEEL_POST", "DECOR_DISPLAY"]),
        "DJI_20261009162409_0062_D.MP4": (4.27, ["WOOD_BOARD", "OPEN_SHELF", "DEEP_OPEN"]),
        "DJI_20261009162420_0063_D.MP4": (4.42, ["CROSS_BRACE", "STEEL_BRACKET", "OPEN_SHELF"]),
        "DJI_20261009162432_0064_D.MP4": (3.69, ["DEEP_OPEN", "WOOD_BOARD", "OPEN_SHELF"]),
        "DJI_20261009162446_0065_D.MP4": (12.48, ["WOOD_BOARD", "DEEP_OPEN", "STEEL_BRACKET"]),
        "DJI_20261009162510_0066_D.MP4": (6.40, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261009162520_0067_D.MP4": (8.64, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261009162535_0068_D.MP4": (4.67, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261009162823_0069_D.MP4": (4.61, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261009162839_0070_D.MP4": (5.12, ["WOOD_BOARD", "BOOKS_STUDY", "DEEP_OPEN"]),
        "DJI_20261009162853_0071_D.MP4": (4.71, ["BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261009162905_0072_D.MP4": (5.06, ["STORAGE_BOX", "DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261009162914_0073_D.MP4": (4.20, ["BOOKS_STUDY", "DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20261009162929_0074_D.MP4": (5.03, ["STEEL_POST", "STEEL_BRACKET", "OPEN_SHELF"]),
        "DJI_20261009162945_0075_D.MP4": (4.82, ["WIRE_BASKET", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009162955_0076_D.MP4": (5.06, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261009163005_0077_D.MP4": (4.57, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261009163014_0078_D.MP4": (5.11, ["DECOR_DISPLAY", "BOOKS_STUDY", "OPEN_SHELF"]),
        "DJI_20261009163043_0080_D.MP4": (10.39, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20261009163057_0081_D.MP4": (6.42, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20261009163113_0082_D.MP4": (5.62, ["WIDE_MODULAR", "BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261009163138_0083_D.MP4": (3.73, ["OPEN_SHELF", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261009163201_0084_D.MP4": (5.80, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
    },
    "6-10-2026": {
        "DJI_20261006145112_0042_D.MP4": (6.26, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261006145146_0045_D.MP4": (6.49, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20261006145156_0046_D.MP4": (3.99, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261006145203_0047_D.MP4": (4.89, ["OPEN_SHELF", "CROSS_BRACE", "SINGLE_COMPACT"]),
        "DJI_20261006145217_0048_D.MP4": (4.22, ["CROSS_BRACE", "STEEL_POST", "OPEN_SHELF"]),
        "DJI_20261006145229_0049_D.MP4": (4.48, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261006145246_0050_D.MP4": (7.06, ["STEEL_POST", "STEEL_BRACKET", "CROSS_BRACE"]),
        "DJI_20261006150058_0054_D.MP4": (3.86, ["STEEL_BRACKET", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20261006150105_0055_D.MP4": (3.88, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20261006150114_0056_D.MP4": (5.95, ["STEEL_BRACKET", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20261006151044_0057_D.MP4": (3.44, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20261006151052_0058_D.MP4": (3.88, ["WIRE_BASKET", "STORAGE_BOX", "OPEN_SHELF"]),
        "DJI_20261006151101_0059_D.MP4": (5.96, ["BOOKS_STUDY", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261006151116_0060_D.MP4": (5.48, ["WOOD_BOARD", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261006151135_0061_D.MP4": (5.29, ["DEEP_OPEN", "BOOKS_STUDY", "DECOR_DISPLAY"]),
        "DJI_20261006151145_0062_D.MP4": (8.04, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20261006151200_0063_D.MP4": (2.99, ["WIRE_BASKET", "STORAGE_BOX", "STEEL_POST"]),
        "DJI_20261006151206_0064_D.MP4": (6.02, ["WIRE_BASKET", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20261006151220_0065_D.MP4": (3.71, ["BOOKS_STUDY", "DECOR_DISPLAY", "STEEL_BRACKET"]),
    },
    "2-10-2026": {
        "DJI_20261003145341_0026_D.MP4": (10.97, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20261003145435_0027_D.MP4": (4.89, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20261003145443_0028_D.MP4": (3.54, ["OPEN_SHELF", "STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20261003145454_0029_D.MP4": (5.51, ["STEEL_POST"]),
        "DJI_20261003145623_0032_D.MP4": (5.96, ["WOOD_BOARD", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20261003150914_0035_D.MP4": (3.41, ["SINGLE_COMPACT", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20261003150921_0036_D.MP4": (4.61, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261003150928_0037_D.MP4": (3.99, ["DECOR_DISPLAY", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20261003150937_0038_D.MP4": (4.27, ["DECOR_DISPLAY", "OPEN_SHELF", "WOOD_BOARD"]),
        "DJI_20261003150944_0039_D.MP4": (5.29, ["DECOR_DISPLAY", "STEEL_POST", "OPEN_SHELF"]),
        "DJI_20261003150956_0040_D.MP4": (3.95, ["SINGLE_COMPACT", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20261003151007_0041_D.MP4": (4.76, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
    },
    "29-9-2026": {
        "DJI_20260929150429_0031_D.MP4": (5.82, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20260929150441_0032_D.MP4": (4.48, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20260929150448_0033_D.MP4": (3.97, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20260929150455_0034_D.MP4": (4.05, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20260929150506_0035_D.MP4": (3.27, ["WIRE_BASKET", "STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20260929150513_0036_D.MP4": (3.20, ["DECOR_DISPLAY", "CROSS_BRACE", "DEEP_OPEN"]),
        "DJI_20260929150521_0037_D.MP4": (5.14, ["BOOKS_STUDY", "WIRE_BASKET", "STORAGE_BOX"]),
        "DJI_20260929150530_0038_D.MP4": (4.12, ["STORAGE_BOX", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20260929150543_0039_D.MP4": (4.59, ["WIRE_BASKET", "DECOR_DISPLAY", "STEEL_POST"]),
        "DJI_20260929150554_0040_D.MP4": (7.10, ["DECOR_DISPLAY", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20260929150609_0041_D.MP4": (4.57, ["CROSS_BRACE", "DEEP_OPEN", "WOOD_BOARD"]),
        "DJI_20260929150618_0042_D.MP4": (4.05, ["WOOD_BOARD", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20260929150636_0044_D.MP4": (3.95, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20260929150706_0045_D.MP4": (5.19, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20260929150743_0047_D.MP4": (3.20, ["STEEL_POST", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20260929150751_0048_D.MP4": (3.37, ["SINGLE_COMPACT", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20260929150807_0049_D.MP4": (5.31, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20260929150838_0050_D.MP4": (5.01, ["WIDE_MODULAR", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20260929150847_0051_D.MP4": (5.66, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20260929151045_0052_D.MP4": (5.81, ["WIDE_MODULAR", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20260929151108_0053_D.MP4": (4.65, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20260929151123_0054_D.MP4": (3.54, ["WIRE_BASKET", "STORAGE_BOX", "WOOD_BOARD"]),
        "DJI_20260929151133_0055_D.MP4": (4.80, ["OPEN_SHELF", "CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20260929151145_0056_D.MP4": (4.01, ["BOOKS_STUDY", "WIRE_BASKET", "WOOD_BOARD"]),
        "DJI_20260929151155_0057_D.MP4": (2.92, ["STORAGE_BOX", "WIRE_BASKET", "DEEP_OPEN"]),
        "DJI_20260929151204_0058_D.MP4": (4.16, ["STORAGE_BOX", "WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20260929151213_0059_D.MP4": (2.95, ["DEEP_OPEN", "STORAGE_BOX", "CROSS_BRACE"]),
        "DJI_20260929151221_0060_D.MP4": (6.19, ["DECOR_DISPLAY", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20260929151232_0061_D.MP4": (5.87, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20260929151248_0062_D.MP4": (3.69, ["SINGLE_COMPACT", "DECOR_DISPLAY", "OPEN_SHELF"]),
        "DJI_20260929151304_0063_D.MP4": (3.27, ["SINGLE_COMPACT", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20260929151318_0064_D.MP4": (6.46, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20260929151329_0065_D.MP4": (5.33, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20260929151337_0066_D.MP4": (4.34, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
    },
    "26-9-2026": {
        "DJI_20260926141038_0017_D.MP4": (8.68, ["SINGLE_COMPACT", "WIDE_MODULAR", "BOOKS_STUDY"]),
        "DJI_20260926141051_0018_D.MP4": (3.50, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20260926141059_0019_D.MP4": (6.89, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20260926141110_0020_D.MP4": (5.14, ["DECOR_DISPLAY", "CROSS_BRACE", "WOOD_BOARD"]),
        "DJI_20260926141119_0021_D.MP4": (6.42, ["STORAGE_BOX", "CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20260926141132_0022_D.MP4": (6.62, ["WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20260926141203_0023_D.MP4": (3.88, ["BOOKS_STUDY", "STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20260926141212_0024_D.MP4": (4.10, ["OPEN_SHELF", "STEEL_POST", "DECOR_DISPLAY"]),
        "DJI_20260926141222_0025_D.MP4": (8.06, ["BOOKS_STUDY", "STEEL_BRACKET", "STEEL_POST"]),
        "DJI_20260926142832_0034_D.MP4": (4.84, ["STEEL_BRACKET", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20260926142842_0035_D.MP4": (7.98, ["WIDE_MODULAR", "BOOKS_STUDY", "WIRE_BASKET"]),
        "DJI_20260926142855_0036_D.MP4": (7.01, ["SINGLE_COMPACT", "OPEN_SHELF", "WIRE_BASKET"]),
        "DJI_20260926142916_0037_D.MP4": (4.37, ["WOOD_BOARD", "STEEL_BRACKET", "DEEP_OPEN"]),
        "DJI_20260926142925_0038_D.MP4": (4.22, ["STORAGE_BOX", "WIRE_BASKET", "WOOD_BOARD"]),
        "DJI_20260926142937_0039_D.MP4": (4.22, ["OPEN_SHELF", "BOOKS_STUDY", "WIRE_BASKET"]),
        "DJI_20260926142945_0040_D.MP4": (3.46, ["WIRE_BASKET", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20260926143013_0041_D.MP4": (5.18, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20260926143023_0042_D.MP4": (5.72, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
    },
    "25-9-2026": {
        "DJI_20000129143327_0002_D.MP4": (3.58, ["OPEN_SHELF", "CROSS_BRACE", "SINGLE_COMPACT"]),
        "DJI_20000129143336_0003_D.MP4": (5.82, ["WIDE_MODULAR", "DEEP_OPEN", "BOOKS_STUDY"]),
        "DJI_20000129143345_0004_D.MP4": (3.07, ["WIDE_MODULAR", "DEEP_OPEN", "DECOR_DISPLAY"]),
        "DJI_20000129144957_0008_D.MP4": (5.62, ["OPEN_SHELF", "CROSS_BRACE", "WOOD_BOARD"]),
        "DJI_20000129145009_0009_D.MP4": (4.48, ["OPEN_SHELF", "WOOD_BOARD", "STEEL_POST"]),
        "DJI_20000129145021_0010_D.MP4": (4.93, ["WIDE_MODULAR", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20000129145033_0011_D.MP4": (6.38, ["STEEL_POST", "STEEL_BRACKET", "WOOD_BOARD"]),
        "DJI_20000129145048_0012_D.MP4": (5.12, ["STEEL_BRACKET", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20000129150417_0019_D.MP4": (7.10, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20000129150428_0020_D.MP4": (5.59, ["WIDE_MODULAR", "WIRE_BASKET", "STORAGE_BOX"]),
        "DJI_20000129150444_0021_D.MP4": (7.21, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000129150523_0022_D.MP4": (4.04, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000129150532_0023_D.MP4": (4.16, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20000129150540_0024_D.MP4": (4.87, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20000129150619_0025_D.MP4": (5.74, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000129150631_0026_D.MP4": (3.78, ["DEEP_OPEN", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20000129150727_0030_D.MP4": (3.14, ["STORAGE_BOX", "DECOR_DISPLAY", "DEEP_OPEN"]),
        "DJI_20000129150756_0031_D.MP4": (7.21, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000129150858_0033_D.MP4": (5.93, ["WIDE_MODULAR", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20000129150908_0034_D.MP4": (4.17, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20000129150917_0035_D.MP4": (5.16, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20000129151125_0037_D.MP4": (7.11, ["DECOR_DISPLAY", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20000129151137_0038_D.MP4": (9.34, ["DECOR_DISPLAY", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20000129202730_0005_D.MP4": (4.52, ["STEEL_POST", "CROSS_BRACE", "BOOKS_STUDY"]),
        "DJI_20000129202748_0006_D.MP4": (7.11, ["STEEL_POST", "CROSS_BRACE", "STEEL_BRACKET"]),
    },
    "25-9-2026#b": {
        "DJI_20260925152107_0009_D.MP4": (7.57, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20260925152121_0010_D.MP4": (4.50, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20260925152139_0011_D.MP4": (6.19, ["OPEN_SHELF", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20260925152225_0012_D.MP4": (4.57, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20260925152241_0013_D.MP4": (3.43, ["OPEN_SHELF", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20260925152249_0014_D.MP4": (4.37, ["WOOD_BOARD", "CROSS_BRACE", "STEEL_BRACKET"]),
        "DJI_20260925152301_0015_D.MP4": (4.25, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20260925152310_0016_D.MP4": (4.63, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20260925152322_0017_D.MP4": (4.49, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20260925152333_0018_D.MP4": (8.11, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20260925152345_0019_D.MP4": (6.31, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20260925152355_0020_D.MP4": (4.61, ["WIDE_MODULAR", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20260925154933_0024_D.MP4": (4.84, ["DECOR_DISPLAY", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20260925154959_0025_D.MP4": (6.12, ["DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20260925155024_0026_D.MP4": (5.01, ["DECOR_DISPLAY", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20260925155056_0027_D.MP4": (6.06, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20260925155120_0028_D.MP4": (11.76, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20260925155153_0029_D.MP4": (5.10, ["DECOR_DISPLAY", "WIRE_BASKET", "STORAGE_BOX"]),
        "DJI_20260925155205_0030_D.MP4": (4.91, ["WIRE_BASKET", "DECOR_DISPLAY", "STORAGE_BOX"]),
        "DJI_20260925155218_0031_D.MP4": (8.62, ["DEEP_OPEN", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20260925155622_0033_D.MP4": (8.60, ["WOOD_BOARD", "DECOR_DISPLAY", "DEEP_OPEN"]),
        "DJI_20260925155645_0034_D.MP4": (4.49, ["WOOD_BOARD", "DECOR_DISPLAY", "BOOKS_STUDY"]),
    },
    "22-9-2026": {
        "DJI_20000126201856_0267_D.MP4": (10.20, ["WOOD_BOARD", "CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20000126201947_0268_D.MP4": (4.89, ["SINGLE_COMPACT", "OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20000126204256_0271_D.MP4": (7.32, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000126204601_0277_D.MP4": (10.39, ["DECOR_DISPLAY", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20000126204618_0278_D.MP4": (4.50, ["DECOR_DISPLAY", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20000126204635_0279_D.MP4": (6.72, ["STEEL_POST", "STEEL_BRACKET", "OPEN_SHELF"]),
        "DJI_20000126204729_0280_D.MP4": (5.12, ["BOOKS_STUDY", "WOOD_BOARD"]),
        "DJI_20000126204741_0281_D.MP4": (4.20, ["DECOR_DISPLAY", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20000126204751_0282_D.MP4": (4.84, ["STORAGE_BOX", "DECOR_DISPLAY", "WOOD_BOARD"]),
        "DJI_20000126210435_0287_D.MP4": (5.08, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000126210525_0290_D.MP4": (6.21, ["WOOD_BOARD", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000126210537_0291_D.MP4": (7.08, ["DECOR_DISPLAY", "BOOKS_STUDY", "CROSS_BRACE"]),
        "DJI_20000126210551_0292_D.MP4": (5.64, ["BOOKS_STUDY", "WOOD_BOARD", "STEEL_BRACKET"]),
        "DJI_20000126210632_0294_D.MP4": (6.78, ["STORAGE_BOX", "DECOR_DISPLAY", "STEEL_BRACKET"]),
        "DJI_20000126210645_0295_D.MP4": (5.76, ["STEEL_POST", "STEEL_BRACKET"]),
        "DJI_20000126210712_0297_D.MP4": (3.67, ["SINGLE_COMPACT", "OPEN_SHELF", "BOOKS_STUDY"]),
        "DJI_20000126210726_0298_D.MP4": (9.09, ["WIDE_MODULAR", "BOOKS_STUDY", "STORAGE_BOX"]),
        "DJI_20000126210918_0299_D.MP4": (4.27, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000126210926_0300_D.MP4": (10.18, ["WIDE_MODULAR", "STORAGE_BOX", "WIRE_BASKET"]),
        "DJI_20000126210941_0301_D.MP4": (4.46, ["WIDE_MODULAR", "STORAGE_BOX", "DECOR_DISPLAY"]),
        "DJI_20000126212418_0302_D.MP4": (4.07, ["OPEN_SHELF", "CROSS_BRACE", "SINGLE_COMPACT"]),
        "DJI_20000126212431_0303_D.MP4": (3.82, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20000126212441_0304_D.MP4": (3.14, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20000126212449_0305_D.MP4": (3.80, ["STEEL_POST", "CROSS_BRACE", "OPEN_SHELF"]),
        "DJI_20000126212515_0308_D.MP4": (3.71, ["WOOD_BOARD", "DEEP_OPEN", "OPEN_SHELF"]),
        "DJI_20000126212523_0309_D.MP4": (3.75, ["CROSS_BRACE", "STEEL_POST", "DEEP_OPEN"]),
    },
    "21-9-2026": {
        "DJI_20000125203445_0213_D.MP4": (3.90, ["SINGLE_COMPACT", "WIDE_MODULAR", "STORAGE_BOX"]),
        "DJI_20000125203458_0214_D.MP4": (3.48, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20000125203620_0216_D.MP4": (3.90, ["WIDE_MODULAR", "SINGLE_COMPACT", "BOOKS_STUDY"]),
        "DJI_20000125203629_0217_D.MP4": (3.73, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20000125203645_0219_D.MP4": (6.51, ["WIDE_MODULAR", "OPEN_SHELF", "DECOR_DISPLAY"]),
        "DJI_20000125203715_0220_D.MP4": (5.27, ["STORAGE_BOX", "WOOD_BOARD", "DECOR_DISPLAY"]),
        "DJI_20000125203726_0221_D.MP4": (4.72, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20000125203737_0222_D.MP4": (5.53, ["STEEL_POST", "STEEL_BRACKET", "STORAGE_BOX"]),
        "DJI_20000125203806_0223_D.MP4": (5.48, ["DEEP_OPEN", "CROSS_BRACE", "DECOR_DISPLAY"]),
        "DJI_20000125204018_0224_D.MP4": (3.71, ["STEEL_BRACKET", "STEEL_POST", "WOOD_BOARD"]),
        "DJI_20000125204030_0225_D.MP4": (3.39, ["OPEN_SHELF", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20000125204042_0226_D.MP4": (3.88, ["BOOKS_STUDY", "WOOD_BOARD", "DEEP_OPEN"]),
        "DJI_20000125204105_0228_D.MP4": (6.36, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20000125204516_0231_D.MP4": (6.81, ["OPEN_SHELF", "STEEL_POST", "BOOKS_STUDY"]),
        "DJI_20000125204600_0232_D.MP4": (3.54, ["DECOR_DISPLAY", "STEEL_POST", "CROSS_BRACE"]),
        "DJI_20000125204612_0233_D.MP4": (3.73, ["DECOR_DISPLAY", "BOOKS_STUDY", "STEEL_POST"]),
        "DJI_20000125204625_0234_D.MP4": (3.35, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20000125211014_0235_D.MP4": (5.08, ["WIDE_MODULAR", "SINGLE_COMPACT", "STORAGE_BOX"]),
        "DJI_20000125211028_0237_D.MP4": (3.22, ["WIDE_MODULAR", "SINGLE_COMPACT", "DECOR_DISPLAY"]),
        "DJI_20000125211034_0238_D.MP4": (4.02, ["SINGLE_COMPACT", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20000125211045_0239_D.MP4": (4.79, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000125211104_0240_D.MP4": (4.40, ["SINGLE_COMPACT", "WIDE_MODULAR", "DECOR_DISPLAY"]),
        "DJI_20000125211112_0241_D.MP4": (3.26, ["SINGLE_COMPACT", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000125211119_0242_D.MP4": (4.48, ["WIDE_MODULAR", "STORAGE_BOX", "BOOKS_STUDY"]),
        "DJI_20000125211130_0243_D.MP4": (5.27, ["OPEN_SHELF", "DECOR_DISPLAY", "BOOKS_STUDY"]),
        "DJI_20000125211146_0244_D.MP4": (3.42, ["WIDE_MODULAR", "OPEN_SHELF", "STORAGE_BOX"]),
        "DJI_20000125211154_0245_D.MP4": (3.39, ["SINGLE_COMPACT", "WIDE_MODULAR", "OPEN_SHELF"]),
        "DJI_20000125211203_0246_D.MP4": (4.71, ["DEEP_OPEN", "DECOR_DISPLAY", "STEEL_POST"]),
        "DJI_20000125211216_0247_D.MP4": (3.39, ["OPEN_SHELF", "CROSS_BRACE", "SINGLE_COMPACT"]),
        "DJI_20000125211643_0249_D.MP4": (3.07, ["SINGLE_COMPACT", "OPEN_SHELF", "CROSS_BRACE"]),
        "DJI_20000125211649_0250_D.MP4": (3.25, ["WIDE_MODULAR", "SINGLE_COMPACT", "OPEN_SHELF"]),
        "DJI_20000125211655_0251_D.MP4": (3.03, ["WOOD_BOARD", "CROSS_BRACE", "STEEL_POST"]),
        "DJI_20000125211729_0255_D.MP4": (3.31, ["SINGLE_COMPACT", "OPEN_SHELF", "WOOD_BOARD"]),
        "DJI_20000125211813_0258_D.MP4": (3.41, ["WOOD_BOARD", "STEEL_BRACKET", "CROSS_BRACE"]),
        "DJI_20000125211821_0259_D.MP4": (4.70, ["DEEP_OPEN", "WOOD_BOARD", "CROSS_BRACE"]),
        "DJI_20000125211831_0260_D.MP4": (4.61, ["WOOD_BOARD", "STEEL_BRACKET", "OPEN_SHELF"]),
        "DJI_20000125211839_0261_D.MP4": (3.87, ["STEEL_POST", "STEEL_BRACKET", "CROSS_BRACE"]),
    },
}


# 10 Bộ Kịch Bản Text Công Năng & Công Dụng (Ngắn gọn, đủ ý, khớp 100% nhãn hình ảnh)
def _load_local_catalog() -> list[str]:
    """
    Gộp catalog_rieng.json (buổi quay của riêng máy này) vào CLIP_CATALOG.
    {"5-1-2027": {"go": "sang" | "toi", "clips": {"DJI_....MP4": [4.95, ["WIDE_MODULAR", "OPEN_SHELF"]]}}}
    """
    global DARK_WALNUT_FOLDERS
    if not cau_hinh.CATALOG_FILE.exists():
        return []
    data = json.loads(cau_hinh.CATALOG_FILE.read_text(encoding="utf-8"))
    seen = {fn: fk for fk, cm in CLIP_CATALOG.items() for fn in cm}
    for name, info in data.items():
        if info.get("go") not in ("sang", "toi"):
            raise ValueError(f"catalog_rieng.json, buổi '{name}': 'go' phải là 'sang' hoặc 'toi'")
        for fn, (dur, tags) in info["clips"].items():
            bad = [t for t in tags if t not in TAGS]
            if not tags or bad:
                raise ValueError(f"catalog_rieng.json, '{name}' / {fn}: nhãn trống hoặc không hợp lệ {bad}")
            if seen.get(fn, name) != name:
                raise ValueError(f"catalog_rieng.json: clip {fn} đã có ở buổi '{seen[fn]}'. Đổi tên file để không trùng.")
            seen[fn] = name
        CLIP_CATALOG.setdefault(name, {}).update({fn: (float(d), list(t)) for fn, (d, t) in info["clips"].items()})
        if info["go"] == "toi" and name not in DARK_WALNUT_FOLDERS:
            DARK_WALNUT_FOLDERS += (name,)
    return list(data)


LOCAL_SESSIONS = _load_local_catalog()

PRODUCT_TEXT_SETS = [
    {
        "id": 1,
        "theme": "Đa năng & Chịu tải chuẩn mực",
        "b1": {
            "tag_group": "hook_brand",
            "title": "Kệ Gỗ Khung Sắt Đa Năng",
            "body": "Beemi",
            "body_bold": True,
            "slot_tags": [["WIDE_MODULAR"], ["OPEN_SHELF", "WIDE_MODULAR"]],
        },
        "b2": {
            "tag_group": "steel_100kg",
            "title": "Tải trọng 100kg/tầng",
            "body": "Khung thép mạ sáng chống gỉ",
            "slot_tags": [["STEEL_POST"], ["STEEL_BRACKET", "STEEL_POST"]],
        },
        "b3": {
            "tag_group": "use_all",
            "title": "Đa công năng",
            "body": "Đựng sách tài liệu, hộp gia dụng\ntrưng bày mô hình, đồ decor",
            "slot_tags": [["BOOKS_STUDY", "STORAGE_BOX"], ["DECOR_DISPLAY"]],
        },
    },
    {
        "id": 2,
        "theme": "Ván gỗ dày 2.5cm & Góc học tập",
        "b1": {
            "tag_group": "hook_neat",
            "title": "Kệ Đa Tầng Khung Thép",
            "body": "Gọn đẹp mọi góc phòng",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR", "SINGLE_COMPACT"], ["OPEN_SHELF", "BOOKS_STUDY"]],
        },
        "b2": {
            "tag_group": "wood_25cm",
            "title": "Mặt gỗ dày 2.5cm",
            "body": "Cứng cáp, hạn chế cong võng",
            "slot_tags": [["WOOD_BOARD"], ["WOOD_BOARD", "DEEP_OPEN"]],
        },
        "b3": {
            "tag_group": "use_books",
            "title": "Góc sách ngăn nắp",
            "body": "Xếp trọn sách dày, tạp chí, hồ sơ\nlấy cất thuận tay mỗi ngày",
            "slot_tags": [["BOOKS_STUDY"], ["BOOKS_STUDY", "WIDE_MODULAR"]],
        },
    },
    {
        "id": 3,
        "theme": "Giằng chéo chữ X & Rổ kéo phân loại",
        "b1": {
            "tag_group": "hook_tidy",
            "title": "Nhà gọn thoáng tức thì",
            "body": "với Kệ Gỗ Đa Năng Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR"], ["OPEN_SHELF", "WIDE_MODULAR"]],
        },
        "b2": {
            "tag_group": "x_brace",
            "title": "Gia cố giằng chéo chữ X",
            "body": "Khung sườn vững, chống rung lắc",
            "slot_tags": [["CROSS_BRACE"], ["STEEL_BRACKET", "CROSS_BRACE"]],
        },
        "b3": {
            "tag_group": "use_basket",
            "title": "Phân loại thông minh",
            "body": "Kết hợp rổ lưới kéo & giỏ đựng\ngọn gàng, không lo thất lạc",
            "slot_tags": [["WIRE_BASKET"], ["STORAGE_BOX", "WIRE_BASKET"]],
        },
    },
    {
        "id": 4,
        "theme": "Lòng kệ sâu 40cm & Sức chứa lớn",
        "b1": {
            "tag_group": "hook_space",
            "title": "Tối ưu không gian sống",
            "body": "Kệ Gỗ Khung Thép Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR"], ["DEEP_OPEN", "OPEN_SHELF"]],
        },
        "b2": {
            "tag_group": "deep_40cm",
            "title": "Lòng kệ sâu rộng 40cm",
            "body": "Cao tầng 37cm, để hộp lớn thoải mái",
            "slot_tags": [["DEEP_OPEN"], ["WOOD_BOARD", "STORAGE_BOX"]],
        },
        "b3": {
            "tag_group": "use_storage",
            "title": "Sức chứa cực lớn",
            "body": "Gom gọn thùng đồ, sách vở, vật dụng\ngiải phóng mặt sàn chật hẹp",
            "slot_tags": [["STORAGE_BOX"], ["WIDE_MODULAR", "BOOKS_STUDY"]],
        },
    },
    {
        "id": 5,
        "theme": "Kệ mở thoáng khí & Decor thẩm mỹ",
        "b1": {
            "tag_group": "hook_aesthetic",
            "title": "Nâng tầm thẩm mỹ góc nhà",
            "body": "Kệ Decor Đa Năng Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR", "DECOR_DISPLAY"], ["DECOR_DISPLAY", "OPEN_SHELF"]],
        },
        "b2": {
            "tag_group": "open_4side",
            "title": "Thiết kế kệ mở 4 mặt",
            "body": "Thoáng khí, nhìn thấy đồ ngay",
            "slot_tags": [["OPEN_SHELF"], ["DEEP_OPEN", "OPEN_SHELF"]],
        },
        "b3": {
            "tag_group": "use_decor",
            "title": "Cân mọi góc Decor",
            "body": "Bày khung tranh, bình hoa, mô hình\ngóc nào lên hình cũng sang",
            "slot_tags": [["DECOR_DISPLAY"], ["DECOR_DISPLAY", "WIDE_MODULAR"]],
        },
    },
    {
        "id": 6,
        "theme": "Ghép nối mô-đun linh hoạt cho phòng nhỏ",
        "b1": {
            "tag_group": "hook_smallroom",
            "title": "Giải pháp cho phòng nhỏ",
            "body": "Tận dụng tối đa chiều cao",
            "body_bold": False,
            "slot_tags": [["SINGLE_COMPACT", "WIDE_MODULAR"], ["WIDE_MODULAR", "OPEN_SHELF"]],
        },
        "b2": {
            "tag_group": "modular_fit",
            "title": "Ghép nối cực linh hoạt",
            "body": "Đặt lẻ góc hẹp hay ghép đôi đều vừa",
            "slot_tags": [["WIDE_MODULAR", "SINGLE_COMPACT"], ["STEEL_BRACKET", "WIDE_MODULAR"]],
        },
        "b3": {
            "tag_group": "use_rooms",
            "title": "Hợp mọi không gian",
            "body": "Phòng khách, phòng ngủ, góc làm việc\nđâu cũng gọn gàng, sáng thoáng",
            "slot_tags": [["DECOR_DISPLAY", "BOOKS_STUDY"], ["WIDE_MODULAR", "STORAGE_BOX"]],
        },
    },
    {
        "id": 7,
        "theme": "Mặt gỗ sáng mịn dễ lau & Chia tầng khoa học",
        "b1": {
            "tag_group": "hook_minimal",
            "title": "Kệ Gỗ Sáng Khung Ánh Kim",
            "body": "Chuẩn tối giản nhà Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR"], ["WOOD_BOARD", "DECOR_DISPLAY"]],
        },
        "b2": {
            "tag_group": "wood_clean",
            "title": "Mặt gỗ mịn dễ lau chùi",
            "body": "Ít bám bụi, bo cạnh phẳng phiu",
            "slot_tags": [["WOOD_BOARD"], ["WOOD_BOARD", "DEEP_OPEN"]],
        },
        "b3": {
            "tag_group": "use_layers",
            "title": "Chia tầng khoa học",
            "body": "Tầng trên bày đồ hay dùng, sách decor\ntầng dưới cất gọn hộp lưu trữ",
            "slot_tags": [["BOOKS_STUDY", "DECOR_DISPLAY"], ["STORAGE_BOX", "WIRE_BASKET"]],
        },
    },
    {
        "id": 8,
        "theme": "Chốt gài hợp kim & Độ bền dài lâu",
        "b1": {
            "tag_group": "hook_durable",
            "title": "Mua 1 lần, bền nhiều năm",
            "body": "Kệ Gỗ Khung Sắt Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR"], ["OPEN_SHELF", "WIDE_MODULAR"]],
        },
        "b2": {
            "tag_group": "alloy_joint",
            "title": "Trụ thép & chốt hợp kim",
            "body": "Liên kết khít chặt, chịu tải 100kg",
            "slot_tags": [["STEEL_BRACKET"], ["STEEL_POST", "CROSS_BRACE"]],
        },
        "b3": {
            "tag_group": "use_heavy",
            "title": "Để đồ nặng vẫn vững",
            "body": "Từ dàn sách dày đến hộp đồ sinh hoạt\nkệ luôn đầm chắc, êm ái",
            "slot_tags": [["BOOKS_STUDY"], ["STORAGE_BOX", "WIDE_MODULAR"]],
        },
    },
    {
        "id": 9,
        "theme": "Biến góc trống thành góc Chill",
        "b1": {
            "tag_group": "hook_chill",
            "title": "Góc trống hóa góc Chill",
            "body": "chỉ với 1 hệ kệ Beemi",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR", "SINGLE_COMPACT"], ["DECOR_DISPLAY", "WIDE_MODULAR"]],
        },
        "b2": {
            "tag_group": "warm_wood_steel",
            "title": "Phối gỗ ấm & thép sáng",
            "body": "Tối giản hiện đại, bắt nắng cực xinh",
            "slot_tags": [["WOOD_BOARD", "DECOR_DISPLAY"], ["STEEL_POST", "OPEN_SHELF"]],
        },
        "b3": {
            "tag_group": "use_chill",
            "title": "Vừa đựng đồ vừa Decor",
            "body": "Đặt cây xanh, đèn bàn, sách yêu thích\nnhà gọn gàng mà vẫn có gu",
            "slot_tags": [["DECOR_DISPLAY"], ["BOOKS_STUDY", "DECOR_DISPLAY"]],
        },
    },
    {
        "id": 10,
        "theme": "Quy hoạch gọn gàng, tìm đồ 3 giây",
        "b1": {
            "tag_group": "hook_messy",
            "title": "Tạm biệt cảnh bừa bộn",
            "body": "Gọn ngay trên 1 chiếc kệ",
            "body_bold": False,
            "slot_tags": [["WIDE_MODULAR"], ["STORAGE_BOX", "OPEN_SHELF"]],
        },
        "b2": {
            "tag_group": "multi_tier_find",
            "title": "Nhiều tầng rộng thoáng",
            "body": "Mỗi món một ngăn, cần là lấy ngay",
            "slot_tags": [["OPEN_SHELF", "WIRE_BASKET"], ["STORAGE_BOX", "DEEP_OPEN"]],
        },
        "b3": {
            "tag_group": "use_family",
            "title": "Tiện dụng cả gia đình",
            "body": "Đựng hộp gia dụng, phụ kiện, sách decor\ndọn nhà nhàn tênh mỗi ngày",
            "slot_tags": [["STORAGE_BOX", "WIRE_BASKET"], ["DECOR_DISPLAY", "WIDE_MODULAR"]],
        },
    },
]


_ALL_720_TRIPLES = [
    (i1, i2, i3)
    for i1 in range(len(PRODUCT_TEXT_SETS))
    for i2 in range(len(PRODUCT_TEXT_SETS))
    if i2 != i1
    for i3 in range(len(PRODUCT_TEXT_SETS))
    if i3 not in (i1, i2)
]


def get_remixed_text_set(seq_idx: int) -> dict:
    """
    - seq_idx 0..9: Trả về trọn bộ Bộ 1 -> Bộ 10.
    - seq_idx >= 10: Duyệt qua không gian đủ 720 tổ hợp (Hook_i + Kết_cấu_j + Công_năng_k) khác nhau
      với bước nhảy nguyên tố cùng nhau 197 (gcd(197, 720) = 1), không lặp lại chu kỳ ngắn!
    """
    n = len(PRODUCT_TEXT_SETS)
    if seq_idx < n:
        base = PRODUCT_TEXT_SETS[seq_idx]
        return {
            "label": f"Bộ {base['id']} ({base['theme']})",
            "b1": base["b1"],
            "b2": base["b2"],
            "b3": base["b3"],
        }
    r = seq_idx - n
    i1, i2, i3 = _ALL_720_TRIPLES[(r * 197 + 13) % len(_ALL_720_TRIPLES)]
    s1, s2, s3 = PRODUCT_TEXT_SETS[i1], PRODUCT_TEXT_SETS[i2], PRODUCT_TEXT_SETS[i3]
    return {
        "label": f"Mix H{s1['id']}+K{s2['id']}+C{s3['id']}",
        "b1": s1["b1"],
        "b2": s2["b2"],
        "b3": s3["b3"],
    }


def _ensure_motion_profiles_parallel(items: list[tuple[str, str, float]]) -> None:
    """Quét song song bằng VideoToolbox cho mọi clip chưa có trong motion_cache.json."""
    cache = _load_motion_cache()
    missing = [
        (folder, cname, dur_s)
        for folder, cname, dur_s in items
        if not (cname in cache and isinstance(cache[cname].get("mads"), list) and len(cache[cname]["mads"]) >= 3)
    ]
    if not missing:
        return

    def _worker(arg):
        folder, cname, dur_s = arg
        return cname, get_clip_motion_profile(folder, cname, dur_s=dur_s, persist=False)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for cname, prof in ex.map(_worker, missing):
            cache[cname] = prof
    _save_motion_cache()


def _normalize_clip_stats(
    used_clips: set[str] | dict[str, int | tuple[int, int]] | None,
) -> dict[str, tuple[int, int]]:
    """Chuẩn hóa lịch sử dùng clip về {clip_name: (play_count, last_video_order)}."""
    stats: dict[str, tuple[int, int]] = {}
    if not used_clips:
        return stats
    if isinstance(used_clips, dict):
        for k, v in used_clips.items():
            if isinstance(v, (tuple, list)) and len(v) >= 2:
                stats[k] = (int(v[0]), int(v[1]))
            else:
                stats[k] = (int(v), 0)
    else:
        for k in used_clips:
            stats[k] = (1, 0)
    return stats


def select_matched_shots_for_text(
    tset: dict,
    used_clips: set[str] | dict[str, int | tuple[int, int]],
    folder_order: list[str],
    rotation_offset: int = 0,
    batch_used_clips: set[str] | None = None,
    batch_folder_counts: dict[str, int] | None = None,
    current_video_order: int = 0,
):
    """
    Tìm 6 cảnh quay cùng 1 buổi quay sao cho:
    1. Cảnh 0..1 khớp nhãn hình ảnh của b1, cảnh 2..3 khớp b2, cảnh 4..5 khớp b3.
    2. KHÔNG BAO GIỜ lặp lại bất kỳ clip nào nằm trong `batch_used_clips` (cùng đợt dựng).
    3. ƯU TIÊN TUYỆT ĐỐI:
       - Source đang có chuyển động lia máy liên tục (`is_moving == True` ở Lượt 1).
       - Clip mới chưa từng dùng (`play_count == 0` -> vét sạch toàn bộ clip mới còn sót trong từng thư mục!),
         sau đó mới đến clip ít dùng nhất & dùng từ đợt cũ xa nhất (`lowest play_count`, `lowest last_video_order`),
         đồng thời cắt sang cửa sổ chuyển động mới (`variant_idx = play_count`).
       - Phân bổ đều qua các thư mục (`batch_folder_counts`) để không lặp lại bối cảnh liên tiếp.
    4. Nếu bắt buộc phải dùng cảnh tĩnh ở Lượt 2 thì tự động gắn `zoom_mode = "in"` / `"out"` xen kẽ.
    """
    clip_stats = _normalize_clip_stats(used_clips)
    forbidden = batch_used_clips if batch_used_clips is not None else set(clip_stats.keys())
    f_counts = batch_folder_counts or {}

    required_slots = (
        tset["b1"]["slot_tags"]
        + tset["b2"]["slot_tags"]
        + tset["b3"]["slot_tags"]
    )
    frame_patterns = [
        [87, 84, 87, 84, 87, 87],  # 17.20s
        [90, 81, 87, 84, 87, 90],  # 17.30s
        [84, 84, 90, 84, 87, 90],  # 17.30s
        [87, 81, 87, 84, 84, 90],  # 17.10s
    ]
    fpat = frame_patterns[rotation_offset % len(frame_patterns)]

    eligible_folders = []
    for folder in folder_order:
        if folder in DARK_WALNUT_FOLDERS and (
            tset["b1"]["tag_group"] in LIGHT_WOOD_TEXT_GROUPS
            or tset["b2"]["tag_group"] in LIGHT_WOOD_TEXT_GROUPS
        ):
            continue
        cmap = CLIP_CATALOG.get(folder, {})
        avail_items = [(c, meta) for c, meta in cmap.items() if c not in forbidden and cau_hinh.has_clip(folder, c)]
        if len(avail_items) < 6:
            continue
        if rotation_offset > 0:
            shift = (rotation_offset * 5) % len(avail_items)
            avail_items = avail_items[shift:] + avail_items[:shift]
        eligible_folders.append((folder, avail_items))

    to_warm = [
        (folder, cname, dur_s)
        for folder, avail_items in eligible_folders
        for cname, (dur_s, _ctags) in avail_items
    ]
    _ensure_motion_profiles_parallel(to_warm)

    for strict_moving_only in (True, False):
        best_match = None  # (cost_tuple, folder, shots)

        for folder, avail_items in eligible_folders:
            clip_windows: dict[tuple[str, int], tuple[int, float, bool, float]] = {}
            rot_pos = {cname: idx for idx, (cname, _) in enumerate(avail_items)}

            for cname, (dur_s, _ctags) in avail_items:
                p_cnt, _last_ord = clip_stats.get(cname, (0, -1))
                prof = get_clip_motion_profile(folder, cname, dur_s=dur_s, persist=False)
                for s_idx in range(6):
                    tf = fpat[s_idx]
                    mkey = (cname, tf, p_cnt)
                    if mkey not in _WINDOW_MEMO:
                        _WINDOW_MEMO[mkey] = find_best_motion_window(prof, dur_s, tf / 30.0, variant_idx=p_cnt)
                    clip_windows[(cname, s_idx)] = _WINDOW_MEMO[mkey]

            slot_candidates = []
            possible = True
            for s_idx, req_tags in enumerate(required_slots):
                scored_cands = []
                for c, (_, ctags) in avail_items:
                    _st_us, _spd, is_mov, _sc = clip_windows[(c, s_idx)]
                    if strict_moving_only and not is_mov:
                        continue
                    if req_tags[0] in ctags:
                        tag_rank = 0
                    elif any(t in ctags for t in req_tags):
                        tag_rank = 1
                    else:
                        continue
                    p_cnt, last_ord = clip_stats.get(c, (0, -1))
                    # Cooldown penalty if clip was just used in the last 30 videos (recent 3 batches)
                    is_recent = 1 if (last_ord >= 0 and current_video_order - last_ord < 30) else 0
                    # Moving clips first -> least play_count -> non-recent -> primary tag -> oldest last_order!
                    cand_key = (0 if is_mov else 1, p_cnt, is_recent, tag_rank, last_ord, rot_pos[c])
                    scored_cands.append((cand_key, c))
                if not scored_cands:
                    possible = False
                    break
                scored_cands.sort(key=lambda x: x[0])
                slot_candidates.append((s_idx, req_tags, [c for _, c in scored_cands]))
            if not possible:
                continue

            order = sorted(range(6), key=lambda k: len(slot_candidates[k][2]))
            chosen = [None] * 6
            taken = set()
            ord_hist: dict[int, int] = {}

            # First try max_same_prev_video = 1 (every reused clip comes from a DIFFERENT old video -> 100% brand-new 6-shot montage!),
            # relaxing to 2 or 6 only when a small shoot folder had only 2-3 videos total.
            matched_ok = False
            for max_same_old in (1, 2, 6):
                chosen = [None] * 6
                taken.clear()
                ord_hist.clear()

                def backtrack(pos: int) -> bool:
                    if pos == 6:
                        return True
                    k = order[pos]
                    for c in slot_candidates[k][2]:
                        if c in taken:
                            continue
                        _pc, lo = clip_stats.get(c, (0, -1))
                        if lo >= 0 and ord_hist.get(lo, 0) >= max_same_old:
                            continue
                        taken.add(c)
                        chosen[k] = c
                        if lo >= 0:
                            ord_hist[lo] = ord_hist.get(lo, 0) + 1
                        if backtrack(pos + 1):
                            return True
                        if lo >= 0:
                            ord_hist[lo] -= 1
                        chosen[k] = None
                        taken.remove(c)
                    return False

                if backtrack(0):
                    matched_ok = True
                    break

            if matched_ok:
                shots = []
                moving_count = 0
                static_seq = 0
                total_play_cnt = 0
                zero_use_cnt = 0
                recent_cnt = 0
                max_last_ord = -1
                sum_last_ord = 0

                for s_idx, cname in enumerate(chosen):
                    src_start, spd, is_mov, _sc = clip_windows[(cname, s_idx)]
                    tgt_frames = fpat[s_idx]
                    p_cnt, last_ord = clip_stats.get(cname, (0, -1))
                    total_play_cnt += p_cnt
                    if p_cnt == 0:
                        zero_use_cnt += 1
                    if last_ord >= 0 and current_video_order - last_ord < 30:
                        recent_cnt += 1
                    if last_ord > max_last_ord:
                        max_last_ord = last_ord
                    sum_last_ord += max(0, last_ord)
                    if is_mov:
                        moving_count += 1
                        zoom_mode = None
                    else:
                        zoom_mode = "in" if (rotation_offset + static_seq) % 2 == 0 else "out"
                        static_seq += 1
                    shots.append((cname, src_start, tgt_frames, spd, zoom_mode))

                # Cost tuple (lower is better):
                # 1) Most moving clips (-moving_count)
                # 2) Distinct shoot folders within this batch (f_counts.get(folder, 0))
                # 3) Avoid clips used in recent 30 videos (recent_cnt), while rewarding >=3 brand-new 0-use clips
                # 4) Least total previous uses + oldest historical videos first (total_play_cnt * 25 + sum_last_ord // 6)
                effective_freshness = total_play_cnt * 25 + recent_cnt * 60 + (sum_last_ord // 6) - zero_use_cnt * 15
                cost = (
                    -moving_count,
                    f_counts.get(folder, 0),
                    effective_freshness,
                    max_last_ord,
                )
                if best_match is None or cost < best_match[0]:
                    best_match = (cost, folder, shots)
                    if moving_count == 6 and total_play_cnt == 0 and f_counts.get(folder, 0) == 0:
                        return folder, shots

        if best_match is not None:
            return best_match[1], best_match[2]

    return None


class NotEnoughSource(RuntimeError):
    def __init__(self, possible: int, wanted: int):
        self.possible = possible
        super().__init__(
            f"Source chỉ đủ dựng {possible}/{wanted} video mà không lặp clip. "
            + (f"Chạy lại với --count {possible}, hoặc thêm" if possible else "Cần thêm")
            + " clip. Mỗi video cần 6 clip CÙNG một buổi quay, đủ nhãn cho ba phần: toàn cảnh/kệ mở, cận gỗ/thép, đồ bày trên kệ."
        )


def generate_semantic_video_plans(
    count: int,
    start_stt: int,
    primary_subfolder: str,
    already_used_clips: set[str] | dict[str, int | tuple[int, int]],
    already_used_songs: set[str] | dict[str, int],
    existing_total_videos: int | None = None,
    already_used_text_triples: set[tuple[str, str, str]] | None = None,
) -> list[dict]:
    """
    Sinh `count` kịch bản video hoàn chỉnh:
    - Dựa trên tổng số video đã có trong project (`existing_total_videos`):
      0..9 dùng Bộ 1..10; từ video thứ 11 trở đi tự động xào trộn 720 tổ hợp ('xào đi xào lại') không trùng tổ hợp cũ.
    - Không lặp lại bất kỳ cụm text nào của video ngay trước đó.
    - Xoay vòng kho nhạc theo số lần đã dùng ít nhất trước.
    - Mỗi cụm text đều ghép đúng cảnh quay mang nhãn hình ảnh tương ứng, chống trùng lặp clip tối đa.
    """
    # Buổi quay của riêng máy này trước, rồi các buổi có sẵn trong code. Clip không có trên máy này bị bỏ qua.
    order = ([primary_subfolder] if primary_subfolder else []) + LOCAL_SESSIONS + list(CLIP_CATALOG)
    folder_order = [f for f in dict.fromkeys(order) if f in CLIP_CATALOG]
    clip_stats = _normalize_clip_stats(already_used_clips)
    batch_used_clips: set[str] = set()
    batch_folder_counts: dict[str, int] = {}
    used_triples = set(already_used_text_triples or set())
    base_seq_offset = existing_total_videos if existing_total_videos is not None else (start_stt - 1)

    raw_songs = already_used_songs if isinstance(already_used_songs, dict) else {s: (1, 0) for s in already_used_songs}
    song_stats: dict[str, tuple[int, int]] = {}
    for k, v in raw_songs.items():
        if isinstance(v, (tuple, list)) and len(v) >= 2:
            song_stats[k] = (int(v[0]), int(v[1]))
        else:
            song_stats[k] = (int(v), 0)

    # Cooldown phải tính trên cùng một thước đếm với lịch sử (thứ tự video trên timeline), không theo tổng số
    # Subproject: user xóa bớt hoặc gộp thêm compound là hai con số này lệch nhau.
    last_orders = [lo for _, lo in list(clip_stats.values()) + list(song_stats.values())]
    order_base = max(last_orders, default=base_seq_offset - 1) + 1

    preferred_songs = [
        "Kệ_Xinh_Nhà_Sáng.mp3",
        "Góc_Nhỏ_Bình_Yên.mp3",
        "Góc_Xinh_Gọn_Gàng.mp3",
        "Góc_Nhà_Bừng_Sáng.mp3",
        "Kệ_Xinh_Lên_Level.mp3",
        "Nắng_Sớm_Bên_Hiên.mp3",
        "Gọn_Gàng_Tinh_Tế.mp3",
        "Góc_Nhỏ_Đầy_Nắng.mp3",
        "Nhà_Thêm_Mê.mp3",
        "Gọn_gàng_từng_centimet.mp3",
        "Góc_Nhỏ_Rạng_Rỡ.mp3",
        "Góc_Nhỏ_Xinh_Tươi.mp3",
        "Góc_Nhỏ_Cực_Đỉnh.mp3",
        "Góc_Nhỏ_Niềm_Vui_Lớn.mp3",
        "Ceramic_Sunlight.mp3",
        "Walnut_and_Soft_Light.mp3",
    ]
    disk_songs = list(cau_hinh.songs())
    ordered_songs = [s for s in preferred_songs if s in disk_songs] + [s for s in disk_songs if s not in preferred_songs]

    def _song_sort_key(s: str):
        pc, lo = song_stats.get(s, (0, -1))
        if pc == 0:
            return (0, 0, 0, -1, ordered_songs.index(s))
        is_recent_song = 1 if (lo >= 0 and order_base - lo < 15) else 0
        return (1, is_recent_song, pc, lo, ordered_songs.index(s))

    avail_songs = sorted(ordered_songs, key=_song_sort_key)

    plans = []
    remix_cursor = max(10, base_seq_offset)
    prev_groups = set()
    cycle_num = 0

    for i in range(count):
        seq_idx = base_seq_offset + i
        chosen_pair = None
        rot = base_seq_offset + i + cycle_num

        if seq_idx < 10:
            tset = get_remixed_text_set(seq_idx)
            matched = select_matched_shots_for_text(
                tset,
                clip_stats,
                folder_order,
                rotation_offset=rot,
                batch_used_clips=batch_used_clips,
                batch_folder_counts=batch_folder_counts,
                current_video_order=order_base + i,
            )
            if matched is not None:
                chosen_pair = (tset, matched[0], matched[1])

        while chosen_pair is None:
            for attempt in range(len(_ALL_720_TRIPLES)):
                cand_tset = get_remixed_text_set(remix_cursor + attempt)
                triple_sig = (
                    cand_tset["b1"]["title"],
                    cand_tset["b2"]["title"],
                    cand_tset["b3"]["title"],
                )
                if len(used_triples) < len(_ALL_720_TRIPLES) and triple_sig in used_triples:
                    continue
                cur_groups = {
                    cand_tset["b1"]["tag_group"],
                    cand_tset["b2"]["tag_group"],
                    cand_tset["b3"]["tag_group"],
                }
                if prev_groups and (cur_groups & prev_groups):
                    continue
                matched = select_matched_shots_for_text(
                    cand_tset,
                    clip_stats,
                    folder_order,
                    rotation_offset=rot,
                    batch_used_clips=batch_used_clips,
                    batch_folder_counts=batch_folder_counts,
                    current_video_order=order_base + i,
                )
                if matched is not None:
                    remix_cursor = remix_cursor + attempt + 1
                    chosen_pair = (cand_tset, matched[0], matched[1])
                    used_triples.add(triple_sig)
                    break
            if chosen_pair is None:
                if prev_groups:  # nới điều kiện "không trùng nhóm chữ với video liền trước" rồi thử lại
                    prev_groups = set()
                    continue
                raise NotEnoughSource(len(plans), count)

        tset, folder, shots = chosen_pair
        prev_groups = {tset["b1"]["tag_group"], tset["b2"]["tag_group"], tset["b3"]["tag_group"]}
        batch_folder_counts[folder] = batch_folder_counts.get(folder, 0) + 1
        for s in shots:
            cname = s[0]
            batch_used_clips.add(cname)
            old_cnt, _ = clip_stats.get(cname, (0, -1))
            clip_stats[cname] = (old_cnt + 1, order_base + i)

        music_name = avail_songs[i % len(avail_songs)]
        plans.append(
            {
                "subfolder": folder,
                "music": music_name,
                "text_set": tset,
                "shots": shots,
            }
        )

    return plans
