"""Search weights: set per request by the agent, with email and bulk mail a little lower."""
from __future__ import annotations

import pytest
from ulid import ULID

from memoreei.search.people import Filter
from memoreei.search.weights import DEFAULTS, Weights
from memoreei.storage.database import Database
from memoreei.storage.models import MemoryItem
from memoreei.tools.memory_tools import MemoryTools

MAIL = "email:darunia@example.com:INBOX"
WORK = "email:darunia.work@example.com:INBOX"
CHAT = "imessage:+12025550142"


class WordEmbedder:
    VOCAB = ["pizza", "party", "printer", "boat"]

    def _embed(self, text: str) -> list[float]:
        return [1.0 if w in text.lower() else 0.0 for w in self.VOCAB]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def item(source: str, text: str, when: int, **meta) -> MemoryItem:
    return MemoryItem(
        id=str(ULID()), source=source, source_id=f"{source}:{ULID()}", content=text,
        summary=None, participants=["Darunia"], ts=when, ingested_at=when, metadata=meta,
        embedding=WordEmbedder()._embed(text),
    )


@pytest.fixture
async def tools(tmp_path):
    db = Database(db_path=str(tmp_path / "weights.db"))
    await db.connect()
    # Mail first, so with equal text it would rank first unweighted.
    await db.bulk_insert([
        item(MAIL, "pizza party on friday", 1_700_000_000),
        item(WORK, "pizza party in the office", 1_700_000_100),
        item(MAIL, "pizza party coupons inside", 1_700_000_200, bulk=True),
        item(CHAT, "pizza party tonight", 1_700_000_300),
    ])
    yield MemoryTools(db, WordEmbedder())
    await db.close()


def sources(out: dict) -> list[str]:
    return [r["source"] for r in out["results"]]


# --- Weights itself -------------------------------------------------------------------

def test_defaults_rank_email_and_bulk_lower():
    w = Weights()
    assert w.applied() == {"bulk": 0.75, "email": 0.95}
    assert w.of(CHAT, {}) == 1.0
    assert w.of(MAIL, {}) == pytest.approx(0.95)
    assert w.of(MAIL, {"bulk": True}) == pytest.approx(0.95 * 0.75)
    assert w.left_out() == set()


def test_request_replaces_only_the_keys_it_names():
    w = Weights({"email": 1.2})
    assert w.applied() == {"bulk": 0.75, "email": 1.2}
    assert DEFAULTS["email"] == 0.95  # a request never changes the defaults


def test_most_specific_key_wins():
    w = Weights({"email:darunia.work@example.com": 0.5, "Email": 1.0})
    assert w.of(WORK, {}) == 0.5
    assert w.of(MAIL, {}) == 1.0  # "Email" is the kind, folded to lower case
    assert w.of("emailish:x", {}) == 1.0  # a prefix matches at ":" only


def test_zero_leaves_out():
    w = Weights({"email:darunia.work@example.com": 0, "bulk": 0})
    assert w.left_out() == {"email:darunia.work@example.com"}
    assert w.drops_bulk


@pytest.mark.parametrize("bad", [{"email": -0.1}, {"email": 2.5}, {"email": True},
                                 {"email": "high"}, {"": 1}, {"email": float("nan")}])
def test_bad_weights_are_refused(bad):
    with pytest.raises(ValueError):
        Weights(bad)


def test_filter_left_out_sql():
    where, params = Filter(left_out={"email"}).sql()
    assert "NOT (source = ? OR substr(source, 1, ?) = ?)" in where
    assert params == ["email", 6, "email:"]


# --- Through search_memoreei -----------------------------------------------------------

async def test_default_search_ranks_chats_above_equal_mail(tools):
    out = await tools.search_memoreei("pizza party")
    assert sources(out)[0] == CHAT
    assert out["weights_applied"] == {"bulk": 0.75, "email": 0.95}
    # bulk mail comes last: 0.95 × 0.75
    assert out["results"][-1]["source"] == MAIL and "coupons" in out["results"][-1]["content"]


async def test_request_can_rank_mail_higher(tools):
    out = await tools.search_memoreei("pizza party", weights={"email": 1.5})
    assert sources(out)[0].startswith("email:")
    assert out["weights_applied"]["email"] == 1.5


async def test_one_account_left_out(tools):
    out = await tools.search_memoreei("pizza party", weights={"email:darunia.work@example.com": 0})
    assert WORK not in sources(out)
    assert MAIL in sources(out) and CHAT in sources(out)


async def test_bulk_left_out(tools):
    out = await tools.search_memoreei("pizza party", weights={"bulk": 0})
    assert not any("coupons" in r["content"] for r in out["results"])
    assert len(out["results"]) == 3


async def test_leaving_out_what_source_asks_for_says_why(tools):
    out = await tools.search_memoreei("pizza party", source="email", weights={"email": 0})
    assert out["results"] == []
    assert "weights leaving out 'email'" in out["note"]


async def test_bad_weight_is_an_error_for_the_caller(tools):
    with pytest.raises(ValueError, match="from 0"):
        await tools.search_memoreei("pizza party", weights={"email": 3})


async def test_weights_through_the_network_server(tools, monkeypatch):
    """As a chatbot sends it: a JSON object, checked against the output schema."""
    from mcp.shared.memory import create_connected_server_and_client_session

    import memoreei.server as server

    async def fake_tools():
        return tools

    monkeypatch.setattr(server, "_get_tools", fake_tools)
    mcp = server.build_network_server()
    async with create_connected_server_and_client_session(mcp._mcp_server) as client:
        out = await client.call_tool("search_memoreei", {"query": "pizza party",
                                                         "weights": {"email": 2}})
        assert not out.isError, out.content
        assert out.structuredContent["weights_applied"] == {"bulk": 0.75, "email": 2}
        assert out.structuredContent["results"][0]["source"].startswith("email:")
        plain = await client.call_tool("search_memoreei", {"query": "pizza party"})
        assert plain.structuredContent["results"][0]["source"] == CHAT  # nothing remembered
        bad = await client.call_tool("search_memoreei", {"query": "pizza", "weights": {"email": 9}})
        assert bad.isError
