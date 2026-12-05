"""Which phonetic input makes CHIMERA easiest to understand? Renders lyric lines (and Harvard
sentences as a control) spoken and sung, from plain text and from phonetic variants of the
G2P's own IPA, transcribes each with faster-whisper small.en (greedy, as speech_wer.py) and
scores word errors. See docs/diction-phonetic.md.

usage: diction_search.py <outdir> [--lines phantom,harvard,held] [--modes speech,sung]
                         [--rounds 4] [--only ID,ID] [--jobs 4] [--placebo] [--recipe mode:feat+feat]...
       diction_search.py --emit "lyric line" --feats onset_long+coda_long+cluster   (syllables JSON)

Writes <outdir>/results.tsv (every render scored), <outdir>/best.tsv (each line's baseline,
G2P IPA and the search's best, re-scored on held-out views), <outdir>/rules.tsv (each feature's
effect over all lines, one at a time on the G2P IPA) and the renders. Transcripts are cached in
<outdir>/asr-cache.json, so a rerun only transcribes what changed.

The judge is chaotic: renders 50-100 dB apart flip Whisper's words (docs/hill-climb/log.md,
experiment 20). So every render is heard in several views (sub-frame shifts, white noise 50 dB
under the signal's RMS) and scored by its mean; the search's winner is re-heard in views it
never saw.

Set up once with tools/asr/setup.sh. The model is read from the Hugging Face cache, offline.
"""

import argparse
import hashlib
import json
import math
import multiprocessing as mp
import os
import re
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CHIMERA = os.path.join(REPO, "target/release/chimera")

# ---------------------------------------------------------------- the lines

# "Phantom Pt. III": each line's melody as the song sings it (mscratch/phantom3/vocals.py): the
# man an octave under the written tune, 120 BPM. Verse cells are in 90-feel beats (x 4/3).
NINETY = 4 / 3
_V = {
    "a": [(0, 57, 1), (1, 57, 1), (2, 60, 0.5), (2.5, 57, 0.5), (3, 55, 1), (4, 53, 3)],
    "b": [(0, 53, 1.5), (1.5, 55, 0.5), (2, 57, 1), (3, 55, 1), (4, 52, 3)],
    "c": [(0, 57, 1), (1, 57, 1), (2, 58, 0.5), (2.5, 57, 0.5), (3, 55, 1), (4, 53, 3)],
    "d": [(0, 57, 1), (1, 55, 1), (2, 53, 1), (3, 52, 1), (4, 49, 3)],
    "e": [(0, 57, 1), (1, 57, 1), (2, 60, 0.5), (2.5, 57, 0.5), (3, 55, 1), (4, 50, 3)],
    "f": [(0, 58, 0.5), (0.5, 57, 0.5), (1, 55, 1), (2, 53, 1), (3, 52, 0.5), (3.5, 49, 1.5)],
}


def _verse(cells):
    return [(a * NINETY, p - 12, d * NINETY) for a, p, d in cells]


def _chorus(cells):
    t0 = cells[0][0]
    return [(a - t0, p - 24, d) for a, p, d in cells]


PHANTOM = [
    ("v1", "midnight on the freeway", _verse(_V["a"])),
    ("v2", "chrome and neon rain", _verse(_V["b"])),
    ("v3", "something in the mirror", _verse(_V["c"])),
    ("v4", "calling out my name", _verse(_V["d"])),
    ("v5", "no hands on the wheel now", _verse(_V["e"])),
    ("v6", "the phantom drives alone", _verse(_V["f"])),
    ("w1", "city lights are fading", _verse(_V["a"])),
    ("w2", "static on the line", _verse(_V["b"])),
    ("w3", "the night will take me home", _verse(_V["f"])),
    ("c1", "ride with the phantom", _chorus([(0, 74, 1.5), (1.5, 72, 0.5), (2, 70, 1), (3, 69, 1), (4, 72, 3)])),
    ("c2", "all the way to dawn", _chorus([(8, 72, 1), (9, 70, 0.5), (9.5, 69, 1.5), (11, 67, 1), (12, 69, 3)])),
    ("c3", "ghost in the rearview", _chorus([(16, 74, 1.5), (17.5, 72, 0.5), (18, 70, 1), (19, 70, 1), (20, 74, 3)])),
    ("c4", "take me home", _chorus([(24, 76, 1.5), (25.5, 73, 0.5), (26, 74, 8)])),
]  # fmt: skip

# The man's source in the song: a little breath and fry.
MAN = {"robot": 0, "tension": 0.45, "brightness": 0.5, "breathiness": 0.12, "fry": 0.08, "roughness": 0.05}
BPM = 120.0


