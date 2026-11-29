"""Efek suara per adegan (whoosh, pop, ding, boom, ...).

- Dengan ELEVENLABS_API_KEY: dibuat ElevenLabs Sound Effects dari teks petunjuk adegan (mis. "soft whoosh").
- Tanpa key (atau bila gagal): efek bawaan yang disintesis sendiri (gratis), dipilih dari kata kunci petunjuknya.
Hasilnya WAV 48 kHz mono, di-cache per petunjuk.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np

from . import tts
from .utils import ClipAgentError, log

SR = 48000
KINDS = {
    "whoosh": r"whoosh|swoosh|swish|transition|slide|wind|angin|sapuan|lewat",
    "pop": r"\bpop\b|bubble|appear|muncul|blip|plop|gelembung",
    "ding": r"ding|bell|chime|success|correct|benar|notif|lonceng|berhasil",
    "boom": r"boom|impact|hit|thud|explosion|ledak|dentum|bam|slam|drop",
    "click": r"click|tick|typing|keyboard|klik|ketik|ketukan|tap",
    "rise": r"rise|riser|build|tension|naik|tegang|suspense",
    "cash": r"cash|coin|money|kaching|uang|koin|register",
    "glitch": r"glitch|error|static|digital|rusak|bug",
}


def kind_of(cue: str) -> str:
    c = (cue or "").lower()
    for k, rx in KINDS.items():
        if re.search(rx, c):
            return k
    return "whoosh"


def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    return np.minimum(1.0, t / max(attack, 1e-4)) * np.exp(-t / max(decay, 1e-4))


def builtin(kind: str, seed: int = 1) -> np.ndarray:
    """Efek bawaan buatan sendiri (tanpa sampel berhak cipta)."""
    rng = np.random.default_rng(seed)
    if kind == "pop":
        n = int(0.16 * SR)
        t = np.arange(n) / SR
        f = 900 * np.exp(-t * 18) + 380
        y = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.002, 0.04)
    elif kind == "ding":
        n = int(1.1 * SR)
        t = np.arange(n) / SR
        y = sum(a * np.sin(2 * np.pi * f * t) for f, a in ((1318.5, 0.6), (2637, 0.25), (3951, 0.1))) * _env(n, 0.003, 0.35)
    elif kind == "boom":
        n = int(1.0 * SR)
        t = np.arange(n) / SR
        f = 110 * np.exp(-t * 3) + 38
        y = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.004, 0.32)
        y += 0.35 * rng.standard_normal(n) * _env(n, 0.001, 0.05)
    elif kind == "click":
        n = int(0.05 * SR)
        y = rng.standard_normal(n) * _env(n, 0.0005, 0.006)
        y = np.convolve(y, np.ones(4) / 4, mode="same")
    elif kind == "rise":
        n = int(1.6 * SR)
        t = np.arange(n) / SR
        f = 180 * (2 ** (t * 2.2))
        y = 0.6 * np.sin(2 * np.pi * np.cumsum(f) / SR) * (t / t[-1]) ** 2
        y += 0.25 * rng.standard_normal(n) * (t / t[-1]) ** 3
    elif kind == "cash":
        a, b = builtin("click", seed), builtin("ding", seed + 1)[: int(0.6 * SR)] * 0.8
        y = np.concatenate([a, np.zeros(int(0.04 * SR)), b])
    elif kind == "glitch":
        n = int(0.45 * SR)
        y = np.sign(np.sin(2 * np.pi * 70 * np.arange(n) / SR)) * 0.4 + rng.standard_normal(n) * 0.3
        gate = (np.floor(np.arange(n) / (SR * 0.03)) % 2).astype(float)
        y = y * gate * _env(n, 0.002, 0.2)
    else:                                                    # whoosh: derau yang disaring dan menyapu
        n = int(0.7 * SR)
        x = rng.standard_normal(n)
        t = np.arange(n) / SR
        k = np.clip((np.sin(np.pi * t / t[-1]) * 0.18), 0.01, 0.2)
        y = np.zeros(n)
        acc = 0.0
        for i in range(n):                                   # filter lolos-rendah satu kutub dengan koefisien berubah
            acc += k[i] * (x[i] - acc)
            y[i] = acc
        y *= np.sin(np.pi * t / t[-1]) ** 1.5 * 3.0
    y = np.asarray(y, dtype=np.float32)
    peak = float(np.abs(y).max() or 1.0)
    return (y / peak * 0.8).astype(np.float32)


def _eleven(cue: str, seconds: float, out: Path) -> None:
    import requests
    r = requests.post(f"{tts.eleven_base()}/v1/sound-generation", headers={"xi-api-key": tts.eleven_key()},
                      json={"text": cue, "duration_seconds": round(min(4.0, max(0.6, seconds)), 1),
                            "prompt_influence": 0.4}, timeout=120)
    if r.status_code == 401:
        raise ClipAgentError("ElevenLabs menolak API key.")
    if not r.ok or not r.content:
        raise ClipAgentError(f"ElevenLabs Sound Effects gagal (HTTP {r.status_code}): {r.text[:160]}")
    out.write_bytes(r.content)


def make(cue: str, cache_dir: Path, seconds: float = 1.2) -> Path | None:
    """WAV efek suara untuk satu petunjuk adegan, atau None bila petunjuknya kosong."""
    cue = re.sub(r"\s+", " ", cue or "").strip()[:120]
    if not cue or cue.lower() in ("-", "none", "tidak ada", "no sfx"):
        return None
    use_el = bool(tts.eleven_key())
    key = hashlib.sha1(f"{cue}|{seconds:.1f}|{'el' if use_el else 'b1'}".encode()).hexdigest()[:12]
    cache_dir.mkdir(parents=True, exist_ok=True)
    wav = cache_dir / f"sfx_{key}.wav"
    if wav.is_file():
        return wav
    if use_el:
        raw = cache_dir / f"sfx_{key}.mp3"
        try:
            _eleven(cue, seconds, raw)
            tts._to_wav48(raw, wav)
            raw.unlink(missing_ok=True)
            return wav
        except (ClipAgentError, OSError) as exc:
            raw.unlink(missing_ok=True)
            log(f"  Efek suara ElevenLabs gagal ({str(exc).splitlines()[0][:140]}); memakai efek bawaan.")
            wav = cache_dir / f"sfx_{hashlib.sha1(f'{cue}|{seconds:.1f}|b1'.encode()).hexdigest()[:12]}.wav"
            if wav.is_file():
                return wav
    seed = int(hashlib.sha1(cue.encode()).hexdigest()[:6], 16)
    tts.write_wav(wav, builtin(kind_of(cue), seed), SR)
    return wav
