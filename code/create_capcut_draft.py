#!/usr/bin/env python3
"""
Dựng hàng loạt video kệ gỗ Beemi thành Subproject (Compound Clip) trong 1 project CapCut Desktop. Chạy trên Mac và Windows.

    python create_capcut_draft.py --count 10

Thứ tự: kiểm tra máy -> xin CapCut tắt -> sao lưu -> dựng -> audit -> mở lại CapCut. Lỗi ở đâu cũng tự khôi phục.
Đường dẫn và những gì riêng của từng máy nằm trong cau_hinh.py / cau_hinh.json.
"""

import argparse
import array
import copy
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import uuid
from pathlib import Path

import cau_hinh
from audit import run_audit
from cau_hinh import MAIN_FILE, SAMPLE, json_path
from music_level import MUSIC_TARGET_LUFS, background_volume, measure_lufs
from cau_hinh import capcut_running
from project_backup import atomic_write_text, create_snapshot, discard_new_project, restore_snapshot
from beemi_text_and_catalog import (
    PRODUCT_TEXT_SETS,
    evaluate_motion_window,
    find_best_motion_window,
    generate_semantic_video_plans,
    get_clip_motion_profile,
)


# Học từ project mẫu do CapCut trên chính máy này tạo ra (kiem_tra_may.py), không ghi cứng theo máy khác
ADJUST_EFFECT_RES_ID = SAMPLE.get("adjust_resource_id") or "7501974767453474064"
ADJUST_BUNDLE_PATH = SAMPLE.get("adjust_path", "")
ADJUST_LUMI_HUB_PATH = SAMPLE.get("adjust_lumi_hub_path", "")
LUT_JSON_PATH = SAMPLE.get("lut_json_path", "")
SUBDRAFT_PLACEHOLDER = "##_subdraft_placeholder_536E1D01-0D97-4295-AA34-0CC47A957B82_##"
DRAFTPATH_PLACEHOLDER = "##_draftpath_placeholder_0E685133-18CE-45ED-8CB8-2904A212EC80_##"
EMPTY_PLATFORM = {
    "app_id": 0,
    "app_source": "",
    "app_version": "",
    "device_id": "",
    "hard_disk_id": "",
    "mac_address": "",
    "os": "",
    "os_version": "",
}

class ProjectSafetyError(RuntimeError):
    """Dừng lại thay vì ghi đè khi không chắc đã đọc được dữ liệu cũ."""


