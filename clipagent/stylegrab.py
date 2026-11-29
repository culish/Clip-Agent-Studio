"""Gaya Motion dari gambar contoh: palet warna + arahan gaya (art direction) untuk penulis kode animasi.

- Palet: k-means warna gambar → bg, surface, ink, muted, accent, accent2 (kontras teks dijaga).
- Arahan gaya: dibaca AI yang bisa melihat gambar (Gemini API bila ada GEMINI_API_KEY, atau Claude Code dengan alat
  Read). Tanpa keduanya: arahan disusun dari ciri gambar (gelap/terang, cerah/kalem, datar/bertekstur, bergaris tebal).
Hasilnya dict "motion_custom" untuk pengaturan proyek (motion_style = "custom"), di-cache per isi gambar.
"""
from __future__ import annotations

import base64
import colorsys
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from .utils import ClipAgentError, extract_json, log

VISION_MODELS = ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
ASK = """Look at this reference image. A motion designer must recreate its visual STYLE (not its content) for an
animated explainer video built with HTML, CSS and SVG. Describe the style as art direction in English, 70-120 words:
illustration technique (flat vector, cel-shaded, isometric, 3D render look, paper cut, watercolor, line art, photo
collage...), shapes and line work, shading and texture, composition habits, typography feel, mood, and the kind of
motion that would suit it. Also pick fonts from this list that fit best: {fonts}.
Answer ONLY with JSON: {{"name": "2-4 word style name", "direction": "...", "head": "font", "body": "font",
"radius": 0-40}}"""


# ---------------------------------------------------------------- palet
def _hex(rgb) -> str:
    return "#" + "".join(f"{int(max(0, min(255, round(c)))):02X}" for c in rgb)


def _lum(rgb) -> float:
    def ch(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _sat(rgb) -> float:
    h, l, s = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))
    return s * (1 - abs(2 * l - 1))                      # "chroma": tinggi untuk warna cerah, rendah untuk abu/hitam/putih


def _mix(a, b, t: float):
    return tuple(a[i] * (1 - t) + b[i] * t for i in range(3))


def _hue(rgb) -> float:
    return colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))[0]


def _load(path: Path) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ClipAgentError("Gambar contoh tidak bisa dibaca. Pakai JPG, PNG, atau WEBP.")
    h, w = img.shape[:2]
    k = 240 / max(h, w)
    return cv2.resize(img, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA) if k < 1 else img


