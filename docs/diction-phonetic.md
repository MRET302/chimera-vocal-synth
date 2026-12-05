# Phonetic input for clearer diction

Does feeding CHIMERA phonetic input (edited IPA, or syllables with consonant lengths) instead of
plain lyrics make it easier to understand? Measured with Whisper on the lyric lines of a song
("Phantom Pt. III", a low male voice under a channel vocoder) and on the Harvard and
semantically unpredictable sentences of `tools/asr/sentences.tsv` as a control.

Short answer:

- **Through a vocoder, yes.** Longer consonants at word edges and in clusters nearly halve
  the word error rate of the song's vocoded lines (36 % → 19-20 %). On the 40 control
  sentences, vocoded, the same edit gains about 4 points (36.0 → 31.8 %).
- **Dry, mostly no.** The sung lines are already understood (10 % WER). Most single edits move
  WER less than Whisper's own noise. A per-line search finds a "winning" variant for almost
  every line, but a placebo (the same syllables, detuned by a few cents) finds about as much.
- **Spelling can't reach the cues that matter.** Respellings mostly give the G2P the same phones
  back. Direct syllables (IPA plus `dur`) can.

## Method

`tools/asr/diction_search.py` builds each line as words, then syllables, then phones from two
sources:

- the sung front end (`chimera syllables`, citation forms: *on* [ɑn]);
- `render text`'s speech IPA (reduced function words, flaps, dark l: *on* [ən]).

It applies variant **features** to that structure and renders each variant:

- spoken, through `render speech` (IPA);
- sung, through `render notes` with a `"syllables"` list, on the song's own melody: the man an
  octave under the tune, 120 BPM, the song's source settings (`MAN` in `phantom3/vocals.py`),
  no vibrato. The control sentences use a generic tune in the same range.

Each render is transcribed by faster-whisper small.en (int8, greedy, as `speech_wer.py`).

| Feature | Spoken IPA | Sung syllables |
|---|---|---|
| `long_stress` | content words' stressed vowels `ː` | (the note sets it) |
| `schwa_full` | every ə → ʌ | same |
| `full_function` / `reduce_function` | function words in citation vowels | function words as speech reduces them |
| `the_dhi` | *the* → [ði] | same |
| `no_flap`, `clear_l` | ɾ → t/d, ɫ → l | (already) |
| `asp_final`, `asp_all`, `vot_long` | `ʰ` on final / all /p t k/, 80 ms VOT on onsets | `aspirated`, `vot` |
| `fric_long`, `sib_long` | /f θ v ð/, /s z ʃ tʃ dʒ/ `ː` | `dur` = 1.6 × the sung default |
| `onset_long`, `coda_long` | a content word's first / last consonants `ː` | `dur` × 1.6 |
| `cluster` | the first consonant of every consonant run long (aspirated if /p t k/) | same |
| `gaps` | `,` between words (a 160 ms pause) | — |
| `respell` | the line read from respellings (*fan-tum*, *free-way*, *nee-on*) | same |

Two details of the scoring:

- **The judge is chaotic.** Renders 50-100 dB apart flip Whisper's words
  (`docs/hill-climb/log.md`, experiment 20). So every render is heard in 3 "views": shifts of
  0/7/13 ms, two of them with white noise 50 dB under the signal. A render scores the mean.
  Winners and recipes are then re-heard in 3 further views the search never saw.
- **WER per view is capped at the line's length.** A decoding loop ("e-e-e-…", seen once)
  counts as one wrong line, not 50 errors.

The steps:

1. **Baseline.** Plain text through `render text` (spoken) and `"lyrics"` (sung), then the G2P's
   own IPA/syllables.
2. **Greedy search per line.** Each round toggles every feature on the current best and keeps
   the best if it has fewer word errors (or as many and clearly fewer character errors). Round 1
   is also each feature's one-at-a-time effect (`rules.tsv`).
3. **Placebo** (`--placebo`). Each line's G2P syllables sung detuned by ±5…40 cents: 16 renders
   that differ in nothing phonetic. Their best-of-16 is the gain any search of that size finds
   by chance.
4. **Recipes** (`--recipe mode:feat+feat`). One fixed feature set for every line: the honest
   test of a rule.
