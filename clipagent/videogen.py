"""Video AI per adegan lewat Gemini Omni Flash (Interactions API). Opsional dan berbayar.

Gambar adegan (yang sudah memuat karakter) dipakai sebagai frame awal (image_to_video), sehingga
karakter tetap konsisten. Audio bawaan video AI dibuang karena narasi dibuat terpisah.
Perkiraan harga: sekitar US$0,10 per detik video 720p (lihat ai.google.dev/gemini-api/docs/pricing).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .gemini import api_key, with_fallbacks
from .utils import ClipAgentError, log

PRICE_PER_SECOND = 0.10
EST_SECONDS = 8


def video_models() -> list[str]:
    return [os.getenv("VIDEO_MODEL") or "gemini-omni-1.1-flash"]


def available() -> bool:
    return bool(api_key())


def generate_clip(prompt: str, image: np.ndarray | None, aspect: str, cache_dir: Path,
                  resolution: str = "720p") -> Path:
    """Buat satu klip video AI (di-cache berdasarkan prompt + gambar)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    jpg = b""
    if image is not None:
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
        jpg = buf.tobytes() if ok else b""
    key = hashlib.sha1(prompt.encode() + jpg + aspect.encode() + resolution.encode()).hexdigest()[:14]
    out = cache_dir / f"aivid_{key}.mp4"
    if out.is_file():
        return out
    import base64

    text = (f"{prompt.strip()}. Smooth cinematic camera motion, natural movement, keep the same character, "
            "no on-screen text, no captions, no logos, no watermarks.")

    def body(model):
        parts = []
        if jpg:
            parts.append({"type": "image", "data": base64.b64encode(jpg).decode(), "mime_type": "image/jpeg"})
        parts.append({"type": "text", "text": text})
        return {"model": model, "input": parts,
                "response_format": {"type": "video", "aspect_ratio": "9:16" if aspect == "9:16" else "16:9",
                                    "resolution": resolution},
                "generation_config": {"video_config": {"task": "image_to_video" if jpg else "text_to_video"}}}

    log("  Membuat video AI (bisa 1–3 menit per adegan)...")
    data, _, model = with_fallbacks(video_models(), body, "video", timeout=900, what="video")
    out.write_bytes(data)
    log(f"  Video AI siap ({model}).")
    return out


_OK_CACHE: dict[tuple, bool] = {}


def video_ok(path: Path, need: float = 0.0) -> bool:
    """File video utuh dan bisa dibaca sampai detik yang dibutuhkan (bukan file terpotong atau rusak)."""
    try:
        stt = path.stat()
    except OSError:
        return False
    key = (str(path), stt.st_size, stt.st_mtime, round(need, 2))
    if key in _OK_CACHE:
        return _OK_CACHE[key]
    ok = False
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name:format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=60)
        info = json.loads(r.stdout or "{}")
        dur = float(info.get("format", {}).get("duration") or 0)
        if r.returncode == 0 and info.get("streams") and dur >= need - 0.05:
            t = max(0.0, (need or dur) - 0.7)                 # baca bagian akhir: file terpotong gagal di sini
            r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-t", "0.7",
                                "-f", "null", "-"], capture_output=True, text=True, timeout=120)
            ok = r.returncode == 0 and not r.stderr.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        ok = False
    _OK_CACHE[key] = ok
    return ok


def fit_clip(src: Path, dur: float, width: int, height: int, dst: Path) -> Path:
    """Sesuaikan klip (stok/AI) ke ukuran & durasi adegan: crop isi layar, 30 fps, tanpa audio, diulang bila pendek.

    Hasil ditulis ke file sementara lalu diganti namanya, jadi proses yang terputus tidak meninggalkan file rusak;
    file lama yang terpotong/rusak dibuat ulang."""
    if dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime and video_ok(dst, dur):
        return dst
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
          f"fps=30,format=yuv420p")
    tmp = dst.with_name(dst.stem + ".part.mp4")
    cmd = ["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", str(src), "-t", f"{dur + 0.5:.2f}",
           "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not tmp.is_file() or not video_ok(tmp, dur):
        tmp.unlink(missing_ok=True)
        raise ClipAgentError(f"Gagal menyiapkan klip video: {(r.stderr or 'hasilnya rusak atau terlalu pendek')[-300:]}")
    os.replace(tmp, dst)
    return dst


def source_of(fit: Path) -> Path | None:
    """File asli dari klip hasil fit_clip (nama fit_<asli>_<durasi>.mp4), bila masih ada."""
    if not fit.name.startswith("fit_"):
        return None
    stem = fit.stem[4:].rsplit("_", 1)[0]
    for p in sorted(fit.parent.glob(stem + ".*")):
        if p.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv", ".m4v") and ".part" not in p.name:
            return p
    return None
