# speech2text

Minimal local audio transcription helper built on `faster-whisper`.

## Setup

Requires [uv](https://docs.astral.sh/uv/). The first `./transcribe.sh` run creates `.venv` and installs the locked dependencies; to do it ahead of time:

```bash
uv sync
```

Dependencies live in `pyproject.toml`; `uv.lock` pins them. Add one with `uv add <package>`.

## Usage

```bash
./transcribe.sh /path/to/audio.mp3
./transcribe.sh /path/to/audio.mp3 --model large-v3 --language en --vad-filter
```

Default behavior:

- Uses the `small.en` Whisper model.
- Stores downloaded model files in `./.cache`.
- Writes `audio_name.transcript.txt` and `audio_name.transcript.json` next to the source audio.

Common options:

```bash
./transcribe.sh /path/to/audio.mp3 --model small.en
./transcribe.sh /path/to/audio.mp3 --model large-v3 --language en
./transcribe.sh /path/to/audio.mp3 --output-prefix /tmp/my_transcript
./transcribe.sh /path/to/audio.mp3 --stdout
./transcribe.sh /path/to/audio.mp3 --task translate
```

If you want VAD-based silence trimming, add `--vad-filter`.

`--language en` is implied only for `*.en` models; pass it for `large-v3` on English audio.

## Labeling speakers

Pass the number of people in the recording to label each line by voice:

```bash
./transcribe.sh /path/to/call.mp3 --vad-filter --speakers 2
```

```
[   12.40 ->    15.10] SPEAKER_1: Thanks for making the time.
[   15.30 ->    19.85] SPEAKER_2: Happy to be here.
```

Speakers are numbered in the order they are first heard. Name them once you know who is who; this updates the `.json` and the `.txt` beside it and transcribes nothing:

```bash
./transcribe.sh /path/to/call.transcript.json --names "1=John,2=Recruiter"
```

If you have edited the `.txt` by hand, `--names` stops rather than overwrite it; pass `--output-prefix` to write a renamed copy instead. `--stdout` prints the renamed transcript and writes nothing.

Labeling runs locally with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). The first run downloads about 50 MB of models to `./.cache/speakers`. Expect mislabeled lines where people talk over each other or say only a word or two.

## Choosing a model

| Model | Role | Approx. size | Speed (30 min of audio, CPU, int8) | Notes |
| --- | --- | --- | --- | --- |
| `small.en` | Default | ~0.5 GB | ~4 min, fast | Mishears names and jargon. |
| `large-v3` | Fallback | ~3 GB | ~20 min including first download | Most accurate expected. |

The first run with a model downloads it to `./.cache`.

## Agents

See [AGENTS.md](AGENTS.md) for how agents choose a model.