5. **Held-out sentences** (`--lines held`). The 30 sentences of `sentences.tsv` that no choice
   above looked at: Harvard list 2 and every unpredictable sentence.
6. **Vocoded.** The song's vocoder (mscratch `tools/vocoder.py`, carriers on the sung line and
   its octave, `dry` 0.45, no chord) applied to the sung renders, then heard the same way. This
   step used a scratch script against mscratch, which this repo doesn't depend on.

## Results

### Overall (WER %, mean over views)

| Set | Plain text | G2P IPA | Fixed recipe | Per-line search (its own views / held-out views) |
|---|---|---|---|---|
| Spoken, Phantom (13 lines, 56 words) | 19.6 | 22.0 | 11.6 ¹ | 1.8 / 4.8 |
| Spoken, Harvard train (10) | 21.7 | 21.7 | 10.6 ¹ | 8.8 / 9.2 |
| Spoken, held-out (30) | 32.4 | 32.7 | **29.6** ¹ | 18.6 / 22.2 |
| Sung dry, Phantom | 10.1 | 10.1 | 11.0 ² | 7.1 / 10.7; placebo 8.9 / 8.3 |
| Sung dry, Harvard train | 26.7 | 26.7 | 20.8 ² | 12.1 / 13.8; placebo 19.6 / 22.1 |
| Sung dry, held-out | 31.7 | 31.7 | 30.3 ² | 17.2 / 20.7 |
| **Sung vocoded, Phantom** | 36.3 | 36.3 | **19.1** ³ | 13.4 (per-line pick among tested variants) |
| **Sung vocoded, 40 control sentences** | 36.0 | 36.0 | **31.8** ² (19 helped, 18 hurt) | — |

¹ `schwa_full+full_function+long_stress`. It was chosen on the Phantom and Harvard-train lines,
so only the held-out row is unbiased: 32.7 → 29.6, 15 sentences helped and 12 hurt.
² `onset_long+coda_long+cluster`.
³ ² on every line, plus [tʌm] in *phantom*.

The per-line search's gains are mostly selection. Re-heard in new views they hold, so they are
properties of the audio, not of a view. But on the sung Phantom lines a placebo of 16 detunings
reaches 8.3 % on held-out views, against the search's 10.7 %.

### Per Phantom line, sung through the vocoder

Errors per view (mean of 6 views), out of the line's words. "Plain" is `"lyrics"`, which is
identical to the G2P syllables. ː on a consonant means `dur` = 1.6 × its sung default.

| Line | Words | Plain | Recipe ² | Best tested | Recommended input (sung syllables) | Heard (view 1) |
|---|---|---|---|---|---|---|
| midnight on the freeway | 4 | 0 | 0 | 0 | plain, or recipe: mːˈɪdːnaɪtː ˈɑnː ðə fːɹːˈiweɪ | Midnight on the freeway |
| chrome and neon rain | 4 | 4.0 | 2.67 | 1.83 | kɹˈoʊmː ənd nˈiɑnː ɹˈeɪnː (`coda_long`) | From the neon rain |
| something in the mirror | 4 | 0 | 0.33 | 0 | plain (sˈʌmθɪŋ ɪn ðə mˈɪɹɚ) | Something in the mirror |
| calling out my name | 4 | 0 | 0 | 0 | recipe: kːˈɔlɪŋː ˈaʊtʰː mˈaɪ nːˈeɪmː | Calling out my name |
| no hands on the wheel now | 6 | 3.0 | 1.0 | 1.0 | recipe: nˈoʊ hːˈænːdːzː ˈɑnː ðə wːˈilː nːˈaʊ | No pants on the wheel now |
| the phantom drives alone | 4 | 2.0 | 0 | 0 | recipe + [tʌm], or ðə fˈænːtəmː dːɹˈaɪvːz əlˈoʊn (`cluster`) | The phantom drives alone |
| city lights are fading | 4 | 1.33 | 0 | 0 | recipe: sːˈɪti lːˈaɪtʰːsː ˈɑɹː fːˈeɪdɪŋː | City lights are fading |
| static on the line | 4 | 2.83 | 3.17 | 2.83 | plain (nothing tested beats it) | static of the light |
| the night will take me home | 6 | 3.33 | 0 | 0 | recipe: ðə nːˈaɪtʰː wˈɪlː tːˈeɪkʰː mˈi hːˈoʊmː | The night will take me home |
| ride with the phantom | 4 | 1.0 | 1.0 | 0.5 | ɹˈad wˈɪð ðə fˈæn tʌm (see below) | Glad / Grad with the phantom |
| all the way to dawn | 5 | 0.33 | 0 | 0 | recipe: ˈɔlː ðə wːˈeɪ tˈu dːˈɔnː | All the way to dawn |
| ghost in the rearview | 4 | 2.5 | 2.5 | 1.33 | `onset_long`: gːˈoʊst ɪn ðə ɹːˈɪɹvju | Of course, it's the rear view |
| take me home | 3 | 0 | 0 | 0 | recipe: tːˈeɪkʰː mˈi hːˈoʊmː | Take me home |