def harvard_lines():
    """The training Harvard sentences of sentences.tsv, sung on a generic tune in the verse's range."""
    out = []
    for i, line in enumerate(open(os.path.join(HERE, "sentences.tsv"))):
        kind, text, part = (line.rstrip("\n").split("\t") + ["train"])[:3]
        if kind == "harvard" and part == "train":
            out.append((f"h{i + 1:02d}", text.rstrip("."), None))
    return out


def held_lines():
    """The sentences a tuning loop never chose anything on: the held-out Harvard ones and every
    semantically unpredictable one."""
    out = []
    for i, line in enumerate(open(os.path.join(HERE, "sentences.tsv"))):
        kind, text, part = (line.rstrip("\n").split("\t") + ["train"])[:3]
        if not (kind == "harvard" and part == "train"):
            out.append((f"x{i + 1:02d}", text.rstrip("."), None))
    return out


def generic_tune(n):
    """n notes: A2 A2 C3 A2 G2 F2 ... one 90-beat each, the last three."""
    pitches = [45, 45, 48, 45, 43, 41, 43, 45]
    return [(k * NINETY, pitches[k % len(pitches)], (3 if k == n - 1 else 1) * NINETY) for k in range(n)]


# Respellings (variant c): spelled the way they sound, read by the same G2P.
RESPELL = {
    "phantom": "fan-tum", "freeway": "free-way", "midnight": "mid-night", "neon": "nee-on",
    "rearview": "rear-view", "static": "stat-ick", "city": "sit-ee", "fading": "fay-ding",
    "something": "sum-thing", "mirror": "meer-er", "chrome": "krome", "alone": "uh-lone",
    "calling": "call-ing", "ghost": "goast", "dawn": "dawn", "drives": "drives",
}  # fmt: skip

# ---------------------------------------------------------------- phones

# English's G2P writes these as one segment; `render text` prints t+s ("lights") as "ts" too
MULTI = ["tʃ", "dʒ", "aɪ", "aʊ", "ɔɪ", "eɪ", "oʊ"]
# The engine's IPA tokenizer reads an untied "ts", "dz", "pf" as one affricate (and drops tie
# bars), so IPA text can't say the cluster of "lights" or "hands". A zero-width non-joiner between
# them is skipped (with a warning) and keeps them two segments.
ENGINE_JOINS = {"ts", "dz", "pf", "tɕ", "dʑ", "tʂ", "dʐ"}
ZWNJ = "\u200c"
VOWELS = set("iyɨʉɯuɪʏʊeøɘɵɤoəɛœɜɞʌɔæɐaɶɑɒɝɚ")
FUNCTION = {"the", "a", "an", "and", "on", "in", "of", "to", "my", "me", "will", "with", "are", "is",
            "at", "it's", "it", "was", "by", "for", "her", "his", "us", "as", "out", "no", "all"}  # fmt: skip
STOPS = {"p", "t", "k"}


def is_vowel(p):
    return p[0] in VOWELS


def tokens(ipa):
    """IPA without spaces → [(phone, stressed)], as the engine's tokenizer reads it."""
    s = ipa.replace("ɡ", "g").replace("͡", "")
    out, i, stress = [], 0, False
    while i < len(s):
        ch = s[i]
        if ch in "ˈ'":
            stress, i = True, i + 1
            continue
        if ch in "ˌ ":
            i += 1
            continue
        tok = next((m for m in MULTI if s.startswith(m, i)), ch)
        i += len(tok)
        out.append((tok, stress and is_vowel(tok)))
        if is_vowel(tok):
            stress = False
    return out


def chimera_out(*args):
    return subprocess.run([CHIMERA, *args], check=True, capture_output=True, text=True).stdout


def inventory_durs():
    """Each consonant's default length (s), from the inventory's table."""
    src = open(os.path.join(REPO, "crates/chimera/src/phonetics/inventory.rs"), encoding="utf-8").read()
    rows = re.finditer(r'^\s*c\("([^"]+)",.*,\s*([0-9.]+)\)(?:\.|,|$)', src, re.M)
    return {m.group(1): float(m.group(2)) for m in rows}


INV = inventory_durs()


