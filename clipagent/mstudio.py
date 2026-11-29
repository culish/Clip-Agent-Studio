"""Motion bertahap: video motion graphics lewat obrolan bertahap, disetujui di tiap langkah.

Alur: brief → AI mengusulkan 3 konsep → uji gaya (gambar adegan 1; belum memakai kredit suara) → naskah per adegan →
suara → animasi semua adegan → MP4. Setelah video jadi, revisi cukup satu kalimat ("perpendek adegan 3",
"suaranya lebih santai", "warna latar lebih gelap"); setiap video tersimpan sebagai versi yang bisa dipulihkan, dan
format lain (9:16, 16:9, 1:1) bisa dibuat dari naskah yang sama.

Proyeknya proyek biasa tab Buat video (visual Motion AI), jadi juga bisa dibuka di editor lengkap. Status alurnya
disimpan di project["ms"].
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from . import motion, music, remake, stylegrab, tts
from .utils import ClipAgentError, check_cancel, log, progress

STEPS = ("concepts", "style", "script", "voice", "video")
STEP_NAMES = {"concepts": "Konsep", "style": "Uji gaya", "script": "Naskah", "voice": "Suara", "video": "Video"}
LENGTHS = (15, 30, 45, 60, 90)
SFX_HINT = ("soft whoosh", "pop", "ding", "boom", "click", "riser", "cash register", "glitch")


# ---------------------------------------------------------------- data
def _ms(proj: dict) -> dict:
    ms = proj.setdefault("ms", {})
    ms.setdefault("step", "concepts")
    ms.setdefault("brief", {})
    ms.setdefault("concepts", [])
    ms.setdefault("style_test", {})
    ms.setdefault("voice", {})
    ms.setdefault("chat", [])
    ms.setdefault("versions", [])
    return ms


def _say(ms: dict, who: str, text: str, **extra) -> None:
    text = re.sub(r"\s+\n", "\n", str(text or "")).strip()
    if text:
        ms["chat"].append({"who": who, "text": text[:1500], "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "step": ms.get("step", ""), **extra})
        ms["chat"] = ms["chat"][-120:]


def _lang(st: dict) -> str:
    return "English" if st.get("audience") == "us" else "Bahasa Indonesia"


def _mdir(out_dir: Path, pid: str) -> Path:
    d = remake.pdir(out_dir, pid) / "ms"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_all(out_dir: Path) -> list[dict]:
    out = []
    for it in remake.list_projects(out_dir):
        try:
            proj = remake.load(out_dir, it["id"])
        except ClipAgentError:
            continue
        if "ms" not in proj:
            continue
        ms = proj["ms"]
        out.append({"id": it["id"], "title": it["title"] or ms.get("brief", {}).get("idea", "")[:70],
                    "step": ms.get("step"), "updated": it["updated"], "versions": len(ms.get("versions", [])),
                    "aspect": proj["settings"].get("aspect")})
    return out


def meta() -> dict:
    pub = motion.public()
    return {"steps": [{"id": s, "name": STEP_NAMES[s]} for s in STEPS], "lengths": LENGTHS,
            "recipes": {k: pub["styles"][k] for k in motion.RECIPES},
            "styles": {k: v for k, v in pub["styles"].items() if v["group"] != "resep"},
            "aspects": list(remake.ASPECTS)}


def new(out_dir: Path, body: dict) -> dict:
    from . import reels
    idea = re.sub(r"\s+", " ", str(body.get("idea") or "")).strip()
    if len(idea) < 5:
        raise ClipAgentError("Tulis ide atau brief videonya dulu (minimal satu kalimat).")
    length = int(body.get("length") or 30) if str(body.get("length") or "30").isdigit() else 30
    length = min(LENGTHS, key=lambda x: abs(x - length))
    recipe = str(body.get("recipe") or "auto")
    if recipe not in ("auto", "image") and recipe not in motion.STYLES:
        recipe = "auto"
    engine = body.get("engine") if body.get("engine") in reels.ENGINES else "auto"
    settings = {"visual": "motion", "length": length, "aspect": body.get("aspect") or "9:16",
                "audience": "us" if body.get("audience") == "us" else "id",
                "voice_engine": body.get("voice_engine") or "edge", "voice": str(body.get("voice") or ""),
                "sfx": bool(body.get("sfx", True)), "captions": bool(body.get("captions", False)), "music": "auto",
                "motion_engine": engine if engine in motion.ENGINES else "auto"}
    if recipe in motion.STYLES:
        settings["motion_style"] = recipe
    proj = remake.new_project(out_dir, idea, settings)
    ms = _ms(proj)
    ms["brief"] = {"idea": idea[:4000], "recipe": recipe, "engine": engine,
                   "audience_note": str(body.get("audience_note") or "").strip()[:300]}
    if recipe == "image":
        if not str(body.get("image") or "").startswith("data:image/"):
            raise ClipAgentError("Pilih gambar contoh untuk gaya 'Dari gambar contoh'.")
        ref = stylegrab.save_upload(str(body["image"]), _mdir(out_dir, proj["id"]))
        ms["brief"]["image"] = ref.name
    _say(ms, "me", idea + (f"\nPenonton: {ms['brief']['audience_note']}" if ms["brief"]["audience_note"] else ""))
    return remake.save(out_dir, proj)


def set_image(out_dir: Path, pid: str, data_url: str) -> dict:
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    ref = stylegrab.save_upload(data_url, _mdir(out_dir, pid))
    ms["brief"].update(image=ref.name, recipe="image")
    ms["style_test"] = {}
    if STEPS.index(ms["step"]) > STEPS.index("style"):
        ms["step"] = "style"
    _say(ms, "me", "Gaya dari gambar contoh ini.", image=ref.name)
    return remake.save(out_dir, proj)


def view(out_dir: Path, proj: dict) -> dict:
    """Proyek untuk UI: data proyek + alur bertahap dengan URL gambar, suara, video, dan versi."""
    out = remake.public(out_dir, proj)
    d = remake.pdir(out_dir, proj["id"])
    ms = json.loads(json.dumps(_ms(proj)))
    md = d / "ms"
    stt = ms.get("style_test") or {}
    stt["still_urls"] = [remake._url(out_dir, md / f) for f in stt.get("stills", []) if (md / f).is_file()]
    stt.pop("code", None)
    if ms["brief"].get("image") and (md / ms["brief"]["image"]).is_file():
        ms["brief"]["image_url"] = remake._url(out_dir, md / ms["brief"]["image"])
    for m in ms["chat"]:
        if m.get("image") and (md / m["image"]).is_file():
            m["image_url"] = remake._url(out_dir, md / m["image"])
    adir = d / "assets"
    ms["voice"]["urls"] = [remake._url(out_dir, adir / f) if f and (adir / f).is_file() else ""
                           for f in ms["voice"].get("files", [])]
    vid = d / (ms.get("video") or "-")
    ms["video_url"] = remake._url(out_dir, vid) if ms.get("video") and vid.is_file() else ""
    for v in ms["versions"]:
        f = d / (v.get("file") or "-")
        v["video_url"] = remake._url(out_dir, f) if v.get("file") and f.is_file() else ""
    ms["style_name"] = motion._style(proj["settings"].get("motion_style") or "clean",
                                     proj["settings"].get("motion_custom"))["name"]
    out["ms"] = ms
    return out


# ---------------------------------------------------------------- AI teks
def _ask(out_dir: Path, proj: dict, system: str, prompt: str) -> dict:
    from . import reels
    return reels.ai_json(proj["ms"]["brief"].get("engine") or "auto", system, prompt, out_dir,
                         proj["settings"].get("audience", "id"))


def _recipes_block() -> str:
    return "\n".join(f"- {k}: {motion.STYLES[k]['name']} ({motion.STYLES[k].get('desc', '')})" for k in motion.RECIPES)


CONCEPT_SYSTEM = """You are the creative director of a studio that makes motion-graphics explainer and promo videos in
code (animated typography, SVG illustration, diagrams, maps, product shots). You turn a client brief into strong,
distinct video concepts. Answer ONLY with valid JSON."""

CONCEPT_PROMPT = """Client brief: \"\"\"{idea}\"\"\"
{audience}Video length: about {length} seconds. Format: {aspect}. Language of everything the viewer sees or hears: {lang}.

