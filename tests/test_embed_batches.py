"""The embedder's batches: long texts few at a time, short ones many (memory, not speed)."""
from memoreei.search.embeddings import BATCH_MAX, MAX_CHARS, _batches, embed_threads


def test_long_texts_go_four_at_a_time_and_short_ones_many():
    emails = ["Cabbage report. " * 200] * 10   # 3,200 characters each
    chats = ["pizza?"] * 200
    assert [len(b) for b in _batches(emails)] == [4, 4, 2]
    assert [len(b) for b in _batches(chats)] == [BATCH_MAX, BATCH_MAX, BATCH_MAX, 200 - 3 * BATCH_MAX]


def test_batches_keep_the_order():
    texts = ["x" * n for n in (10, 5000, 20, 3000, 7)]
    assert [t for b in _batches(texts) for t in b] == texts


def test_threads_default_to_half_the_cores(monkeypatch):
    monkeypatch.delenv("MEMOREEI_EMBED_THREADS", raising=False)
    monkeypatch.setattr("os.cpu_count", lambda: 4)
    assert embed_threads() == 2
    monkeypatch.setenv("MEMOREEI_EMBED_THREADS", "3")
    assert embed_threads() == 3
    monkeypatch.setattr("os.cpu_count", lambda: 1)
    monkeypatch.delenv("MEMOREEI_EMBED_THREADS")
    assert embed_threads() == 1
    assert MAX_CHARS >= 2048  # never cuts what the model would read