def palette(path: Path) -> dict:
    """Design token warna dari gambar."""
    img = _load(path)
    px = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).reshape(-1, 3).astype(np.float32)
    k = 7
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, labels, centers = cv2.kmeans(px, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    cols = [(tuple(float(x) for x in centers[i]), int(counts[i])) for i in np.argsort(-counts)]
    bg = cols[0][0]
    dark_bg = _lum(bg) < 0.25
    # tinta: warna gambar dengan kontras tertinggi terhadap latar; bila kurang, hitam/putih yang diwarnai sedikit
    ink = max((c for c, _ in cols), key=lambda c: contrast(c, bg))
    if contrast(ink, bg) < 7:
        ink = _mix((255, 255, 255) if dark_bg else (14, 14, 18), bg, 0.06)
    # aksen: warna paling "hidup" yang cukup berbeda dari latar; aksen 2: hue lain
    vivid = sorted((c for c, n in cols if n > len(px) * 0.01), key=_sat, reverse=True)
    accent = next((c for c in vivid if contrast(c, bg) > 1.6 and _sat(c) > 0.18), None)
    if accent is None:
        accent = (47, 107, 255) if not dark_bg else (76, 201, 240)
    def hue_gap(c):
        d = abs(_hue(c) - _hue(accent))
        return min(d, 1 - d)
    accent2 = next((c for c in vivid if c != accent and hue_gap(c) > 0.08 and _sat(c) > 0.15), None)
    if accent2 is None:                                  # warna komplementer dari aksen
        h, l, s = colorsys.rgb_to_hls(*(c / 255.0 for c in accent))
        accent2 = tuple(x * 255 for x in colorsys.hls_to_rgb((h + 0.45) % 1, l, s))
    surface = _mix(bg, (255, 255, 255), 0.6) if not dark_bg else _mix(bg, (255, 255, 255), 0.07)
    if contrast(ink, surface) < 4.5:
        surface = bg
    muted = _mix(ink, bg, 0.42)
    if contrast(muted, bg) < 4.5:
        muted = _mix(ink, bg, 0.25)
    return {"bg": _hex(bg), "surface": _hex(surface), "ink": _hex(ink), "muted": _hex(muted), "accent": _hex(accent),
            "accent2": _hex(accent2)}


def traits(path: Path) -> dict:
    """Ciri gambar sederhana untuk arahan gaya tanpa AI."""
    img = _load(path)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    edges = cv2.Canny(gray, 80, 160)
    lap = cv2.Laplacian(cv2.GaussianBlur(gray, (3, 3), 0), cv2.CV_64F)
    flat = cv2.medianBlur(gray, 5)
    noise = float(np.mean(np.abs(gray.astype(np.int16) - flat.astype(np.int16))))
    near = cv2.dilate(edges, None) > 0
    dark = gray < 60
    dark_lines = float(dark[near].mean() - dark.mean()) if near.any() else 0.0   # garis tepi gelap (outline kartun)
    return {"bright": float(gray.mean()) / 255, "sat": float(hsv[..., 1].mean()) / 255,
            "edges": float(np.mean(edges > 0)), "detail": float(np.var(lap)) ** 0.5 / 100, "noise": noise,
            "outline": dark_lines}


def heuristic_direction(t: dict) -> str:
    parts = []
    parts.append("Dark, moody scenes with glowing highlights." if t["bright"] < 0.35 else
                 "Light, airy scenes with plenty of clean background." if t["bright"] > 0.7 else "Balanced mid-tone scenes.")
    parts.append("Saturated, vivid colors used boldly." if t["sat"] > 0.45 else
                 "Muted, desaturated palette with restrained accents." if t["sat"] < 0.2 else "Moderately colorful palette.")
    if t["outline"] > 0.2:
        parts.append("Shapes have bold dark outlines like a cartoon or comic; cel shading with one hard shadow tone.")
    elif t["edges"] < 0.04:
        parts.append("Flat vector shapes without outlines, large simple color areas, soft geometric forms.")
    else:
        parts.append("Detailed illustration with fine line work and layered shapes.")
    if t["noise"] > 6:
        parts.append("Add a subtle grain or paper texture over large shapes (SVG feTurbulence at low opacity).")
    parts.append("Motion: smooth eased reveals, gentle drift on background layers, accents pop in with a little overshoot.")
    return " ".join(parts)


# ---------------------------------------------------------------- AI penglihat
def _gemini(path: Path, prompt: str) -> dict:
    import requests
    from . import gemini
    data = base64.b64encode(path.read_bytes()).decode()
    mime = "image/png" if path.suffix.lower() == ".png" else "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": data}}]}],
            "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"}}
    models = [m for m in [os.getenv("VISION_MODEL", "")] + VISION_MODELS if m]
    last = ""
    for m in dict.fromkeys(models):
        try:
            r = requests.post(f"{gemini.base_url()}/models/{m}:generateContent", json=body, timeout=120,
                              headers={"x-goog-api-key": gemini.api_key(), "Content-Type": "application/json"})
        except requests.RequestException as exc:
            last = type(exc).__name__
            continue
        if not r.ok:
            last = f"HTTP {r.status_code}"
            continue
        try:
            txt = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
            return extract_json(txt)
        except (KeyError, IndexError, ValueError, ClipAgentError) as exc:
            last = f"jawaban tidak terbaca ({type(exc).__name__})"
    raise ClipAgentError(f"Gemini tidak bisa membaca gambar: {last}")