def structure(text):
    """Words → syllables, with both phone sources: 'cit' (the sung front end's citation forms,
    `chimera syllables`) and 'red' (what `render text` says: reduced function words, flaps, dark
    l), aligned word by word."""
    syls = json.loads(chimera_out("syllables", text, "en"))
    words, cur = [], []
    for s in syls:
        cur.append(s)
        if s.get("wordEnd"):
            words.append(cur)
            cur = []
    if cur:
        words.append(cur)
    red = tokens(spoken_ipa(text))
    out, k = [], 0
    for w in words:
        ws = []
        for s in w:
            ws.append({
                "text": s["text"],
                "onset": [{"ipa": c["ipa"]} for c in s["onset"]],
                "nucleus": {"ipa": s["nucleus"]["ipa"], "stress": s["nucleus"].get("stress", 0) == 1},
                "coda": [{"ipa": c["ipa"]} for c in s["coda"]],
            })
        n = sum(len(s["onset"]) + 1 + len(s["coda"]) for s in ws)
        piece = red[k : k + n]
        k += n
        flat = [p for s in ws for p in (*s["onset"], s["nucleus"], *s["coda"])]
        if len(piece) == n and all(is_vowel(a["ipa"]) == is_vowel(b[0]) for a, b in zip(flat, piece)):
            for p, (ph, st) in zip(flat, piece):
                p["red"] = ph
                if is_vowel(ph):
                    p["red_stress"] = st
        else:
            for p in flat:
                p["red"] = p["ipa"]
                p["red_stress"] = p.get("stress", False)
        out.append({"text": "".join(s["text"] for s in ws), "syls": ws})
    return out


_SPOKEN = {}


def spoken_ipa(text):
    """The G2P's IPA for speech, as `render text` prints it (no word gaps)."""
    if text not in _SPOKEN:
        tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"diction-{os.getpid()}")
        _SPOKEN[text] = chimera_out("render", "text", tmp, text, "male").splitlines()[0]
        if os.path.exists(tmp + ".wav"):
            os.remove(tmp + ".wav")
    return _SPOKEN[text]


# ---------------------------------------------------------------- variant features


def phones(words):
    for wi, w in enumerate(words):
        for si, s in enumerate(w["syls"]):
            for pos in ("onset", "nucleus", "coda"):
                items = [s["nucleus"]] if pos == "nucleus" else s[pos]
                for p in items:
                    yield wi, si, pos, p


def word_final_consonants(w):
    """The consonants after the word's last vowel."""
    return w["syls"][-1]["coda"]


def word_initial_consonants(w):
    return w["syls"][0]["onset"]


def is_content(w):
    return w["text"].lower() not in FUNCTION


def feat(name, modes):
    def deco(f):
        FEATURES[name] = (f, modes)
        return f

    return deco


FEATURES = {}

# Which phones a mode starts from: speech says the G2P's speech IPA ('red'), song sings the
# front end's syllables ('cit').


@feat("no_flap", {"speech"})
def _no_flap(words, mode):
    for _, _, _, p in phones(words):
        if p["cur"] == "ɾ":
            p["cur"] = p["ipa"] if p["ipa"] != "ɾ" else "t"


@feat("clear_l", {"speech"})
def _clear_l(words, mode):
    for _, _, _, p in phones(words):
        if p["cur"] == "ɫ":
            p["cur"] = "l"


@feat("full_function", {"speech"})
def _full_function(words, mode):
    """Function words in their citation vowels (on [ɑn], and [ænd], will [wɪl], to [tu])."""
    for w in words:
        if not is_content(w):
            for s in w["syls"]:
                for p in (*s["onset"], s["nucleus"], *s["coda"]):
                    p["cur"] = p["ipa"]


@feat("reduce_function", {"sung"})
def _reduce(words, mode):
    """Function words as speech says them (on [ən], will [wɪɫ])."""
    for w in words:
        if not is_content(w):
            for s in w["syls"]:
                for p in (*s["onset"], s["nucleus"], *s["coda"]):
                    p["cur"] = p["red"]


@feat("schwa_full", {"speech", "sung"})
def _schwa(words, mode):
    """Every schwa a full, unstressed /ʌ/ ([fæntʌm], [ʌloʊn])."""
    for _, _, _, p in phones(words):
        if p["cur"] == "ə":
            p["cur"] = "ʌ"


@feat("the_dhi", {"speech", "sung"})
def _the(words, mode):
    """'the' as [ði]: a tense vowel instead of a schwa."""
    for w in words:
        if w["text"].lower() == "the":
            w["syls"][0]["nucleus"]["cur"] = "i"


@feat("long_stress", {"speech"})
def _long_stress(words, mode):
    """Stressed vowels of content words long (ː)."""
    for w in words:
        if is_content(w):
            for s in w["syls"]:
                if s["nucleus"]["st"]:
                    s["nucleus"]["long"] = 1


@feat("asp_final", {"speech", "sung"})
def _asp_final(words, mode):
    """Word-final /p t k/ aspirated: a released, breathy final stop."""
    for w in words:
        for p in word_final_consonants(w):
            if p["cur"] in STOPS:
                p["asp"] = True


@feat("asp_all", {"speech", "sung"})
def _asp_all(words, mode):
    for _, _, pos, p in phones(words):
        if p["cur"] in STOPS:
            p["asp"] = True


