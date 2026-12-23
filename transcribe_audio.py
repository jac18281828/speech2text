#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from faster_whisper import WhisperModel
except ImportError as exc:
    raise SystemExit(
        "Missing dependency 'faster-whisper'. Run ./transcribe.sh (or 'uv run transcribe_audio.py') to use the uv-managed environment."
    ) from exc

from speakers import find_turns, parse_names, split_by_speaker
from word_times import WordTimedWhisperModel

# --names transcribes nothing and keeps the .json and .txt in step.
REJECTED_WITH_NAMES = (
    "model",
    "language",
    "task",
    "beam_size",
    "device",
    "compute_type",
    "vad_filter",
    "speakers",
    "cache_dir",
    "no_json",
)


def positive_int(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError(f"expected a whole number above 0, got {value!r}")
    return int(value)


def speaker_names(value: str) -> dict[str, str]:
    try:
        return parse_names(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcribe an audio file with faster-whisper."
    )
    parser.add_argument(
        "audio_path",
        type=Path,
        help="Path to an audio file, or with --names a transcript .json.",
    )
    parser.add_argument(
        "--model",
        default="small.en",
        help="Whisper model to use. Default: small.en",
    )
    parser.add_argument(
        "--language",
        help="Language code, for example 'en'. Defaults to 'en' for *.en models.",
    )
    parser.add_argument(
        "--task",
        default="transcribe",
        choices=("transcribe", "translate"),
        help="Whisper task to run. Default: transcribe",
    )
    parser.add_argument(
        "--beam-size",
        type=int,
        default=5,
        help="Beam size for decoding. Default: 5",
    )
    parser.add_argument(
        "--device",
        default="cpu",
        help="Execution device. Default: cpu",
    )
    parser.add_argument(
        "--compute-type",
        default="int8",
        help="Model compute type. Default: int8",
    )
    parser.add_argument(
        "--vad-filter",
        action="store_true",
        help="Enable voice activity detection filtering.",
    )
    parser.add_argument(
        "--speakers",
        type=positive_int,
        metavar="N",
        help="Label each line with one of N speakers, told apart by voice.",
    )
    parser.add_argument(
        "--names",
        type=speaker_names,
        metavar="1=NAME,2=NAME",
        help="Name the speakers in a finished transcript .json and its .txt.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(__file__).resolve().parent / ".cache",
        help="Directory for downloaded model files.",
    )
    parser.add_argument(
        "--output-prefix",
        type=Path,
        help="Write outputs to <prefix>.txt and <prefix>.json. Defaults next to the audio file.",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Print the timestamped transcript to stdout instead of writing files.",
    )
    parser.add_argument(
        "--no-json",
        action="store_true",
        help="Skip the JSON sidecar output.",
    )
    return parser


def choose_output_prefix(audio_path: Path, output_prefix: Path | None) -> Path:
    if output_prefix is not None:
        return output_prefix
    return audio_path.with_name(f"{audio_path.stem}.transcript")


def render_transcript(document: dict) -> str:
    lines = [
        f"# language={document['language']} "
        f"probability={document['language_probability']:.4f}"
    ]
    names = document.get("speaker_names", {})
    for row in document["segments"]:
        speaker = row.get("speaker")
        label = f"{names.get(speaker, speaker)}: " if speaker else ""
        lines.append(f"[{row['start']:8.2f} -> {row['end']:8.2f}] {label}{row['text']}")
    return "\n".join(lines) + "\n"


def load_transcript(json_path: Path) -> dict:
    try:
        document = json.loads(json_path.read_text(encoding="utf-8"))
        render_transcript(document)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SystemExit(f"{json_path} is not a transcript .json") from exc
    return document


def name_speakers(document: dict, names: dict[str, str]) -> dict:
    known = {row["speaker"] for row in document["segments"] if "speaker" in row}
    unknown = sorted(names.keys() - known)
    if unknown:
        raise SystemExit(
            f"the transcript has no {', '.join(unknown)}; "
            f"it has {', '.join(sorted(known)) or 'no speaker labels'}"
        )
    return {
        **document,
        "speaker_names": {**document.get("speaker_names", {}), **names},
    }


def write_outputs(document: dict, output_prefix: Path, args: argparse.Namespace) -> None:
    transcript = render_transcript(document)
    if args.stdout:
        sys.stdout.write(transcript)
        return

    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    text_path = output_prefix.with_name(f"{output_prefix.name}.txt")
    text_path.write_text(transcript, encoding="utf-8")
    print(f"Wrote transcript to {text_path}")

    if not args.no_json:
        json_path = output_prefix.with_name(f"{output_prefix.name}.json")
        json_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote segment JSON to {json_path}")


def refuse_overwrite(source: Path, document: dict, output_prefix: Path) -> None:
    """Exit unless writing to the prefix only updates the source transcript."""
    text_path = output_prefix.with_name(f"{output_prefix.name}.txt")
    json_path = output_prefix.with_name(f"{output_prefix.name}.json")
    if not (json_path.exists() and json_path.samefile(source)):
        for path in (text_path, json_path):
            if path.exists():
                raise SystemExit(
                    f"{path} already exists; nothing was written. "
                    "Pass a new --output-prefix."
                )
    elif text_path.exists() and text_path.read_bytes() != render_transcript(
        document
    ).encode("utf-8"):
        raise SystemExit(
            f"{text_path} differs from {source}, so it may hold hand edits; "
            "nothing was written. Pass a new --output-prefix to keep both."
        )


def rename_speakers(
    json_path: Path, parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    # argparse fills in only missing attributes, so None survives if not typed.
    unset = argparse.Namespace(**dict.fromkeys(REJECTED_WITH_NAMES))
    typed = parser.parse_args(namespace=unset)
    for option in REJECTED_WITH_NAMES:
        if getattr(typed, option) is not None:
            flag = option.replace("_", "-")
            parser.error(f"--{flag} cannot be combined with --names")

    document = load_transcript(json_path)
    renamed = name_speakers(document, args.names)
    output_prefix = args.output_prefix or json_path.with_suffix("")
    if not args.stdout:
        refuse_overwrite(json_path, document, output_prefix)
    write_outputs(renamed, output_prefix, args)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    audio_path = args.audio_path.expanduser().resolve()
    if not audio_path.exists():
        parser.error(f"audio file not found: {audio_path}")

    is_transcript = audio_path.suffix.lower() == ".json"
    if args.names is not None:
        if not is_transcript:
            parser.error("--names takes a finished transcript .json, not audio")
        rename_speakers(audio_path, parser, args)
        return 0
    if is_transcript:
        parser.error("a transcript .json needs --names; pass audio to transcribe")

    cache_dir = args.cache_dir.expanduser().resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)

    language = args.language
    if language is None and args.model.endswith(".en"):
        language = "en"

    # Runs before transcription so a failure surfaces before the longer wait.
    turns = []
    if args.speakers is not None:
        turns = find_turns(audio_path, args.speakers, cache_dir)
        found = len({speaker for _, _, speaker in turns})
        if not turns:
            print("No speech found by voice; lines are unlabeled.", file=sys.stderr)
        elif found < args.speakers:
            print(
                f"Told apart {found} of the {args.speakers} speakers requested.",
                file=sys.stderr,
            )

    model_class = WordTimedWhisperModel if turns else WhisperModel
    model = model_class(
        args.model,
        device=args.device,
        compute_type=args.compute_type,
        download_root=str(cache_dir),
    )

    segments, info = model.transcribe(
        str(audio_path),
        beam_size=args.beam_size,
        language=language,
        vad_filter=args.vad_filter,
        task=args.task,
    )

    segment_rows: list[dict[str, object]] = []
    for segment in segments:
        if turns and segment.words:
            words = [(word.start, word.end, word.word) for word in segment.words]
            segment_rows.extend(split_by_speaker(words, turns))
        else:
            segment_rows.append(
                {
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text.strip(),
                }
            )

    document = {
        "language": info.language,
        "language_probability": info.language_probability,
        "segments": segment_rows,
    }
    write_outputs(document, choose_output_prefix(audio_path, args.output_prefix), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