Visual style recipes (art direction presets) you can choose from:
{recipes}
{recipe_rule}
Propose 3 clearly different concepts (different angle, structure and hook). For each give:
"title" (max 8 words), "hook" (the first spoken line, max 14 words, in {lang}, creates curiosity),
"headline" (2-5 words shown on screen in the first scene, in {lang}), "angle" (one sentence),
"beats" (3-6 short story beats in {lang}), "recipe" (one recipe id from the list), "look" (one English sentence: what
the first scene shows and how it moves), "why" (one sentence in {lang}: why it works for this audience).
Also "reply": one friendly sentence to the client in {lang} introducing the concepts.
Do not invent precise statistics.
JSON: {{"reply": "", "concepts": [{{...}}, {{...}}, {{...}}]}}"""

SCRIPT_SYSTEM = remake.SCRIPT_SYSTEM.replace("faceless YouTube Shorts and TikTok channels", "motion-graphics videos")

SCRIPT_PROMPT = """Write the full script for this approved concept.

Brief: \"\"\"{idea}\"\"\"
Concept: {concept}
Language for narration, headings, title and description: {lang}. {audience}
Target length: about {seconds} seconds of narration (about {words} words in total), {scenes} scenes.
Scene 1 narration starts with the hook: "{hook}". Follow the beats in order; end with a short call to action.
Do not invent precise statistics, quotes or names.
{motion_rules}
- "sound": a short English sound-effect cue for the moment the scene starts, e.g. {sfx} — or "" for no effect.
  Give an effect to about half of the scenes, where something appears, lands or changes.
{feedback}
JSON: {{"reply": "one sentence to the client in {lang}", "title": "", "description": "", "hashtags": [], "mood": "santai|semangat|inspiratif|dramatis|misteri|teknologi",
"scenes": [{{"narration": "", "heading": "", "prompt": "", "sound": ""}}]}}"""

STYLE_SYSTEM = """You are the art director of a motion-graphics studio. The client reviewed a style test frame and gives
feedback in one sentence. Translate it into concrete changes. Answer ONLY with valid JSON."""

STYLE_PROMPT = """Current style: {name}. Design tokens: {tokens}.
Art direction: {direction}
Recipes available (switch only if the client clearly wants a different kind of look):
{recipes}

Client feedback on the test frame: \"{text}\"

Return JSON: {{"recipe": "recipe id or empty", "colors": {{"bg"?: "#RRGGBB", "surface"?, "ink"?, "muted"?, "accent"?,
"accent2"?}}, "head"?: "font from: {fonts}", "direction": "an English sentence to ADD to the art direction, or empty",
"note": "an English instruction for the animator about this test scene (layout, objects, motion), or empty",
"reply": "one short sentence to the client in {lang} saying what will change"}}
Keep text readable: ink must contrast strongly with bg."""

PLAN_SYSTEM = """You are the editor of a motion-graphics video studio. The client asks for a change in one sentence,
without starting over. Turn the request into precise edit actions on the current project. Answer ONLY with valid JSON."""

PLAN_PROMPT = """PROJECT
Title: {title}
Format: {aspect} · captions {captions} · sound effects {sfx} · music mood {mood} (volume {volume})
Voice: engine {engine}, voice "{voice}" ({voice_name}), speaking style "{vstyle}"
Voice choices for this engine: {voices}
Visual style: {style} ({style_id}). Recipes: {recipes}
Music moods: {moods}

SCRIPT (scene number: narration | on-screen heading | visual direction | sound effect)
{scenes}

CLIENT REQUEST: \"{text}\"