def load_json_strict(path: Path) -> dict:
    """Đọc hỏng thì DỪNG. (Bản cũ bỏ qua lỗi rồi ghi đè project chỉ còn đợt mới.)"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ProjectSafetyError(f"Không đọc được {path.name}, dừng để tránh ghi đè mất video cũ: {e}") from e


def copy_atomic(src: Path, dst: Path) -> None:
    """Chép qua file tạm: rút ổ rời giữa chừng không để lại clip cụt trong Resources/."""
    tmp = dst.with_name(dst.name + ".part")
    shutil.copyfile(src, tmp)  # không chép quyền truy cập: ổ nguồn chỉ đọc sẽ làm file trong project bị khóa ghi
    if tmp.stat().st_size != src.stat().st_size:
        tmp.unlink()
        raise ProjectSafetyError(f"Chép {src.name} chưa đủ dung lượng")
    os.replace(tmp, dst)


def fit_source_window(start_us: int, tgt_dur_us: int, spd: float, clip_dur_us: int) -> tuple[int, int, float]:
    """Trả về (start, src_dur, speed) luôn nằm gọn trong clip. Clip ngắn hơn cảnh vài frame thì phát chậm lại một chút."""
    src_dur_us = int(round(tgt_dur_us * spd))
    if src_dur_us > clip_dur_us:
        return 0, clip_dur_us, clip_dur_us / tgt_dur_us
    return max(0, min(start_us, clip_dur_us - src_dur_us)), src_dur_us, spd


def quit_capcut(timeout_s: int = 60) -> None:
    """Xin CapCut tự tắt và chờ. Không ép tắt: lúc CapCut đang lưu có thể làm hỏng project."""
    if not capcut_running():
        return
    print("Đang xin CapCut tắt...")
    cau_hinh.ask_capcut_to_quit()
    for _ in range(timeout_s * 2):
        if not capcut_running():
            print("CapCut đã tắt.")
            return
        time.sleep(0.5)
    raise ProjectSafetyError("CapCut chưa tắt (đang export hoặc đang hỏi lưu?). Hãy tự tắt CapCut rồi chạy lại.")


def new_uuid() -> str:
    return str(uuid.uuid4()).upper()


def new_lower_uuid() -> str:
    return str(uuid.uuid4()).lower()


def frames_to_us(frames: int, fps: int = 30) -> int:
    return int(round(frames * 1_000_000 / fps))


def slugify_ascii(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", ascii_str).strip("_")


def detect_audio_start_us(audio_path: Path, target_dur_s: float = 18.0, variant_idx: int = 0) -> int:
    """
    Phân tích đường cong âm lượng RMS (mỗi 0.25s) toàn bài nhạc để chọn đúng cửa sổ `target_dur_s` giây
    có tiếng rõ ràng, đầy đặn từ đầu đến cuối — loại bỏ hoàn toàn đoạn câm, intro nhỏ đầu bài và outro tắt dần cuối bài.
    Khi `variant_idx >= 1` trên bài nhạc dài, tự động chọn đoạn cao trào khác cách đoạn trước >= 18s (nếu có).
    """
    try:
        sr = 8000
        bucket = sr // 4  # 0.25s
        raw = subprocess.check_output(
            [
                cau_hinh.FFMPEG,
                "-v", "error",
                "-i", str(audio_path),
                "-ac", "1",
                "-ar", str(sr),
                "-f", "s16le",
                "-",
            ]
        )
        samples = array.array("h")
        samples.frombytes(raw)
        n_b = len(samples) // bucket
        if n_b < 8:
            return 0
        dbs = []
        for i in range(n_b):
            chunk = samples[i * bucket : (i + 1) * bucket]
            rms = math.sqrt(sum(x * x for x in chunk) / len(chunk)) / 32768.0
            dbs.append(20.0 * math.log10(max(rms, 1e-6)))

        dur_s = len(samples) / sr
        win = min(len(dbs), max(16, int(math.ceil(target_dur_s * 4))))
        sorted_dbs = sorted(dbs)
        p75 = sorted_dbs[int(0.75 * len(sorted_dbs))]
        thresh = max(p75 - 5.0, -24.0)

        loud_idx = [i for i, d in enumerate(dbs) if d >= thresh]
        first_loud = loud_idx[0] * 0.25 if loud_idx else 0.0
        last_loud = (loud_idx[-1] + 1) * 0.25 if loud_idx else dur_s

        scored_windows = []
        max_start_idx = max(0, len(dbs) - win)
        for s in range(0, max_start_idx + 1):
            sub = dbs[s : s + win]
            intro_min = min(sub[:8])
            outro_min = min(sub[-8:])
            overall_min = min(sub)
            mean_db = sum(sub) / len(sub)
            margin_pen = 0.0
            if dur_s >= target_dur_s + 10.0:
                if s * 0.25 < max(2.0, first_loud):
                    margin_pen -= 15.0
                if (s + win) * 0.25 > min(dur_s - 4.0, last_loud):
                    margin_pen -= 15.0
            sc = mean_db + 0.6 * intro_min + 0.6 * outro_min + 0.4 * overall_min + margin_pen
            scored_windows.append((sc, s))

        scored_windows.sort(key=lambda x: x[0], reverse=True)
        best_s = scored_windows[0][1]
        if variant_idx >= 1 and len(scored_windows) > 1:
            distinct_s = []
            min_gap_b = max(40, win)  # >= 18s separation
            for sc, s in scored_windows:
                if sc < scored_windows[0][0] - 4.0:
                    break
                if all(abs(s - prev_s) >= min_gap_b for prev_s in distinct_s):
                    distinct_s.append(s)
            if len(distinct_s) >= 2:
                best_s = distinct_s[variant_idx % len(distinct_s)]

        start_s = best_s * 0.25
        max_safe_s = max(0.0, dur_s - target_dur_s - 0.1)
        return int(round(min(start_s, max_safe_s) * 1_000_000))
    except Exception:
        return 0


def probe_media(path: Path) -> dict:
    out = subprocess.check_output(
        [
            cau_hinh.FFPROBE,
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        text=True,
        encoding="utf-8",
    )
    data = json.loads(out)
    dur_us = int(round(float(data.get("format", {}).get("duration", 0)) * 1_000_000))
    vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    astream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {
        "duration_us": dur_us,
        "width": int(vstream.get("width", 0) or 0),
        "height": int(vstream.get("height", 0) or 0),
        "has_audio": astream is not None,
        "size_bytes": path.stat().st_size,
    }


def measure_post_lut_yavg(clip_path: Path, sample_sec: float = 1.0) -> float:
    try:
        proc = subprocess.run(
            [
                cau_hinh.FFMPEG,
                "-ss", f"{sample_sec:.2f}",
                "-i", str(clip_path),
                "-frames:v", "1",
                "-vf", f"scale=360:640,{cau_hinh.lut_filter()},format=yuv420p,signalstats,metadata=mode=print",
                "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        m = re.search(r"lavfi\.signalstats\.YAVG=([0-9.]+)", proc.stderr)
        if m:
            return float(m.group(1))
    except Exception:
        pass
    return 160.0


def empty_materials_dict() -> dict:
    return {
        "ai_text_effects": [],
        "ai_translates": [],
        "audio_balances": [],
        "audio_effects": [],
        "audio_fades": [],
        "audio_pannings": [],
        "audio_pitch_shifts": [],
        "audio_track_indexes": [],
        "audios": [],
        "beats": [],
        "canvases": [],
        "chromas": [],
        "color_curves": [],
        "common_mask": [],
        "digital_human_model_dressing": [],
        "digital_humans": [],
        "drafts": [],
        "effects": [],
        "flowers": [],
        "green_screens": [],
        "handwrites": [],
        "hsl": [],
        "hsl_curves": [],
        "images": [],
        "log_color_wheels": [],
        "loudnesses": [],
        "manual_beautys": [],
        "manual_deformations": [],
        "material_animations": [],
        "material_colors": [],
        "multi_language_refs": [],
        "placeholder_infos": [],
        "placeholders": [],
        "plugin_effects": [],
        "primary_color_wheels": [],
        "realtime_denoises": [],
        "shapes": [],
        "smart_crops": [],
        "smart_relights": [],
        "sound_channel_mappings": [],
        "speeds": [],
        "stickers": [],
        "tail_leaders": [],
        "text_templates": [],
        "texts": [],
        "time_marks": [],
        "transitions": [],
        "video_effects": [],
        "video_radius": [],
        "video_shadows": [],
        "video_strokes": [],
        "video_trackings": [],
        "videos": [],
        "vocal_beautifys": [],
        "vocal_separations": [],
    }


def make_video_material(mat_id: str, local_mat_id: str, path: Path, info: dict, is_photo: bool = False, extra_type_option: int = 0, custom_name: str = None) -> dict:
    return {
        "id": mat_id,
        "unique_id": uuid.uuid4().hex if (not is_photo and path.name) else "",
        "type": "photo" if is_photo else "video",
        "duration": 10_800_000_000 if is_photo else info["duration_us"],
        "path": json_path(path) if path.name else "",
        "media_path": "",
        "local_id": "",
        "has_audio": False if is_photo else info["has_audio"],
        "reverse_path": "",
        "intensifies_path": "",
        "reverse_intensifies_path": "",
        "intensifies_audio_path": "",
        "cartoon_path": "",
        "width": info["width"],
        "height": info["height"],
        "category_id": "",
        "category_name": "local" if path.name else "",
        "material_id": "",
        "material_name": custom_name if custom_name is not None else path.name,
        "material_url": "",
        "crop": {
            "upper_left_x": 0.0,
            "upper_left_y": 0.0,
            "upper_right_x": 1.0,
            "upper_right_y": 0.0,
            "lower_left_x": 0.0,
            "lower_left_y": 1.0,
            "lower_right_x": 1.0,
            "lower_right_y": 1.0,
        },
        "crop_ratio": "free",
        "audio_fade": None,
        "crop_scale": 1.0,
        "extra_type_option": extra_type_option,
        "stable": {"stable_level": 0, "matrix_path": "", "time_range": {"start": 0, "duration": 0}},
        "matting": {
            "flag": 0,
            "path": "",
            "interactiveTime": [],
            "has_use_quick_brush": False,
            "strokes": [],
            "has_use_quick_eraser": False,
            "expansion": 0,
            "feather": 0,
            "reverse": False,
            "custom_matting_id": "",
            "enable_matting_stroke": False,
            "is_clould": False,
            "mask_video_path": "",
            "cloud_product_fps": 0.0,
        },
        "source": 0,
        "source_platform": 0,
        "formula_id": "",
        "check_flag": 62978047,
        "video_algorithm": {
            "algorithms": [],
            "time_range": None,
            "path": "",
            "gameplay_configs": [],
            "ai_in_painting_config": [],
            "complement_frame_config": None,
            "motion_blur_config": None,
            "deflicker": None,
            "noise_reduction": None,
            "quality_enhance": None,
            "super_resolution": None,
            "ai_background_configs": [],
            "smart_complement_frame": None,
            "aigc_generate": None,
            "aigc_generate_list": [],
            "mouth_shape_driver": None,
            "ai_expression_driven": None,
            "ai_motion_driven": None,
            "image_interpretation": None,
            "story_video_modify_video_config": {
                "task_id": "",
                "is_overwrite_last_video": False,
                "tracker_task_id": "",
                "generate_id": "",
                "generate_card_id": "",
            },
            "skip_algorithm_index": [],
        },
        "is_unified_beauty_mode": False,
        "is_set_beauty_mode": False,
        "object_locked": None,
        "smart_motion": None,
        "multi_camera_info": None,
        "freeze": None,
        "picture_from": "none",
        "picture_set_category_id": "",
        "picture_set_category_name": "",
        "team_id": "",
        "local_material_id": local_mat_id,
        "origin_material_id": "",
        "request_id": "",
        "has_sound_separated": False,
        "is_text_edit_overdub": False,
        "is_ai_generate_content": False,
        "is_video_copilot_aigc_content": False,
        "aigc_type": "none",
        "is_copyright": False,
        "aigc_history_id": "",
        "aigc_item_id": "",
        "local_material_from": "",
        "smart_match_info": None,
        "beauty_face_preset_infos": [],
        "beauty_body_preset_id": "",
        "beauty_face_auto_preset": {"preset_id": "", "name": "", "rate_map": "", "scene": ""},
        "beauty_face_auto_preset_infos": [],
        "beauty_body_auto_preset": None,
        "live_photo_timestamp": -1,
        "live_photo_cover_path": "",
        "content_feature_info": None,
        "corner_pin": None,
        "surface_trackings": [],
        "video_mask_stroke": {
            "resource_id": "",
            "path": "",
            "type": "",
            "color": "",
            "size": 0.0,
            "alpha": 0.0,
            "distance": 0.0,
            "texture": 0.0,
            "horizontal_shift": 0.0,
            "vertical_shift": 0.0,
        },
        "video_mask_shadow": {
            "resource_id": "",
            "path": "",
            "color": "",
            "alpha": 0.0,
            "blur": 0.0,
            "distance": 0.0,
            "angle": 0.0,
        },
        "pre_applied_vip_materials": [],
        "workflow_node_id": "",
    }


def attach_video_extra_materials(materials: dict, speed_val: float = 1.0) -> list:
    spd_id = new_uuid()
    ph_id = new_uuid()
    canv_id = new_uuid()
    scm_id = new_uuid()
    mc_id = new_uuid()
    vs_id = new_uuid()

    materials["speeds"].append({"id": spd_id, "type": "speed", "mode": 0, "speed": speed_val, "curve_speed": None})
    materials["placeholder_infos"].append(
        {"id": ph_id, "type": "placeholder_info", "meta_type": "none", "res_path": "", "res_text": "", "error_path": "", "error_text": ""}
    )
    materials["canvases"].append(
        {"id": canv_id, "type": "canvas_color", "color": "", "blur": 0.0, "image": "", "album_image": "", "image_id": "", "image_name": "", "source_platform": 0, "team_id": ""}
    )
    materials["sound_channel_mappings"].append(
        {"id": scm_id, "type": "", "audio_channel_mapping": 0, "is_config_open": False}
    )
    materials["material_colors"].append(
        {"id": mc_id, "is_color_clip": False, "is_gradient": False, "solid_color": "", "gradient_colors": [], "gradient_percents": [], "gradient_angle": 90.0, "width": 0.0, "height": 0.0}
    )
    materials["vocal_separations"].append(
        {"id": vs_id, "type": "vocal_separation", "choice": 0, "removed_sounds": [], "time_range": None, "production_path": "", "final_algorithm": "", "enter_from": ""}
    )
    return [spd_id, ph_id, canv_id, scm_id, mc_id, vs_id]


def make_zoom_keyframes(
    src_start_us: int,
    src_dur_us: int,
    zoom_mode: str,
    tx: float = 0.0,
    ty: float = 0.0,
    zoom_scale: float = 1.16,
) -> tuple[float, list[dict]]:
    """
    Tạo bộ 4 track Keyframe Transform chuẩn CapCut 9.5.0 (KFTypePositionX, KFTypePositionY, KFTypeScaleX, KFTypeRotation)
    trong hệ tọa độ `source_timerange` [src_start_us .. src_start_us + src_dur_us]:
    - zoom_mode == "in" : phóng to mượt từ 1.00 -> 1.16
    - zoom_mode == "out": thu nhỏ mượt từ 1.16 -> 1.00
    """
    t0 = int(src_start_us)
    t1 = int(src_start_us + max(33_333, src_dur_us - 33_333))
    if zoom_mode == "out":
        s0, s1 = float(zoom_scale), 1.0
    else:
        s0, s1 = 1.0, float(zoom_scale)

    def _kf_track(prop_type: str, v0: float, v1: float) -> dict:
        return {
            "id": new_uuid(),
            "material_id": "",
            "property_type": prop_type,
            "keyframe_list": [
                {
                    "id": new_uuid(),
                    "curveType": "Line",
                    "time_offset": t0,
                    "left_control": {"x": 0.0, "y": 0.0},
                    "right_control": {"x": 0.0, "y": 0.0},
                    "values": [v0],
                    "string_value": "",
                    "graphID": "",
                },
                {
                    "id": new_uuid(),
                    "curveType": "Line",
                    "time_offset": t1,
                    "left_control": {"x": 0.0, "y": 0.0},
                    "right_control": {"x": 0.0, "y": 0.0},
                    "values": [v1],
                    "string_value": "",
                    "graphID": "",
                },
            ],
        }

    kfs = [
        _kf_track("KFTypePositionX", tx, tx),
        _kf_track("KFTypePositionY", ty, ty),
        _kf_track("KFTypeScaleX", s0, s1),
        _kf_track("KFTypeRotation", 0.0, 0.0),
    ]
    return s1, kfs


def make_video_segment(
    mat_id: str,
    extra_refs: list,
    src_start_us: int,
    src_dur_us: int,
    tgt_start_us: int,
    tgt_dur_us: int,
    speed_val: float = 1.0,
    volume: float = 0.0,
    scale_xy: float = 1.0,
    tx: float = 0.0,
    ty: float = 0.0,
    render_index: int = 0,
    track_render_index: int = 0,
    enable_lut: bool = True,
    enable_adjust: bool = True,
    hdr_on: bool = True,
    zoom_mode: str | None = None,
) -> dict:
    common_kfs = []
    final_scale = scale_xy
    if zoom_mode in ("in", "out"):
        final_scale, common_kfs = make_zoom_keyframes(
            src_start_us=src_start_us,
            src_dur_us=src_dur_us,
            zoom_mode=zoom_mode,
            tx=tx,
            ty=ty,
        )
    return {
        "id": new_uuid(),
        "source_timerange": {"start": src_start_us, "duration": src_dur_us},
        "target_timerange": {"start": tgt_start_us, "duration": tgt_dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": speed_val,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": volume,
        "last_nonzero_volume": 1.0,
        "clip": {
            "scale": {"x": final_scale, "y": final_scale},
            "rotation": 0.0,
            "transform": {"x": tx, "y": ty},
            "flip": {"vertical": False, "horizontal": False},
            "alpha": 1.0,
        },
        "uniform_scale": {"on": True, "value": 1.0},
        "material_id": mat_id,
        "extra_material_refs": extra_refs,
        "render_index": render_index,
        "keyframe_refs": [],
        "enable_lut": enable_lut,
        "enable_adjust": enable_adjust,
        "enable_hsl": False,
        "visible": True,
        "group_id": "",
        "enable_color_curves": True,
        "enable_hsl_curves": True,
        "track_render_index": track_render_index,
        "hdr_settings": {"mode": 1, "intensity": 1.0, "nits": 1000} if hdr_on else None,
        "hdr_vivid_settings": None,
        "enable_color_wheels": True,
        "track_attribute": 0,
        "is_placeholder": False,
        "template_id": "",
        "enable_smart_color_adjust": False,
        "template_scene": "default",
        "common_keyframes": common_kfs,
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0, "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_adjust_mask": False,
        "raw_segment_id": "",
        "lyric_keyframes": None,
        "enable_video_mask": True,
        "digital_human_template_group_id": "",
        "color_correct_alg_result": "",
        "source": "segmentsourcenormal",
        "enable_mask_stroke": False,
        "enable_mask_shadow": False,
        "enable_color_adjust_pro": False,
        "segment_color_tag": "",
    }


def _make_base_effect_dict(eff_type: str, value: float, version: str, sub_type: str = "none") -> dict:
    learned = SAMPLE.get("effects", {}).get(eff_type)
    if learned:  # đúng cấu trúc mà CapCut trên máy này ghi ra
        return {**copy.deepcopy(learned), "id": new_uuid(), "value": value}
    return {
        "id": new_uuid(),
        "effect_id": ADJUST_EFFECT_RES_ID,
        "resource_id": ADJUST_EFFECT_RES_ID,
        "third_resource_id": "",
        "name": "",
        "report_name": "",
        "type": eff_type,
        "sub_type": sub_type,
        "path": ADJUST_BUNDLE_PATH,
        "value": value,
        "visible": True,
        "item_effect_type": 0,
        "category_id": "",
        "category_name": "",
        "category_key": "",
        "sub_category_id": "",
        "sub_category_name": "",
        "platform": "all",
        "apply_target_type": 0,
        "source_platform": 1,
        "version": version,
        "adjust_params": [],
        "time_range": None,
        "formula_id": "",
        "enable_skin_tone_correction": False,
        "algorithm_artifact_path": "",
        "intensity_key": "",
        "face_adjust_params": [],
        "exclusion_group": [],
        "panel_id": "",
        "bloom_params": None,
        "request_id": "",
        "color_match_info": {"target_feature_path": "", "source_feature_path": "", "target_image_path": ""},
        "multi_language_current": "",
        "lumi_hub_path": ADJUST_LUMI_HUB_PATH,
        "covering_relation_change": 0,
        "beauty_face_auto_preset_id": "",
        "beauty_body_auto_preset_id": "",
        "beauty_face_auto_retouch_info": {"face_id": [], "beauty_face_auto_retouch_id": ""},
        "smart_color_mode": 0,
        "is_from_intelligent_quality": False,
    }


def _make_adjust_hsl_dict() -> dict:
    return {
        "id": new_uuid(),
        "constant_material_id": new_uuid(),
        "hsl_color_type": 1,
        "hue": 0,
        "saturation": 0,
        "lightness": 0,
        "interacting": True,
        "version": "1",
        "path": ADJUST_BUNDLE_PATH,
        "type": "hsl",
        "lumi_hub_path": ADJUST_LUMI_HUB_PATH,
        "custom_color": "#FFE64444",
        "resource_id": "",
        "source_platform": 0,
    }


def _make_adjust_segment_shell(ph_id: str, extra_refs: list, tgt_start_us: int, tgt_dur_us: int, render_index: int, track_render_index: int) -> dict:
    return {
        "id": new_uuid(),
        "source_timerange": None,
        "target_timerange": {"start": tgt_start_us, "duration": tgt_dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": 1.0,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": 1.0,
        "last_nonzero_volume": 1.0,
        "clip": None,
        "uniform_scale": None,
        "material_id": ph_id,
        "extra_material_refs": extra_refs,
        "render_index": render_index,
        "keyframe_refs": [],
        "enable_lut": True,
        "enable_adjust": True,
        "enable_hsl": True,
        "visible": True,
        "group_id": "",
        "enable_color_curves": True,
        "enable_hsl_curves": True,
        "track_render_index": track_render_index,
        "hdr_settings": None,
        "hdr_vivid_settings": None,
        "enable_color_wheels": True,
        "track_attribute": 0,
        "is_placeholder": False,
        "template_id": "",
        "enable_smart_color_adjust": False,
        "template_scene": "default",
        "common_keyframes": [],
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0, "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_adjust_mask": True,
        "raw_segment_id": "",
        "lyric_keyframes": None,
        "enable_video_mask": True,
        "digital_human_template_group_id": "",
        "color_correct_alg_result": "",
        "source": "segmentsourcenormal",
        "enable_mask_stroke": False,
        "enable_mask_shadow": False,
        "enable_color_adjust_pro": False,
        "segment_color_tag": "",
    }


def make_color_adjust_segment(
    materials: dict,
    tgt_start_us: int,
    tgt_dur_us: int,
    brightness: float = 0.0,
    contrast: float = 0.20,
    saturation: float = 0.0,
    sharpen: float = 0.25,
    highlight: float = 0.0,
    temperature: float = 0.0,
    track_render_index: int = 1,
) -> dict:
    ph_id = new_uuid()
    materials["placeholders"].append({"id": ph_id, "name": "Adjust2", "type": "adjust", "material_resource_id": ""})

    eff_list = [
        _make_base_effect_dict("brightness", brightness, "v2", sub_type="none"),
        _make_base_effect_dict("contrast", contrast, "v3", sub_type="none"),
        _make_base_effect_dict("saturation", saturation, "v1", sub_type="none"),
        _make_base_effect_dict("sharpen", sharpen, "v1", sub_type="none"),
        _make_base_effect_dict("highlight", highlight, "v3", sub_type="none"),
        _make_base_effect_dict("temperature", temperature, "v3", sub_type="none"),
    ]
    refs = []
    for e in eff_list:
        materials["effects"].append(e)
        refs.append(e["id"])

    hsl_item = _make_adjust_hsl_dict()
    materials["hsl"].append(hsl_item)
    refs.append(hsl_item["id"])

    return _make_adjust_segment_shell(
        ph_id=ph_id,
        extra_refs=refs,
        tgt_start_us=tgt_start_us,
        tgt_dur_us=tgt_dur_us,
        render_index=1,
        track_render_index=track_render_index,
    )


def make_lut_adjust_segment(
    materials: dict,
    tgt_start_us: int,
    tgt_dur_us: int,
    lut_intensity: float = 1.0,
    track_render_index: int = 2,
) -> dict:
    ph_id = new_uuid()
    materials["placeholders"].append({"id": ph_id, "name": "Adjust1", "type": "adjust", "material_resource_id": ""})

    lut_eff_id = new_uuid()
    lut_eff = {
        **copy.deepcopy(SAMPLE.get("effects", {}).get("lut") or {}),
        "id": lut_eff_id,
        "effect_id": "",
        "resource_id": ADJUST_EFFECT_RES_ID,
        "third_resource_id": "",
        "name": cau_hinh.LUT.name,
        "report_name": "",
        "type": "lut",
        "sub_type": "none",
        "path": LUT_JSON_PATH,
        "value": lut_intensity,
        "visible": True,
        "item_effect_type": 0,
        "category_id": "",
        "category_name": "",
        "category_key": "",
        "sub_category_id": "",
        "sub_category_name": "",
        "platform": "all",
        "apply_target_type": 0,
        "source_platform": 0,
        "version": "",
        "adjust_params": [],
        "time_range": None,
        "formula_id": "",
        "enable_skin_tone_correction": False,
        "algorithm_artifact_path": "",
        "intensity_key": "",
        "face_adjust_params": [],
        "exclusion_group": [],
        "panel_id": "",
        "bloom_params": None,
        "request_id": "",
        "color_match_info": {"target_feature_path": "", "source_feature_path": "", "target_image_path": ""},
        "multi_language_current": "",
        "lumi_hub_path": ADJUST_LUMI_HUB_PATH,
        "covering_relation_change": 0,
        "beauty_face_auto_preset_id": "",
        "beauty_body_auto_preset_id": "",
        "beauty_face_auto_retouch_info": {"face_id": [], "beauty_face_auto_retouch_id": ""},
        "smart_color_mode": 0,
        "is_from_intelligent_quality": False,
    }
    materials["effects"].append(lut_eff)

    hsl_item = _make_adjust_hsl_dict()
    materials["hsl"].append(hsl_item)

    return _make_adjust_segment_shell(
        ph_id=ph_id,
        extra_refs=[lut_eff_id, hsl_item["id"]],
        tgt_start_us=tgt_start_us,
        tgt_dur_us=tgt_dur_us,
        render_index=0,
        track_render_index=track_render_index,
    )


def make_text_material_and_segment(
    materials: dict,
    full_text: str,
    style_ranges: list,
    tgt_start_us: int,
    tgt_dur_us: int,
    tx: float,
    ty: float,
    track_render_index: int = 4,
) -> dict:
    font_path = SAMPLE.get("font_path", "")
    styles_payload = []
    for sr in style_ranges:
        styles_payload.append(
            {
                "bold": sr.get("bold", True),
                "italic": sr.get("italic", True),
                "fill": {
                    "alpha": 1.0,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1.0, "color": [1.0, 1.0, 1.0]},
                    },
                },
                "font": {"id": "", "path": font_path},
                "strokes": [
                    {
                        "alpha": 1.0,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1.0, "color": [0.0, 0.0, 0.0]},
                        },
                        "width": 0.08,
                    }
                ],
                "range": sr["range"],
                "size": sr["size"],
            }
        )

    content_str = json.dumps({"styles": styles_payload, "text": full_text}, ensure_ascii=False, separators=(",", ":"))
    mat_id = new_uuid()
    base_size = style_ranges[0]["size"]

    text_mat = {
        "recognize_task_id": "",
        "id": mat_id,
        "name": "",
        "recognize_text": "",
        "recognize_model": "",
        "punc_model": "",
        "type": "text",
        "content": content_str,
        "base_content": content_str,
        "words": {"start_time": [], "end_time": [], "text": []},
        "current_words": {"start_time": [], "end_time": [], "text": []},
        "global_alpha": 1.0,
        "combo_info": {"text_templates": []},
        "caption_template_info": {
            "resource_id": "",
            "third_resource_id": "",
            "resource_name": "",
            "category_id": "",
            "category_name": "",
            "effect_id": "",
            "request_id": "",
            "path": "",
            "is_new": False,
            "source_platform": 0,
        },
        "layer_weight": 1,
        "letter_spacing": 0.0,
        "text_curve": None,
        "text_loop_on_path": False,
        "offset_on_path": 0.0,
        "enable_path_typesetting": False,
        "text_exceeds_path_process_type": 0,
        "text_typesetting_paths": None,
        "text_typesetting_paths_file": "",
        "text_typesetting_path_index": 0,
        "line_spacing": 0.04,
        "has_shadow": True,
        "shadow_color": "#000000",
        "shadow_alpha": 0.85,
        "shadow_smoothing": 0.45,
        "shadow_distance": 5.0,
        "shadow_point": {"x": 0.6363961030678928, "y": -0.6363961030678927},
        "shadow_angle": -45.0,
        "shadow_thickness_projection_enable": False,
        "shadow_thickness_projection_angle": 0.0,
        "shadow_thickness_projection_distance": 0.0,
        "border_alpha": 1.0,
        "border_color": "#000000",
        "border_width": 0.08,
        "border_mode": 0,
        "style_name": "",
        "text_color": "#FFFFFF",
        "text_alpha": 1.0,
        "font_name": "",
        "font_title": "none",
        "font_size": base_size,
        "font_path": font_path,
        "font_id": "",
        "font_resource_id": "",
        "initial_scale": 1.0,
        "font_url": "",
        "typesetting": 0,
        "alignment": 1,
        "line_feed": 1,
        "use_effect_default_color": False,
        "is_rich_text": True,
        "shape_clip_x": False,
        "shape_clip_y": False,
        "ktv_color": "",
        "text_to_audio_ids": [],
        "bold_width": 0.008,
        "italic_degree": 10,
        "underline": False,
        "underline_width": 0.05,
        "underline_offset": 0.22,
        "sub_type": 0,
        "check_flag": 47,
        "text_size": 30,
        "font_category_name": "",
        "font_source_platform": 0,
        "font_third_resource_id": "",
        "font_category_id": "",
        "add_type": 0,
        "operation_type": 0,
        "recognize_type": 0,
        "fonts": [],
        "background_color": "",
        "background_alpha": 1.0,
        "background_style": 0,
        "background_round_radius": 0.0,
        "background_width": 0.14,
        "background_height": 0.14,
        "background_vertical_offset": 0.0,
        "background_horizontal_offset": 0.0,
        "background_fill": "",
        "single_char_bg_enable": False,
        "single_char_bg_color": "",
        "single_char_bg_alpha": 1.0,
        "single_char_bg_round_radius": 0.3,
        "single_char_bg_width": 0.0,
        "single_char_bg_height": 0.0,
        "single_char_bg_vertical_offset": 0.0,
        "single_char_bg_horizontal_offset": 0.0,
        "font_team_id": "",
        "tts_auto_update": False,
        "text_preset_resource_id": "",
        "group_id": "",
        "preset_id": "",
        "preset_name": "",
        "preset_category": "",
        "preset_category_id": "",
        "preset_index": 0,
        "preset_has_set_alignment": False,
        "force_apply_line_max_width": False,
        "language": "vi-VN",
        "relevance_segment": [],
        "original_size": [],
        "fixed_width": -1.0,
        "fixed_height": -1.0,
        "autoAdaptCanvasEnabled": False,
        "line_max_width": 0.86,
        "oneline_cutoff": False,
        "cutoff_postfix": "",
        "subtitle_template_original_fontsize": 0.0,
        "subtitle_keywords": {"range": []},
        "inner_padding": -1.0,
        "multi_language_current": "none",
        "source_from": "",
        "is_lyric_effect": False,
        "lyric_group_id": "",
        "lyrics_template": {
            "resource_id": "",
            "resource_name": "",
            "panel": "",
            "effect_id": "",
            "path": "",
            "category_id": "",
            "category_name": "",
            "request_id": "",
        },
        "is_batch_replace": False,
        "is_words_linear": False,
        "ssml_content": "",
        "subtitle_keywords_config": None,
        "sub_template_id": -1,
        "translate_original_text": "",
    }
    materials["texts"].append(text_mat)

    anim_id = new_uuid()
    materials["material_animations"].append(
        {"id": anim_id, "type": "sticker_animation", "animations": [], "multi_language_current": "none"}
    )

    return {
        "id": new_uuid(),
        "source_timerange": None,
        "target_timerange": {"start": tgt_start_us, "duration": tgt_dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": 1.0,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": 1.0,
        "last_nonzero_volume": 1.0,
        "clip": {
            "scale": {"x": 1.0, "y": 1.0},
            "rotation": 0.0,
            "transform": {"x": tx, "y": ty},
            "flip": {"vertical": False, "horizontal": False},
            "alpha": 1.0,
        },
        "uniform_scale": {"on": True, "value": 1.0},
        "material_id": mat_id,
        "extra_material_refs": [anim_id],
        "render_index": 14000,
        "keyframe_refs": [],
        "enable_lut": False,
        "enable_adjust": False,
        "enable_hsl": False,
        "visible": True,
        "group_id": "",
        "enable_color_curves": True,
        "enable_hsl_curves": True,
        "track_render_index": track_render_index,
        "hdr_settings": None,
        "hdr_vivid_settings": None,
        "enable_color_wheels": True,
        "track_attribute": 0,
        "is_placeholder": False,
        "template_id": "",
        "enable_smart_color_adjust": False,
        "template_scene": "default",
        "common_keyframes": [],
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0, "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_adjust_mask": False,
        "raw_segment_id": "",
        "lyric_keyframes": None,
        "enable_video_mask": True,
        "digital_human_template_group_id": "",
        "color_correct_alg_result": "",
        "source": "segmentsourcenormal",
        "enable_mask_stroke": False,
        "enable_mask_shadow": False,
        "enable_color_adjust_pro": False,
        "segment_color_tag": "",
    }


def make_audio_material_and_segment(
    materials: dict,
    audio_path: Path,
    display_name: str,
    local_mat_id: str,
    full_dur_us: int,
    src_start_us: int,
    tgt_dur_us: int,
    volume: float = 0.8,
    fade_in_us: int = 300_000,
    fade_out_us: int = 1_500_000,
    track_render_index: int = 5,
) -> dict:
    mat_id = new_uuid()
    materials["audios"].append(
        {
            "id": mat_id,
            "unique_id": uuid.uuid4().hex,
            "type": "music",
            "name": display_name,
            "duration": full_dur_us,
            "path": json_path(audio_path),
            "category_name": "local",
            "wave_points": [],
            "music_id": "",
            "app_id": 0,
            "text_id": "",
            "tone_type": "",
            "source_platform": 0,
            "video_id": "",
            "effect_id": "",
            "resource_id": "",
            "third_resource_id": "",
            "category_id": "",
            "intensifies_path": "",
            "formula_id": "",
            "check_flag": 1,
            "team_id": "",
            "local_material_id": local_mat_id,
            "tone_speaker": "",
            "mock_tone_speaker": "",
            "tone_effect_id": "",
            "tone_effect_name": "",
            "tone_platform": "",
            "cloned_model_type": "",
            "tone_category_id": "",
            "tone_category_name": "",
            "tone_second_category_id": "",
            "tone_second_category_name": "",
            "tone_emotion_name_key": "",
            "tone_emotion_style": "",
            "tone_emotion_role": "",
            "tone_emotion_selection": "",
            "tone_emotion_scale": 0.0,
            "moyin_emotion": "",
            "request_id": "",
            "query": "",
            "search_id": "",
            "sound_separate_type": "",
            "is_text_edit_overdub": False,
            "is_ugc": False,
            "is_ai_clone_tone": False,
            "is_ai_clone_tone_post": False,
            "source_from": "",
            "copyright_limit_type": "none",
            "aigc_history_id": "",
            "aigc_item_id": "",
            "music_source": "local",
            "pgc_id": "",
            "pgc_name": "",
            "similiar_music_info": {"original_song_id": "", "original_song_name": ""},
            "ai_music_type": 0,
            "ai_music_enter_from": "",
            "lyric_type": 0,
            "tts_task_id": "",
            "tts_generate_scene": "",
            "ai_music_generate_scene": 0,
            "tts_benefit_info": {"benefit_type": "none", "benefit_log_id": "", "benefit_log_extra": "", "benefit_amount": -1},
            "tts_language_info": None,
        }
    )

    spd_id = new_uuid()
    ph_id = new_uuid()
    beat_id = new_uuid()
    scm_id = new_uuid()
    vs_id = new_uuid()
    fade_id = new_uuid()

    materials["speeds"].append({"id": spd_id, "type": "speed", "mode": 0, "speed": 1.0, "curve_speed": None})
    materials["placeholder_infos"].append(
        {"id": ph_id, "type": "placeholder_info", "meta_type": "none", "res_path": "", "res_text": "", "error_path": "", "error_text": ""}
    )
    materials["beats"].append(
        {
            "id": beat_id,
            "type": "beats",
            "enable_ai_beats": False,
            "gear": 404,
            "gear_count": 0,
            "mode": 404,
            "user_beats": [],
            "user_delete_ai_beats": None,
            "ai_beats": {"melody_url": "", "melody_path": "", "beats_url": "", "beats_path": "", "melody_percents": [0.0], "beat_speed_infos": []},
        }
    )
    materials["sound_channel_mappings"].append(
        {"id": scm_id, "type": "none", "audio_channel_mapping": 0, "is_config_open": False}
    )
    materials["vocal_separations"].append(
        {"id": vs_id, "type": "vocal_separation", "choice": 0, "removed_sounds": [], "time_range": None, "production_path": "", "final_algorithm": "", "enter_from": ""}
    )
    materials["audio_fades"].append(
        {"id": fade_id, "fade_in_duration": fade_in_us, "fade_out_duration": fade_out_us, "fade_type": 0, "type": "audio_fade"}
    )

    return {
        "id": new_uuid(),
        "source_timerange": {"start": src_start_us, "duration": tgt_dur_us},
        "target_timerange": {"start": 0, "duration": tgt_dur_us},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": 1.0,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": volume,
        "last_nonzero_volume": volume,
        "clip": None,
        "uniform_scale": None,
        "material_id": mat_id,
        "extra_material_refs": [spd_id, ph_id, beat_id, scm_id, vs_id, fade_id],
        "render_index": 0,
        "keyframe_refs": [],
        "enable_lut": False,
        "enable_adjust": False,
        "enable_hsl": False,
        "visible": True,
        "group_id": "",
        "enable_color_curves": True,
        "enable_hsl_curves": True,
        "track_render_index": track_render_index,
        "hdr_settings": None,
        "hdr_vivid_settings": None,
        "enable_color_wheels": True,
        "track_attribute": 0,
        "is_placeholder": False,
        "template_id": "",
        "enable_smart_color_adjust": False,
        "template_scene": "default",
        "common_keyframes": [],
        "caption_info": None,
        "responsive_layout": {"enable": False, "target_follow": "", "size_layout": 0, "horizontal_pos_layout": 0, "vertical_pos_layout": 0},
        "enable_color_match_adjust": False,
        "enable_color_correct_adjust": False,
        "enable_adjust_mask": False,
        "raw_segment_id": "",
        "lyric_keyframes": None,
        "enable_video_mask": True,
        "digital_human_template_group_id": "",
        "color_correct_alg_result": "",
        "source": "segmentsourcenormal",
        "enable_mask_stroke": False,
        "enable_mask_shadow": False,
        "enable_color_adjust_pro": False,
        "segment_color_tag": "",
    }


def build_single_video_timeline(
    skeleton_info: dict,
    timeline_id: str,
    timeline_name: str,
    shot_plan: list,
    session: str,
    music_filename: str,
    logo_in_draft: Path,
    logo_local_id: str,
    logo_info: dict,
    resources_dir: Path,
    staged_media_registry: dict,
    now_sec: int,
    now_us: int,
    text_set: dict | None = None,
    music_lufs: float = MUSIC_TARGET_LUFS,
) -> tuple[dict, Path, int]:
    """Builds a complete 6-track timeline dict (inner draft for a Subproject or Main timeline)."""
    t_info = copy.deepcopy(skeleton_info)
    materials = empty_materials_dict()

    video_segments = []
    cur_frame = 0
    first_clip_path = None
    sub_bytes = 0

    static_zoom_counter = 0
    for shot_tuple in shot_plan:
        clip_name, src_start_us, tgt_frames, spd = shot_tuple[:4]
        zoom_mode = shot_tuple[4] if len(shot_tuple) >= 5 else None

        raw_cpath = cau_hinh.raw_clip(session, clip_name)  # None khi ổ nguồn không cắm nhưng clip đã có trong project
        staged_cpath = resources_dir / clip_name
        if raw_cpath is not None and (not staged_cpath.exists() or staged_cpath.stat().st_size != raw_cpath.stat().st_size):
            copy_atomic(raw_cpath, staged_cpath)
        if not staged_cpath.exists():
            raise ProjectSafetyError(f"Không tìm thấy clip {clip_name} (buổi quay {session})")
        if first_clip_path is None:
            first_clip_path = staged_cpath

        if json_path(staged_cpath) not in staged_media_registry:
            minfo = probe_media(staged_cpath)
            local_mat_id = new_lower_uuid()
            staged_media_registry[json_path(staged_cpath)] = {
                "info": minfo,
                "local_id": local_mat_id,
                "meta": {
                    "ai_group_type": "",
                    "create_time": now_sec,
                    "duration": minfo["duration_us"],
                    "enter_from": 0,
                    "extra_info": staged_cpath.name,
                    "file_Path": json_path(staged_cpath),
                    "height": minfo["height"],
                    "id": local_mat_id,
                    "import_time": now_sec,
                    "import_time_ms": now_us,
                    "item_source": 1,
                    "material_color_tag": "",
                    "md5": "",
                    "metetype": "video",
                    "roughcut_time_range": {"duration": minfo["duration_us"], "start": 0},
                    "sub_time_range": {"duration": -1, "start": -1},
                    "type": 0,
                    "width": minfo["width"],
                },
            }
        reg = staged_media_registry[json_path(staged_cpath)]
        minfo = reg["info"]
        local_mat_id = reg["local_id"]
        sub_bytes += minfo["size_bytes"]

        tgt_start_us = frames_to_us(cur_frame)
        cur_frame += tgt_frames
        tgt_end_us = frames_to_us(cur_frame)
        tgt_dur_us = tgt_end_us - tgt_start_us
        src_start_us, src_dur_us, spd = fit_source_window(src_start_us, tgt_dur_us, spd, minfo["duration_us"])

        # Kiểm tra trực tiếp chuyển động trong đoạn cắt [src_start_us .. src_start_us + src_dur_us]:
        # Nếu đoạn hiện tại đứng im / khựng tay máy, tự động dời sang cửa sổ đang chuyển động của clip;
        # nếu cả clip đều đứng im trên tripod thì BẮT BUỘC gắn Keyframe Zoom In / Zoom Out!
        clip_dur_s = minfo["duration_us"] / 1e6
        mprof = get_clip_motion_profile(staged_cpath, clip_name, dur_s=clip_dur_s)
        win_moving, _, _, _ = evaluate_motion_window(mprof.get("mads", []), src_start_us / 1e6, src_dur_us / 1e6)
        if not win_moving and zoom_mode is None:
            best_st_us, best_spd, best_is_mov, _ = find_best_motion_window(mprof, clip_dur_s, tgt_dur_us / 1e6)
            if best_is_mov:
                src_start_us, src_dur_us, spd = fit_source_window(best_st_us, tgt_dur_us, best_spd, minfo["duration_us"])
                # Đo lại trên đúng đoạn cuối cùng: nếu vẫn khựng thì gắn zoom (cùng tiêu chí với audit.py)
                best_is_mov = evaluate_motion_window(mprof.get("mads", []), src_start_us / 1e6, src_dur_us / 1e6)[0]
            if not best_is_mov:
                zoom_mode = "in" if static_zoom_counter % 2 == 0 else "out"
                static_zoom_counter += 1
        elif zoom_mode in ("in", "out"):
            static_zoom_counter += 1

        mat_id = new_uuid()
        materials["videos"].append(make_video_material(mat_id, local_mat_id, staged_cpath, minfo, is_photo=False))
        extra_refs = attach_video_extra_materials(materials, speed_val=spd)

        video_segments.append(
            make_video_segment(
                mat_id=mat_id,
                extra_refs=extra_refs,
                src_start_us=src_start_us,
                src_dur_us=src_dur_us,
                tgt_start_us=tgt_start_us,
                tgt_dur_us=tgt_dur_us,
                speed_val=spd,
                volume=0.0,
                scale_xy=1.0,
                tx=0.0,
                ty=0.0,
                render_index=0,
                track_render_index=0,
                zoom_mode=zoom_mode,
            )
        )

    total_duration_us = frames_to_us(cur_frame)

    # Track 1: Adjust2 (Lower Adjustment Layer - per-clip auto brightness/exposure under LUT)
    lower_adjust_segments = []
    for idx, vseg in enumerate(video_segments):
        cpath = Path(materials["videos"][idx]["path"])
        sample_s = (vseg["source_timerange"]["start"] + vseg["source_timerange"]["duration"] * 0.5) / 1e6
        yavg = measure_post_lut_yavg(cpath, sample_sec=sample_s)
        auto_bright = 0.0
        auto_high = 0.0
        if yavg < 152.0:
            auto_bright = round(min(0.28, max(0.0, (162.0 - yavg) / 160.0)), 3)
        elif yavg > 175.0:
            auto_bright = round(max(-0.22, min(0.0, (162.0 - yavg) / 180.0)), 3)
            auto_high = -0.15
        lower_adjust_segments.append(
            make_color_adjust_segment(
                materials=materials,
                tgt_start_us=vseg["target_timerange"]["start"],
                tgt_dur_us=vseg["target_timerange"]["duration"],
                brightness=auto_bright,
                contrast=0.20,
                saturation=0.0,
                sharpen=0.25,
                highlight=auto_high,
                temperature=0.0,
                track_render_index=1,
            )
        )

    # Track 2: Adjust1 (Upper Adjustment Layer - DJI OSMO Pocket 3 D-Log M to Rec.709 V1.cube)
    upper_lut_segment = make_lut_adjust_segment(
        materials=materials,
        tgt_start_us=0,
        tgt_dur_us=total_duration_us,
        lut_intensity=1.0,
        track_render_index=2,
    )

    # Track 3: Beemi Logo (above LUT & Adjust, unaffected by LUT)
    logo_mat_id = new_uuid()
    materials["videos"].append(make_video_material(logo_mat_id, logo_local_id, logo_in_draft, logo_info, is_photo=True))
    logo_extra_refs = attach_video_extra_materials(materials, speed_val=1.0)
    logo_segment = make_video_segment(
        mat_id=logo_mat_id,
        extra_refs=logo_extra_refs,
        src_start_us=0,
        src_dur_us=total_duration_us,
        tgt_start_us=0,
        tgt_dur_us=total_duration_us,
        speed_val=1.0,
        volume=1.0,
        scale_xy=0.22,
        tx=0.70,
        ty=-0.86,
        render_index=3,
        track_render_index=3,
        enable_lut=False,
        enable_adjust=False,
    )

    # Track 4: 3 Styled Text Blocks (matched 1-to-1 with Shot 1-2, Shot 3-4, Shot 5-6)
    active_tset = text_set or PRODUCT_TEXT_SETS[0]
    s2_start_frame = shot_plan[0][2] + shot_plan[1][2]  # exact start frame of Shot 3 (b2 build/material feature)
    s4_end_frame = sum(x[2] for x in shot_plan[:4])     # exact start frame of Shot 5 (b3 practical use-case)

    t1_line1 = active_tset["b1"]["title"] + "\n"
    t1_line2 = active_tset["b1"]["body"]
    t1_str = t1_line1 + t1_line2
    t1_body_bold = bool(active_tset["b1"].get("body_bold", False))
    t1_seg = make_text_material_and_segment(
        materials=materials,
        full_text=t1_str,
        style_ranges=[
            {"range": [0, len(t1_line1)], "size": 9.0, "bold": True, "italic": True},
            {"range": [len(t1_line1), len(t1_str)], "size": 9.0 if t1_body_bold else 8.0, "bold": t1_body_bold, "italic": True},
        ],
        tgt_start_us=frames_to_us(6),
        tgt_dur_us=frames_to_us(max(90, s2_start_frame - 12) - 6),
        tx=0.0,
        ty=0.08,
        track_render_index=4,
    )

    t2_line1 = active_tset["b2"]["title"] + "\n"
    t2_line2 = active_tset["b2"]["body"]
    t2_str = t2_line1 + t2_line2
    t2_seg = make_text_material_and_segment(
        materials=materials,
        full_text=t2_str,
        style_ranges=[
            {"range": [0, len(t2_line1)], "size": 9.0, "bold": True, "italic": True},
            {"range": [len(t2_line1), len(t2_str)], "size": 7.8, "bold": False, "italic": True},
        ],
        tgt_start_us=frames_to_us(s2_start_frame),
        tgt_dur_us=frames_to_us(max(90, s4_end_frame - 12 - s2_start_frame)),
        tx=0.0,
        ty=0.05,
        track_render_index=4,
    )

    t3_line1 = active_tset["b3"]["title"] + "\n"
    t3_line2 = active_tset["b3"]["body"]
    t3_str = t3_line1 + t3_line2
    t3_seg = make_text_material_and_segment(
        materials=materials,
        full_text=t3_str,
        style_ranges=[
            {"range": [0, len(t3_line1)], "size": 10.5, "bold": True, "italic": True},
            {"range": [len(t3_line1), len(t3_str)], "size": 6.5, "bold": False, "italic": True},
        ],
        tgt_start_us=frames_to_us(s4_end_frame - 6),
        tgt_dur_us=frames_to_us(cur_frame - 6 - (s4_end_frame - 6)),
        tx=0.0,
        ty=-0.52,
        track_render_index=4,
    )

    # Track 5: nhạc nền
    music_src_path = cau_hinh.songs()[music_filename]
    music_display_name = unicodedata.normalize("NFC", music_src_path.stem)
    staged_music = resources_dir / f"bgm_{slugify_ascii(music_display_name)}.mp3"
    if not staged_music.exists():
        copy_atomic(music_src_path, staged_music)

    if json_path(staged_music) not in staged_media_registry:
        m_info = probe_media(staged_music)
        m_local_id = new_lower_uuid()
        staged_media_registry[json_path(staged_music)] = {
            "info": m_info,
            "local_id": m_local_id,
            "start_us": None,
            "meta": {
                "ai_group_type": "",
                "create_time": now_sec,
                "duration": m_info["duration_us"],
                "enter_from": 0,
                "extra_info": music_display_name + ".mp3",
                "file_Path": json_path(staged_music),
                "height": 0,
                "id": m_local_id,
                "import_time": now_sec,
                "import_time_ms": now_us,
                "item_source": 1,
                "material_color_tag": "",
                "md5": "",
                "metetype": "music",
                "roughcut_time_range": {"duration": m_info["duration_us"], "start": 0},
                "sub_time_range": {"duration": -1, "start": -1},
                "type": 0,
                "width": 0,
            },
        }
    m_reg = staged_media_registry[json_path(staged_music)]
    if m_reg.get("start_us") is None:
        m_reg["start_us"] = detect_audio_start_us(staged_music, target_dur_s=total_duration_us / 1e6, variant_idx=now_sec % 3)
    sub_bytes += m_reg["info"]["size_bytes"]

    # Nhạc chỉ là nền: đo đúng đoạn sẽ dùng rồi hạ về cùng một mức, không đặt cứng một con số cho mọi bài
    music_volume = background_volume(measure_lufs(staged_music, m_reg["start_us"], total_duration_us), music_lufs)

    audio_seg = make_audio_material_and_segment(
        materials=materials,
        audio_path=staged_music,
        display_name=music_display_name,
        local_mat_id=m_reg["local_id"],
        full_dur_us=m_reg["info"]["duration_us"],
        src_start_us=m_reg["start_us"],
        tgt_dur_us=total_duration_us,
        volume=music_volume,
        fade_in_us=150_000,
        fade_out_us=1_200_000,
        track_render_index=5,
    )

    tracks = [
        {"id": new_uuid(), "type": "video", "segments": video_segments, "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
        {"id": new_uuid(), "type": "adjust", "segments": lower_adjust_segments, "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
        {"id": new_uuid(), "type": "adjust", "segments": [upper_lut_segment], "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
        {"id": new_uuid(), "type": "video", "segments": [logo_segment], "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
        {"id": new_uuid(), "type": "text", "segments": [t1_seg, t2_seg, t3_seg], "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
        {"id": new_uuid(), "type": "audio", "segments": [audio_seg], "flag": 0, "attribute": 0, "name": "", "is_default_name": True},
    ]

    t_info["id"] = timeline_id
    t_info["name"] = timeline_name
    t_info["duration"] = total_duration_us
    t_info["fps"] = 30.0
    t_info["config"]["adjust_max_index"] = 3
    t_info["config"]["maintrack_adsorb"] = False
    t_info["canvas_config"] = {"ratio": "custom", "width": 1080, "height": 1920, "background": None}
    t_info["tracks"] = tracks
    t_info["materials"] = materials

    return t_info, first_clip_path, sub_bytes


def wrap_timeline_as_subproject(
    skeleton_info: dict,
    inner_draft: dict,
    sub_id: str,
    sub_name: str,
    first_clip_path: Path,
    subdraft_root: Path,
    create_sec: int,
    import_ms: int,
) -> tuple[dict, str]:
    """Creates subdraft/<sub_id>/{draft_content.json, sub_draft_config.json, draft_cover.jpg} and returns (type=18 meta entry, combination_id)."""
    sub_dir = subdraft_root / sub_id
    sub_dir.mkdir(parents=True, exist_ok=True)
    dur_us = inner_draft["duration"]

    inner_clean = copy.deepcopy(inner_draft)
    inner_clean["last_modified_platform"] = copy.deepcopy(EMPTY_PLATFORM)

    outer = copy.deepcopy(skeleton_info)
    outer_mats = empty_materials_dict()

    comb_id = new_uuid()
    draft_mat_id = new_uuid()
    outer_mats["drafts"].append(
        {
            "aimusic_mv_template_info": None,
            "category_id": "",
            "category_name": "",
            "combination_id": comb_id,
            "combination_type": "none",
            "draft": inner_clean,
            "draft_config_path": f"{SUBDRAFT_PLACEHOLDER}/sub_draft_config.json",
            "draft_cover_path": f"{SUBDRAFT_PLACEHOLDER}/draft_cover.jpg",
            "draft_file_path": f"{SUBDRAFT_PLACEHOLDER}/draft_content.json",
            "formula_id": "",
            "id": draft_mat_id,
            "name": "",
            "precompile_combination": False,
            "type": "combination",
        }
    )

    outer_vid_id = new_uuid()
    outer_mats["videos"].append(
        make_video_material(
            mat_id=outer_vid_id,
            local_mat_id="",
            path=Path(""),
            info={"duration_us": dur_us, "width": 1080, "height": 1920, "has_audio": True},
            is_photo=False,
            extra_type_option=2,
            custom_name=sub_name,
        )
    )
    extra_refs = [draft_mat_id] + attach_video_extra_materials(outer_mats, speed_val=1.0)
    outer_seg = make_video_segment(
        mat_id=outer_vid_id,
        extra_refs=extra_refs,
        src_start_us=0,
        src_dur_us=dur_us,
        tgt_start_us=0,
        tgt_dur_us=dur_us,
        speed_val=1.0,
        volume=1.0,
        scale_xy=1.0,
        tx=0.0,
        ty=0.0,
        render_index=0,
        track_render_index=0,
        hdr_on=False,
    )

    outer["id"] = new_uuid()
    outer["name"] = ""
    outer["duration"] = 0
    outer["color_space"] = -1
    outer["render_index_track_mode_on"] = False
    outer["platform"] = copy.deepcopy(EMPTY_PLATFORM)
    outer["last_modified_platform"] = copy.deepcopy(EMPTY_PLATFORM)
    outer["canvas_config"] = {"background": None, "height": 0, "ratio": "original", "width": 0}
    outer["materials"] = outer_mats
    outer["tracks"] = [
        {
            "id": new_uuid(),
            "type": "video",
            "segments": [outer_seg],
            "flag": 0,
            "attribute": 0,
            "name": "",
            "is_default_name": True,
        }
    ]

    (sub_dir / "draft_content.json").write_text(json.dumps(outer, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    subprocess.run(
        [
            cau_hinh.FFMPEG,
            "-y", "-v", "error",
            "-ss", "1.0",
            "-i", str(first_clip_path),
            "-frames:v", "1",
            "-vf", f"scale=180:320,{cau_hinh.lut_filter()}",
            "-q:v", "4",
            str(sub_dir / "draft_cover.jpg"),
        ],
        check=True,
    )

    sub_cfg = {
        "audio_path": "",
        "cover_height": 320,
        "cover_path": "draft_cover.jpg",
        "cover_width": 180,
        "create_time": create_sec,
        "draft_json_file": "draft_content.json",
        "id": sub_id,
        "import_time_ms": import_ms,
        "is_from_multi_timeline": False,
        "is_from_sub_draft": True,
        "name": sub_name,
        "project_id": sub_id,
        "rough_cut_duration": dur_us,
        "rough_cut_start": 0,
        "source": "timeline",
        "type": "video",
    }
    (sub_dir / "sub_draft_config.json").write_text(json.dumps(sub_cfg, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    meta_entry = {
        "ai_group_type": "",
        "create_time": create_sec,
        "duration": dur_us,
        "enter_from": 0,
        "extra_info": sub_name,
        "file_Path": f"./subdraft/{sub_id}/sub_draft_config.json",
        "height": 0,
        "id": new_uuid(),
        "import_time": create_sec,
        "import_time_ms": import_ms,
        "item_source": 1,
        "material_color_tag": "",
        "md5": "",
        "metetype": "combination",
        "roughcut_time_range": {"duration": dur_us, "start": 0},
        "sub_time_range": {"duration": -1, "start": -1},
        "type": 18,
        "width": 0,
    }
    return meta_entry, comb_id


def append_compound_clip_to_main_timeline(
    main_materials: dict,
    main_segments: list,
    inner_draft: dict,
    sub_id: str,
    sub_name: str,
    combination_id: str,
    tgt_start_us: int,
    layer_index: int = 0,
) -> int:
    """Equivalent to selecting all layers of a finished video on Timeline and pressing Option+G ('Create compound clip (subproject)'), leaving it on the Main Timeline."""
    dur_us = inner_draft["duration"]
    inner_copy = copy.deepcopy(inner_draft)
    inner_copy["last_modified_platform"] = copy.deepcopy(EMPTY_PLATFORM)

    draft_mat_id = new_uuid()
    main_materials["drafts"].append(
        {
            "id": draft_mat_id,
            "type": "combination",
            "name": "",
            "category_id": "",
            "category_name": "",
            "formula_id": "",
            "combination_id": combination_id,
            "combination_type": "none",
            "aimusic_mv_template_info": None,
            "precompile_combination": False,
            "draft": inner_copy,
            "draft_file_path": f"{DRAFTPATH_PLACEHOLDER}/subdraft/{sub_id}/draft_content.json",
            "draft_cover_path": f"{DRAFTPATH_PLACEHOLDER}/subdraft/{sub_id}/draft_cover.jpg",
            "draft_config_path": f"{DRAFTPATH_PLACEHOLDER}/subdraft/{sub_id}/sub_draft_config.json",
        }
    )

    vid_mat_id = new_uuid()
    vid_mat = make_video_material(
        mat_id=vid_mat_id,
        local_mat_id="",
        path=Path(""),
        info={"duration_us": dur_us, "width": 1080, "height": 1920, "has_audio": True},
        is_photo=False,
        extra_type_option=2,
        custom_name=sub_name,
    )
    vid_mat["is_copyright"] = True
    main_materials["videos"].append(vid_mat)

    extra_refs = [draft_mat_id] + attach_video_extra_materials(main_materials, speed_val=1.0)
    seg = make_video_segment(
        mat_id=vid_mat_id,
        extra_refs=extra_refs,
        src_start_us=0,
        src_dur_us=dur_us,
        tgt_start_us=tgt_start_us,
        tgt_dur_us=dur_us,
        speed_val=1.0,
        volume=1.0,
        scale_xy=1.0,
        tx=0.0,
        ty=0.0,
        render_index=layer_index,
        track_render_index=layer_index,
        enable_lut=True,
        enable_adjust=True,
        hdr_on=True,
    )
    seg["last_nonzero_volume"] = 1.0
    main_segments.append(seg)
    return tgt_start_us + dur_us


def collect_existing_usage(subdraft_dir: Path) -> tuple[dict[str, tuple[int, int]], dict, set]:
    """
    Quét lịch sử sử dụng trên Timeline chính (theo đúng thứ tự Layer #1 -> Layer mới nhất) và subdraft/*:
    Trả về:
      - clip_usage: {clip_name: (play_count, last_video_order)} để ưu tiên clip mới 0 lần dùng, sau đó đến clip cũ xa nhất.
      - song_counts: {song_filename: play_count}
      - used_triples: set((title1, title2, title3))
    """
    clip_usage: dict[str, tuple[int, int]] = {}
    song_counts: dict[str, tuple[int, int]] = {}
    used_triples: set[tuple[str, str, str]] = set()
    seen_subdraft_ids: set[str] = set()
    vid_order = 0

    draft_dir = subdraft_dir.parent
    tl_info_path = draft_dir / MAIN_FILE
    proj_meta_path = draft_dir / "Timelines" / "project.json"
    if proj_meta_path.exists():
        try:
            active_tl_id = json.loads(proj_meta_path.read_text(encoding="utf-8")).get("main_timeline_id", "")
            cand_tl = draft_dir / "Timelines" / active_tl_id / MAIN_FILE
            if active_tl_id and cand_tl.exists():
                tl_info_path = cand_tl
        except Exception:
            pass

    if tl_info_path.exists():
        try:
            tl_info = json.loads(tl_info_path.read_text(encoding="utf-8"))
            draft_map = {d["id"]: d for d in tl_info.get("materials", {}).get("drafts", [])}

            def flat_videos(tracks: list, depth: int = 0):
                """Duyệt cả video đã bị user gộp thêm lớp compound bên ngoài."""
                for tr in tracks:
                    for seg in tr.get("segments", []):
                        d = next((draft_map[e] for e in seg.get("extra_material_refs", []) if e in draft_map), None)
                        if d and "draft" in d:
                            nested = list(flat_videos(d["draft"].get("tracks", []), depth + 1)) if depth < 5 else []
                            yield from nested or [d["draft"]]

            for inner in flat_videos(tl_info.get("tracks", [])):
                if inner:
                    if inner.get("id"):
                        seen_subdraft_ids.add(inner["id"])
                    for v in inner.get("materials", {}).get("videos", []):
                        p = v.get("path", "")
                        if p and Path(p).suffix.lower() in (".mp4", ".mov"):
                            nm = Path(p).name
                            old_cnt, _ = clip_usage.get(nm, (0, -1))
                            clip_usage[nm] = (old_cnt + 1, vid_order)
                    for a in inner.get("materials", {}).get("audios", []):
                        nm = unicodedata.normalize("NFC", a.get("name", ""))
                        if nm:
                            key = nm + ".mp3"
                            old_sc, _ = song_counts.get(key, (0, -1))
                            song_counts[key] = (old_sc + 1, vid_order)
                    txts = inner.get("materials", {}).get("texts", [])
                    if len(txts) >= 3:
                        titles = tuple(json.loads(t["content"])["text"].split("\n")[0].strip() for t in txts[:3])
                        used_triples.add(titles)
                    vid_order += 1
        except Exception:
            pass

    if not subdraft_dir.exists():
        return clip_usage, song_counts, used_triples
    for sd in sorted(subdraft_dir.iterdir()):
        if not sd.is_dir() or sd.name in seen_subdraft_ids:
            continue
        dc_file = sd / "draft_content.json"
        if dc_file.exists():
            try:
                dc = json.loads(dc_file.read_text(encoding="utf-8"))
                inner = dc["materials"]["drafts"][0]["draft"]
                for v in inner["materials"].get("videos", []):
                    p = v.get("path", "")
                    if p and Path(p).suffix.lower() in (".mp4", ".mov"):
                        nm = Path(p).name
                        old_cnt, old_ord = clip_usage.get(nm, (0, 0))
                        clip_usage[nm] = (old_cnt + 1, old_ord)
                for a in inner["materials"].get("audios", []):
                    nm = unicodedata.normalize("NFC", a.get("name", ""))
                    if nm:
                        key = nm + ".mp3"
                        old_sc, old_so = song_counts.get(key, (0, 0))
                        song_counts[key] = (old_sc + 1, old_so)
                txts = inner["materials"].get("texts", [])
                if len(txts) >= 3:
                    titles = tuple(json.loads(t["content"])["text"].split("\n")[0].strip() for t in txts[:3])
                    used_triples.add(titles)
            except Exception:
                pass
    return clip_usage, song_counts, used_triples


def find_next_daily_index(date_prefix: str, existing_type18: list) -> int:
    pattern = re.compile(rf"^{re.escape(date_prefix)}\s+kệ\s+gỗ\s+(\d+)", re.IGNORECASE)
    max_idx = 0
    for item in existing_type18:
        name = unicodedata.normalize("NFC", str(item.get("extra_info", "")))
        m = pattern.match(name)
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return max_idx + 1


DRAFT_ROOT = cau_hinh.DRAFT_ROOT


def main() -> int:
    parser = argparse.ArgumentParser(description="Dựng hàng loạt video kệ gỗ Beemi vào CapCut")
    parser.add_argument("--count", type=int, required=True, help="Số video")
    parser.add_argument("--source-subfolder", type=str, default="", help="Buổi quay muốn ưu tiên")
    parser.add_argument("--date", type=str, default=None, help="Override DD.MM.YYYY date prefix")
    parser.add_argument("--reset-project", action="store_true", help="Clear previous subprojects in target draft before generating")
    parser.add_argument("--music-lufs", type=float, default=MUSIC_TARGET_LUFS, help="Độ to nhạc nền; số càng âm càng nhỏ (mặc định: %(default)s)")
    parser.add_argument("--no-open", action="store_true", help="Không tự mở lại CapCut sau khi xong")
    args = parser.parse_args()

    draft_dir = DRAFT_ROOT / cau_hinh.PROJECT_NAME
    is_append = (draft_dir / MAIN_FILE).exists() and not args.reset_project
    is_new = not draft_dir.exists()
    snap = None
    try:
        if args.count < 1:
            raise ProjectSafetyError("--count phải từ 1 trở lên")
        # Kiểm tra máy TRƯỚC khi tắt CapCut
        if problems := cau_hinh.problems():
            raise ProjectSafetyError("Máy chưa sẵn sàng, chạy kiem_tra_may.py để xem cách sửa:\n  - " + "\n  - ".join(problems))
        quit_capcut()
        if draft_dir.exists():
            snap = create_snapshot(draft_dir, note=f"trước khi thêm {args.count} video")
            print(f"Đã sao lưu: {snap}")

        songs_available = build_batch(args, draft_dir)
        if capcut_running():
            raise ProjectSafetyError("CapCut bị mở lên giữa lúc đang ghi project")
        report = run_audit(
            draft_dir,
            baseline=snap if is_append else None,
            expected_count=args.count,
            just_written=True,
            songs_available=songs_available,
            music_lufs=args.music_lufs,
        )
        report.print()
        if not report.ok:
            raise ProjectSafetyError("Audit không đạt")
    except BaseException as e:
        print(f"\nDỪNG: {type(e).__name__}: {e}", file=sys.stderr)
        if snap is None:
            if is_new and draft_dir.exists() and not capcut_running():
                print(f"Project mới dựng dở đã được cất ở: {discard_new_project(draft_dir)}", file=sys.stderr)
            else:
                print("Project chưa bị thay đổi.", file=sys.stderr)
            return 1
        if capcut_running():
            print(f"CapCut đang mở nên chưa tự khôi phục. Tắt CapCut rồi chạy: project_backup.py restore {snap.name}", file=sys.stderr)
            return 1
        failed = restore_snapshot(snap, draft_dir)
        print(f"Đã khôi phục project về trước khi chạy. Bản lỗi giữ ở: {failed}", file=sys.stderr)
        return 1

    if not args.no_open:
        print("Đã mở lại CapCut." if cau_hinh.open_capcut() else "Không tìm thấy CapCut để tự mở, hãy mở bằng tay.")
    return 0


def build_batch(args, draft_dir: Path) -> int:
    """Dựng và ghi 1 đợt video. Trả về số bài nhạc trong kho. main() lo sao lưu, audit và khôi phục."""
    draft_root = DRAFT_ROOT

    logo_perm = cau_hinh.logo()

    draft_name = cau_hinh.PROJECT_NAME
    if args.reset_project and draft_dir.exists():
        # Preserve Resources/ cache to avoid re-copying gigabytes of staged media unnecessarily
        for item in draft_dir.iterdir():
            if item.name == "Resources":
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()

    resources_dir = draft_dir / "Resources"
    subdraft_dir = draft_dir / "subdraft"
    resources_dir.mkdir(parents=True, exist_ok=True)
    subdraft_dir.mkdir(parents=True, exist_ok=True)
    (draft_dir / "Timelines").mkdir(parents=True, exist_ok=True)
    (draft_dir / "common_attachment").mkdir(parents=True, exist_ok=True)

    logo_in_draft = resources_dir / "logo_beemi_pill.png"
    if logo_in_draft.exists() and logo_in_draft.read_bytes() != logo_perm.read_bytes():
        # Logo mới khác logo cũ: lưu tên khác, không ghi đè kẻo đổi logo của các video đã dựng
        logo_in_draft = resources_dir / f"logo_{hashlib.md5(logo_perm.read_bytes()).hexdigest()[:8]}.png"
    if not logo_in_draft.exists():
        copy_atomic(logo_perm, logo_in_draft)
    logo_info = probe_media(logo_in_draft)

    skeleton_info = load_json_strict(cau_hinh.CODE / "mau" / "timeline.json")
    base_meta = load_json_strict(cau_hinh.CODE / "mau" / "meta.json")

    for aux in ["draft_agency_config.json", "attachment_editing.json", "attachment_pc_common.json", "performance_opt_info.json"]:
        src_aux = cau_hinh.CODE / "mau" / aux
        if src_aux.exists() and src_aux.is_file() and not (draft_dir / aux).exists():
            shutil.copy2(src_aux, draft_dir / aux)
    (draft_dir / "draft_biz_config.json").write_text("", encoding="utf-8")

    now_sec = int(time.time())
    now_ms = int(time.time() * 1000)
    now_us = int(time.time() * 1_000_000)

    # Preserve existing media & subprojects if appending in the same project
    existing_type0 = []
    existing_type18 = []
    preserved_draft_id = None
    preserved_create_us = None
    existing_meta_path = draft_dir / "draft_meta_info.json"
    if existing_meta_path.exists() and not args.reset_project:
        old_meta = load_json_strict(existing_meta_path)
        preserved_draft_id = old_meta.get("draft_id")
        preserved_create_us = old_meta.get("tm_draft_create")
        for dm in old_meta.get("draft_materials", []):
            if dm.get("type") == 0:
                existing_type0 = dm.get("value", [])
            elif dm.get("type") == 18:
                existing_type18 = dm.get("value", [])

    staged_media_registry = {}
    for item in existing_type0:
        fp = json_path(item.get("file_Path", ""))
        if fp.startswith("./"):  # CapCut lưu lại thành đường dẫn tương đối với thư mục project
            fp = str(draft_dir / fp[2:])
        fp = json_path(fp)
        if fp and Path(fp).exists():
            dur_u = int(item.get("duration", 0) or 0)
            w_u = int(item.get("width", 0) or 0)
            h_u = int(item.get("height", 0) or 0)
            fast_info = (
                {
                    "duration_us": dur_u,
                    "width": w_u,
                    "height": h_u,
                    "has_audio": item.get("metetype") != "photo",
                    "size_bytes": Path(fp).stat().st_size,
                }
                if dur_u > 0 and (item.get("metetype") == "music" or w_u > 0)
                else probe_media(Path(fp))
            )
            staged_media_registry[fp] = {
                "info": fast_info,
                "local_id": item["id"],
                "start_us": None if item.get("metetype") == "music" else 0,
                "meta": item,
            }

    if json_path(logo_in_draft) not in staged_media_registry:
        logo_local_id = new_lower_uuid()
        staged_media_registry[json_path(logo_in_draft)] = {
            "info": logo_info,
            "local_id": logo_local_id,
            "meta": {
                "ai_group_type": "",
                "create_time": now_sec,
                "duration": 10_800_000_000,
                "enter_from": 0,
                "extra_info": logo_in_draft.name,
                "file_Path": json_path(logo_in_draft),
                "height": logo_info["height"],
                "id": logo_local_id,
                "import_time": now_sec,
                "import_time_ms": now_us,
                "item_source": 1,
                "material_color_tag": "",
                "md5": "",
                "metetype": "photo",
                "roughcut_time_range": {"duration": -1, "start": -1},
                "sub_time_range": {"duration": -1, "start": -1},
                "type": 0,
                "width": logo_info["width"],
            },
        }
    logo_local_id = staged_media_registry[json_path(logo_in_draft)]["local_id"]

    date_prefix = args.date or datetime.datetime.now().strftime("%d.%m.%Y")
    start_stt = find_next_daily_index(date_prefix, existing_type18)
    already_used_clips, already_used_songs, already_used_triples = collect_existing_usage(subdraft_dir)

    # Generate semantic plans matching 10 Text Sets (+ 720-triple Remixing) 1-to-1 with visually tagged clips
    plans = generate_semantic_video_plans(
        count=args.count,
        start_stt=start_stt,
        primary_subfolder=args.source_subfolder,
        already_used_clips=already_used_clips,
        already_used_songs=already_used_songs,
        existing_total_videos=len(existing_type18),
        already_used_text_triples=already_used_triples,
    )

    # Prepare Main Timeline container (preserving all old tracks and placing each new batch onto a separate upper video layer!)
    main_tl_id = new_uuid()
    main_materials = empty_materials_dict()
    existing_tracks = []
    new_layer_segments = []
    cur_main_tl_us = 0
    gap_between_videos_us = frames_to_us(60)  # 2.0s visual spacing between Compound Clips on Timeline

    existing_info_path = draft_dir / MAIN_FILE
    proj_meta_path = draft_dir / "Timelines" / "project.json"
    old_project_json = None
    if proj_meta_path.exists() and not args.reset_project:
        old_project_json = load_json_strict(proj_meta_path)
        active_tl_id = old_project_json.get("main_timeline_id", "")
        cand_tl_info = draft_dir / "Timelines" / active_tl_id / MAIN_FILE
        if active_tl_id and cand_tl_info.exists():
            existing_info_path = cand_tl_info

    if not args.reset_project:
        if existing_info_path.exists():
            old_info = load_json_strict(existing_info_path)
            if old_info.get("tracks") or old_info.get("materials", {}).get("drafts"):
                main_tl_id = old_info.get("id") or main_tl_id
                main_materials.update(old_info["materials"])
                existing_tracks = old_info.get("tracks") or []
                for tr_item in existing_tracks:
                    for seg in tr_item.get("segments", []):
                        tr = seg.get("target_timerange") or {}
                        cur_main_tl_us = max(cur_main_tl_us, int(tr.get("start", 0)) + int(tr.get("duration", 0)))
                if cur_main_tl_us > 0:
                    cur_main_tl_us += gap_between_videos_us
        elif existing_type18:
            raise ProjectSafetyError("Project có Subprojects cũ nhưng thiếu file timeline, dừng để tránh ghi đè")

    target_layer_index = len(existing_tracks)  # 0 if fresh project, >= 1 (separate upper video layer) when appending!
    created_subprojects = []
    first_sub_cover_clip = None

    print(f"=== GENERATING {len(plans)} COMPOUND CLIPS ON TIMELINE LAYER #{target_layer_index + 1} STARTING AT #{start_stt} ({date_prefix}) ===")
    for idx, plan in enumerate(plans):
        stt = start_stt + idx
        sub_name = f"{date_prefix} kệ gỗ {stt}"
        sub_id = new_uuid()
        plan_subfolder = plan.get("subfolder", args.source_subfolder).split("#")[0]

        plan_tset = plan.get("text_set") or PRODUCT_TEXT_SETS[0]
        inner_draft, first_clip, _ = build_single_video_timeline(
            skeleton_info=skeleton_info,
            timeline_id=sub_id,
            timeline_name=sub_name,
            shot_plan=plan["shots"],
            session=plan_subfolder,
            music_filename=plan["music"],
            logo_in_draft=logo_in_draft,
            logo_local_id=logo_local_id,
            logo_info=logo_info,
            resources_dir=resources_dir,
            staged_media_registry=staged_media_registry,
            now_sec=now_sec + idx,
            now_us=now_us + idx * 1_000_000,
            text_set=plan_tset,
            music_lufs=args.music_lufs,
        )

        if first_sub_cover_clip is None:
            first_sub_cover_clip = first_clip

        meta_entry, comb_id = wrap_timeline_as_subproject(
            skeleton_info=skeleton_info,
            inner_draft=inner_draft,
            sub_id=sub_id,
            sub_name=sub_name,
            first_clip_path=first_clip,
            subdraft_root=subdraft_dir,
            create_sec=now_sec + idx,
            import_ms=now_ms + idx * 1000,
        )
        existing_type18.append(meta_entry)

        end_tl_us = append_compound_clip_to_main_timeline(
            main_materials=main_materials,
            main_segments=new_layer_segments,
            inner_draft=inner_draft,
            sub_id=sub_id,
            sub_name=sub_name,
            combination_id=comb_id,
            tgt_start_us=cur_main_tl_us,
            layer_index=target_layer_index,
        )
        start_tl_s = cur_main_tl_us / 1e6
        end_tl_s = end_tl_us / 1e6
        cur_main_tl_us = end_tl_us + gap_between_videos_us

        created_subprojects.append((sub_name, sub_id, inner_draft["duration"] / 1e6, plan["music"], plan_subfolder, [s[0] for s in plan["shots"]]))
        print(f"  + [{stt}] '{sub_name}' ({inner_draft['duration']/1e6:.2f}s | Layer #{target_layer_index + 1} | {plan_tset.get('label', '')} | Source: {plan_subfolder} | Timeline {start_tl_s:.1f}s..{end_tl_s:.1f}s)")

    new_video_track = {
        "id": new_uuid(),
        "type": "video",
        "segments": new_layer_segments,
        "flag": 0 if target_layer_index == 0 else 2,
        "attribute": 0,
        "name": "",
        "is_default_name": True,
    }
    all_main_tracks = existing_tracks + [new_video_track]

    total_bytes = sum(v["info"]["size_bytes"] for v in staged_media_registry.values())
    total_main_duration_us = max(
        (s["target_timerange"]["start"] + s["target_timerange"]["duration"] for tr_item in all_main_tracks for s in tr_item.get("segments", [])),
        default=0,
    )

    main_info = copy.deepcopy(skeleton_info)
    main_info["id"] = main_tl_id
    main_info["name"] = ""
    main_info["duration"] = total_main_duration_us
    main_info["fps"] = 30.0
    main_info["config"]["maintrack_adsorb"] = False
    main_info["config"]["adjust_max_index"] = 3
    main_info["config"]["combination_max_index"] = len(existing_type18) + 1
    main_info["canvas_config"] = {"ratio": "original", "width": 1080, "height": 1920, "background": None}
    main_info["materials"] = main_materials
    main_info["tracks"] = all_main_tracks

    cover_path = draft_dir / "draft_cover.jpg"
    if not cover_path.exists() or args.reset_project:
        subprocess.run(
            [
                cau_hinh.FFMPEG,
                "-y", "-v", "error",
                "-ss", "1.0",
                "-i", str(first_sub_cover_clip),
                "-frames:v", "1",
                "-vf", f"scale=540:960,{cau_hinh.lut_filter()}",
                "-q:v", "3",
                str(cover_path),
            ],
            check=True,
        )

    # Assemble type=0 media list
    none_placeholder = {
        "ai_group_type": "",
        "create_time": now_sec,
        "duration": 33333,
        "enter_from": 0,
        "extra_info": "",
        "file_Path": "",
        "height": 0,
        "id": new_lower_uuid(),
        "import_time": now_sec,
        "import_time_ms": now_us,
        "item_source": 1,
        "material_color_tag": "",
        "md5": "",
        "metetype": "none",
        "roughcut_time_range": {"duration": 33333, "start": 0},
        "sub_time_range": {"duration": -1, "start": -1},
        "type": 0,
        "width": 0,
    }
    type0_values = [none_placeholder] + [v["meta"] for v in staged_media_registry.values() if v["meta"].get("metetype") != "none"]

    draft_meta_id = preserved_draft_id or new_uuid()
    create_ts_us = preserved_create_us or now_us
    base_meta["draft_cover"] = "draft_cover.jpg"
    base_meta["draft_fold_path"] = json_path(draft_dir)
    base_meta["draft_id"] = draft_meta_id
    base_meta["draft_name"] = draft_name
    base_meta["draft_root_path"] = json_path(draft_root)
    base_meta["draft_timeline_materials_size_"] = total_bytes
    base_meta["tm_draft_create"] = create_ts_us
    base_meta["tm_draft_modified"] = now_us
    base_meta["tm_duration"] = main_info["duration"]
    base_meta["draft_materials"] = [
        {"type": 0, "value": type0_values},
        {"type": 1, "value": []},
        {"type": 2, "value": []},
        {"type": 3, "value": []},
        {"type": 6, "value": []},
        {"type": 7, "value": []},
        {"type": 8, "value": []},
        {"type": 18, "value": existing_type18},
    ]

    info_json_str = json.dumps(main_info, ensure_ascii=False, separators=(",", ":"))
    atomic_write_text(draft_dir / MAIN_FILE, info_json_str)
    atomic_write_text(draft_dir / (MAIN_FILE + ".bak"), info_json_str)
    atomic_write_text(draft_dir / "template-2.tmp", info_json_str)
    atomic_write_text(draft_dir / "draft_meta_info.json", json.dumps(base_meta, ensure_ascii=False, separators=(",", ":")))

    (draft_dir / "draft_settings").write_text(
        f"[General]\ncloud_last_modify_platform={cau_hinh.OS}\ncustom_ratio_height=1920\ncustom_ratio_width=1080\ndraft_create_time={now_sec}\ndraft_last_edit_time={now_sec}\nreal_edit_keys=1\nreal_edit_seconds=10\n",
        encoding="utf-8",
    )
    (draft_dir / "key_value.json").write_text("{}", encoding="utf-8")

    all_local_children = [{"child_id": m["id"], "parent_id": ""} for m in type0_values]
    virtual_store = {
        "draft_materials": [],
        "draft_virtual_store": [
            {
                "type": 0,
                "value": [
                    {
                        "creation_time": 0,
                        "display_name": "",
                        "filter_type": 0,
                        "id": "",
                        "import_time": 0,
                        "import_time_us": 0,
                        "material_color_tag": "",
                        "sort_sub_type": 0,
                        "sort_type": 0,
                        "subdraft_filter_type": 0,
                    }
                ],
            },
            {"type": 1, "value": all_local_children},
            {"type": 2, "value": []},
        ],
    }
    (draft_dir / "draft_virtual_store.json").write_text(json.dumps(virtual_store, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    timeline_layout = {
        "dockItems": [
            {
                "dockIndex": 0,
                "ratio": 1,
                "timelineIds": [main_tl_id],
                "timelineNames": ["Timeline 01"],
            }
        ],
        "layoutOrientation": 1,
    }
    # Timeline phụ do user tự tạo trong cùng project (nếu có) phải được giữ nguyên
    other_timelines = [
        t for t in (old_project_json or {}).get("timelines", [])
        if t.get("id") != main_tl_id and not t.get("is_marked_delete") and (draft_dir / "Timelines" / t["id"]).is_dir()
    ]
    if not (other_timelines and (draft_dir / "timeline_layout.json").exists()):
        (draft_dir / "timeline_layout.json").write_text(json.dumps(timeline_layout, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    common_att_files = {
        "attachment_action_scene.json": '{"action_scene":{"removed_segments":[],"segment_infos":[]}}\n',
        "attachment_pc_timeline.json": '{"reference_lines_config":{"horizontal_lines":[],"is_lock":false,"is_visible":false,"vertical_lines":[]},"safe_area_type":0}',
        "attachment_plugin_draft.json": '{"plugin_draft":{"plugin_segments":[],"version":"1.0.0"}}\n',
        "attachment_script_video.json": '{"script_video":{"attachment_valid":false,"language":"","overdub_recover":[],"overdub_sentence_ids":[],"parts":[],"sync_subtitle":false,"translate_segments":[],"translate_type":"","version":"1.0.0"}}\n',
    }
    for fname, fcontent in common_att_files.items():
        (draft_dir / "common_attachment" / fname).write_text(fcontent, encoding="utf-8")

    # Clean old Timelines/* subfolders and write fresh Main Timeline
    keep_ids = {t["id"] for t in other_timelines}
    for child in (draft_dir / "Timelines").iterdir():
        if child.is_dir() and child.name not in keep_ids:
            shutil.rmtree(child)

    project_json = {
        "config": {
            "color_space": -1,
            "hdr_vivid": False,
            "mixed_track_mode_on": False,
            "render_index_track_mode_on": False,
            "use_float_render": False,
        },
        "create_time": now_us,
        "id": new_uuid(),
        "main_timeline_id": main_tl_id,
        "timelines": [
            {
                "create_time": now_us,
                "id": main_tl_id,
                "is_marked_delete": False,
                "name": "Timeline 01",
                "update_time": now_us,
            }
        ] + other_timelines,
        "update_time": now_us,
        "version": 0,
    }
    proj_str = json.dumps(project_json, ensure_ascii=False, separators=(",", ":"))
    (draft_dir / "Timelines" / "project.json").write_text(proj_str, encoding="utf-8")
    (draft_dir / "Timelines" / "project.json.bak").write_text(proj_str, encoding="utf-8")

    tl_sub = draft_dir / "Timelines" / main_tl_id
    (tl_sub / "common_attachment").mkdir(parents=True, exist_ok=True)
    atomic_write_text(tl_sub / MAIN_FILE, info_json_str)
    atomic_write_text(tl_sub / (MAIN_FILE + ".bak"), info_json_str)
    atomic_write_text(tl_sub / "template-2.tmp", info_json_str)
    shutil.copy2(cover_path, tl_sub / "draft_cover.jpg")
    for aux in ["attachment_editing.json", "attachment_pc_common.json"]:
        if (draft_dir / aux).exists():
            shutil.copy2(draft_dir / aux, tl_sub / aux)
    for fname, fcontent in common_att_files.items():
        (tl_sub / "common_attachment" / fname).write_text(fcontent, encoding="utf-8")

    # Update root_meta_info.json while CapCut is closed
    root_meta_path = draft_root / "root_meta_info.json"
    if root_meta_path.exists():
        rmeta = load_json_strict(root_meta_path)
        store = [d for d in rmeta.get("all_draft_store", []) if d.get("draft_name") != draft_name]
        new_store_entry = {
            "cloud_draft_cover": False,
            "cloud_draft_sync": False,
            "draft_cloud_last_action_download": False,
            "draft_cloud_purchase_info": "",
            "draft_cloud_template_id": "",
            "draft_cloud_tutorial_info": "",
            "draft_cloud_videocut_purchase_info": "",
            "draft_cover": json_path(cover_path),
            "draft_fold_path": json_path(draft_dir),
            "draft_id": draft_meta_id,
            "draft_is_ai_shorts": False,
            "draft_is_cloud_temp_draft": False,
            "draft_is_infinite_canvas_draft": False,
            "draft_is_invisible": False,
            "draft_is_pippit_draft": False,
            "draft_is_web_article_video": False,
            "draft_json_file": json_path(draft_dir / MAIN_FILE),
            "draft_name": draft_name,
            "draft_new_version": "",
            "draft_root_path": json_path(draft_root),
            "draft_timeline_materials_size": total_bytes,
            "draft_type": "",
            "draft_web_article_video_enter_from": "",
            "pippit_avatar_url": "",
            "pippit_extra_info": "",
            "pippit_id": "",
            "pippit_user_name": "",
            "streaming_edit_draft_ready": True,
            "tm_draft_cloud_completed": "",
            "tm_draft_cloud_entry_id": -1,
            "tm_draft_cloud_modified": 0,
            "tm_draft_cloud_parent_entry_id": -1,
            "tm_draft_cloud_space_id": -1,
            "tm_draft_cloud_user_id": -1,
            "tm_draft_create": create_ts_us,
            "tm_draft_modified": now_us,
            "tm_draft_removed": 0,
            "tm_duration": main_info["duration"],
        }
        store.insert(0, new_store_entry)
        rmeta["all_draft_store"] = store
        rmeta["draft_ids"] = max(int(rmeta.get("draft_ids", 0)), len(store)) + 1
        atomic_write_text(root_meta_path, json.dumps(rmeta, ensure_ascii=False, separators=(",", ":")))

    # Strict Integrity Validation across Main Timeline Compound Clips & all Subprojects!
    main_check = json.loads((draft_dir / MAIN_FILE).read_text(encoding="utf-8"))
    main_mat_ids = set()
    for v in main_check["materials"].values():
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and "id" in item:
                    main_mat_ids.add(item["id"])
    total_segs_on_tl = sum(len(t.get("segments", [])) for t in main_check["tracks"])
    assert total_segs_on_tl >= len(created_subprojects), "Main timeline missing Compound Clip segments"
    for t in main_check["tracks"]:
        for seg in t.get("segments", []):
            assert seg["material_id"] in main_mat_ids, "Main timeline segment missing material_id"
            for ref in seg["extra_material_refs"]:
                assert ref in main_mat_ids, "Main timeline segment missing extra_material_ref"

    for sub_name, sub_id, _, _, _, _ in created_subprojects:
        sd = subdraft_dir / sub_id
        assert (sd / "sub_draft_config.json").exists(), f"Missing sub_draft_config for {sub_name}"
        assert (sd / "draft_cover.jpg").exists(), f"Missing draft_cover for {sub_name}"
        dc = json.loads((sd / "draft_content.json").read_text(encoding="utf-8"))
        inner = dc["materials"]["drafts"][0]["draft"]
        mat_ids = set()
        for k, v in inner["materials"].items():
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, dict) and "id" in item:
                        mat_ids.add(item["id"])
                        if k in ("videos", "audios") and item.get("path"):
                            assert Path(item["path"]).exists(), f"Missing staged media in {sub_name}: {item['path']}"
        for tr in inner["tracks"]:
            for seg in tr["segments"]:
                assert seg["material_id"] in mat_ids, f"Missing material_id in {sub_name}"
                for ref in seg["extra_material_refs"]:
                    assert ref in mat_ids, f"Missing extra_material_ref in {sub_name}"

    print(f"=== ALL {len(created_subprojects)} SUBPROJECTS VERIFIED OK! TOTAL SUBPROJECTS IN DRAFT: {len(existing_type18)} ===")
    return len(cau_hinh.songs())

if __name__ == "__main__":
    sys.exit(main())