Totals: 56 words. Plain 36.3 %, the recipe on every line 19.1 %, the per-line picks 13.4 %.

To get any recipe's syllables for `render notes`:

```sh
~/.cache/chimera-asr/.venv/bin/python tools/asr/diction_search.py \
  --emit "the phantom drives alone" --feats onset_long+coda_long+cluster
```

Then hand-edit single phones in the JSON (for example *phantom*'s second nucleus to `ʌ`).

### "Ride with the phantom" heard as "right with…"

Sung dry, "ride" was heard as "right" in 6 of 6 views, whatever was done to its /d/. None of
these helped:

- a /d/ of 100, 160 or 240 ms;
- the /d/ moved into the next syllable ([ɹaɪ.dwɪð]), or doubled;
- respellings: *ryde*, *rhyde*, *ryed* and *rye dwith* all give the G2P the same [ɹaɪd]
  (or [dwɪθ]).

The cue is the vowel. The planner holds a falling diphthong's [a] and glides to [ɪ] over the
note's last 20 %, straight into the /d/. Whisper reads that as the clipped /aɪ/ of *right*.

| "ride" as | dry: "ride" heard | vocoded: "ride" heard | vocoded errors / 4 |
|---|---|---|---|
| [ɹaɪd] (G2P) | 0/6 | 0/6 | 1.0 |
| [ɹaɪd], `offglideShare` 0.8 | 5/6 | 0/6 | 1.0 |
| [ɹɑd] | 6/6 | 2/6 | 0.83 |
| [ɹad] | 5/6 | 3/6 | 0.83 |
| [ɹad] … [fæn tʌm] | 6/6 | 3/6 | **0.5** |

So sing it as `ɹad wɪð ðə fæn tʌm`. Dry it is understood every time. Through the vocoder the
/ɹ/ onset comes out as "gr"/"gl" ("Grad", "Glad") half the time. That is the vocoder smearing
/ɹ/'s low formants, and no input change tried here fixes it.

### Respelling compared with direct IPA

Respelling only helps when it changes the G2P's phones, and then it is the same render as the
IPA edit:

- *fan-tum* is exactly [fæn tʌm], so it scores the same as `schwa` → ʌ on *phantom*.
- *fan-tom*, *fan tom* and *fantom* give [fæn tɑm]/[tɔm]: "fed top" on the chorus line, worse
  than plain.
- One-at-a-time, `respell` changed spoken Phantom WER by −1.2 points (4 lines helped, 2 hurt)
  and sung WER by 0.

What helped most through the vocoder can't be spelled: consonant lengths, and an off-glide's
timing or a monophthong. A respelling like "meed nayght" would change the vowels ([i] for [ɪ])
and isn't what *midnight* sounds like. That line is already understood plain.

## Rules that generalise

Signs that hold on all three sets (Phantom, Harvard train, held-out), from `rules.tsv` (one
feature at a time on the G2P input, WER points), and through the vocoder:

1. **Through a vocoder, lengthen consonants at word edges and in clusters** (`onset_long`,
   `coda_long`, `cluster`, `dur` × 1.6). Vocoded: Phantom 36.3 → 20.1 % (5 lines helped, 2
   hurt), control 36.0 → 31.8 %. The vocoder smears short consonants. `onset_long` alone is the
   one sung edit that helped on every set dry too (−0.6, −0.8, −4.4; held-out: 15 sentences
   helped, 5 hurt).
2. **Never separate words with pauses.** `gaps` costs +33 to +38 points everywhere: Whisper
   fills each pause with a word.
3. **Spoken: don't lengthen onsets** (+7 to +10 everywhere). **Sung: don't replace schwa with
   [ʌ]** across a whole line (+2 to +6 everywhere), only in a word that needs it (*phantom*).
   Spoken, full vowels for schwa help (−3, −8, −2).
4. **Aspirating final stops, a longer VOT, a clear /l/, and *the* as [ði] don't help** (each
   positive on at least two of three sets). Strengthening /f/ is neutral dry and harmful through
   the vocoder: a long /f/ in *phantom* was heard as "sad terms", like the song's old
   "sandbirds", because the vocoder's dry band above 1.8 kHz passes /f/'s hiss as /s/.
