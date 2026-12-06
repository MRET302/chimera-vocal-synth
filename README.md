<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/mret302-banner-light.svg">
  <img alt="MRET302" src="assets/mret302-banner.svg" width="1280">
</picture>

# CHIMERA

A physical-modeling voice synthesizer in the browser. Every sound comes from a simulated
airway (lungs, vocal folds or syrinx, a branched vocal tract, lips, nose), not from samples.
The engine is Rust, compiled to WebAssembly for an AudioWorklet; the same code runs natively
for tests, the `chimera` CLI and a CLAP/VST3/AU plugin.

MRET302's fork of [jamesondh/chimera-vocal-synth](https://github.com/jamesondh/chimera-vocal-synth), used for the vocals of [MRET302](https://github.com/MRET302)'s songs ([mscratch](https://github.com/MRET302/mscratch)).

## What it does

- **Play**: drag the tongue, lips and jaw in a live cutaway of the head; vowel pad, encoders,
  computer keyboard and Web MIDI.
- **Speak**: English text (CMUdict with a letter-to-sound fallback), Turkish or Finnish text
  (EN/TR/FI) or IPA, turned into gestures and prosody, with the gestural score and a consonant
  chart on screen. In IPA mode a notice under the box lists the symbols and marks the voice
  doesn't say (`chimera render speech` prints the same as warnings).
- **Sing**: type words and the **Sing** button sings them to a tune picked by its mood, each line
  fitted to a phrase of it (Tempo and Key on the Voice screen); **Record video** sings it again
  into a 9:16 clip to share. The keys sing the same words a syllable at a time, legato or not,
  onto a pitch roll; consonants land before the beat. Lyrics can be English, Turkish or Finnish
  (chosen with EN/TR/FI: Latin script can't tell them apart), Korean (Hangul: one block per note,
  with Korean sound rules), Japanese (kana, one mora per note), Mandarin (Han characters or toned
  pinyin) or Russian; each language is a front end ([docs/language-front-ends.md](docs/language-front-ends.md)).
- **Beatbox**: pads and a step sequencer, every drum an articulatory gesture.
- **Bestiary**: songbird (two-voice syrinx), seal, alligator and elephant.
- **Duet** (`?show=<id>`): two 3D heads replay a pre-rendered song.
- **Plugin** (early): MIDI notes sing the lyrics, one syllable per note (Sing); play the posture
  you've set (Play); say the next line of text (Speak); or play mouth drums and hum, with a beat
  that follows the host's tempo (Beatbox). The same UI runs in a resizable webview (in your web
  browser on Linux); everything saves with the project, and the voice parameters can be automated.
- **CLI**: offline renders to WAV, speech diagnostics, and scores against a real singer and real speakers.

Male, female and child bodies blend continuously. Everything on screen animates from live
engine state: pressure in the airway, airflow, the vocal folds, spectra and formants.

## Vision & scope

1. **One instrument**: a physically modeled voice (lungs, vocal folds, throat, mouth). No
   samples, no neural audio.
2. **The web app is the primary surface**: anyone should be able to make songs in it without
   an LLM's help. Mobile is the likely next surface. The plugin (CLAP/VST3/AU) still ships, but
   it's secondary.
3. **As realistic as we can make it**: the main push is to see how close the simulation gets to
   a real voice. The robotic, Vocaloid-like sound people like today stays playable as a preset
   ([#93](https://github.com/jamesondh/chimera-vocal-synth/issues/93)).
4. **Languages enter through one shared front-end design**, not one-off hacks. Each needs a
   native speaker's check and must leave English unchanged.
5. **The design language (the vector display) is settled**; the look within it can still evolve.
6. **Nothing copyrighted in git**; MIT; a deterministic, real-time-safe engine.
7. **The 3D head can be worn by a body** ([docs/rig.md](docs/rig.md)), for the videos people
   make with the voice, posed by joint angles or moved by other tools' motion (Mixamo, BVH,
   glTF): a small library, not animation software (no timeline, no renderer).
8. **Not now**: a DAW or sequencer, a light theme, multi-voice dialogue, translating the
   interface (the voice speaks and sings many languages; the labels stay in English).

## Get started

**Web app.** Needs Rust with the `wasm32-unknown-unknown` target, and Bun.

```sh
bun install
bun run dev        # builds the wasm, then Vite on 127.0.0.1:5317
bun run test       # wasm build, cargo test --workspace, bun test tests
```

The AudioWorklet needs a secure context, so open it on localhost or over HTTPS (for example
`tailscale serve`). Vercel builds it with `vercel.json`.

**CLI** (offline renders and measurement):

```sh
cargo run --release -p chimera-cli -- render speech|text|song|notes|beatbox|creature|vowels …
cargo run --release -p chimera-cli -- diagnose       # nasal leakage, formants, bandwidths, pitch
cargo run --release -p chimera-cli -- compare csd    # against a real singer (docs/csd-comparison.md)
cargo run --release -p chimera-cli -- compare tsp    # against 23 real speakers (docs/speech-comparison.md)
bun tools/spectrogram.ts in.wav out.png
bun tools/musicxml-to-notes.ts score.mxl P1 --out p1.json   # a score's part → `render notes` melody
```

**Plugin**: CLAP, VST3 and AU on macOS; CLAP and VST3 on Windows and Linux. The macOS (signed and
notarised) and Linux x86_64 releases install with one command, or download from
[chimera.audio/plugin](https://chimera.audio/plugin/):

```sh
curl -fsSL https://chimera.audio/install.sh | sh
crates/chimera-plugin/macos/build.sh --install     # build it yourself (needs Xcode's command line tools)
crates/chimera-plugin/macos/update.sh              # or install CI's newest build (needs a logged-in gh)
crates/chimera-plugin/linux/build.sh --install     # Linux
crates/chimera-plugin/windows/build.sh --install   # Windows, in Git Bash with Rust's MSVC toolchain
```

The Windows build isn't released yet. See [docs/plugin.md](docs/plugin.md), "Releases".

## Docs

- [docs/architecture.md](docs/architecture.md): the acoustic model (FDTD airway, sources, anatomy, gestures) and its references.
- [docs/rust-engine.md](docs/rust-engine.md): the engine's real-time and determinism contract, and the browser boundary.
- [docs/plugin.md](docs/plugin.md): the CLAP/VST3/AU plugin: design, threads, MIDI, state, releases, testing in a host.
- [docs/language-front-ends.md](docs/language-front-ends.md): how a language plugs in; Korean, Japanese and Mandarin.
- [docs/russian.md](docs/russian.md), [docs/turkish.md](docs/turkish.md), [docs/finnish.md](docs/finnish.md): how Russian, Turkish and Finnish text is read.
- [docs/diction-phonetic.md](docs/diction-phonetic.md): whether phonetic input makes the words clearer, measured with Whisper.
- [docs/csd-comparison.md](docs/csd-comparison.md): scoring the voice against the Children's Song Dataset.
- [docs/speech-comparison.md](docs/speech-comparison.md): scoring the speech against real speakers, phone by phone (the TSP speech database).
- [docs/hill-climb/](docs/hill-climb/README.md): the rules and log for tuning the voice one measured step at a time.
- [docs/ui-redesign.md](docs/ui-redesign.md) and [docs/mockups/](docs/mockups/README.md): the vector display look.
- [docs/rig.md](docs/rig.md): the body rig the 3D head can be worn on.
- [AGENTS.md](AGENTS.md): the code's map, rules and the checks to run for each area.
- [CONTRIBUTING.md](CONTRIBUTING.md): what gets merged and how to write a PR.

## Credits

- **[Jameson Hodge](https://github.com/jamesondh)** wrote CHIMERA ([upstream](https://github.com/jamesondh/chimera-vocal-synth)), with upstream's contributors (see the git history); most of this repo is their work.
- **Data shipped**: the [CMU Pronouncing Dictionary](https://github.com/cmusphinx/cmudict) (English); mozillazg's [pinyin-data](https://github.com/mozillazg/pinyin-data) and [phrase-pinyin-data](https://github.com/mozillazg/phrase-pinyin-data) (Mandarin).
- **Fonts**: [AVHershey Simplex](https://github.com/scruss/AVHershey-OTF) by Stewart C. Russell, from Allen V. Hershey's strokes; [Archivo](https://github.com/Omnibus-Type/Archivo) (OFL).
- **Body rig mesh**: [MakeHuman](https://github.com/makehumancommunity/makehuman) and [MPFB2](https://github.com/makehumancommunity/mpfb2) (CC0).
- **Judges and datasets** (not in git): the [Children's Song Dataset](https://zenodo.org/record/4916302); the [TSP speech database](https://www.mmsp.ece.mcgill.ca/Documents/Data/TSP-Speech-Database/) (Peter Kabal) aligned with the [Montreal Forced Aligner](https://github.com/MontrealCorpusTools/Montreal-Forced-Aligner); [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and SenseVoice through [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx); [M4Singer](https://github.com/M4Singer/M4Singer) and [FLEURS](https://huggingface.co/datasets/google/fleurs) for language tuning.
- **Libraries**: [nih-plug](https://github.com/robbert-vdh/nih-plug), [clap-wrapper](https://github.com/free-audio/clap-wrapper) (with the CLAP, VST3 and AudioUnit SDKs), [wry](https://github.com/tauri-apps/wry), [React](https://react.dev), [three.js](https://threejs.org), [zustand](https://github.com/pmndrs/zustand), [Vite](https://vite.dev), `libm` and `serde`.
- The papers the model builds on: [docs/architecture.md](docs/architecture.md#references-and-credits). Every licence the plugin ships: `bun tools/third-party-notices.ts` ([tools/third-party-notices.ts](tools/third-party-notices.ts)).

## License

[MIT](LICENSE). Bundled third-party files keep their own licenses: the CMU Pronouncing
Dictionary ([public/data/CMUDICT-LICENSE.txt](public/data/CMUDICT-LICENSE.txt)), the fonts
([public/fonts/](public/fonts/)) and the body rig's mesh (CC0, MakeHuman and MPFB2:
[docs/rig.md](docs/rig.md#provenance)).