def _claude(path: Path, prompt: str) -> dict:
    from . import agents
    exe = agents.find("claude")
    if not exe:
        raise ClipAgentError("Claude Code tidak ditemukan.")
    with tempfile.TemporaryDirectory(prefix="clipagent-look-") as tmp:
        img = Path(tmp) / ("ref" + (path.suffix.lower() or ".jpg"))
        shutil.copyfile(path, img)
        ask = f"Use the Read tool to open the image file {img.name} in the current folder, then do this:\n\n{prompt}"
        cmd = agents.launch(exe) + ["-p", "--output-format", "json", "--tools", "Read", "--allowedTools", "Read",
                                    "--no-session-persistence"]
        r = subprocess.run(cmd, input=ask, cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300, env=agents.env())
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {}
        except ValueError:
            res = {}
        if r.returncode != 0 or res.get("is_error") or not res.get("result"):
            raise ClipAgentError(f"Claude Code tidak bisa membaca gambar: {(r.stderr or str(res.get('result')))[:200]}")
        return extract_json(str(res["result"]))


def describe(path: Path, fonts: list[str]) -> dict:
    """Arahan gaya dari AI yang bisa melihat gambar, atau {} bila tidak ada."""
    from . import agents, gemini
    prompt = ASK.format(fonts=", ".join(fonts))
    tried = []
    if gemini.api_key():
        tried.append(("Gemini", _gemini))
    if agents.find("claude"):
        tried.append(("Claude Code", _claude))
    for name, fn in tried:
        try:
            data = fn(path, prompt)
            if isinstance(data, dict) and str(data.get("direction") or "").strip():
                log(f"  Gaya gambar contoh dibaca {name}.")
                return data
        except (ClipAgentError, OSError, subprocess.SubprocessError) as exc:
            log(f"  {name}: {str(exc).splitlines()[0][:160]}")
    return {}


def from_image(path: Path, cache_dir: Path) -> dict:
    """motion_custom dari gambar contoh (palet + arahan gaya), di-cache per isi gambar."""
    from . import motion
    key = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cp = cache_dir / f"look_{key}.json"
    if cp.is_file():
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    pal = palette(path)
    seen = describe(path, motion.FONTS)
    t = traits(path)
    out = dict(pal)
    out["name"] = str(seen.get("name") or "Gaya gambar contoh")[:40]
    out["direction"] = (str(seen.get("direction") or "").strip() or heuristic_direction(t))[:1400]
    out["direction"] += f" Palette taken from the reference: background {pal['bg']}, ink {pal['ink']}, accents " \
                        f"{pal['accent']} and {pal['accent2']}."
    out["head"] = seen.get("head") if seen.get("head") in motion.FONTS else ("Bangers" if t["outline"] > 0.2 else "Montserrat Black")
    out["body"] = seen.get("body") if seen.get("body") in motion.FONTS else "Plus Jakarta Sans"
    try:
        out["radius"] = max(0, min(40, int(seen.get("radius", 18 if t["edges"] < 0.06 else 10))))
    except (TypeError, ValueError):
        out["radius"] = 16
    out["source"] = "ai" if seen else "palette"
    cp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def save_upload(data_url: str, dest_dir: Path) -> Path:
    """Simpan gambar contoh (data URL) sebagai JPG/PNG di folder proyek."""
    m = data_url.split(",", 1)
    if len(m) != 2 or not m[0].startswith("data:image/"):
        raise ClipAgentError("Unggah gambar (JPG, PNG, atau WEBP).")
    raw = base64.b64decode(m[1], validate=False)
    if len(raw) > 12 * 1024 * 1024:
        raise ClipAgentError("Gambar terlalu besar (maks. 12 MB).")
    img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ClipAgentError("Gambar contoh tidak bisa dibaca.")
    h, w = img.shape[:2]
    k = 1280 / max(h, w)
    if k < 1:
        img = cv2.resize(img, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for old in dest_dir.glob("ref_*.jpg"):
        old.unlink(missing_ok=True)
    p = dest_dir / f"ref_{hashlib.sha1(raw).hexdigest()[:10]}.jpg"
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ClipAgentError("Gambar contoh tidak bisa disimpan.")
    p.write_bytes(buf.tobytes())
    return p
