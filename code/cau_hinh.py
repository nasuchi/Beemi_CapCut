"""
Mọi thứ khác nhau giữa các máy nằm ở đây: hệ điều hành, đường dẫn, tên file project của CapCut.
Giá trị lưu trong cau_hinh.json, do kiem_tra_may.py ghi. Các script khác KHÔNG ghi cứng đường dẫn.
"""
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

for _s in (sys.stdout, sys.stderr):  # Terminal Windows mặc định không in được tiếng Việt
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

CODE = Path(__file__).resolve().parent
KIT = CODE.parent
FILE = CODE / "cau_hinh.json"
CATALOG_FILE = CODE / "catalog_rieng.json"
OS = os.environ.get("BEEMI_OS") or {"win32": "windows", "darwin": "mac"}.get(sys.platform, "khac")
VIDEO_EXT = (".mp4", ".mov")
SAMPLE_NAME = "MAU BEEMI"
LUT_FILE = "DJI OSMO Pocket 3 D-Log M to Rec.709 V1.cube"


def nfc(s) -> str:
    return unicodedata.normalize("NFC", str(s))


def json_path(p) -> str:
    """CapCut ghi đường dẫn bằng dấu / trên cả Windows."""
    return str(p).replace("\\", "/")


def default_projects_dir() -> Path:
    if OS == "windows":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "CapCut/User Data/Projects/com.lveditor.draft"
    return Path.home() / "Movies/CapCut/User Data/Projects/com.lveditor.draft"


def find_tool(name: str) -> str:
    exe = name + (".exe" if OS == "windows" else "")
    for c in (KIT / "ffmpeg" / exe, KIT / "ffmpeg" / "bin" / exe, Path("/opt/homebrew/bin") / exe, Path("/usr/local/bin") / exe):
        if c.exists():
            return str(c)
    return shutil.which(name) or ""


def load() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}


def save(cfg: dict) -> None:
    tmp = FILE.with_name(FILE.name + ".part")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, FILE)


CFG = load()
SAMPLE = CFG.get("mau") or {}
DRAFT_ROOT = Path(CFG.get("projects_dir") or default_projects_dir())
PROJECT_NAME = CFG.get("project_name") or "Kệ Bàn Beemi (AI)"
SOURCES = [Path(p) for p in CFG.get("sources", [])]
LUT = Path(CFG.get("lut") or KIT / "tai_nguyen" / "lut" / LUT_FILE)
ONLY_DJI = CFG.get("only_dji", True)
BACKUP_ROOT = Path(CFG.get("backup_dir") or KIT / "backup")
REVIEW_DIR = KIT / "duyet_hinh"
FFMPEG = CFG.get("ffmpeg") or find_tool("ffmpeg")
FFPROBE = CFG.get("ffprobe") or find_tool("ffprobe")
MAIN_FILE = SAMPLE.get("main_file") or ("draft_content.json" if OS == "windows" else "draft_info.json")


def problems() -> list[str]:
    """Những thứ thiếu khiến không thể dựng video."""
    out = []
    if OS == "khac":
        out.append("Máy này không phải Windows hay Mac. CapCut Desktop không chạy ở đây.")
    if not SAMPLE:
        out.append(f"Chưa học project mẫu '{SAMPLE_NAME}'.")
    if not DRAFT_ROOT.is_dir():
        out.append(f"Không thấy thư mục project của CapCut: {DRAFT_ROOT}")
    if not SOURCES:
        out.append("Chưa khai báo thư mục source video.")
    out += [f"Không thấy thư mục source: {p}" for p in SOURCES if not p.is_dir()]
    if not FFMPEG or not FFPROBE:
        out.append("Chưa có ffmpeg/ffprobe.")
    if not LUT.is_file():
        out.append(f"Không thấy file LUT: {LUT}")
    if SOURCES and not songs():
        out.append("Không có file nhạc .mp3 nào trong thư mục source.")
    if SOURCES and logo() is None:
        out.append("Không có logo trong thư mục source (file .png có chữ 'logo' trong tên), hoặc có nhiều logo mà chưa chọn.")
    return out


_FILES: list[Path] | None = None


def _source_files() -> list[Path]:
    """Mọi file .mp3 và .png trong các thư mục source, bỏ qua file và thư mục ẩn."""
    global _FILES
    if _FILES is None:
        _FILES = []
        for root in SOURCES:
            if root.is_dir():
                _FILES += sorted(p for p in root.rglob("*") if p.suffix.lower() in (".mp3", ".png") and p.is_file()
                                 and not any(part.startswith(".") for part in p.relative_to(root).parts))
    return _FILES


