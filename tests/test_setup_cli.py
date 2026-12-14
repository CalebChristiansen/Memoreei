"""Tests for the `memoreei setup` CLI command."""

from __future__ import annotations

import sys

import os

from pathlib import Path
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from memoreei.cli import app
from memoreei.storage.vault import read_secrets

runner = CliRunner()


def _make_mock_questionary(
    text_values: list[str],
    password_values: list[str] | None = None,
    checkbox_values: list[str] | None = None,
    select_values: list[str] | None = None,
    confirm_values: list[bool] | None = None,
):
    """Build a mock questionary module that returns values in order."""
    mock_q = MagicMock()
    text_iter = iter(text_values)
    password_iter = iter(password_values or [])
    select_iter = iter(select_values or [])
    confirm_iter = iter(confirm_values or [])

    def _text_side_effect(prompt, **kwargs):
        m = MagicMock()
        m.ask.return_value = next(text_iter)
        return m

    def _password_side_effect(prompt, **kwargs):
        m = MagicMock()
        m.ask.return_value = next(password_iter)
        return m

    def _checkbox_side_effect(prompt, **kwargs):
        m = MagicMock()
        m.ask.return_value = checkbox_values
        return m

    def _select_side_effect(prompt, **kwargs):
        m = MagicMock()
        m.ask.return_value = next(select_iter)
        return m

    def _confirm_side_effect(prompt, **kwargs):
        m = MagicMock()
        m.ask.return_value = next(confirm_iter)
        return m

    mock_q.text.side_effect = _text_side_effect
    mock_q.password.side_effect = _password_side_effect
    mock_q.checkbox.side_effect = _checkbox_side_effect
    mock_q.select.side_effect = _select_side_effect
    mock_q.confirm.side_effect = _confirm_side_effect
    mock_q.Choice = lambda **kw: kw  # just pass through
    return mock_q