ACTIONS you can use (scene numbers = the numbers above):
{{"do":"edit","scene":N,"narration"?,"heading"?,"visual"?,"sound"?}}  rewrite fields; narration/heading in {lang}.
   "Shorten scene 3" = give the shorter narration. "Remove the sound of scene 2" = "sound":"".
{{"do":"animate","scene":N,"note":"English instruction for the animator"}}  change only how scene N looks or moves.
{{"do":"delete","scene":N}}   {{"do":"insert","after":N,"narration","heading","visual","sound"}} (after 0 = at the start)
{{"do":"move","scene":N,"to":M}}
{{"do":"voice","engine"?:"gemini|edge|elevenlabs","voice"?:"voice id from the list","style"?:"English speaking style, e.g. relaxed, warm, conversational"}}
{{"do":"style","recipe"?:"recipe id","colors"?:{{"bg","surface","ink","muted","accent","accent2"}},"direction"?:"English art direction to add"}}  whole-video look.
{{"do":"music","mood"?:"mood id","volume"?:0.0-1.0,"off"?:true}}
{{"do":"captions","on":true|false}}   {{"do":"sfx","on":true|false}}   {{"do":"aspect","value":"9:16|16:9|1:1"}}
{{"do":"title","value":"..."}}
{{"do":"rewrite","instruction":"English instruction"}}  ONLY when the request changes the whole script (tone, length, angle).
Use the fewest actions that do exactly what was asked; do not touch anything else.
If the request is unclear, return no actions and ask one short question in "reply".
JSON: {{"reply": "one or two sentences to the client in {lang} saying what you changed", "actions": [ ... ]}}"""


# ---------------------------------------------------------------- 1. konsep
def concepts(out_dir: Path, pid: str, text: str = "") -> dict:
    proj = remake.load(out_dir, pid)
    st, ms = proj["settings"], _ms(proj)
    b = ms["brief"]
    lang = _lang(st)
    if text:
        _say(ms, "me", text)
        remake.save(out_dir, proj)
    fixed = b.get("recipe") not in ("auto", "image", None)
    rule = (f"The client chose the recipe \"{b['recipe']}\": use it for all 3 concepts.\n" if fixed else
            "The client will supply the look from a reference image: still pick the closest recipe id.\n"
            if b.get("recipe") == "image" else "Pick the recipe that suits each concept best (they may differ).\n")
    prompt = CONCEPT_PROMPT.format(idea=b["idea"], length=st["length"], aspect=st["aspect"], lang=lang,
                                   recipes=_recipes_block(), recipe_rule=rule,
                                   audience=f"Audience: {b['audience_note']}.\n" if b.get("audience_note") else "")
    if text and ms["concepts"]:
        prompt += ("\n\nYour previous concepts were:\n" + json.dumps(ms["concepts"], ensure_ascii=False)[:5000]
                   + f"\nThe client's feedback: \"{text}\". Propose 3 new concepts that answer it.")
    progress(0.15, "AI menyusun 3 konsep")
    data = _ask(out_dir, proj, CONCEPT_SYSTEM, prompt)
    rows = []
    for c in (data.get("concepts") or [])[:3]:
        if not isinstance(c, dict) or not str(c.get("hook") or "").strip():
            continue
        rec = c.get("recipe") if c.get("recipe") in motion.RECIPES else (b["recipe"] if fixed else motion.RECIPES[0])
        rows.append({"title": str(c.get("title") or "Konsep")[:80], "hook": str(c["hook"]).strip()[:160],
                     "headline": str(c.get("headline") or "")[:60], "angle": str(c.get("angle") or "")[:300],
                     "beats": [str(x)[:140] for x in (c.get("beats") or []) if str(x).strip()][:6],
                     "recipe": b["recipe"] if fixed else rec, "look": str(c.get("look") or "")[:300],
                     "why": str(c.get("why") or "")[:300]})
    if not rows:
        raise ClipAgentError("AI tidak mengusulkan konsep. Coba lagi atau ganti penulis AI.")
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    ms.update(concepts=rows, concept=None, step="concepts")
    _say(ms, "ai", str(data.get("reply") or "Ini 3 konsep untuk brief Anda. Pilih satu, atau minta konsep lain."))
    remake.save(out_dir, proj)
    progress(1.0, "Konsep siap")
    return {"concepts": len(rows)}


def pick(out_dir: Path, pid: str, i: int) -> dict:
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    if not 0 <= i < len(ms["concepts"]):
        raise ClipAgentError("Konsep tidak ditemukan.")
    c = ms["concepts"][i]
    ms["concept"] = i
    st = proj["settings"]
    if ms["brief"].get("recipe") == "auto" and c.get("recipe") in motion.STYLES:
        st["motion_style"] = c["recipe"]
        st.pop("motion_custom", None)
    ms["style_test"] = {}
    ms["step"] = "style"
    proj["script"]["title"] = c["title"]
    _say(ms, "me", f"Pilih konsep {i + 1}: {c['title']}")
    return remake.save(out_dir, proj)


# ---------------------------------------------------------------- 2. uji gaya
def apply_style(st: dict, recipe: str = "", colors: dict | None = None, direction: str = "", head: str = "") -> bool:
    """Ubah gaya visual seluruh video. Warna/arah tambahan mengubah gaya jadi 'gaya sendiri' (custom)."""
    changed = False
    if recipe and recipe in motion.STYLES and recipe != st.get("motion_style"):
        st["motion_style"] = recipe
        st.pop("motion_custom", None)
        changed = True
    colors = {k: v.upper() for k, v in (colors or {}).items() if k in motion.TOKENS[:6] and remake.HEX.fullmatch(str(v))}
    direction = re.sub(r"\s+", " ", direction or "").strip()
    if colors or direction or head in motion.FONTS:
        cur = motion._style(st.get("motion_style") or "clean", st.get("motion_custom"))
        if colors.get("bg") and stylegrab.contrast(_rgb(colors["bg"]), _rgb(colors.get("ink") or cur["ink"])) < 4.5:
            dark = stylegrab._lum(_rgb(colors["bg"])) < 0.25          # tinta ikut agar teks tetap terbaca
            colors["ink"] = "#F5F5F7" if dark else "#141418"
            colors.setdefault("muted", "#B8B8C2" if dark else "#55555F")
        custom = {k: cur[k] for k in motion.TOKENS if k in cur}
        custom.update(colors)
        if head in motion.FONTS:
            custom["head"] = head
        base_name = cur["name"].removesuffix(" (disesuaikan)")
        custom["name"] = (base_name + " (disesuaikan)")[:40]
        custom["direction"] = (" ".join(x for x in (cur.get("direction", ""), direction) if x))[-1500:]
        st["motion_custom"] = custom
        st["motion_style"] = "custom"
        changed = True
    return changed


def _rgb(h: str) -> tuple:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _test_row(proj: dict) -> dict:
    ms = proj["ms"]
    c = ms["concepts"][ms["concept"]]
    narration = c["hook"]
    n = len(narration.split())
    dur = round(max(3.2, min(8.0, n / 2.4 + 1.0)), 2)
    words = tts.estimate_words(narration, 0.15, dur - 0.35)
    notes = " ".join(ms["style_test"].get("notes", [])[-3:])
    return {"sid": "s1", "i": 0, "dur": dur, "narration": narration, "heading": c.get("headline") or c["title"],
            "prompt": c.get("look") or "", "words": words, "rev": proj["settings"].get("motion_rev", 0), "note": notes}


def _props(proj: dict, x: dict, code: dict, W: int, H: int) -> dict:
    st = proj["settings"]
    sc_ = {"start": 0, "dur": x["dur"], "heading": x["heading"], "bubble": "", "sfx": "", "camera": "static",
           "transition": "none", "motion": {k: code[k] for k in ("html", "css", "js")}, "sceneWords": x["words"],
           "motionId": x["sid"], "lang": "en" if st["audience"] == "us" else "id"}
    return {"fps": 30, "width": W, "height": H, "duration": x["dur"], "audioParts": [], "words": [], "scenes": [sc_],
            "progressBar": False, "hook": "", "style": remake._motion_style({**st, "captions": False}),
            "motionDesign": remake.mdesign(st)}


def style_test(out_dir: Path, pid: str, text: str = "") -> dict:
    """Gambar adegan 1 dengan gaya terpilih: kode animasi ditulis + diuji + 3 frame. Belum memakai suara."""
    from .animation import _run_remotion
    proj = remake.load(out_dir, pid)
    st, ms = proj["settings"], _ms(proj)
    if ms.get("concept") is None:
        raise ClipAgentError("Pilih konsep dulu.")
    md = _mdir(out_dir, pid)
    stt = ms["style_test"]
    if ms["brief"].get("recipe") == "image" and ms["brief"].get("image") and stt.get("image") != ms["brief"]["image"]:
        progress(0.05, "Membaca gaya gambar contoh")
        look = stylegrab.from_image(md / ms["brief"]["image"], md)
        st["motion_custom"] = {k: v for k, v in look.items() if k in motion.TOKENS + ("name", "direction")}
        st["motion_style"] = "custom"
        stt["image"] = ms["brief"]["image"]
        _say(ms, "ai", f"Gaya dari gambar contoh: {look['name']}" + ("" if look.get("source") == "ai" else
             " (palet warna diambil dari gambar; untuk membaca gaya gambarnya juga, isi GEMINI_API_KEY atau login Claude Code)."))
    if text:
        _say(ms, "me", text)
        progress(0.08, "AI menerjemahkan masukan gaya")
        cur = motion._style(st.get("motion_style") or "clean", st.get("motion_custom"))
        data = _ask(out_dir, proj, STYLE_SYSTEM, STYLE_PROMPT.format(
            name=cur["name"], tokens=json.dumps({k: cur[k] for k in motion.TOKENS if k in cur}),
            direction=cur.get("direction") or "-", recipes=_recipes_block(), text=text, fonts=", ".join(motion.FONTS),
            lang=_lang(st)))
        apply_style(st, str(data.get("recipe") or ""), data.get("colors") if isinstance(data.get("colors"), dict) else {},
                    str(data.get("direction") or ""), str(data.get("head") or ""))
        if str(data.get("note") or "").strip():
            stt["notes"] = (stt.get("notes", []) + [str(data["note"]).strip()[:300]])[-3:]
        st["motion_rev"] = (st.get("motion_rev", 0) + 1) % 100000
        if data.get("reply"):
            _say(ms, "ai", str(data["reply"]))
    stt["approved"] = False
    remake.save(out_dir, proj)

    W, H = remake._dims(st["aspect"])
    lang = "en" if st["audience"] == "us" else "id"
    x = _test_row(proj)
    adir = remake.pdir(out_dir, pid) / "assets"
    adir.mkdir(parents=True, exist_ok=True)
    opts = dict(style_id=st.get("motion_style") or "clean", W=W, H=H, lang=lang, captions=False,
                engine=st.get("motion_engine") or "auto", client_factory=lambda: remake._llm(out_dir, st["audience"]),
                custom=st.get("motion_custom"), note="")
    title = proj["script"].get("title") or ms["brief"]["idea"][:80]
    codes = motion.generate([x], title=title, topic=ms["brief"]["idea"][:300], adir=adir,
                            progress_cb=lambda f, m: progress(0.1 + 0.5 * f, "Menulis animasi uji gaya"), **opts)
    design = remake.mdesign(st)

    def still(row):
        code = codes[row["sid"]]
        key = hashlib.sha1(json.dumps([code, design, W, H, row["dur"]], sort_keys=True).encode()).hexdigest()[:12]
        return adir / f"thumb_motion_{key}.jpg", _props(proj, row, code, W, H), max(0.3, row["dur"] - 0.4)

    good, changed = {}, set()
    remake._motion_check([x], {"s1": x}, codes, [{}], still, opts, adir, 0.6, 0.3, good, changed)
    if "s1" in changed:
        motion.save_cache(x, codes["s1"])
    code = codes["s1"]
    key = hashlib.sha1(json.dumps([code, design, W, H], sort_keys=True).encode()).hexdigest()[:10]
    frames = [round(x["dur"] * f, 2) for f in (0.3, 0.62)] + [round(max(0.3, x["dur"] - 0.3), 2)]
    names = [f"style_{key}_{k}.jpg" for k in range(len(frames))]
    todo = [{"props": _props(proj, x, code, W, H), "frame": int(t * 30), "output": str((md / n).resolve())}
            for t, n in zip(frames, names) if not (md / n).is_file()]
    if todo:
        _run_remotion({"mode": "stills", "props": todo[0]["props"], "stills": todo, "scale": 0.5}, 0.9, 0.99,
                      "Menggambar frame uji gaya")
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    st = proj["settings"]
    ms["style_test"].update(code={k: code[k] for k in ("html", "css", "js")}, stills=[n for n in names if (md / n).is_file()],
                            fallback=bool(code.get("fallback")), approved=False,
                            skey=motion.style_key(st.get("motion_style") or "clean", st.get("motion_custom")))
    ms["step"] = "style"
    name = motion._style(st.get("motion_style") or "clean", st.get("motion_custom"))["name"]
    _say(ms, "ai", (f"Uji gaya adegan 1 dengan gaya \"{name}\" siap. Suara belum dibuat, jadi belum ada kredit terpakai. "
                    "Setujui gaya ini, atau tulis apa yang perlu diubah.") +
         (" Catatan: kode animasi belum bisa ditulis AI, ini animasi cadangan." if code.get("fallback") else ""))
    remake.save(out_dir, proj)
    progress(1.0, "Uji gaya siap")
    return {"stills": len(ms["style_test"]["stills"])}


# ---------------------------------------------------------------- 3. naskah
def script(out_dir: Path, pid: str, text: str = "", say_me: bool = True) -> dict:
    proj = remake.load(out_dir, pid)
    st, ms = proj["settings"], _ms(proj)
    if ms.get("concept") is None:
        raise ClipAgentError("Pilih konsep dulu.")
    c = ms["concepts"][ms["concept"]]
    lang = _lang(st)
    seconds = st["length"]
    words = int(seconds * (2.5 if st["audience"] == "us" else 2.2))
    n = max(3, min(18, round(seconds / 5)))
    fb = ""
    if text:
        if say_me:
            _say(ms, "me", text)
            remake.save(out_dir, proj)
        cur = [{k: s.get(k, "") for k in ("narration", "heading", "prompt", "sound")} for s in proj["script"]["scenes"]]
        fb = ("\nCurrent script:\n" + json.dumps(cur, ensure_ascii=False)[:6000] +
              f"\nRewrite it applying the client's feedback: \"{text}\". Keep what they did not ask to change.")
    prompt = SCRIPT_PROMPT.format(
        idea=ms["brief"]["idea"], concept=json.dumps({k: c[k] for k in ("title", "angle", "beats")}, ensure_ascii=False),
        lang=lang, audience=f"Audience: {ms['brief']['audience_note']}." if ms["brief"].get("audience_note") else "",
        seconds=seconds, words=words, scenes=n, hook=c["hook"], motion_rules=remake.MOTION_SCRIPT.strip(),
        sfx=", ".join(f'"{x}"' for x in SFX_HINT), feedback=fb)
    progress(0.2, "AI menulis naskah per adegan")
    data = _ask(out_dir, proj, SCRIPT_SYSTEM, prompt)
    rows = []
    for i, s in enumerate(data.get("scenes") or []):
        if isinstance(s, dict):
            rows.append({"narration": s.get("narration"), "heading": s.get("heading"), "prompt": s.get("prompt"),
                         "sound": s.get("sound"), "camera": "static", "transition": "fade" if i else "none"})
    scenes = remake.clean_scenes(rows)
    if not scenes:
        raise ClipAgentError("AI tidak menulis adegan. Coba lagi.")
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    tags = [re.sub(r"[^\w]", "", str(t)) for t in (data.get("hashtags") or []) if str(t).strip()][:8]
    proj["script"].update(title=str(data.get("title") or c["title"])[:100], scenes=scenes, hashtags=tags,
                          description=str(data.get("description") or "")[:4000],
                          mood=data.get("mood") if data.get("mood") in music.MOODS else proj["script"].get("mood", "santai"))
    proj.pop("preview", None)
    ms["step"] = "script"
    ms["voice"] = {}
    total = sum(len(s["narration"].split()) for s in scenes) / (2.5 if st["audience"] == "us" else 2.2)
    _say(ms, "ai", str(data.get("reply") or "Naskah siap.") +
         f" {len(scenes)} adegan, sekitar {round(total)} detik. Ubah langsung di tabel, minta revisi, atau setujui.")
    remake.save(out_dir, proj)
    progress(1.0, "Naskah siap")
    return {"scenes": len(scenes)}


def save_script(out_dir: Path, pid: str, body: dict) -> dict:
    proj = remake.load(out_dir, pid)
    rows = [s for s in (body.get("scenes") or []) if isinstance(s, dict)]
    by_id = {s["id"]: s for s in proj["script"].get("scenes", [])}
    merged = []
    for s in rows:
        base = dict(by_id.get(str(s.get("id")), {"camera": "static", "transition": "fade"}))
        base.update({k: s[k] for k in ("id", "narration", "heading", "prompt", "sound", "motion_note") if k in s})
        merged.append(base)
    scenes = remake.clean_scenes(merged)
    if not scenes:
        raise ClipAgentError("Naskah tidak boleh kosong.")
    proj["script"]["scenes"] = scenes
    if str(body.get("title") or "").strip():
        proj["script"]["title"] = str(body["title"]).strip()[:100]
    ms = _ms(proj)
    if STEPS.index(ms["step"]) > STEPS.index("script"):
        ms["voice"]["approved"] = False
    return remake.save(out_dir, proj)


# ---------------------------------------------------------------- 4. suara
def voice(out_dir: Path, pid: str) -> dict:
    proj = remake.load(out_dir, pid)
    st, ms = proj["settings"], _ms(proj)
    scenes = remake.clean_scenes(proj["script"].get("scenes"))
    if not scenes:
        raise ClipAgentError("Naskah masih kosong.")
    adir = remake.pdir(out_dir, pid) / "assets"
    adir.mkdir(parents=True, exist_ok=True)
    eng, v, style = remake.voice_params(out_dir, st)
    vo = remake.narrate(st, scenes, adir, eng, v, style, lambda f, m: progress(0.05 + 0.9 * f, m))
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    used = {x.get("engine") for x in vo}
    ms["voice"] = {"files": [x["file"] for x in vo], "durations": [round(x["duration"], 2) for x in vo],
                   "ids": [s["id"] for s in scenes], "approved": False, "engine": ", ".join(sorted(e for e in used if e))}
    ms["step"] = "voice"
    total = sum(x["duration"] for x in vo)
    _say(ms, "ai", f"Suara {len(vo)} adegan siap ({round(total)} detik, {ms['voice']['engine'] or eng}). "
                   "Dengarkan, lalu setujui atau minta perubahan, mis. \"suaranya lebih santai\".")
    remake.save(out_dir, proj)
    progress(1.0, "Suara siap")
    return {"duration": round(total, 1)}


# ---------------------------------------------------------------- 5. video + versi
def _state_hash(proj: dict) -> str:
    st = {k: v for k, v in proj["settings"].items() if k != "ms"}
    return hashlib.sha1(json.dumps([proj["script"], st], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def snapshot(out_dir: Path, proj: dict, label: str, file: str = "") -> dict | None:
    """Cadangan otomatis: naskah + pengaturan (+ video) sebagai versi yang bisa dipulihkan."""
    ms = _ms(proj)
    h = _state_hash(proj)
    if ms["versions"] and ms["versions"][-1]["hash"] == h and (not file or ms["versions"][-1].get("file") == file):
        return None
    n = (ms["versions"][-1]["n"] + 1) if ms["versions"] else 1
    vd = remake.pdir(out_dir, proj["id"]) / "versions"
    vd.mkdir(parents=True, exist_ok=True)
    (vd / f"v{n}.json").write_text(json.dumps({"script": proj["script"], "settings": proj["settings"]},
                                              ensure_ascii=False), encoding="utf-8")
    entry = {"n": n, "label": label[:120], "created": time.strftime("%Y-%m-%d %H:%M:%S"), "file": file, "hash": h,
             "aspect": proj["settings"].get("aspect")}
    ms["versions"].append(entry)
    ms["versions"] = ms["versions"][-40:]
    return entry


def render(out_dir: Path, pid: str, label: str = "") -> dict:
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    ms["step"] = "video"
    remake.save(out_dir, proj)
    res = remake.render(out_dir, pid)
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    ms["video"] = res["file"]
    ms["voice"]["approved"] = True
    v = snapshot(out_dir, proj, label or "Video pertama", res["file"]) or ms["versions"][-1]
    if v.get("file") != res["file"]:
        v["file"] = res["file"]
    falls = sum(1 for s in (proj.get("preview") or {}).get("scenes", []) if s.get("motion_fallback"))
    _say(ms, "ai", f"Video v{v['n']} selesai ({res['duration']:.0f} detik). Minta revisi dengan satu kalimat, "
                   "mis. \"perpendek adegan 3\" atau \"warna latar lebih gelap\"; versi lama tetap tersimpan."
         + (f" {falls} adegan memakai animasi cadangan." if falls else ""), version=v["n"])
    remake.save(out_dir, proj)
    return {**res, "version": v["n"]}


def restore(out_dir: Path, pid: str, n: int) -> dict:
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    v = next((x for x in ms["versions"] if x["n"] == n), None)
    f = remake.pdir(out_dir, pid) / "versions" / f"v{n}.json"
    if not v or not f.is_file():
        raise ClipAgentError("Versi tidak ditemukan.")
    snapshot(out_dir, proj, "Sebelum pulihkan v" + str(n), "")
    data = json.loads(f.read_text(encoding="utf-8"))
    proj["script"] = data["script"]
    proj["settings"] = {**data["settings"]}
    proj.pop("preview", None)
    if v.get("file"):
        ms["video"] = v["file"]
        ms["step"] = "video"
    _say(ms, "me", f"Pulihkan versi {n}.")
    _say(ms, "ai", f"Versi {n} dipulihkan" + (" (videonya juga)." if v.get("file") else ". Buat video untuk melihat hasilnya."))
    return remake.save(out_dir, proj)


def goto(out_dir: Path, pid: str, step: str) -> dict:
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    if step not in STEPS:
        raise ClipAgentError("Langkah tidak dikenal.")
    need = {"style": ms.get("concept") is not None, "script": bool(ms["style_test"].get("approved")),
            "voice": bool(proj["script"].get("scenes")), "video": bool(ms.get("video"))}
    if step != "concepts" and not need[step]:
        raise ClipAgentError(f"Langkah {STEP_NAMES[step]} belum bisa dibuka.")
    ms["step"] = step
    return remake.save(out_dir, proj)


def approve(out_dir: Path, pid: str, step: str) -> dict:
    """Setujui langkah ini; langkah berikutnya dijalankan UI (job)."""
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    if step == "style":
        if not ms["style_test"].get("stills") and not ms["style_test"].get("code"):
            raise ClipAgentError("Buat uji gaya dulu.")
        ms["style_test"]["approved"] = True
        ms["step"] = "script"
        _say(ms, "me", "Gaya disetujui.")
    elif step == "script":
        if not remake.clean_scenes(proj["script"].get("scenes")):
            raise ClipAgentError("Naskah masih kosong.")
        ms["step"] = "voice"
        _say(ms, "me", "Naskah disetujui.")
    elif step == "voice":
        ms["voice"]["approved"] = True
        ms["step"] = "video"
        _say(ms, "me", "Suara disetujui.")
    else:
        raise ClipAgentError("Langkah tidak dikenal.")
    return remake.save(out_dir, proj)


# ---------------------------------------------------------------- revisi satu kalimat
def _plan(out_dir: Path, proj: dict, text: str) -> dict:
    st = proj["settings"]
    scenes = proj["script"].get("scenes") or []
    eng = tts.pick_engine(st.get("voice_engine") or "edge")
    voices = {"gemini": tts.GEMINI_VOICES, "edge": tts.EDGE_VOICES, "elevenlabs": tts.eleven_voices()}.get(eng, {})
    lang_code = "en" if st["audience"] == "us" else "id"
    if eng == "edge":
        voices = {k: v for k, v in voices.items() if k.lower().startswith(lang_code)} or voices
    cur = motion._style(st.get("motion_style") or "clean", st.get("motion_custom"))
    rows = "\n".join(f"{i + 1}: {s.get('narration', '')} | {s.get('heading', '')} | {s.get('prompt', '')[:160]} | "
                     f"{s.get('sound', '') or '-'}" for i, s in enumerate(scenes))
    prompt = PLAN_PROMPT.format(
        title=proj["script"].get("title", ""), aspect=st["aspect"], captions="on" if st.get("captions") else "off",
        sfx="on" if st.get("sfx") else "off", mood=proj["script"].get("mood", "santai"),
        volume=st.get("music_volume", 0.35), engine=eng, voice=st.get("voice") or "(default)",
        voice_name=voices.get(st.get("voice"), "default"), vstyle=st.get("voice_style") or "-",
        voices="; ".join(f"{k} = {v}" for k, v in list(voices.items())[:24]), style=cur["name"],
        style_id=st.get("motion_style"), recipes=", ".join(motion.RECIPES + [k for k in motion.STYLES if k not in motion.RECIPES]),
        moods=", ".join(music.MOODS), scenes=rows or "(empty)", text=text, lang=_lang(st))
    return _ask(out_dir, proj, PLAN_SYSTEM, prompt)


def apply_actions(out_dir: Path, proj: dict, actions: list) -> list[str]:
    """Terapkan aksi revisi. Mengembalikan ringkasan perubahan (untuk log)."""
    st, script_ = proj["settings"], proj["script"]
    scenes = script_.get("scenes") or []
    ids = [s["id"] for s in scenes]
    by_id = {s["id"]: s for s in scenes}

    def sid(n):
        try:
            n = int(n)
        except (TypeError, ValueError):
            return None
        return ids[n - 1] if 1 <= n <= len(ids) else None

    done: list[str] = []
    acts = [a for a in (actions or []) if isinstance(a, dict)][:20]
    order = {"edit": 0, "animate": 0, "delete": 1, "insert": 2, "move": 3}
    for a in sorted(acts, key=lambda a: order.get(a.get("do"), 4)):
        do = a.get("do")
        if do in ("edit", "animate") and sid(a.get("scene")):
            s = by_id[sid(a["scene"])]
            if do == "animate":
                if str(a.get("note") or "").strip():
                    s["motion_note"] = str(a["note"]).strip()[:400]
                    done.append(f"animasi adegan {a['scene']}")
                continue
            for k, field in (("narration", "narration"), ("heading", "heading"), ("visual", "prompt"), ("sound", "sound")):
                if k in a and a[k] is not None:
                    s[field] = str(a[k]).strip()[:600]
            done.append(f"adegan {a['scene']}")
        elif do == "delete" and sid(a.get("scene")) and len(scenes) > 1:
            x = by_id.pop(sid(a["scene"]))
            scenes.remove(x)
            done.append(f"hapus adegan {a['scene']}")
        elif do == "insert" and str(a.get("narration") or "").strip():
            new_sc = {"id": uuid.uuid4().hex[:6], "narration": str(a["narration"])[:600], "heading": str(a.get("heading") or "")[:80],
                      "prompt": str(a.get("visual") or "")[:400], "sound": str(a.get("sound") or "")[:100],
                      "camera": "static", "transition": "fade", "visual": "", "stock": ""}
            after = sid(a.get("after"))
            pos = scenes.index(by_id[after]) + 1 if after and after in by_id else 0
            scenes.insert(pos, new_sc)
            by_id[new_sc["id"]] = new_sc
            done.append("adegan baru")
        elif do == "move" and sid(a.get("scene")) and sid(a["scene"]) in by_id:
            x = by_id[sid(a["scene"])]
            scenes.remove(x)
            try:
                to = max(0, min(len(scenes), int(a.get("to", 1)) - 1))
            except (TypeError, ValueError):
                to = len(scenes)
            scenes.insert(to, x)
            done.append(f"pindah adegan {a['scene']}")
        elif do == "voice":
            if a.get("engine") in ("gemini", "edge", "elevenlabs") and a["engine"] != st.get("voice_engine"):
                st["voice_engine"] = a["engine"]
                st["voice"] = ""
            if str(a.get("voice") or "").strip():
                st["voice"] = str(a["voice"]).strip()[:60]
            if str(a.get("style") or "").strip():
                st["voice_style"] = str(a["style"]).strip()[:120]
            done.append("suara")
        elif do == "style":
            if apply_style(st, str(a.get("recipe") or ""), a.get("colors") if isinstance(a.get("colors"), dict) else {},
                           str(a.get("direction") or "")):
                st["motion_rev"] = (st.get("motion_rev", 0) + 1) % 100000
                done.append("gaya visual")
        elif do == "music":
            if a.get("off"):
                st["music"] = "none"
            elif a.get("mood") in music.MOODS:
                script_["mood"] = a["mood"]
                if st.get("music") in ("none", "") or str(st.get("music", "")).startswith("gen:"):
                    st["music"] = "auto"
            if isinstance(a.get("volume"), (int, float)):
                st["music_volume"] = round(min(1.0, max(0.0, float(a["volume"]))), 2)
            done.append("musik")
        elif do in ("captions", "sfx") and isinstance(a.get("on"), bool):
            st[do] = a["on"]
            done.append("caption" if do == "captions" else "efek suara")
        elif do == "aspect" and a.get("value") in remake.ASPECTS:
            st["aspect"] = a["value"]
            done.append(f"format {a['value']}")
        elif do == "title" and str(a.get("value") or "").strip():
            script_["title"] = str(a["value"]).strip()[:100]
            done.append("judul")
        elif do == "rewrite" and str(a.get("instruction") or "").strip():
            done.append("rewrite:" + str(a["instruction"]).strip()[:400])
    script_["scenes"] = remake.clean_scenes(scenes) or script_.get("scenes")
    return done


def revise(out_dir: Path, pid: str, text: str) -> dict:
    """Revisi satu kalimat: AI merencanakan aksi, Clip Agent menerapkannya, lalu langkah aktif dijalankan ulang."""
    text = re.sub(r"\s+", " ", text or "").strip()[:600]
    if len(text) < 3:
        raise ClipAgentError("Tulis revisinya.")
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    step = ms["step"]
    _say(ms, "me", text)
    remake.save(out_dir, proj)
    progress(0.04, "AI membaca permintaan revisi")
    plan = _plan(out_dir, proj, text)
    actions = plan.get("actions") if isinstance(plan.get("actions"), list) else []
    proj = remake.load(out_dir, pid)
    ms = _ms(proj)
    if not actions:
        _say(ms, "ai", str(plan.get("reply") or "Bagian mana yang perlu diubah? Sebutkan nomor adegan atau hal yang diubah."))
        remake.save(out_dir, proj)
        return {"actions": 0}
    snapshot(out_dir, proj, "Sebelum: " + text, "")
    done = apply_actions(out_dir, proj, actions)
    rewrite = next((d[8:] for d in done if d.startswith("rewrite:")), "")
    _say(ms, "ai", str(plan.get("reply") or "Revisi diterapkan."))
    remake.save(out_dir, proj)
    log(f"Revisi: {', '.join(d for d in done if not d.startswith('rewrite:')) or '-'}")
    if rewrite:
        script(out_dir, pid, rewrite, say_me=False)
        proj = remake.load(out_dir, pid)
        _ms(proj)["step"] = step if step != "voice" else "script"
        remake.save(out_dir, proj)
        if step == "video":
            return render(out_dir, pid, label=text)
        return {"actions": len(actions)}
    if step == "voice":
        return voice(out_dir, pid)
    if step == "video":
        return render(out_dir, pid, label=text)
    return {"actions": len(actions)}


# ---------------------------------------------------------------- format lain
def variant(out_dir: Path, pid: str, aspect: str) -> dict:
    """Salinan proyek dengan format lain (naskah, suara, efek suara dipakai ulang; animasi ditata ulang)."""
    if aspect not in remake.ASPECTS:
        raise ClipAgentError("Format tidak dikenal.")
    proj = remake.load(out_dir, pid)
    if proj["settings"].get("aspect") == aspect:
        raise ClipAgentError(f"Video ini sudah {aspect}.")
    new_id = uuid.uuid4().hex[:10]
    src, dst = remake.pdir(out_dir, pid), remake.pdir(out_dir, new_id)
    dst.mkdir(parents=True)
    ign = shutil.ignore_patterns("thumb_*", "fit_*", "motion_timeline.json")
    for sub in ("assets", "ms"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, dst / sub, ignore=ign)
    cp = json.loads(json.dumps(proj))
    cp.update(id=new_id, created=time.strftime("%Y-%m-%d %H:%M:%S"), renders=[])
    cp.pop("preview", None)
    cp["settings"]["aspect"] = aspect
    ms = _ms(cp)
    ms.update(versions=[], video="", step="video", variant_of=pid,
              chat=[m for m in ms["chat"] if m["who"] == "me"][:1])
    _say(ms, "ai", f"Format {aspect} dari video \"{proj['script'].get('title', '')}\". Naskah dan suaranya sama; "
                   "animasi ditata ulang untuk format ini.")
    remake.save(out_dir, cp)
    res = render(out_dir, new_id, label=f"Format {aspect}")
    proj = remake.load(out_dir, pid)
    _say(_ms(proj), "ai", f"Format {aspect} selesai sebagai proyek baru.", variant=new_id)
    remake.save(out_dir, proj)
    return {**res, "project": new_id}


# ---------------------------------------------------------------- job
KINDS = {"ms_concepts": "Konsep", "ms_style": "Uji gaya", "ms_script": "Naskah", "ms_voice": "Suara",
         "ms_render": "Video", "ms_revise": "Revisi", "ms_variant": "Format lain"}


def validate(body: dict, out_dir: Path) -> None:
    from .animation import remotion_status
    kind = body["kind"]
    proj = remake.load(out_dir, str(body.get("project") or ""))
    ms = _ms(proj)
    body["text"] = re.sub(r"\s+", " ", str(body.get("text") or "")).strip()[:600]
    if kind == "ms_revise" and len(body["text"]) < 3:
        raise ValueError("Tulis revisinya.")
    if kind in ("ms_style", "ms_script") and ms.get("concept") is None:
        raise ValueError("Pilih konsep dulu.")
    if kind in ("ms_style", "ms_render", "ms_variant") or (kind == "ms_revise" and ms["step"] == "video"):
        if not remotion_status()["ready"]:
            raise ValueError(remotion_status()["hint"])
    if kind in ("ms_voice", "ms_render", "ms_variant") or (kind == "ms_revise" and ms["step"] in ("voice", "video")):
        tts.pick_engine(proj["settings"].get("voice_engine", "edge"))
    if kind == "ms_variant" and body.get("aspect") not in remake.ASPECTS:
        raise ValueError("Pilih format.")
    title = proj["script"].get("title") or ms["brief"].get("idea", "")[:50]
    body["label"] = f"Motion bertahap · {KINDS[kind]}: {title[:60]}"


def run(kind: str, opts: dict, out_dir: Path) -> dict:
    pid, text = str(opts["project"]), str(opts.get("text") or "")
    check_cancel()
    if kind == "ms_concepts":
        res = concepts(out_dir, pid, text)
    elif kind == "ms_style":
        res = style_test(out_dir, pid, text)
    elif kind == "ms_script":
        res = script(out_dir, pid, text)
    elif kind == "ms_voice":
        res = voice(out_dir, pid)
    elif kind == "ms_render":
        res = render(out_dir, pid)
    elif kind == "ms_revise":
        res = revise(out_dir, pid, text)
    else:
        res = variant(out_dir, pid, str(opts.get("aspect")))
    return {"kind": kind, "project": pid, **{k: v for k, v in res.items() if k != "project"},
            **({"variant": res["project"]} if kind == "ms_variant" else {})}