5. **A diphthong before a voiced coda on a long note reads as the voiceless coda's clipped
   vowel** (*ride* → *right*). A monophthong ([ɹad]) or a long off-glide (`offglideShare` 0.8)
   fixes it dry.

Caveat for all of these: the effects are a few words per set, and Whisper flips words on
inaudible differences. The vocoded gain on the Phantom lines (rule 1) is the only one clearly
above noise and placebo. It was also measured on the lines the rules came from; the control
sentences show a smaller, mixed gain (19 helped, 18 hurt).

## Front-end and engine limitations found

- **IPA text can't say /t/+/s/ or /d/+/z/.** The IPA tokenizer reads an untied `ts`, `dz` or
  `pf` as one affricate, and drops tie bars, so `lˈaɪts` and `hˈændz` are said with [ts] and [dz]
  affricates. `render text` keeps them two segments. That is part of why the G2P's own IPA
  through `render speech` scored worse than `render text` (24.4 vs 19.6 % before the fix,
  22.0 after). The tool puts a zero-width non-joiner (U+200C) between them, which the tokenizer
  skips with a "not said" warning. A real fix would read untied `ts` as a cluster in English
  input, or honour the tie bar.
- **`render speech` and `render text` differ beyond the phones:** f0 110 vs 112 Hz, and no
  phrase structure. Even with identical phones the two don't render the same.
- **The sung falling diphthong's late off-glide** (20 % of the note) makes *ride* sound like
  *right* (rule 5). An `offglideShare` per syllable already exists; the front end could set a
  longer one before voiced codas.
- **Behind the vocoder, /ɹ/ onsets read as /g/** ("Grom", "Grad", "Glad") and *ghost* as
  "coast" or "of course". The cause is the vocoder, not the input. The song's dry band (150-500
  Hz nasals, above 1.8 kHz) passes neither /ɹ/'s F2-F3 nor /g/'s burst.

## Limits

- One recogniser, small.en. Large models or human listeners may weigh cues differently;
  nothing else was downloaded.
- The vocoder step approximates the song's: no chord carriers, no tuning pass (the song's man
  is retuned 60-80 cents), no mix around it.
- `ː` in spoken IPA is a fixed length (×1.7 of 150 ms for a vowel, 90 ms for a consonant), not a
  scale of the planned length.
- One voice (male), one tempo per line.

## Rerun

```sh
tools/asr/setup.sh                                       # once
cargo build --release -p chimera-cli
py=~/.cache/chimera-asr/.venv/bin/python
R="--recipe speech:schwa_full+full_function+long_stress --recipe sung:onset_long+coda_long+cluster"
$py tools/asr/diction_search.py out/diction --rounds 4 --placebo $R      # Phantom + Harvard, ~35 min
$py tools/asr/diction_search.py out/diction-held --lines held --rounds 1 $R   # unseen sentences, ~20 min
```

Each run writes `results.tsv` (every render), `best.tsv` (per line: text, G2P, search best,
re-heard on held-out views), `rules.tsv`, `recipes.tsv`, `placebo.tsv` and the renders.
Transcripts are cached by audio hash in `asr-cache.json`. The model is read from the Hugging
Face cache with `HF_HUB_OFFLINE=1`.

Run under bash, or quote the recipes: zsh doesn't split `$R`.
