#!/usr/bin/env python3
"""
Sao lưu / khôi phục project CapCut của kệ Beemi.

- Sao lưu mọi thứ trong project TRỪ Resources/ (video, nhạc rất nặng và script chỉ thêm, không sửa/xóa).
- Trên ổ APFS dùng `cp -c` (clone): gần như tức thì và không tốn thêm dung lượng lúc tạo.
- Khôi phục KHÔNG xóa bản hỏng mà chuyển nó sang thư mục `hong_<ngày giờ>` để còn xem lại.

Dùng tay (phải tắt CapCut trước khi restore):
    python project_backup.py list
    python project_backup.py restore            # bản mới nhất
    python project_backup.py restore <tên bản>
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import cau_hinh
from cau_hinh import capcut_running

DRAFT_ROOT = cau_hinh.DRAFT_ROOT
DEFAULT_DRAFT_NAME = cau_hinh.PROJECT_NAME
BACKUP_ROOT = cau_hinh.BACKUP_ROOT  # nằm ngoài thư mục CapCut quản lý
KEEP_SNAPSHOTS = 10
KEEP_FAILED = 3
SKIP_TOP_LEVEL = {"Resources"}
STAGING = ".khoi_phuc_tam"
MANIFEST = "backup_info.json"
_SNAP_RE = re.compile(r"^backup_\d{8}_\d{6}(_\d+)?$")
_FAILED_RE = re.compile(r"^hong_\d{8}_\d{6}(_\d+)?$")


class BackupError(RuntimeError):
    pass


def atomic_write_text(path: Path, text: str) -> None:
    """Ghi ra file tạm rồi đổi tên: mất điện giữa chừng cũng không để lại file JSON cụt."""
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _copy(src: Path, dst: Path) -> None:
    if sys.platform == "darwin":
        if subprocess.run(["/bin/cp", "-Rpc", str(src), str(dst)], capture_output=True).returncode == 0:
            return
        if dst.is_dir():
            shutil.rmtree(dst)
        elif dst.exists():
            dst.unlink()
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


def _listing(root: Path) -> dict[str, int]:
    out = {}
    for base, _dirs, files in os.walk(root):
        for fn in files:
            p = Path(base) / fn
            out[str(p.relative_to(root))] = p.lstat().st_size
    return out


def _unique_dir(root: Path, prefix: str) -> Path:
    stem = prefix + datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    cand, n = root / stem, 1
    while cand.exists():
        cand, n = root / f"{stem}_{n:02d}", n + 1
    return cand


def _root_entry(root_meta: Path, draft_name: str):
    if not root_meta.exists():
        return None
    store = json.loads(root_meta.read_text(encoding="utf-8")).get("all_draft_store", [])
    return next((d for d in store if d.get("draft_name") == draft_name), None)


def list_snapshots(draft_name: str = DEFAULT_DRAFT_NAME, backup_root: Path = BACKUP_ROOT) -> list[Path]:
    """Cũ -> mới. Chỉ tính bản đã hoàn tất (có manifest)."""
    base = backup_root / draft_name
    if not base.exists():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir() and _SNAP_RE.match(p.name) and (p / MANIFEST).exists())


def create_snapshot(draft_dir: Path, backup_root: Path = BACKUP_ROOT, keep: int = KEEP_SNAPSHOTS, note: str = "") -> Path:
    base = backup_root / draft_dir.name
    base.mkdir(parents=True, exist_ok=True)
    snap = _unique_dir(base, "backup_")
    building = snap.with_name(snap.name + ".dang_tao")
    data = building / "project"
    data.mkdir(parents=True)
    try:
        expected = {}
        for item in sorted(draft_dir.iterdir()):
            if item.name in SKIP_TOP_LEVEL or item.name == STAGING:
                continue
            _copy(item, data / item.name)
            if item.is_dir():
                expected.update({f"{item.name}/{k}": v for k, v in _listing(item).items()})
            else:
                expected[item.name] = item.stat().st_size
        if _listing(data) != expected:
            raise BackupError("Bản sao lưu không khớp với project gốc (thiếu file hoặc sai dung lượng).")
        info = {
            "draft_name": draft_dir.name,
            "created": datetime.datetime.now().isoformat(timespec="seconds"),
            "files": len(expected),
            "bytes": sum(expected.values()),
            "note": note,
            "root_meta_entry": _root_entry(draft_dir.parent / "root_meta_info.json", draft_dir.name),
        }
        (building / MANIFEST).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        building.rename(snap)
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise
    # Chỉ dọn thư mục do chính module này tạo ra, sau khi bản mới đã hoàn tất.
    for old in list_snapshots(draft_dir.name, backup_root)[: -max(1, keep)]:
        shutil.rmtree(old, ignore_errors=True)
    return snap


def _set_root_entry(draft_dir: Path, entry: dict | None) -> None:
    """Chỉ sửa dòng của project này trong root_meta_info.json; các project khác giữ nguyên."""
    root_meta = draft_dir.parent / "root_meta_info.json"
    if not root_meta.exists():
        return
    rmeta = json.loads(root_meta.read_text(encoding="utf-8"))
    store = rmeta.get("all_draft_store", [])
    idx = next((i for i, d in enumerate(store) if d.get("draft_name") == draft_dir.name), None)
    if idx is not None:
        store[idx : idx + 1] = [entry] if entry else []
    elif entry:
        store.insert(0, entry)
    rmeta["all_draft_store"] = store
    atomic_write_text(root_meta, json.dumps(rmeta, ensure_ascii=False, separators=(",", ":")))


def discard_new_project(draft_dir: Path, backup_root: Path = BACKUP_ROOT) -> Path:
    """Project vừa tạo lần đầu mà dựng lỗi: cất đi để CapCut không thấy project dở dang."""
    base = backup_root / draft_dir.name
    base.mkdir(parents=True, exist_ok=True)
    failed = _unique_dir(base, "hong_")
    shutil.move(str(draft_dir), str(failed))
    _set_root_entry(draft_dir, None)
    return failed


def restore_snapshot(snap: Path, draft_dir: Path) -> Path:
    """Đưa project về đúng bản `snap`. Trả về thư mục chứa bản hỏng vừa thay ra."""
    data = snap / "project"
    if not (snap / MANIFEST).exists() or not data.is_dir():
        raise BackupError(f"Bản sao lưu không hợp lệ: {snap}")
    info = json.loads((snap / MANIFEST).read_text(encoding="utf-8"))
    if info["draft_name"] != draft_dir.name:
        raise BackupError(f"Bản này của project '{info['draft_name']}', không phải '{draft_dir.name}'.")
    if len(_listing(data)) != info["files"]:
        raise BackupError(f"Bản sao lưu thiếu file, không khôi phục: {snap}")

    # Chép bản tốt vào chính project trước (cùng ổ, nên bước đổi tên sau không thể lỗi giữa chừng);
    # chỉ khi chép đủ mới động vào dữ liệu hiện tại.
    draft_dir.mkdir(parents=True, exist_ok=True)
    staging = draft_dir / STAGING
    if staging.exists():
        shutil.rmtree(staging)
    failed = _unique_dir(snap.parent, "hong_")
    failed.mkdir()
    _copy(data, staging)
    if _listing(staging) != _listing(data):
        shutil.rmtree(staging, ignore_errors=True)
        raise BackupError("Chép bản sao lưu ra chưa đủ file; project hiện tại chưa bị thay đổi.")

    for item in list(draft_dir.iterdir()):
        if item.name not in SKIP_TOP_LEVEL and item.name != STAGING:
            shutil.move(str(item), str(failed / item.name))
    for item in list(staging.iterdir()):
        os.replace(item, draft_dir / item.name)
    staging.rmdir()

    _set_root_entry(draft_dir, info.get("root_meta_entry"))

    fails = sorted(p for p in snap.parent.iterdir() if p.is_dir() and _FAILED_RE.match(p.name))
    for old in fails[:-KEEP_FAILED]:
        shutil.rmtree(old, ignore_errors=True)
    return failed


def main() -> int:
    ap = argparse.ArgumentParser(description="Sao lưu / khôi phục project CapCut Beemi")
    ap.add_argument("action", choices=["list", "backup", "restore"])
    ap.add_argument("name", nargs="?", help="Tên bản sao lưu (mặc định: mới nhất)")
    ap.add_argument("--draft-name", default=DEFAULT_DRAFT_NAME)
    args = ap.parse_args()
    draft_dir = DRAFT_ROOT / args.draft_name
    snaps = list_snapshots(args.draft_name)

    if args.action == "list":
        for s in reversed(snaps):
            i = json.loads((s / MANIFEST).read_text(encoding="utf-8"))
            print(f"{s.name} | {i['files']} file | {i['bytes'] / 1e6:.0f} MB | {i.get('note', '')}")
        if not snaps:
            print("Chưa có bản sao lưu nào.")
        return 0
    if capcut_running():
        print("CapCut đang mở. Hãy lưu và tắt CapCut rồi chạy lại.")
        return 1
    if args.action == "backup":
        print("Đã sao lưu:", create_snapshot(draft_dir, note="thủ công"))
        return 0
    if not snaps:
        print("Chưa có bản sao lưu nào để khôi phục.")
        return 1
    snap = snaps[-1] if not args.name else next((s for s in snaps if s.name == args.name), None)
    if snap is None:
        print(f"Không thấy bản '{args.name}'. Xem danh sách: project_backup.py list")
        return 1
    failed = restore_snapshot(snap, draft_dir)
    print(f"Đã khôi phục {snap.name}. Trạng thái trước khi khôi phục được giữ ở: {failed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
