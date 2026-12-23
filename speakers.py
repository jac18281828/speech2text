"""Label transcript lines by speaker with sherpa-onnx diarization."""
from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION_URL = (
    f"{RELEASES}/speaker-segmentation-models/"
    "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
)
SEGMENTATION_MEMBER = "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
SEGMENTATION_SHA256 = "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488"
# "recongition" is the release tag's own spelling.
EMBEDDING_URL = f"{RELEASES}/speaker-recongition-models/nemo_en_titanet_small.onnx"
EMBEDDING_SHA256 = "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e"
SAMPLE_RATE = 16000

Turn = tuple[float, float, int]


def _download(url: str, sha256: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != sha256:
        raise RuntimeError(f"checksum mismatch for {url}: got {actual}")
    return data


def _store(path: Path, data: bytes) -> None:
    partial = path.with_name(f"{path.name}.partial")
    partial.write_bytes(data)
    partial.replace(path)


def fetch_models(cache_dir: Path) -> tuple[Path, Path]:
    """Return the segmentation and embedding models, downloading them once."""
    model_dir = cache_dir / "speakers"
    model_dir.mkdir(parents=True, exist_ok=True)
    segmentation = model_dir / "pyannote-segmentation-3-0.onnx"
    embedding = model_dir / "nemo_en_titanet_small.onnx"
    if not segmentation.exists():
        archive = _download(SEGMENTATION_URL, SEGMENTATION_SHA256)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:bz2") as tar:
            member = tar.extractfile(SEGMENTATION_MEMBER)
            if member is None:
                raise RuntimeError(f"{SEGMENTATION_MEMBER} is not a file")
            _store(segmentation, member.read())
    if not embedding.exists():
        _store(embedding, _download(EMBEDDING_URL, EMBEDDING_SHA256))
    return segmentation, embedding


def find_turns(audio_path: Path, speakers: int, cache_dir: Path) -> list[Turn]:
    """Return (start, end, speaker) turns; speakers count from 1 by first voice heard."""
    import sherpa_onnx
    from faster_whisper.audio import decode_audio

    segmentation, embedding = fetch_models(cache_dir)
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(segmentation)
            ),
            num_threads=4,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(embedding), num_threads=4
        ),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=speakers),
    )
    if not config.validate():
        raise RuntimeError("invalid speaker diarization configuration")

    samples = decode_audio(str(audio_path), sampling_rate=SAMPLE_RATE)
    result = sherpa_onnx.OfflineSpeakerDiarization(config).process(samples)
    numbers: dict[int, int] = {}
    return [
        (turn.start, turn.end, numbers.setdefault(turn.speaker, len(numbers) + 1))
        for turn in result.sort_by_start_time()
    ]


def speaker_at(start: float, end: float, turns: list[Turn]) -> int:
    """Return the speaker who overlaps the span most, else the nearest one."""

    def closeness(turn: Turn) -> float:
        # Positive is seconds of overlap; negative is the gap to the turn.
        return min(end, turn[1]) - max(start, turn[0])

    return max(turns, key=closeness)[2]


def split_by_speaker(
    words: list[tuple[float, float, str]], turns: list[Turn]
) -> list[dict[str, object]]:
    """Split one segment's words into rows, one per run of the same speaker."""
    rows: list[dict[str, object]] = []
    for start, end, text in words:
        speaker = f"SPEAKER_{speaker_at(start, end, turns)}"
        if rows and rows[-1]["speaker"] == speaker:
            rows[-1]["end"] = end
            rows[-1]["text"] = f"{rows[-1]['text']}{text}"
        else:
            rows.append({"start": start, "end": end, "speaker": speaker, "text": text})
    for row in rows:
        row["text"] = str(row["text"]).strip()
    return rows


def parse_names(value: str) -> dict[str, str]:
    """Parse '1=John,2=Recruiter' into {'SPEAKER_1': 'John', ...}."""
    names: dict[str, str] = {}
    for pair in value.split(","):
        number, separator, name = pair.partition("=")
        number, name = number.strip(), name.strip()
        if not separator or not number.isdecimal() or not name:
            raise ValueError(f"expected NUMBER=NAME, got {pair!r}")
        speaker = f"SPEAKER_{int(number)}"
        if speaker in names:
            raise ValueError(f"speaker {int(number)} is named twice")
        names[speaker] = name
    return names