@feat("vot_long", {"speech", "sung"})
def _vot(words, mode):
    """Aspirated onset stops aspirate 80 ms, not 50."""
    for _, _, pos, p in phones(words):
        if pos == "onset" and p["cur"] in STOPS | {"tʃ"}:
            p["asp"], p["vot"] = True, 0.08


@feat("fric_long", {"speech", "sung"})
def _fric(words, mode):
    """/f θ/ (and /v ð/) long."""
    for _, _, pos, p in phones(words):
        if p["cur"] in ("f", "θ", "v", "ð"):
            p["long"] = 1


@feat("sib_long", {"speech", "sung"})
def _sib(words, mode):
    for _, _, pos, p in phones(words):
        if p["cur"] in ("s", "z", "ʃ", "tʃ", "dʒ"):
            p["long"] = 1


@feat("onset_long", {"speech", "sung"})
def _onset(words, mode):
    """A content word's first consonants long."""
    for w in words:
        if is_content(w):
            for p in word_initial_consonants(w):
                p["long"] = 1


@feat("coda_long", {"speech", "sung"})
def _coda(words, mode):
    """A content word's last consonants long."""
    for w in words:
        if is_content(w):
            for p in word_final_consonants(w):
                p["long"] = 1


@feat("cluster", {"speech", "sung"})
def _cluster(words, mode):
    """In a run of consonants (across word ends too), the first is long, aspirated if a /p t k/."""
    seq = [p for _, _, _, p in phones(words)]
    for a, b in zip(seq, seq[1:]):
        if not is_vowel(a["cur"]) and not is_vowel(b["cur"]):
            a["long"] = 1
            if a["cur"] in STOPS:
                a["asp"] = True


@feat("gaps", {"speech"})
def _gaps(words, mode):
    """A short pause between words (IPA ',', 160 ms)."""
    for w in words[:-1]:
        w["gap"] = True


@feat("respell", {"speech", "sung"})
def _respell(words, mode):
    """Marker: the line is read from its respelling (handled when the structure is built)."""


ORDER = list(FEATURES)


def build(line_text, feats, mode, cache):
    """The structure for a variant: base phones for the mode, then each feature in a fixed order."""
    text = line_text
    if "respell" in feats:
        text = " ".join(RESPELL.get(w.lower(), w) for w in line_text.split())
    if text not in cache:
        cache[text] = structure(text)
    words = json.loads(json.dumps(cache[text]))
    for _, _, _, p in phones(words):
        p["cur"] = p["red"] if mode == "speech" else p["ipa"]
        p["st"] = p.get("red_stress", False) if mode == "speech" else p.get("stress", False)
    for f in ORDER:
        if f in feats:
            FEATURES[f][0](words, mode)
    return words


def to_ipa(words):
    out = []
    for w in words:
        s, prev = "", None
        for si in w["syls"]:
            for p in (*si["onset"], si["nucleus"], *si["coda"]):
                if is_vowel(p["cur"]) and p.get("st"):
                    s += "ˈ"
                if prev is not None and not prev.get("asp") and not prev.get("long") and prev["cur"] + p["cur"] in ENGINE_JOINS:
                    s += ZWNJ
                prev = p
                s += p["cur"] + ("ʰ" if p.get("asp") else "") + "ː" * p.get("long", 0)
        out.append(s + ("," if w.get("gap") else ""))
    return " ".join(out)


def to_syllables(words):
    out = []
    for w in words:
        for k, s in enumerate(w["syls"]):

            def cons(p):
                c = {"ipa": p["cur"]}
                if p.get("asp"):
                    c["aspirated"] = True
                if p.get("vot"):
                    c["vot"] = p["vot"]
                if p.get("long"):
                    c["dur"] = round(INV.get(p["cur"], 0.07) * 0.8 * 1.6, 4)
                return c

            out.append({"text": s["text"], "onset": [cons(p) for p in s["onset"]],
                        "nucleus": {"ipa": s["nucleus"]["cur"]}, "coda": [cons(p) for p in s["coda"]],
                        "wordEnd": k == len(w["syls"]) - 1})  # fmt: skip
    return out


def sung_spec(tune, syllables=None, lyrics=None):
    notes = []
    t = 0.0
    for i, (at, p, d) in enumerate(tune):
        if at > t + 1e-6:
            notes.append([0, round(at - t, 4)])
        nxt = tune[i + 1][0] if i + 1 < len(tune) else at + d + 0.25
        sung = nxt - at if i + 1 < len(tune) and nxt - at <= d + 0.5 else d + 0.25
        notes.append([p, round(sung, 4)])
        t = at + sung
    spec = {"bpm": BPM, "vibrato": 0, "t0": 0.3, "notes": notes, "source": MAN}
    if syllables is not None:
        spec["syllables"] = syllables
    else:
        spec["lyrics"] = lyrics
    return spec