def songs() -> dict[str, Path]:
    """
    {tên file: đường dẫn}. Nhạc nằm trong thư mục source. Có thư mục tên nhạc/nhac/music/bgm thì chỉ lấy ở đó,
    để không nhầm file ghi âm giọng nói thành nhạc nền.
    """
    if CFG.get("music_dir"):
        found = sorted(p for p in Path(CFG["music_dir"]).glob("*") if p.suffix.lower() == ".mp3" and not p.name.startswith("."))
    else:
        found = [p for p in _source_files() if p.suffix.lower() == ".mp3"]
        named = [p for p in found if any(k in nfc(p.parent.name).lower() for k in ("nhạc", "nhac", "music", "bgm"))]
        found = named or found
    out: dict[str, Path] = {}
    for p in found:
        out.setdefault(nfc(p.name), p)
    return out


def logo_candidates() -> list[Path]:
    return [p for p in _source_files() if p.suffix.lower() == ".png" and "logo" in nfc(p.name).lower()]


def logo() -> Path | None:
    """Logo trong thư mục source. Nhiều logo khác nhau mà không có logo_beemi_pill.png thì phải chọn bằng --logo."""
    if CFG.get("logo"):
        p = Path(CFG["logo"])
        return p if p.is_file() else None
    cand = logo_candidates()
    exact = [p for p in cand if p.name.lower() == "logo_beemi_pill.png"]
    return exact[0] if exact else cand[0] if len(cand) == 1 else None


def clips_in(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT and not p.name.startswith("."))


_SESSIONS: dict[str, Path] | None = None


def sessions() -> dict[str, Path]:
    """
    {tên buổi quay: thư mục}. Mỗi thư mục có chứa clip là một buổi quay, kể cả khi clip nằm ngay trong thư mục source.
    Trùng tên thì buổi sau mang thêm tên thư mục cha.
    """
    global _SESSIONS
    if _SESSIONS is None:
        _SESSIONS = {}
        for root in SOURCES:
            if not root.is_dir():
                continue
            for d in [root] + sorted(p for p in root.rglob("*") if p.is_dir()):
                if any(part.startswith(".") for part in d.relative_to(root).parts) or not clips_in(d):
                    continue
                name = nfc(d.name)
                if name in _SESSIONS:
                    name = nfc(f"{d.parent.name} - {d.name}")
                _SESSIONS[name.replace("#", "_")] = d
    return _SESSIONS


_CLIP_PATHS: dict[tuple[str, str], Path] | None = None


def raw_clip(session: str, clip: str) -> Path | None:
    """File gốc của clip, hoặc None nếu nguồn không có trên máy này."""
    global _CLIP_PATHS
    if _CLIP_PATHS is None:
        _CLIP_PATHS = {(k, nfc(c.name)): c for k, d in sessions().items() for c in clips_in(d)}
    return _CLIP_PATHS.get((nfc(session).split("#")[0], nfc(clip)))


def resources_dir() -> Path:
    return DRAFT_ROOT / PROJECT_NAME / "Resources"


def has_clip(session: str, clip: str) -> bool:
    return raw_clip(session, clip) is not None or (resources_dir() / clip).exists()


def lut_filter() -> str:
    """Bộ lọc lut3d của ffmpeg. Trên Windows dấu ':' sau tên ổ đĩa phải được thoát."""
    return "lut3d=file='" + json_path(LUT).replace(":", "\\:").replace("'", "'\\\\\\''") + "'"


# --- Điều khiển CapCut ---
def capcut_running() -> bool:
    if OS == "windows":
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CapCut.exe", "/NH"], capture_output=True).stdout
        return b"capcut.exe" in out.lower()
    return subprocess.run(["pgrep", "-f", "CapCut.app"], capture_output=True).returncode == 0


def ask_capcut_to_quit() -> None:
    """Chỉ XIN tắt, không ép: ép tắt lúc CapCut đang lưu có thể làm hỏng project."""
    if OS == "windows":
        subprocess.run(["taskkill", "/IM", "CapCut.exe"], capture_output=True)  # không có /F
    else:
        subprocess.run(["osascript", "-e", 'tell application "CapCut" to quit'], check=False)


def capcut_exe() -> Path | None:
    if OS != "windows":
        app = Path("/Applications/CapCut.app")
        return app if app.exists() else None
    base = DRAFT_ROOT
    for up in [Path(os.environ.get("LOCALAPPDATA") or "") / "CapCut", *base.parents]:
        for c in (up / "Apps" / "CapCut.exe", up / "CapCut.exe"):
            if c.exists():
                return c
    return None


def open_capcut() -> bool:
    exe = capcut_exe()
    if exe is None:
        return False
    if OS == "windows":
        subprocess.Popen([str(exe)], close_fds=True)
    else:
        subprocess.run(["open", "-a", "CapCut"], check=False)
    return True
