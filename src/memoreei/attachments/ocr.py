"""The text in a picture, read by the computer's own OCR.

  macOS     Apple's Vision framework (what Live Text uses), through PyObjC. macOS 10.15+.
  Windows   Windows.Media.Ocr, through the winrt packages, in the languages Windows has.
  elsewhere Tesseract, when its ``tesseract`` command is installed (apt install
            tesseract-ocr); MEMOREEI_TESSERACT names it if it's not on PATH.

Each takes an image's bytes and blocks; nothing leaves the computer. A computer with none
of them keeps photos (and their names) but reads no words from them, and says so.
"""
from __future__ import annotations

import functools
import io
import os
import shutil
import subprocess
import sys

from memoreei.attachments.extract import NotNow, Unreadable

MAX_SIDE = 4096  # Windows' OCR refuses bigger; nothing in a photo needs more to be read


@functools.lru_cache(maxsize=1)
def engine_name() -> str:
    """Which OCR this computer has: "vision", "windows", "tesseract", or "" for none."""
    if sys.platform == "darwin":
        try:
            import Vision  # noqa: F401

            return "vision"
        except ImportError:
            pass
    if sys.platform == "win32":
        try:
            from winrt.windows.media.ocr import OcrEngine

            if OcrEngine.try_create_from_user_profile_languages() is not None:
                return "windows"
        except Exception:
            pass
    if _tesseract():
        return "tesseract"
    return ""


def available() -> bool:
    return bool(engine_name())


def _tesseract() -> str | None:
    return os.environ.get("MEMOREEI_TESSERACT") or shutil.which("tesseract")


def read_image(data: bytes) -> str:
    """The words in a picture, top to bottom, a line each."""
    engine = engine_name()
    if engine == "vision":
        return _vision(data)
    if engine == "windows":
        return _windows(data)
    if engine == "tesseract":
        return _run_tesseract(data)
    raise NotNow("no OCR on this computer")


def _vision(data: bytes) -> str:
    import objc
    import Vision
    from Foundation import NSData

    with objc.autorelease_pool():
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
            NSData.dataWithBytes_length_(data, len(data)), None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        if hasattr(request, "setAutomaticallyDetectsLanguage_"):  # macOS 13+
            request.setAutomaticallyDetectsLanguage_(True)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise Unreadable(f"the picture couldn't be read ({error.localizedDescription() if error else 'Vision'})")
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if candidates:
                lines.append(str(candidates[0].string()))
        return "\n".join(lines)


def _normalised(data: bytes) -> bytes:
    """The picture as a PNG no bigger than MAX_SIDE, where Pillow can open it (it can't
    open HEIC); else as it came."""
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((MAX_SIDE, MAX_SIDE))
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            out = io.BytesIO()
            image.save(out, format="PNG")
            return out.getvalue()
    except Exception:
        return data


def _windows(data: bytes) -> str:
    import asyncio

    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapDecoder,
        BitmapPixelFormat,
    )
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    async def recognise() -> str:
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(_normalised(data))
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        try:
            decoder = await BitmapDecoder.create_async(stream)
        except OSError as exc:
            raise Unreadable("Windows can't open this kind of picture") from exc
        bitmap = await decoder.get_software_bitmap_async(BitmapPixelFormat.BGRA8, BitmapAlphaMode.PREMULTIPLIED)
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise NotNow("Windows has no OCR language installed")
        result = await engine.recognize_async(bitmap)
        return "\n".join(line.text for line in result.lines)

    return asyncio.run(recognise())


def _run_tesseract(data: bytes) -> str:
    command = _tesseract()
    assert command
    try:
        done = subprocess.run([command, "stdin", "stdout"], input=_normalised(data),
                              capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotNow(f"tesseract didn't run ({exc})") from exc
    if done.returncode != 0:
        raise Unreadable("tesseract couldn't read the picture")
    return done.stdout.decode("utf-8", errors="replace")
