"""What is said in a video or a voice note, written down on this computer.

faster-whisper (OpenAI's Whisper, run by CTranslate2 on the CPU, int8) with the audio
decoded by PyAV, which brings its own FFmpeg. Both have wheels for Intel Macs back to
macOS 11, Windows and Linux. The model is fetched once, the first time something needs
hearing, into memoreei's model cache (beside the search model):

    MEMOREEI_TRANSCRIBE_MODEL   tiny (75 MB), base (145 MB, the default), small (480 MB),
                                medium (1.5 GB); or "off"

A bigger model hears better and takes longer: base writes down a minute of speech in a
few seconds on an Apple silicon Mac, and in about half a minute on an old Intel one.
Silence is skipped (Silero VAD, which ships inside faster-whisper), and each stretch of
speech is written with when it starts, "[1:05] …", so a long video can be found in.
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

from memoreei.attachments.extract import NotNow, Unreadable

MODEL_SETTING = "MEMOREEI_TRANSCRIBE_MODEL"
DEFAULT_MODEL = "base"
MODELS = ("tiny", "base", "small", "medium")
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
MODEL_URL = "https://huggingface.co/Systran/faster-whisper-{name}/resolve/main/{file}"
MAX_SECONDS = 2 * 3600  # longer recordings are kept, not transcribed
SAMPLE_RATE = 16000  # what Whisper hears

_lock = threading.Lock()
_loaded: dict[str, Any] = {}


def model_name() -> str:
    from memoreei.config import live_setting

    name = (live_setting(MODEL_SETTING) or DEFAULT_MODEL).strip().lower()
    if name in ("off", "none", "0", "false", "no"):
        return "off"
    return name if name in MODELS else DEFAULT_MODEL


def engine_name() -> str:
    return f"whisper-{model_name()}"


def model_dir(name: str) -> Path:
    from memoreei.config import model_cache_dir

    return model_cache_dir() / f"faster-whisper-{name}"


def installed() -> bool:
    """Whether faster-whisper (and PyAV) can be imported here."""
    try:
        import av  # noqa: F401
        import faster_whisper  # noqa: F401
    except Exception:
        return False
    return True


def have_model(name: str | None = None) -> bool:
    folder = model_dir(name or model_name())
    return all((folder / f).is_file() for f in MODEL_FILES)


def download_model(name: str) -> Path:
    """Fetch the model's files, each to a .part and then into place. Blocks."""
    folder = model_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    for file in MODEL_FILES:
        target = folder / file
        if target.is_file():
            continue
        part = target.with_suffix(target.suffix + ".part")
        request = urllib.request.Request(MODEL_URL.format(name=name, file=file),
                                         headers={"User-Agent": "memoreei"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response, open(part, "wb") as out:
                shutil.copyfileobj(response, out, 1024 * 1024)
        except OSError as exc:
            part.unlink(missing_ok=True)
            raise NotNow(f"the speech model couldn't be downloaded ({exc})") from exc
        part.replace(target)
    print(f"[attachments] Speech model {name} is ready in {folder}", file=sys.stderr)
    return folder


def _model(name: str) -> Any:
    with _lock:
        if name not in _loaded:
            if not installed():
                raise NotNow("faster-whisper isn't installed")
            from faster_whisper import WhisperModel

            folder = model_dir(name) if have_model(name) else download_model(name)
            threads = max(1, (os.cpu_count() or 2) // 2)  # half the cores: the computer stays usable
            _loaded.clear()  # one model in memory at a time
            _loaded[name] = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=threads)
        return _loaded[name]


def _stamp(seconds: float) -> str:
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def duration(source: Any) -> float | None:
    """How long a recording is, from its container, without decoding it."""
    import av
    from av.error import InvalidDataError

    try:
        with av.open(source) as container:
            if not container.streams.audio:
                return 0.0
            if container.duration is not None:
                return container.duration / 1_000_000
            stream = container.streams.audio[0]
            if stream.duration is not None and stream.time_base is not None:
                return float(stream.duration * stream.time_base)
    except InvalidDataError as exc:
        raise Unreadable(f"the recording couldn't be opened ({exc})") from exc
    return None


def decode(source: Any) -> Any:
    """The recording's sound as Whisper hears it: 16 kHz mono float32, in a numpy array.

    Decoded here rather than by faster-whisper's decode_audio, which (in 1.2.1) passes
    av.open an argument PyAV 15 removed. Frames PyAV can't decode are skipped, as
    faster-whisper does."""
    import av
    import av.audio.resampler
    import numpy as np
    from av.error import InvalidDataError

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    pieces: list[Any] = []
    with av.open(source) as container:
        if not container.streams.audio:
            return np.zeros(0, dtype=np.float32)
        frames = container.decode(container.streams.audio[0])
        while True:
            try:
                frame = next(frames)
            except StopIteration:
                break
            except InvalidDataError:
                continue
            for out in resampler.resample(frame):
                pieces.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            pieces.append(out.to_ndarray().reshape(-1))
    if not pieces:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(pieces).astype(np.float32) / 32768.0


def transcribe(data: bytes | None, path: Path | None) -> str:
    """The words spoken in a recording, a line per stretch of speech.

    A recording that can't be opened at all is Unreadable (skipped for good); any other
    trouble, in decoding or in the model, raises as itself, so the attachment is tried
    again at a later sync (or after `memoreei attachments retry`)."""
    name = model_name()
    if name == "off":
        raise Unreadable("transcribing is turned off (MEMOREEI_TRANSCRIBE_MODEL=off)")
    if not installed():
        raise NotNow("faster-whisper isn't installed")

    def source() -> Any:
        return str(path) if path is not None else io.BytesIO(data or b"")

    length = duration(source())
    if length == 0.0:
        return ""  # a video with no sound
    if length is not None and length > MAX_SECONDS:
        raise Unreadable(f"longer than {MAX_SECONDS // 3600} hours; not transcribed")
    audio = decode(source())
    if not len(audio):
        return ""
    model = _model(name)
    segments, _info = model.transcribe(audio, vad_filter=True, beam_size=1,
                                       condition_on_previous_text=False)
    return "\n".join(f"[{_stamp(s.start)}] {s.text.strip()}" for s in segments if s.text.strip())
