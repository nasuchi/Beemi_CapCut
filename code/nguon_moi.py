#!/usr/bin/env python3
"""
Phân loại source video. Không sửa clip gốc, không sửa project CapCut.

    python nguon_moi.py                        # liệt kê buổi quay và số clip chưa phân loại
    python nguon_moi.py "5-1-2027"             # lọc clip, ghép ảnh, đo chuyển động, tạo phiếu phan_loai/5-1-2027.json
    python nguon_moi.py --nhap "5-1-2027"      # sau khi XEM ẢNH và điền phiếu: đưa vào catalog của máy này
"""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import beemi_text_and_catalog as btc
import cau_hinh
from duyet_hinh import OUT_DIR, grid

MIN_DUR_S = 2.8
FORM_DIR = cau_hinh.KIT / "phan_loai"
REJECT_FILE = cau_hinh.CODE / "clip_da_loai.json"


def rejected() -> dict[str, str]:
    return json.loads(REJECT_FILE.read_text(encoding="utf-8")) if REJECT_FILE.exists() else {}


def owner() -> dict[str, str]:
    return {fn: fk for fk, clips in btc.CLIP_CATALOG.items() for fn in clips}


def form_path(session: str) -> Path:
    return FORM_DIR / (re.sub(r'[\\/:*?"<>|]', "_", session) + ".json")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def check(p: Path) -> tuple[Path, float, str]:
    """(clip, thời lượng, lý do loại). Lý do rỗng = dùng được về kỹ thuật."""
    r = subprocess.run([cau_hinh.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_format", "-of", "json", str(p)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        d = json.loads(r.stdout)
        s, dur = d["streams"][0], float(d["format"]["duration"])
    except Exception:
        return p, 0.0, "file hỏng, không đọc được"
    rot = s.get("tags", {}).get("rotate") or next((x["rotation"] for x in s.get("side_data_list", []) if "rotation" in x), 0)
    w, h = s["width"], s["height"]
    if abs(int(float(rot))) % 180 == 90:
        w, h = h, w
    if cau_hinh.ONLY_DJI and not p.name.upper().startswith("DJI_"):
        return p, dur, "không phải DJI Pocket 3 (LUT sẽ sai màu)"
    if w >= h:
        return p, dur, "quay ngang"
    if dur < MIN_DUR_S:
        return p, dur, f"ngắn hơn {MIN_DUR_S}s"
    if s.get("color_transfer") == "arib-std-b67":
        return p, dur, "quay HLG, không phải D-Log M (LUT sẽ sai màu)"
    return p, dur, ""


def pending(session: str) -> list[Path]:
    known, no = owner(), rejected()
    return [c for c in cau_hinh.clips_in(cau_hinh.sessions()[session])
            if known.get(c.name, "").split("#")[0] != session and f"{session}/{c.name}" not in no]


def make_form(session: str) -> int:
    known = owner()
    with ThreadPoolExecutor(4) as ex:
        checked = list(ex.map(check, pending(session)))
    checked = [(p, d, why or (f"trùng tên với clip của buổi '{known[p.name]}', đổi tên file rồi chạy lại" if p.name in known else "")) for p, d, why in checked]
    good = [(p, d) for p, d, why in checked if not why]
    for p, d, why in checked:
        if why:
            print(f"  LOẠI {p.name} ({d:.1f}s): {why}")
    # Lỗi không sửa được thì nhớ luôn để lần sau khỏi xét lại
    for_good = {f"{session}/{p.name}": why for p, d, why in checked if why.startswith(("quay ngang", "ngắn hơn", "quay HLG"))}
    if for_good:
        write_json(REJECT_FILE, {**rejected(), **for_good})
    print(f"{len(checked)} clip chưa phân loại, dùng được về kỹ thuật: {len(good)}")
    if not good:
        return 0
    if form_path(session).exists():
        print(f"Phiếu {form_path(session)} đã có, không ghi đè. Điền tiếp phiếu đó, hoặc đổi tên nó rồi chạy lại.")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    safe = form_path(session).stem
    for k in range(0, len(good), 6):
        part = good[k : k + 6]
        out = OUT_DIR / f"nguon_{safe}_{k // 6 + 1}.jpg"
        grid([(p, d * q) for p, d in part for q in (0.1, 0.37, 0.63, 0.9)], 4, out)
        print(f"Ảnh {out}  (mỗi hàng 1 clip, 4 cột = 10%, 37%, 63%, 90% clip)")
        for i, (p, d) in enumerate(part, 1):
            print(f"    hàng {i}: {p.name} ({d:.2f}s)")

    print("Đang đo chuyển động...")
    btc._ensure_motion_profiles_parallel([(session, p.name, round(d, 2)) for p, d in good])
    clips = {}
    for p, d in good:
        prof = btc.get_clip_motion_profile(session, p.name, dur_s=d, persist=False)
        moving = btc.find_best_motion_window(prof, d, 2.9)[2]
        clips[p.name] = {"giay": round(d, 2), "nhan": [], "loai_vi": "", "may_quay": "có chuyển động" if moving else "đứng im, sẽ tự gắn zoom"}
    write_json(form_path(session), {
        "huong_dan": "Xem ảnh rồi điền. go: 'sang' hoặc 'toi' (óc chó, đen). nhan: 1-3 nhãn. Clip xấu: để nhan trống và ghi lý do vào loai_vi.",
        "nhan_hop_le": list(btc.TAGS),
        "buoi": session,
        "go": "",
        "clips": clips,
    })
    print(f"\nPhiếu cần điền: {form_path(session)}\nĐiền xong chạy: python nguon_moi.py --nhap \"{session}\"")
    return 0


def import_form(session: str) -> int:
    path = form_path(session)
    if not path.exists():
        print(f"Không thấy phiếu {path}")
        return 1
    form = json.loads(path.read_text(encoding="utf-8"))
    name, errors, known = form["buoi"], [], owner()
    if form.get("go") not in ("sang", "toi"):
        errors.append("go phải là 'sang' hoặc 'toi'")
    take, drop = {}, {}
    for fn, c in form["clips"].items():
        tags = c.get("nhan") or []
        if not tags:
            if not c.get("loai_vi"):
                errors.append(f"{fn}: chưa có nhãn, cũng chưa ghi lý do loại")
            drop[f"{name.split('#')[0]}/{fn}"] = c.get("loai_vi", "")
            continue
        bad = [t for t in tags if t not in btc.TAGS]
        if bad:
            errors.append(f"{fn}: nhãn không hợp lệ {bad}")
        if len(tags) > 3:
            errors.append(f"{fn}: tối đa 3 nhãn")
        if known.get(fn, name) != name:
            errors.append(f"{fn}: trùng tên với clip của buổi '{known[fn]}'")
        if cau_hinh.raw_clip(name, fn) is None:
            errors.append(f"{fn}: không thấy file trong buổi '{name}'")
        take[fn] = [c["giay"], tags]
    if errors:
        print("Phiếu chưa đạt, chưa ghi gì:\n  - " + "\n  - ".join(errors))
        return 1
    cat = json.loads(cau_hinh.CATALOG_FILE.read_text(encoding="utf-8")) if cau_hinh.CATALOG_FILE.exists() else {}
    if name in cat and cat[name]["go"] != form["go"]:
        print(f"Buổi '{name}' đang ghi gỗ '{cat[name]['go']}'. Hai màu gỗ thì đặt buoi là '{name}#b' trong phiếu.")
        return 1
    cat.setdefault(name, {"go": form["go"], "clips": {}})["clips"].update(take)
    write_json(cau_hinh.CATALOG_FILE, cat)
    write_json(REJECT_FILE, {**rejected(), **drop})
    done = path.with_name(path.stem + ".da_nhap.json")
    os.replace(path, done)
    print(f"Đã nhập {len(take)} clip vào buổi '{name}', loại {len(drop)}. Chạy kiem_tra_may.py để biết dựng được bao nhiêu video.")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not cau_hinh.sessions():
        print("Chưa có source. Chạy: python kiem_tra_may.py --source \"đường dẫn thư mục video\"")
        return 1
    if not args:
        for name, folder in cau_hinh.sessions().items():
            print(f"{name:24} {len(cau_hinh.clips_in(folder)):4} clip | chưa phân loại: {len(pending(name)):4} | {folder}")
        return 0
    if args[0] == "--nhap":
        return import_form(args[1]) if len(args) > 1 else 1
    if args[0] not in cau_hinh.sessions():
        print(f"Không thấy buổi '{args[0]}'. Có: {', '.join(cau_hinh.sessions())}")
        return 1
    return make_form(args[0])


if __name__ == "__main__":
    sys.exit(main())
