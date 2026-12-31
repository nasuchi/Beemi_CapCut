"""
Mức nhạc nền dùng chung cho script dựng và audit.

Nhạc chỉ là nền: mỗi đoạn nhạc được đo độ to thật (LUFS) rồi tính volume để mọi video ra cùng một mức.
-25 LUFS lấy theo mức Hữu Anh tự chỉnh tay trong CapCut (31.12.2026: -24,6). Muốn nhỏ hơn thì giảm số này, ví dụ -28.
"""
import re
import subprocess
from pathlib import Path

import cau_hinh

MUSIC_TARGET_LUFS = -25.0
MUSIC_MAX_VOLUME = 0.50       # trần an toàn, kể cả với bài thu rất nhỏ
MUSIC_FALLBACK_VOLUME = 0.18  # khi không đo được: thà nhỏ còn hơn to
MUSIC_TOLERANCE_DB = 1.5


def measure_lufs(path: Path, start_us: int, dur_us: int) -> float | None:
    """Độ to (integrated LUFS) của đúng đoạn nhạc sẽ dùng. None nếu không đo được."""
    try:
        err = subprocess.run(
            [cau_hinh.FFMPEG, "-hide_banner", "-nostats", "-ss", f"{start_us / 1e6:.3f}", "-t", f"{dur_us / 1e6:.3f}",
             "-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        ).stderr
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"I:\s+(-?[\d.]+) LUFS", err[err.rfind("Summary:"):]) if "Summary:" in err else None
    return float(m.group(1)) if m and float(m.group(1)) > -69 else None


def background_volume(lufs: float | None, target: float = MUSIC_TARGET_LUFS) -> float:
    if lufs is None:
        return MUSIC_FALLBACK_VOLUME
    return round(min(MUSIC_MAX_VOLUME, 10 ** ((target - lufs) / 20)), 3)