# ---------------------------------------------------------------- render, hear, score

VIEWS = [(0, None, 0), (7, -50, 1), (13, -50, 2)]
HELD_VIEWS = [(3, -45, 11), (17, -45, 12), (23, None, 0)]


def render(outdir, kind, payload, tune=None):
    """kind: 'text' (render text), 'ipa' (render speech), 'notes' (a melody spec). → wav path."""
    key = hashlib.sha1(json.dumps([kind, payload, tune], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    stem = os.path.join(outdir, "renders", f"{kind}-{key}")
    if os.path.exists(stem + ".wav"):
        return stem + ".wav"
    if kind == "text":
        chimera_out("render", "text", stem, payload, "male")
    elif kind == "ipa":
        chimera_out("render", "speech", stem, payload, "male")
    else:
        with open(stem + ".json", "w") as f:
            json.dump(payload, f, ensure_ascii=False)
        chimera_out("render", "notes", stem + ".json", stem, "male")
    return stem + ".wav"


def load16k(path):
    with wave.open(path) as w:
        ch, rate = w.getnchannels(), w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768.0
    x = x.reshape(-1, ch).mean(axis=1)
    n = int(round(len(x) * 16000 / rate))
    return (np.fft.irfft(np.fft.rfft(x)[: n // 2 + 1], n) * (n / len(x))).astype(np.float32)


_MODEL = None


def _init(threads):
    global _MODEL
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel

    _MODEL = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=threads)


def _hear(job):
    path, (shift_ms, noise_db, seed) = job
    x = load16k(path)
    x = np.concatenate([np.zeros(int(16 * shift_ms), np.float32), x])
    if noise_db is not None:
        rms = float(np.sqrt(np.mean(x**2))) or 1e-4
        x = x + (np.random.default_rng(seed).standard_normal(len(x)) * rms * 10 ** (noise_db / 20)).astype(np.float32)
    segs, _ = _MODEL.transcribe(x, language="en", beam_size=1, temperature=0.0,
                                condition_on_previous_text=False, vad_filter=False)  # fmt: skip
    return " ".join(s.text.strip() for s in segs)


def words_of(text):
    text = re.sub(r"[^a-z' ]+", " ", text.lower().replace("’", "'").replace("-", " "))
    return [w.strip("'") for w in text.split() if w.strip("'")]


def edits(ref, hyp):
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)]


def score(ref_text, heard):
    """(word errors, words, character errors, characters): compounds split by the recogniser
    ("free way") are joined back when the reference has them as one word."""
    ref = words_of(ref_text)
    hyp = words_of(heard)
    refset = set(ref)
    joined, i = [], 0
    while i < len(hyp):
        if i + 1 < len(hyp) and hyp[i] + hyp[i + 1] in refset and hyp[i] not in refset:
            joined.append(hyp[i] + hyp[i + 1])
            i += 2
        else:
            joined.append(hyp[i])
            i += 1
    r, h = " ".join(ref), " ".join(joined)
    # capped at the line's length: a decoding loop ("e-e-e-…") is one wrong line, not fifty errors
    return min(edits(ref, joined), len(ref)), len(ref), min(edits(list(r), list(h)), len(r)), len(r)


class Judge:
    def __init__(self, outdir, jobs):
        self.outdir = outdir
        self.cache_path = os.path.join(outdir, "asr-cache.json")
        self.cache = json.load(open(self.cache_path)) if os.path.exists(self.cache_path) else {}
        threads = max(1, (os.cpu_count() or 8) // jobs)
        self.pool = mp.get_context("spawn").Pool(jobs, initializer=_init, initargs=(threads,))

    def hear(self, paths, views):
        """{(path, view): transcript}, through the cache (keyed by the audio's hash)."""
        digests = {p: hashlib.sha1(open(p, "rb").read()).hexdigest()[:16] for p in set(paths)}
        want = [(p, v) for p in paths for v in views if f"{digests[p]}/{v}" not in self.cache]
        want = list(dict.fromkeys(want))
        for (p, v), text in zip(want, self.pool.map(_hear, want, chunksize=1)):
            self.cache[f"{digests[p]}/{v}"] = text
        if want:
            tmp = self.cache_path + ".tmp"
            json.dump(self.cache, open(tmp, "w"), ensure_ascii=False)
            os.replace(tmp, self.cache_path)
        return {(p, v): self.cache[f"{digests[p]}/{v}"] for p in paths for v in views}


# ---------------------------------------------------------------- the search


class Line:
    def __init__(self, ident, text, tune):
        self.id, self.text = ident, text
        self.kind = {"h": "harvard", "x": "held"}.get(ident[0], "phantom")
        n = len(json.loads(chimera_out("syllables", text, "en")))
        self.tune = tune if tune is not None else generic_tune(n)
        if len(self.tune) != n:
            raise SystemExit(f"{ident}: {n} syllables for {len(self.tune)} notes")


def variant_job(outdir, line, mode, feats, structs):
    """→ (label, payload shown, wav) or None when the variant can't be sung (syllable count)."""
    feats = tuple(f for f in ORDER if f in feats)
    words = build(line.text, feats, mode, structs)
    if mode == "speech":
        ipa = to_ipa(words)
        return ipa, render(outdir, "ipa", ipa)
    syl = to_syllables(words)
    if len(syl) != sum(1 for n in line.tune):
        return None
    shown = to_ipa(words)
    return shown, render(outdir, "notes", sung_spec(line.tune, syllables=syl))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--emit", metavar="TEXT",
                    help="print TEXT's syllables JSON with --feats applied (for render notes' \"syllables\"), and exit")
    ap.add_argument("--feats", default="", help="with --emit: feat+feat, e.g. onset_long+coda_long+cluster")
    ap.add_argument("--lines", default="phantom,harvard")
    ap.add_argument("--modes", default="speech,sung")
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--placebo", action="store_true",
                    help="also sing each line's G2P syllables detuned by ±5..40 cents (placebo.tsv)")
    ap.add_argument("--recipe", action="append", default=[],
                    help="mode:feat+feat, a fixed set of features scored on every line (recipes.tsv)")
    a = ap.parse_args()
    if a.emit:
        feats = frozenset(f for f in a.feats.split("+") if f)
        unknown = feats - set(FEATURES)
        if unknown:
            raise SystemExit(f"unknown features: {', '.join(sorted(unknown))}; known: {', '.join(ORDER)}")
        words = build(a.emit, feats, "sung", {})
        print(json.dumps(to_syllables(words), ensure_ascii=False))
        print(to_ipa(words), file=sys.stderr)
        return
    if not a.outdir:
        ap.error("outdir is required")
    out = a.outdir
    os.makedirs(os.path.join(out, "renders"), exist_ok=True)
    lines = []
    if "phantom" in a.lines:
        lines += [Line(*l) for l in PHANTOM]
    if "harvard" in a.lines:
        lines += [Line(*l) for l in harvard_lines()]
    if "held" in a.lines:
        lines += [Line(*l) for l in held_lines()]
    if a.only:
        lines = [l for l in lines if l.id in a.only.split(",")]
    modes = a.modes.split(",")
    judge = Judge(out, a.jobs)
    structs = {}
    rows = []  # every scored render

    def evaluate(cands, views=VIEWS, tag="search"):
        """cands: [(line, mode, variant name, feats, shown, wav)] → list of row dicts."""
        heard = judge.hear([c[5] for c in cands], views)
        res = []
        for line, mode, name, feats, shown, wav in cands:
            e = [score(line.text, heard[(wav, v)]) for v in views]
            row = {"id": line.id, "kind": line.kind, "mode": mode, "variant": name, "feats": "+".join(feats) or "-",
                   "views": tag, "errors": sum(x[0] for x in e) / len(e), "words": e[0][1],
                   "cer": sum(x[2] for x in e) / sum(x[3] for x in e), "shown": shown,
                   "heard": " | ".join(heard[(wav, v)] for v in views), "wav": os.path.relpath(wav, out)}  # fmt: skip
            row["wer"] = 100 * row["errors"] / row["words"]
            rows.append(row)
            res.append(row)
        return res

    def prepare(line, mode, feats):
        with_r = variant_job(out, line, mode, feats, structs)
        if with_r is None:
            return None
        return (line, mode, "+".join(f for f in ORDER if f in feats) or "g2p", tuple(f for f in ORDER if f in feats), *with_r)

    pool = ThreadPoolExecutor(os.cpu_count())

    # 1. baselines: plain text, and the G2P's own IPA (the search's start)
    base = []
    for line in lines:
        for mode in modes:
            if mode == "speech":
                base.append((line, mode, "text", (), spoken_ipa(line.text), None))
            else:
                base.append((line, mode, "text", (), line.text, None))
    base_wavs = list(pool.map(lambda c: render(out, "text", c[0].text) if c[1] == "speech"
                              else render(out, "notes", sung_spec(c[0].tune, lyrics=c[0].text)), base))  # fmt: skip
    base = [(*c[:5], w) for c, w in zip(base, base_wavs)]
    evaluate(base)
    g2p = list(pool.map(lambda lm: prepare(lm[0], lm[1], ()), [(l, m) for l in lines for m in modes]))
    current = {}
    for r in evaluate([c for c in g2p if c]):
        current[(r["id"], r["mode"])] = (frozenset(), r)

    # 2. greedy search: each round tries every feature toggled on the current best; round 1 is
    # the one-at-a-time effect of each feature on the G2P IPA (rules.tsv)
    byid = {l.id: l for l in lines}
    first_round = []
    for rnd in range(a.rounds):
        cands = []
        for (lid, mode), (feats, _) in current.items():
            if rnd > 0 and byid[lid].kind == "harvard":
                continue  # the control only gets the one-at-a-time round
            for f, (_, fmodes) in FEATURES.items():
                if mode in fmodes:
                    cands.append((byid[lid], mode, feats ^ {f}))
        prepared = [c for c in pool.map(lambda c: prepare(*c), cands) if c]
        scored = evaluate(prepared)
        if rnd == 0:
            first_round = scored
        improved = 0
        for key in list(current):
            feats, best = current[key]
            mine = [r for r in scored if (r["id"], r["mode"]) == key]
            if not mine:
                continue
            top = min(mine, key=lambda r: (r["errors"], r["cer"]))
            # better: fewer word errors, or as many and clearly fewer character errors
            fewer = top["errors"] < best["errors"] - 1e-9
            tie = abs(top["errors"] - best["errors"]) < 1e-9 and top["cer"] < best["cer"] - 0.01
            if fewer or tie:
                current[key] = (frozenset(top["feats"].split("+")) if top["feats"] != "-" else frozenset(), top)
                improved += 1
        print(f"round {rnd + 1}: {len(prepared)} renders, {improved} lines improved", file=sys.stderr)
        if not improved:
            break

    # 3. the winners and the baselines, re-heard in views the search never saw
    final = []
    for line in lines:
        for mode in modes:
            key = (line.id, mode)
            if key not in current:
                continue
            feats, best = current[key]
            text_row = next(r for r in rows if (r["id"], r["mode"], r["variant"]) == (line.id, mode, "text"))
            g2p_row = next(r for r in rows if (r["id"], r["mode"], r["variant"]) == (line.id, mode, "g2p"))
            held = {}
            for name, r in (("text", text_row), ("g2p", g2p_row), ("best", best)):
                c = (line, mode, name, tuple(r["feats"].split("+")) if r["feats"] != "-" else (), r["shown"], os.path.join(out, r["wav"]))
                held[name] = evaluate([c], HELD_VIEWS, tag="held")[0]
            final.append({"id": line.id, "kind": line.kind, "mode": mode, "text": line.text, "words": best["words"],
                          "text_err": text_row["errors"], "g2p_err": g2p_row["errors"], "best_err": best["errors"],
                          "text_held": held["text"]["errors"], "g2p_held": held["g2p"]["errors"],
                          "best_held": held["best"]["errors"], "best_feats": best["feats"], "best_ipa": best["shown"],
                          "best_heard": held["best"]["heard"]})  # fmt: skip

    # 4. rules: each feature's effect, one at a time on the G2P IPA, summed over lines
    rules = []
    for mode in modes:
        for kind in ("phantom", "harvard", "held"):
            g = {r["id"]: r for r in rows if r["mode"] == mode and r["kind"] == kind and r["variant"] == "g2p"
                 and r["views"] == "search"}
            for f in FEATURES:
                fr = [r for r in first_round if r["mode"] == mode and r["kind"] == kind and r["feats"] == f]
                if not fr:
                    continue
                d = [r["errors"] - g[r["id"]]["errors"] for r in fr]
                n = sum(r["words"] for r in fr)
                rules.append({"mode": mode, "kind": kind, "feature": f, "lines": len(fr),
                              "helped": sum(x < -1e-9 for x in d), "hurt": sum(x > 1e-9 for x in d),
                              "wer_g2p": 100 * sum(g[r["id"]]["errors"] for r in fr) / n,
                              "wer_with": 100 * sum(r["errors"] for r in fr) / n})  # fmt: skip

    def tsv(name, recs):
        if not recs:
            return
        cols = list(recs[0])
        with open(os.path.join(out, name), "w") as f:
            f.write("\t".join(cols) + "\n")
            for r in recs:
                f.write("\t".join(f"{r[c]:.3f}" if isinstance(r[c], float) else str(r[c]) for c in cols) + "\n")

    # 5. recipes: one fixed set of features for every line, the honest test of a rule
    recipes = []
    for spec in a.recipe:
        mode, fs = spec.split(":")
        feats = frozenset(fs.split("+"))
        prepared = [c for c in pool.map(lambda l: prepare(l, mode, feats), lines) if c]
        for r in evaluate(prepared, VIEWS + HELD_VIEWS, tag="recipe"):
            g = [x for x in rows if (x["id"], x["mode"], x["variant"], x["views"]) == (r["id"], mode, "g2p", "search")][0]
            t = [x for x in rows if (x["id"], x["mode"], x["variant"], x["views"]) == (r["id"], mode, "text", "search")][0]
            recipes.append({"recipe": spec, "id": r["id"], "kind": r["kind"], "words": r["words"], "text_err": t["errors"],
                            "g2p_err": g["errors"], "recipe_err": r["errors"], "shown": r["shown"],
                            "heard": r["heard"].split(" | ")[0]})  # fmt: skip
    tsv("recipes.tsv", recipes)
    for spec in a.recipe:
        for kind in ("phantom", "harvard", "held"):
            rs = [r for r in recipes if r["recipe"] == spec and r["kind"] == kind]
            if rs:
                n = sum(r["words"] for r in rs)
                pct = lambda k: f"{100 * sum(r[k] for r in rs) / n:.1f}"  # noqa: E731
                print(f"recipe {spec} {kind}: text {pct('text_err')} → g2p {pct('g2p_err')} → recipe {pct('recipe_err')} "
                      f"(6 views; helped {sum(r['recipe_err'] < r['g2p_err'] for r in rs)}, hurt {sum(r['recipe_err'] > r['g2p_err'] for r in rs)} of {len(rs)})")  # fmt: skip

    # 6. placebo: the same syllables, 16 detunings. Picking the best of 16 renders that differ in
    # nothing phonetic says how much of the search's gain any best-of-16 would find.
    placebo = []
    if a.placebo and "sung" in modes:
        cents = [c for k in range(5, 45, 5) for c in (k, -k)]
        for line in lines:
            syl = to_syllables(build(line.text, (), "sung", structs))
            cands = []
            for c in cents:
                tune = [(at, p + c / 100, d) for at, p, d in line.tune]
                cands.append((line, "sung", f"detune{c:+d}", (), f"{c:+d} c", render(out, "notes", sung_spec(tune, syllables=syl))))
            got = evaluate(cands, tag="search")
            top = min(got, key=lambda r: (r["errors"], r["cer"]))
            g = [x for x in rows if (x["id"], x["mode"], x["variant"], x["views"]) == (line.id, "sung", "g2p", "search")][0]
            c = cands[got.index(top)]
            held = evaluate([c], HELD_VIEWS, tag="held")[0]
            gh = [x for x in rows if (x["id"], x["mode"], x["variant"], x["views"]) == (line.id, "sung", "g2p", "held")]
            placebo.append({"id": line.id, "kind": line.kind, "words": g["words"], "g2p_err": g["errors"],
                            "mean_err": sum(r["errors"] for r in got) / len(got), "best_err": top["errors"],
                            "best_held": held["errors"], "g2p_held": gh[0]["errors"] if gh else float("nan"),
                            "best": top["variant"]})  # fmt: skip
        tsv("placebo.tsv", placebo)
        for kind in ("phantom", "harvard", "held"):
            rs = [r for r in placebo if r["kind"] == kind]
            if rs:
                n = sum(r["words"] for r in rs)
                pct = lambda k: f"{100 * sum(r[k] for r in rs) / n:.1f}"  # noqa: E731
                print(f"placebo sung {kind}: g2p {pct('g2p_err')}, mean of 16 detunings {pct('mean_err')}, "
                      f"best of 16 {pct('best_err')} (held-out views {pct('best_held')} vs g2p {pct('g2p_held')})")

    tsv("results.tsv", rows)
    tsv("best.tsv", final)
    tsv("rules.tsv", rules)
    for mode in modes:
        for kind in ("phantom", "harvard", "held"):
            fs = [r for r in final if r["mode"] == mode and r["kind"] == kind]
            if fs:
                n = sum(r["words"] for r in fs)
                pct = lambda k: f"{100 * sum(r[k] for r in fs) / n:.1f}"  # noqa: E731
                print(f"{mode:6s} {kind:8s} WER %: text {pct('text_err')} → g2p {pct('g2p_err')} → best {pct('best_err')}"
                      f"   held-out views: text {pct('text_held')}, g2p {pct('g2p_held')}, best {pct('best_held')}")  # fmt: skip
    for r in final:
        print(f"  {r['id']} {r['mode']:6s} {r['text_err']:.2f}/{r['g2p_err']:.2f}/{r['best_err']:.2f} (held {r['best_held']:.2f})"
              f"/{r['words']}  {r['best_feats']:30s} {r['best_ipa']}  →  {r['best_heard'].split(' | ')[0]}")  # fmt: skip
    judge.pool.close()


if __name__ == "__main__":
    main()