class TestSetupGmail:
    """Test `memoreei setup gmail` — single connector mode."""

    def test_setup_gmail_writes_env(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        # First-time setup: DB path, embedding provider (select), auto-sync (confirm=False), gmail vars
        mock_q = _make_mock_questionary(
            text_values=[str(tmp_path / "test.db"), "user@gmail.com"],
            password_values=["secret123"],
            select_values=["fastembed"],
            confirm_values=[False, False],  # auto-sync, first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])

        assert result.exit_code == 0
        env_content = (isolated_home / "config.env").read_text()
        assert "GMAIL_EMAIL=user@gmail.com" in env_content
        assert "secret123" not in env_content  # secrets go into the encrypted database
        assert read_secrets(str(tmp_path / "test.db")) == {"GMAIL_APP_PASSWORD": "secret123"}


class TestSetupInteractive:
    """Test `memoreei setup` with no arg — interactive mode."""

    def test_setup_interactive_multi_connector(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        # DB path, embedding provider (select), auto-sync (confirm=False), then connector vars
        mock_q = _make_mock_questionary(
            text_values=[str(tmp_path / "test.db"), "user@gmail.com", "chan123"],
            password_values=["gmailpass", "discordtoken"],
            checkbox_values=["gmail", "discord"],
            select_values=["fastembed"],
            confirm_values=[False, False],  # auto-sync, first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup"])

        assert result.exit_code == 0
        env_content = (isolated_home / "config.env").read_text()
        assert "GMAIL_EMAIL=user@gmail.com" in env_content
        assert read_secrets(str(tmp_path / "test.db")) == {
            "GMAIL_APP_PASSWORD": "gmailpass", "DISCORD_BOT_TOKEN": "discordtoken"}
        assert "DISCORD_CHANNEL_ID=chan123" in env_content


class TestSetupUnknownConnector:
    """Test `memoreei setup nonexistent` — should exit with error."""

    def test_unknown_connector_exits_error(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        # DB path + embedding provider + auto-sync before connector check
        mock_q = _make_mock_questionary(
            text_values=[str(tmp_path / "test.db")],
            select_values=["fastembed"],
            confirm_values=[False, False],  # auto-sync, first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "nonexistent"])

        assert result.exit_code == 1
        assert "Unknown connector: nonexistent" in result.output


class TestSetupFirstTimeDbPath:
    """Test first-time setup prompts for DB path."""

    def test_first_time_prompts_db_path(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        custom_db = str(tmp_path / "custom" / "memoreei.db")
        mock_q = _make_mock_questionary(
            text_values=[custom_db, "user@gmail.com"],
            password_values=["pass"],
            select_values=["fastembed"],
            confirm_values=[False, False],  # auto-sync, first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])

        assert result.exit_code == 0
        env_content = (isolated_home / "config.env").read_text()
        assert f"MEMOREEI_DB_PATH={custom_db}" in env_content
        assert "EMBEDDING_PROVIDER=fastembed" in env_content
        assert "AUTO_SYNC=false" in env_content
        # Parent dir should have been created
        assert (tmp_path / "custom").is_dir()


class TestSetupPreservesExistingEnv:
    """Test that existing .env values are preserved when adding new connectors."""

    def test_existing_env_preserved(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        # Pre-populate .env
        env_file = isolated_home / "config.env"
        env_file.write_text(f"MEMOREEI_DB_PATH={tmp_path}/some.db\nEMBEDDING_PROVIDER=fastembed\nEXISTING_VAR=keep_me\n")

        # Since DB path exists, no DB prompt — just gmail vars
        mock_q = _make_mock_questionary(
            text_values=["user@gmail.com"],
            password_values=["pass"],
            confirm_values=[False],  # first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])

        assert result.exit_code == 0
        env_content = (isolated_home / "config.env").read_text()
        assert "EXISTING_VAR=keep_me" in env_content
        assert f"MEMOREEI_DB_PATH={tmp_path}/some.db" in env_content
        assert "GMAIL_EMAIL=user@gmail.com" in env_content
        assert read_secrets(f"{tmp_path}/some.db") == {"GMAIL_APP_PASSWORD": "pass"}


class TestSetupResetFlag:
    """Test `memoreei setup gmail --reset` clears old values."""

    def test_reset_clears_existing_values(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        env_file = isolated_home / "config.env"
        env_file.write_text(
            f"MEMOREEI_DB_PATH={tmp_path}/some.db\nEMBEDDING_PROVIDER=fastembed\nGMAIL_EMAIL=old@test.com\nGMAIL_APP_PASSWORD=oldpass\n"
        )

        mock_q = _make_mock_questionary(
            text_values=["new@test.com"],
            password_values=["newpass"],
            confirm_values=[False],  # first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail", "--reset"])

        assert result.exit_code == 0
        env_content = (isolated_home / "config.env").read_text()
        assert "GMAIL_EMAIL=new@test.com" in env_content
        assert "old@test.com" not in env_content
        assert "oldpass" not in env_content and "newpass" not in env_content
        assert read_secrets(f"{tmp_path}/some.db") == {"GMAIL_APP_PASSWORD": "newpass"}
        assert f"MEMOREEI_DB_PATH={tmp_path}/some.db" in env_content


class TestSetupHomeConfig:
    """setup writes $MEMOREEI_HOME/config.env, privately, and offers the first key."""

    def test_config_env_is_private(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        mock_q = _make_mock_questionary(
            text_values=[str(isolated_home / "memoreei.db"), "user@gmail.com"],
            password_values=["pass"],
            select_values=["fastembed"],
            confirm_values=[False, False],  # auto-sync, first key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])
        assert result.exit_code == 0, result.output
        env_file = isolated_home / "config.env"
        assert sys.platform == "win32" or env_file.stat().st_mode & 0o777 == 0o600
        assert not (tmp_path / ".env").exists()

    def test_default_db_path_is_not_written(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        mock_q = _make_mock_questionary(
            text_values=[str(isolated_home / "memoreei.db"), "user@gmail.com"],
            password_values=["pass"],
            select_values=["fastembed"],
            confirm_values=[False, False],
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            runner.invoke(app, ["setup", "gmail"])
        assert "MEMOREEI_DB_PATH" not in (isolated_home / "config.env").read_text()

    def test_offers_and_creates_first_key(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        mock_q = _make_mock_questionary(
            text_values=[str(isolated_home / "memoreei.db"), "user@gmail.com", "laptop"],
            password_values=["pass"],
            select_values=["fastembed"],
            confirm_values=[False, True],  # auto-sync off, create a key
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])
        assert result.exit_code == 0, result.output
        assert "Created key 'laptop'" in result.output
        assert "mem_" in result.output
        assert "laptop" in runner.invoke(app, ["key", "list"]).output

    def test_no_key_offer_once_a_key_exists(self, tmp_path, monkeypatch, isolated_home):
        monkeypatch.chdir(tmp_path)
        (isolated_home / "config.env").write_text("EMBEDDING_PROVIDER=fastembed\n")
        runner.invoke(app, ["key", "create", "laptop"])
        mock_q = _make_mock_questionary(
            text_values=["user@gmail.com"],
            password_values=["pass"],
        )
        with patch.dict("sys.modules", {"questionary": mock_q}):
            result = runner.invoke(app, ["setup", "gmail"])
        assert result.exit_code == 0, result.output
        mock_q.confirm.assert_not_called()


def test_home_flag_points_everything_elsewhere(tmp_path, monkeypatch, isolated_home):
    other = tmp_path / "other-home"
    result = runner.invoke(app, ["--home", str(other), "key", "create", "laptop"])
    assert result.exit_code == 0, result.output
    assert (other / "memoreei.db").exists()
    assert not (isolated_home / "memoreei.db").exists()
    from memoreei.config import set_home

    set_home(None)


# ── status and search against a database with something in it ──────────────


def test_status_and_search_with_data(monkeypatch, mock_embedder):
    import asyncio

    from typer.testing import CliRunner

    from memoreei.cli import app
    from memoreei.config import get_config
    from memoreei.storage.database import Database
    from memoreei.storage.models import MemoryItem

    monkeypatch.setattr("memoreei.search.embeddings.get_provider", lambda: mock_embedder)

    async def _seed() -> None:
        async with Database(db_path=get_config().db_path) as db:
            await db.insert_memory(MemoryItem(
                id="m1", source="whatsapp:heist", source_id="1", content="the donut heist",
                summary=None, participants=["Link"], ts=1_700_000_000, ingested_at=1_700_000_000,
                metadata={}, embedding=[0.0] * 10,
            ))
            await db.insert_memory(MemoryItem(
                id="m2", source="whatsapp:heist", source_id="2", content="the donut alibi",
                summary=None, participants=["Link"], ts=1_700_000_100, ingested_at=1_700_000_100,
                metadata={"gone": {"how": "deleted", "at": 1_762_700_000}}, embedding=[0.0] * 10,
            ))

    asyncio.run(_seed())
    runner = CliRunner()
    status = runner.invoke(app, ["status"])
    assert status.exit_code == 0, status.output
    assert "whatsapp:heist" in status.output and "Total messages: 2" in status.output
    miss = runner.invoke(app, ["search", "zzzqqq"])
    assert miss.exit_code == 0, miss.output
    # A message its app deleted says so, as the MCP results do; one it still has doesn't.
    hit = runner.invoke(app, ["search", "donut"])
    assert hit.exit_code == 0, hit.output
    alibi, heist = (next(b for b in hit.output.split("\n[") if word in b) for word in ("alibi", "heist"))
    assert "[deleted in WhatsApp on 2025-11-" in alibi
    assert "deleted in" not in heist
