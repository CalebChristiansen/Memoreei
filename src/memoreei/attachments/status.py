"""What the Sources page and `memoreei attachments` say about attachments."""
from __future__ import annotations

from typing import Any

from memoreei.attachments import PLATFORMS, all_enabled, enabled, max_bytes, store
from memoreei.storage.database import Database


def size_words(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n} bytes"


def readers() -> dict[str, str]:
    """What reads photos and recordings on this computer, in words."""
    from memoreei.attachments import ocr, speech

    engine = ocr.engine_name()
    photos = {"vision": "Apple's Vision (on this Mac)", "windows": "Windows' own OCR",
              "tesseract": "Tesseract"}.get(engine, "")
    model = speech.model_name()
    if model == "off":
        sound = "off (MEMOREEI_TRANSCRIBE_MODEL=off)"
    elif not speech.installed():
        sound = ""
    elif speech.have_model(model):
        sound = f"Whisper {model}, on this computer"
    else:
        sound = f"Whisper {model}, downloaded the first time a video or voice note needs it"
    return {"photos": photos, "sound": sound}


async def summary(db: Database) -> dict[str, Any]:
    from memoreei.attachments.worker import worker

    counts = await store.stats(db)
    rows = []
    for platform, name in PLATFORMS.items():
        c = counts.get(platform, {})
        rows.append({"platform": platform, "name": name, "on": enabled(platform),
                     "done": c.get("done", 0), "waiting": c.get("pending", 0) + c.get("failed", 0),
                     "skipped": c.get("skipped", 0), "kept": c.get("kept", 0), "bytes": c.get("bytes", 0)})
    total_bytes = sum(r["bytes"] for r in rows)
    return {
        "all": all_enabled(),
        "sources": rows,
        "done": sum(r["done"] for r in rows),
        "waiting": sum(r["waiting"] for r in rows if r["on"]),
        "kept": sum(r["kept"] for r in rows),
        "bytes": total_bytes,
        "size": size_words(total_bytes),
        "max": size_words(max_bytes()),
        "reading": worker.running,
        "readers": readers(),
    }
