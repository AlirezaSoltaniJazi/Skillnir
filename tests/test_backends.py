"""Tests for skillnir.backends -- config, command builder, stream parsers."""

import json
import os
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


from skillnir.backends import (
    AIBackend,
    BACKENDS,
    AppConfig,
    _apply_mode,
    _parse_stream_json_line,
    _parse_text_line,
    build_subprocess_command,
    detect_available_backends,
    get_backend_version,
    get_prompt_version_labels,
    get_prompt_versions,
    load_config,
    parse_stream_line,
    resolve_model_id,
    save_config,
    sdk_result_error,
)

# ── AppConfig ────────────────────────────────────────────────


class TestAppConfig:
    def test_defaults(self):
        cfg = AppConfig()
        assert cfg.backend == AIBackend.CLAUDE
        assert cfg.model == "opus"
        assert cfg.prompt_version in get_prompt_versions()
        assert cfg.effort == "high"
        assert cfg.thinking_mode == "adaptive"

    def test_to_dict(self):
        cfg = AppConfig(backend=AIBackend.GEMINI, model="pro", prompt_version="v1")
        d = cfg.to_dict()
        assert d == {
            "backend": "gemini",
            "model": "pro",
            "prompt_version": "v1",
            "compress_prompts": False,
            "effort": "high",
            "thinking_mode": "adaptive",
            "gchat_webhook_cipher": "",
            "slack_webhook_cipher": "",
            "discord_webhook_cipher": "",
            "teams_webhook_cipher": "",
            "telegram_bot_token_cipher": "",
            "telegram_chat_id_cipher": "",
            "cliq_webhook_cipher": "",
            "notifications_enabled": False,
            "active_provider": "",
        }

    def test_webhook_url_round_trip_via_accessors(self):
        cfg = AppConfig()
        assert cfg.get_webhook_url() == ""
        cfg.set_webhook_url("https://chat.googleapis.com/v1/spaces/X/messages?key=Y")
        # Stored field is a cipher blob, not plaintext.
        assert cfg.gchat_webhook_cipher
        assert "chat.googleapis.com" not in cfg.gchat_webhook_cipher
        assert (
            cfg.get_webhook_url()
            == "https://chat.googleapis.com/v1/spaces/X/messages?key=Y"
        )

    def test_legacy_plaintext_field_migrates_to_cipher(self):
        legacy = {
            "backend": "claude",
            "gchat_webhook_url": "https://legacy.test/OLD",
            "notifications_enabled": True,
        }
        migrated = AppConfig.from_dict(legacy)
        assert migrated.gchat_webhook_cipher  # populated
        assert migrated.get_webhook_url() == "https://legacy.test/OLD"
        # to_dict() must NOT emit the legacy plaintext field.
        assert "gchat_webhook_url" not in migrated.to_dict()
        assert "gchat_webhook_cipher" in migrated.to_dict()

    def test_from_dict_round_trip(self):
        original = AppConfig(
            backend=AIBackend.COPILOT, model="claude-sonnet-5", prompt_version="v1"
        )
        restored = AppConfig.from_dict(original.to_dict())
        assert restored.backend == original.backend
        assert restored.model == original.model
        assert restored.prompt_version == original.prompt_version

    def test_from_dict_invalid_model_falls_back(self):
        cfg = AppConfig.from_dict(
            {"backend": "cursor", "model": "gpt-5.3"}  # stale, no longer in registry
        )
        assert cfg.backend == AIBackend.CURSOR
        assert cfg.model == BACKENDS[AIBackend.CURSOR].default_model

    def test_from_dict_invalid_backend_falls_back(self):
        cfg = AppConfig.from_dict({"backend": "nonexistent"})
        assert cfg.backend == AIBackend.CLAUDE

    def test_from_dict_invalid_prompt_version_falls_back(self):
        cfg = AppConfig.from_dict({"prompt_version": "v99"})
        assert cfg.prompt_version in get_prompt_versions()

    def test_from_dict_missing_keys_uses_defaults(self):
        cfg = AppConfig.from_dict({})
        assert cfg.backend == AIBackend.CLAUDE
        assert cfg.prompt_version in get_prompt_versions()


class TestMultiProviderCredentials:
    """Multi-provider AppConfig API: get/set/clear/has_provider_credentials."""

    def test_set_and_get_gchat(self):
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "gchat", {"url": "https://chat.googleapis.com/v1/spaces/X"}
        )
        creds = cfg.get_provider_credentials("gchat")
        assert creds == {"url": "https://chat.googleapis.com/v1/spaces/X"}
        # Stored encrypted — plaintext NOT in the cipher field
        assert "chat.googleapis.com" not in cfg.gchat_webhook_cipher

    def test_set_and_get_slack(self):
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "slack", {"url": "https://hooks.slack.com/services/T/B/X"}
        )
        assert cfg.get_provider_credentials("slack") == {
            "url": "https://hooks.slack.com/services/T/B/X"
        }

    def test_set_and_get_telegram_two_fields(self):
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "telegram",
            {
                "bot_token": "123456789:AAHtYjKlmNopQrStUvWxYzAbCdEfGhIjKl",
                "chat_id": "-100999",
            },
        )
        creds = cfg.get_provider_credentials("telegram")
        assert creds["bot_token"] == "123456789:AAHtYjKlmNopQrStUvWxYzAbCdEfGhIjKl"
        assert creds["chat_id"] == "-100999"
        # Both cipher fields populated
        assert cfg.telegram_bot_token_cipher
        assert cfg.telegram_chat_id_cipher

    def test_round_trip_all_providers_via_dict(self):
        cfg = AppConfig()
        test_creds = {
            "gchat": {"url": "https://chat.googleapis.com/v1/a"},
            "slack": {"url": "https://hooks.slack.com/services/a"},
            "discord": {"url": "https://discord.com/api/webhooks/1/a"},
            "teams": {"url": "https://prod-1.westus.logic.azure.com/x"},
            "telegram": {
                "bot_token": "123456789:AAHtYjKlmNopQrStUvWxYzAbCdEfGhIjKl",
                "chat_id": "@mychannel",
            },
            "cliq": {"url": "https://cliq.zoho.com/api/v2/x?zapikey=abc"},
        }
        for provider_id, creds in test_creds.items():
            cfg.set_provider_credentials(provider_id, creds)

        # Round-trip through to_dict/from_dict
        restored = AppConfig.from_dict(cfg.to_dict())
        for provider_id, expected in test_creds.items():
            assert restored.get_provider_credentials(provider_id) == expected

    def test_clear_provider_credentials(self):
        cfg = AppConfig()
        cfg.set_provider_credentials("slack", {"url": "https://hooks.slack.com/a"})
        assert cfg.has_provider_credentials("slack") is True
        cfg.clear_provider_credentials("slack")
        assert cfg.has_provider_credentials("slack") is False
        assert cfg.slack_webhook_cipher == ""

    def test_has_provider_credentials_telegram_requires_both(self):
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "telegram",
            {
                "bot_token": "123456789:AAHtYjKlmNopQrStUvWxYzAbCdEfGhIjKl",
                "chat_id": "",
            },
        )
        # Only one of two fields populated → not complete
        assert cfg.has_provider_credentials("telegram") is False

    def test_unknown_provider_returns_empty(self):
        cfg = AppConfig()
        assert cfg.get_provider_credentials("myspace") == {}
        cfg.set_provider_credentials("myspace", {"url": "x"})  # no-op
        assert cfg.has_provider_credentials("myspace") is False

    def test_legacy_webhook_url_accessors_still_work(self):
        cfg = AppConfig()
        cfg.set_webhook_url("https://chat.googleapis.com/v1/spaces/X")
        assert cfg.get_webhook_url() == "https://chat.googleapis.com/v1/spaces/X"
        assert (
            cfg.get_provider_credentials("gchat")["url"]
            == "https://chat.googleapis.com/v1/spaces/X"
        )


class TestActiveProviderMigration:
    def test_empty_config_has_empty_active_provider(self):
        cfg = AppConfig.from_dict({})
        assert cfg.active_provider == ""

    def test_legacy_gchat_only_config_auto_promotes(self):
        """Users upgrading from the single-provider era should get
        active_provider auto-set to 'gchat' if they had gchat configured."""
        # Build a config with only gchat cipher set (simulates upgrade)
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "gchat", {"url": "https://chat.googleapis.com/v1/a"}
        )
        d = cfg.to_dict()
        d["active_provider"] = ""  # legacy config had no such field
        restored = AppConfig.from_dict(d)
        assert restored.active_provider == "gchat"

    def test_invalid_active_provider_normalized_to_empty(self):
        cfg = AppConfig.from_dict({"active_provider": "myspace"})
        assert cfg.active_provider == ""

    def test_valid_active_provider_preserved(self):
        cfg = AppConfig.from_dict({"active_provider": "slack"})
        assert cfg.active_provider == "slack"

    def test_first_non_empty_provider_wins_when_no_gchat(self):
        """If only discord is configured but active_provider is empty,
        auto-promote discord."""
        cfg = AppConfig()
        cfg.set_provider_credentials(
            "discord", {"url": "https://discord.com/api/webhooks/1/a"}
        )
        d = cfg.to_dict()
        d["active_provider"] = ""
        restored = AppConfig.from_dict(d)
        assert restored.active_provider == "discord"


class TestConfigPersistence:
    def test_save_and_load_round_trip(self, tmp_path: Path):
        config_file = tmp_path / "config.json"
        config_dir = tmp_path

        with (
            patch("skillnir.backends.CONFIG_FILE", config_file),
            patch("skillnir.backends.CONFIG_DIR", config_dir),
        ):
            original = AppConfig(
                backend=AIBackend.GEMINI, model="flash", prompt_version="v1"
            )
            save_config(original)
            loaded = load_config()

            assert loaded.backend == AIBackend.GEMINI
            assert loaded.model == "flash"
            assert loaded.prompt_version == "v1"

    def test_load_config_returns_defaults_when_missing(self, tmp_path: Path):
        config_file = tmp_path / "nonexistent" / "config.json"
        with patch("skillnir.backends.CONFIG_FILE", config_file):
            cfg = load_config()
            assert cfg.backend == AIBackend.CLAUDE

    def test_load_config_handles_corrupt_json(self, tmp_path: Path):
        config_file = tmp_path / "config.json"
        config_file.write_text("not json!", encoding="utf-8")
        with patch("skillnir.backends.CONFIG_FILE", config_file):
            cfg = load_config()
            assert cfg.backend == AIBackend.CLAUDE

    @pytest.mark.skipif(
        sys.platform.startswith("win"),
        reason="POSIX file mode not enforced on Windows",
    )
    def test_save_config_sets_owner_only_permissions(self, tmp_path: Path):
        config_file = tmp_path / "config.json"
        with (
            patch("skillnir.backends.CONFIG_FILE", config_file),
            patch("skillnir.backends.CONFIG_DIR", tmp_path),
        ):
            save_config(AppConfig())
        mode = os.stat(config_file).st_mode & 0o777
        assert mode == 0o600, f"expected 0o600, got {oct(mode)}"


# ── Prompt version constants ─────────────────────────────────


class TestPromptVersionDiscovery:
    def test_discovers_existing_versions(self):
        versions = get_prompt_versions()
        assert isinstance(versions, tuple)
        assert len(versions) >= 1
        assert "v1" in versions

    def test_labels_match_versions(self):
        versions = get_prompt_versions()
        labels = get_prompt_version_labels()
        assert set(labels.keys()) == set(versions)


# ── resolve_model_id ─────────────────────────────────────────


class TestResolveModelId:
    def test_alias_resolves_to_id(self):
        result = resolve_model_id(AIBackend.CLAUDE, "sonnet")
        assert result == "claude-sonnet-5-5"

    def test_prior_sonnet_and_haiku_aliases_still_resolve(self):
        # Sonnet 5 / Haiku 4.5 keep versioned aliases after 5.5 took the bare ones.
        assert resolve_model_id(AIBackend.CLAUDE, "sonnet-5") == "claude-sonnet-5"
        assert resolve_model_id(AIBackend.CLAUDE, "haiku") == "claude-haiku-5-5"
        assert resolve_model_id(AIBackend.CLAUDE, "haiku-4.5") == "claude-haiku-4-5"

    def test_versioned_sonnet_alias_resolves_to_id(self):
        result = resolve_model_id(AIBackend.CLAUDE, "sonnet-4.6")
        assert result == "claude-sonnet-4-6"

    def test_fable_alias_resolves_to_id(self):
        # The unversioned "fable" alias tracks the newest Fable, like opus/sonnet.
        result = resolve_model_id(AIBackend.CLAUDE, "fable")
        assert result == "claude-fable-5-2"

    def test_prior_fable_aliases_still_resolve(self):
        # Fable 5.1 and 5 stay selectable under their own aliases after 5.2 took
        # "fable".
        assert resolve_model_id(AIBackend.CLAUDE, "fable-5.1") == "claude-fable-5-1"
        assert resolve_model_id(AIBackend.CLAUDE, "fable-5") == "claude-fable-5"

    def test_default_opus_alias_resolves_to_latest(self):
        # The "opus" alias is Claude's default_model; it must point at the flagship.
        result = resolve_model_id(AIBackend.CLAUDE, "opus")
        assert result == "claude-opus-5-5"

    def test_prior_opus_alias_still_resolves(self):
        # Opus 5 stays selectable under its own alias after Opus 5.5 took "opus".
        result = resolve_model_id(AIBackend.CLAUDE, "opus-5")
        assert result == "claude-opus-5"

    def test_older_opus_alias_still_resolves(self):
        result = resolve_model_id(AIBackend.CLAUDE, "opus-4.8")
        assert result == "claude-opus-4-8"

    def test_full_opus_48_id_passes_through(self):
        result = resolve_model_id(AIBackend.CLAUDE, "claude-opus-4-8")
        assert result == "claude-opus-4-8"

    def test_unknown_alias_passed_through(self):
        result = resolve_model_id(AIBackend.CLAUDE, "custom-model-xyz")
        assert result == "custom-model-xyz"


class TestClaudeModelCatalog:
    def test_opus_5_5_present_and_is_the_single_default(self):
        claude_models = BACKENDS[AIBackend.CLAUDE].models
        defaults = [m for m in claude_models if m.is_default]
        assert len(defaults) == 1
        assert defaults[0].id == "claude-opus-5-5"
        assert defaults[0].alias == "opus"

    def test_default_model_alias_resolves(self):
        info = BACKENDS[AIBackend.CLAUDE]
        assert (
            resolve_model_id(AIBackend.CLAUDE, info.default_model) == "claude-opus-5-5"
        )

    def test_retired_models_are_not_offered(self):
        # Retired upstream (Opus 4 / Sonnet 4 on 2026-06-15, Opus 4.1 on 2026-08-05):
        # requests to them fail, so the picker must not offer them.
        # Sonnet 4.5 retires 2026-11-30.
        ids = {m.id for m in BACKENDS[AIBackend.CLAUDE].models}
        assert not ids & {
            "claude-opus-4-0",
            "claude-opus-4-1",
            "claude-sonnet-4-0",
            "claude-sonnet-4-5",
        }

    def test_aliases_are_unique(self):
        aliases = [m.alias for m in BACKENDS[AIBackend.CLAUDE].models]
        assert len(aliases) == len(set(aliases)), "duplicate model alias"


class TestThirdPartyModelCatalog:
    def test_every_backend_has_one_resolvable_default(self):
        for backend, info in BACKENDS.items():
            defaults = [m for m in info.models if m.is_default]
            assert len(defaults) == 1, backend
            assert resolve_model_id(backend, info.default_model) == defaults[0].id

    def test_every_backend_has_unique_aliases(self):
        for backend, info in BACKENDS.items():
            aliases = [m.alias for m in info.models]
            assert len(aliases) == len(set(aliases)), backend

    def test_gemini_family_aliases_track_newest(self):
        assert resolve_model_id(AIBackend.GEMINI, "pro") == "gemini-3.1-pro-preview"
        assert resolve_model_id(AIBackend.GEMINI, "flash") == "gemini-3.8-flash"
        assert resolve_model_id(AIBackend.GEMINI, "argon") == "gemini-4-argon"
        assert resolve_model_id(AIBackend.GEMINI, "carbon") == "gemini-4-carbon"
        assert resolve_model_id(AIBackend.GEMINI, "neon") == "gemini-4-neon"
        assert resolve_model_id(AIBackend.GEMINI, "hydrogen") == "gemini-4-hydrogen"

    def test_gemini_rerouted_models_are_not_offered(self):
        # Google reroutes these deprecated IDs to a different model (2.5 Pro/Flash
        # shut down 2026-12-01), so the picker would name a model that never runs.
        ids = {m.id for m in BACKENDS[AIBackend.GEMINI].models}
        assert not ids & {
            "gemini-2.5-pro",
            "gemini-2.5-flash",
            "gemini-3.7-flash",
            "gemini-3.5-flash",
        }

    def test_copilot_ids_use_dotted_versions(self):
        # Copilot CLI model IDs are "claude-opus-4.8", not "claude-opus-4-8".
        ids = [m.id for m in BACKENDS[AIBackend.COPILOT].models]
        assert "claude-opus-4.8" in ids
        assert "claude-sonnet-5.5" in ids
        assert not [i for i in ids if re.search(r"claude-\w+-\d+-\d", i)]


class TestSdkResultError:
    @staticmethod
    def _result(**overrides):
        from claude_agent_sdk import ResultMessage

        fields = {
            "subtype": "success",
            "duration_ms": 0,
            "duration_api_ms": 0,
            "is_error": False,
            "num_turns": 1,
            "session_id": "test",
        }
        fields.update(overrides)
        return ResultMessage(**fields)

    def test_successful_result_has_no_error(self):
        assert sdk_result_error(self._result(result="ok")) is None

    def test_api_error_text_comes_from_result(self):
        # The CLI reports API failures as is_error=True with subtype "success".
        msg = self._result(is_error=True, result="API Error: 400 upgrade required")
        assert sdk_result_error(msg) == "API Error: 400 upgrade required"

    def test_falls_back_to_errors_then_subtype(self):
        msg = self._result(is_error=True, subtype="error_during_execution")
        assert sdk_result_error(msg) == "error_during_execution"
        msg = self._result(is_error=True, errors=["boom", "bang"])
        assert sdk_result_error(msg) == "boom; bang"


# ── _apply_mode ──────────────────────────────────────────────


class TestApplyMode:
    def test_no_mode_returns_unchanged(self):
        info = BACKENDS[AIBackend.CLAUDE]
        prompt, flags = _apply_mode("hello", None, info)
        assert prompt == "hello"
        assert flags == []

    def test_cursor_ask_mode_returns_flags(self):
        info = BACKENDS[AIBackend.CURSOR]
        prompt, flags = _apply_mode("hello", "ask", info)
        assert prompt == "hello"
        assert "--mode" in flags
        assert "ask" in flags

    def test_claude_ask_mode_prepends_text(self):
        info = BACKENDS[AIBackend.CLAUDE]
        prompt, flags = _apply_mode("my question", "ask", info)
        assert "without making any changes" in prompt
        assert "my question" in prompt
        assert flags == []

    def test_claude_plan_mode_prepends_text(self):
        info = BACKENDS[AIBackend.CLAUDE]
        prompt, flags = _apply_mode("my task", "plan", info)
        assert "implementation plan" in prompt
        assert "my task" in prompt
        assert flags == []

    def test_unknown_mode_returns_unchanged(self):
        info = BACKENDS[AIBackend.CLAUDE]
        prompt, flags = _apply_mode("hello", "nonexistent", info)
        assert prompt == "hello"
        assert flags == []


# ── build_subprocess_command ─────────────────────────────────


class TestBuildSubprocessCommand:
    def test_claude_command(self):
        cmd = build_subprocess_command(AIBackend.CLAUDE, "test prompt", model="sonnet")
        assert cmd[0] == "claude"
        assert "-p" in cmd
        assert "test prompt" in cmd
        assert "--output-format" in cmd
        assert "stream-json" in cmd
        assert "--model" in cmd
        assert "claude-sonnet-5-5" in cmd
        assert "--max-turns" in cmd

    def test_cursor_command(self):
        cmd = build_subprocess_command(AIBackend.CURSOR, "test prompt")
        assert cmd[0] == "agent"
        assert "--trust" in cmd
        assert "--output-format" in cmd

    def test_gemini_command(self):
        cmd = build_subprocess_command(AIBackend.GEMINI, "test prompt")
        assert cmd[0] == "gemini"
        assert "--approval-mode" in cmd
        assert "yolo" in cmd

    def test_copilot_command(self):
        cmd = build_subprocess_command(AIBackend.COPILOT, "test prompt")
        assert cmd[0] == "copilot"
        assert "--allow-all-tools" in cmd
        assert "--output-format" not in cmd

    def test_mode_flags_appended(self):
        cmd = build_subprocess_command(AIBackend.CURSOR, "test", mode="ask")
        assert "--mode" in cmd
        assert "ask" in cmd

    def test_max_turns_customizable(self):
        cmd = build_subprocess_command(AIBackend.CLAUDE, "test", max_turns=5)
        idx = cmd.index("--max-turns")
        assert cmd[idx + 1] == "5"

    def test_prompt_after_double_dash(self):
        """Prompt must come after '--' so content starting with dashes isn't misinterpreted."""
        cmd = build_subprocess_command(
            AIBackend.CLAUDE, "---\nmy prompt", model="sonnet"
        )
        assert cmd[-1] == "---\nmy prompt"
        assert cmd[-2] == "--"

    def test_prompt_position_all_backends(self):
        for backend in AIBackend:
            cmd = build_subprocess_command(backend, "hello world")
            if backend == AIBackend.COPILOT:
                # Copilot uses --prompt <text> inline
                assert "--prompt" in cmd, f"{backend.value}: missing --prompt"
                idx = cmd.index("--prompt")
                assert (
                    cmd[idx + 1] == "hello world"
                ), f"{backend.value}: prompt not after --prompt"
            else:
                assert cmd[-1] == "hello world", f"{backend.value}: prompt not last"
                assert cmd[-2] == "--", f"{backend.value}: missing -- separator"


# ── Stream parsers ───────────────────────────────────────────


class TestParseStreamLine:
    def test_copilot_uses_text_parser(self):
        events = []
        parse_stream_line(
            AIBackend.COPILOT, "hello world\n", lambda p: events.append(p)
        )
        assert len(events) == 1
        assert events[0].kind == "text"
        assert events[0].content == "hello world"

    def test_claude_uses_json_parser(self):
        event = {"type": "result", "result": "done"}
        line = json.dumps(event)
        events = []
        parse_stream_line(AIBackend.CLAUDE, line, lambda p: events.append(p))
        assert len(events) == 1
        assert events[0].content == "done"


class TestParseStreamJsonLine:
    def test_assistant_text_block(self):
        event = {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "hello"}]},
        }
        events = []
        _parse_stream_json_line(json.dumps(event), lambda p: events.append(p))
        assert len(events) == 1
        assert events[0].kind == "text"
        assert events[0].content == "hello"

    def test_assistant_tool_use_block(self):
        event = {
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": "Read"}]},
        }
        events = []
        _parse_stream_json_line(json.dumps(event), lambda p: events.append(p))
        assert len(events) == 1
        assert events[0].kind == "tool_use"
        assert "Read" in events[0].content

    def test_result_event(self):
        event = {"type": "result", "result": "Generation complete"}
        events = []
        _parse_stream_json_line(json.dumps(event), lambda p: events.append(p))
        assert len(events) == 1
        assert events[0].content == "Generation complete"

    def test_empty_line_ignored(self):
        events = []
        _parse_stream_json_line("   \n", lambda p: events.append(p))
        assert events == []

    def test_invalid_json_ignored(self):
        events = []
        _parse_stream_json_line("not json {{{", lambda p: events.append(p))
        assert events == []

    def test_no_callback_does_not_crash(self):
        event = {"type": "result", "result": "ok"}
        _parse_stream_json_line(json.dumps(event), None)


class TestParseTextLine:
    def test_strips_newline(self):
        events = []
        _parse_text_line("hello world\n", lambda p: events.append(p))
        assert events[0].content == "hello world"

    def test_empty_line_ignored(self):
        events = []
        _parse_text_line("\n", lambda p: events.append(p))
        assert events == []


# ── detect_available_backends ────────────────────────────────


class TestDetectAvailableBackends:
    def test_finds_cli_in_path(self):
        def mock_which(cmd):
            return "/usr/bin/claude" if cmd == "claude" else None

        with (
            patch("skillnir.backends.shutil.which", side_effect=mock_which),
            patch.dict("sys.modules", {"claude_agent_sdk": None}),
        ):
            result = detect_available_backends()
            assert AIBackend.CLAUDE in result

    def test_no_cli_returns_empty(self):
        with (
            patch("skillnir.backends.shutil.which", return_value=None),
            patch("builtins.__import__", side_effect=ImportError),
        ):
            result = detect_available_backends()
            assert AIBackend.CLAUDE not in result


# ── get_backend_version ──────────────────────────────────────


class TestGetBackendVersion:
    def test_returns_version_string(self):
        mock_result = MagicMock(returncode=0, stdout="claude v1.2.3\n")
        with patch("skillnir.backends.subprocess.run", return_value=mock_result):
            version = get_backend_version(AIBackend.CLAUDE)
            assert version == "claude v1.2.3"

    def test_returns_none_on_failure(self):
        mock_result = MagicMock(returncode=1, stdout="")
        with patch("skillnir.backends.subprocess.run", return_value=mock_result):
            assert get_backend_version(AIBackend.CLAUDE) is None

    def test_returns_none_when_cli_not_found(self):
        with patch("skillnir.backends.subprocess.run", side_effect=FileNotFoundError):
            assert get_backend_version(AIBackend.CLAUDE) is None


# ── BackendInfo defaults ──────────────────────────────────


class TestBackendInfoDefaults:
    def test_default_slash_commands_is_empty_dict(self):
        from skillnir.backends import BackendInfo, ModelInfo

        info = BackendInfo(
            id=AIBackend.CLAUDE,
            name="Test",
            cli_command="test",
            supports_stream_json=False,
            models=(ModelInfo("m1", "m1", "M1"),),
            default_model="m1",
            usage_command=None,
            usage_url=None,
            version_command=("test", "--version"),
            icon="test",
        )
        assert info.slash_commands == {}
        assert isinstance(info.slash_commands, dict)

    def test_default_mode_flags_is_empty_dict(self):
        from skillnir.backends import BackendInfo, ModelInfo

        info = BackendInfo(
            id=AIBackend.CLAUDE,
            name="Test",
            cli_command="test",
            supports_stream_json=False,
            models=(ModelInfo("m1", "m1", "M1"),),
            default_model="m1",
            usage_command=None,
            usage_url=None,
            version_command=("test", "--version"),
            icon="test",
        )
        assert info.mode_flags == {}
        assert isinstance(info.mode_flags, dict)

    def test_all_backends_have_dict_slash_commands(self):
        for backend, info in BACKENDS.items():
            assert isinstance(
                info.slash_commands, dict
            ), f"{backend}: slash_commands not dict"

    def test_all_backends_have_dict_mode_flags(self):
        for backend, info in BACKENDS.items():
            assert isinstance(info.mode_flags, dict), f"{backend}: mode_flags not dict"


class TestEffortAndThinking:
    """Effort + thinking_mode persistence and SDK kwargs translation."""

    def test_invalid_effort_falls_back_to_default(self):
        cfg = AppConfig.from_dict({"effort": "ludicrous"})
        assert cfg.effort == "high"

    def test_invalid_thinking_mode_falls_back_to_default(self):
        cfg = AppConfig.from_dict({"thinking_mode": "telepathy"})
        assert cfg.thinking_mode == "adaptive"

    def test_valid_effort_and_thinking_round_trip(self):
        original = AppConfig(effort="max", thinking_mode="disabled")
        restored = AppConfig.from_dict(original.to_dict())
        assert restored.effort == "max"
        assert restored.thinking_mode == "disabled"

    def test_sdk_kwargs_default_omits_effort(self):
        # Default effort ("high") is implicit on the CLI/SDK side, so we
        # must NOT pass it explicitly (avoids errors on models without it).
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig())
        assert "effort" not in kwargs
        assert kwargs["thinking"] == {"type": "adaptive"}

    def test_sdk_kwargs_custom_effort_passed_through(self):
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig(effort="max"))
        assert kwargs["effort"] == "max"

    def test_sdk_kwargs_disabled_thinking(self):
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig(thinking_mode="disabled"))
        assert kwargs["thinking"] == {"type": "disabled"}


class TestSdkModelKwargs:
    """The SDK path must honor the configured model, like the CLI path does.

    Regression: every ``*_sdk`` generator built ClaudeAgentOptions without a
    ``model``, so the picker silently had no effect and generation always ran
    on whatever the ``claude`` CLI defaulted to.
    """

    def test_configured_model_is_passed(self):
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig(model="sonnet"))
        assert kwargs["model"] == "claude-sonnet-5-5"

    def test_alias_is_resolved_to_full_id(self):
        # The CLI path resolves aliases via resolve_model_id; the SDK path
        # must agree so both backends target the same model.
        from skillnir.backends import build_claude_sdk_kwargs

        assert build_claude_sdk_kwargs(AppConfig(model="fable"))["model"] == (
            "claude-fable-5-2"
        )

    def test_full_id_passes_through_untouched(self):
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig(), model="claude-opus-4-7")
        assert kwargs["model"] == "claude-opus-4-7"

    def test_explicit_model_overrides_config(self):
        from skillnir.backends import build_claude_sdk_kwargs

        kwargs = build_claude_sdk_kwargs(AppConfig(model="haiku"), model="opus")
        assert kwargs["model"] == "claude-opus-5-5"


class TestAllowedToolsOverride:
    """Tool grants are a build_subprocess_command argument, not an argv rewrite."""

    def test_default_grant_when_unset(self):
        from skillnir.backends import DEFAULT_CLAUDE_TOOLS

        cmd = build_subprocess_command(AIBackend.CLAUDE, "p", compress=False)
        assert cmd[cmd.index("--allowedTools") + 1] == DEFAULT_CLAUDE_TOOLS

    def test_research_grant_includes_web_tools(self):
        from skillnir.backends import RESEARCH_CLAUDE_TOOLS

        cmd = build_subprocess_command(
            AIBackend.CLAUDE,
            "p",
            compress=False,
            allowed_tools=RESEARCH_CLAUDE_TOOLS,
        )
        granted = cmd[cmd.index("--allowedTools") + 1]
        assert "WebSearch" in granted and "WebFetch" in granted

    def test_empty_grant_is_not_treated_as_unset(self):
        # article_cleanup is pure classification and wants zero tools. An
        # `or`-style default would silently hand it the full tool set.
        from skillnir.backends import NO_CLAUDE_TOOLS

        cmd = build_subprocess_command(
            AIBackend.CLAUDE, "p", compress=False, allowed_tools=NO_CLAUDE_TOOLS
        )
        assert cmd[cmd.index("--allowedTools") + 1] == ""


class TestMaybeCompressPrompt:
    def test_passthrough_when_disabled(self):
        from skillnir.backends import maybe_compress_prompt

        text = "The system is basically a very simple tool."
        assert maybe_compress_prompt(text, AppConfig()) == text

    def test_compresses_when_enabled(self):
        from skillnir.backends import maybe_compress_prompt

        text = "The system is basically a very simple tool."
        result = maybe_compress_prompt(text, AppConfig(compress_prompts=True))
        assert len(result) < len(text)
        assert "system" in result


class TestRunStreamingCommand:
    def test_captures_exit_code_and_stderr(self, tmp_path: Path):
        from skillnir.backends import run_streaming_command

        cmd = [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('boom'); sys.exit(3)",
        ]
        run = run_streaming_command(cmd, AIBackend.CLAUDE, tmp_path, None, timeout=30)
        assert run.returncode == 3
        assert "boom" in run.stderr
        assert run.timed_out is False

    def test_zero_exit_success(self, tmp_path: Path):
        from skillnir.backends import run_streaming_command

        cmd = [sys.executable, "-c", "print('not json but harmless')"]
        run = run_streaming_command(cmd, AIBackend.CLAUDE, tmp_path, None, timeout=30)
        assert run.returncode == 0
        assert run.timed_out is False

    def test_wall_clock_timeout_kills_hung_process(self, tmp_path: Path):
        """A CLI that hangs with stdout open must be killed at the deadline.

        The old per-module loops read stdout to EOF before ever calling
        wait(timeout=...), so this exact scenario blocked forever.
        """
        from skillnir.backends import run_streaming_command

        cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
        run = run_streaming_command(cmd, AIBackend.CLAUDE, tmp_path, None, timeout=1)
        assert run.timed_out is True

    def test_missing_executable_raises(self, tmp_path: Path):
        from skillnir.backends import run_streaming_command

        with pytest.raises(FileNotFoundError):
            run_streaming_command(
                ["definitely-not-a-real-cli-xyz"], AIBackend.CLAUDE, tmp_path, None
            )

    def test_max_turns_hit_detected_from_stdout(self, tmp_path: Path):
        """The turn-limit signal rides stdout (subtype error_max_turns), not
        stderr — run_streaming_command must surface it via max_turns_hit."""
        from skillnir.backends import run_streaming_command

        line = json.dumps({"type": "result", "subtype": "error_max_turns"})
        cmd = [sys.executable, "-c", f"print({line!r}); exit(1)"]
        run = run_streaming_command(cmd, AIBackend.CLAUDE, tmp_path, None, timeout=30)
        assert run.returncode == 1
        assert run.max_turns_hit is True

    def test_max_turns_hit_false_on_normal_output(self, tmp_path: Path):
        from skillnir.backends import run_streaming_command

        cmd = [sys.executable, "-c", "print('all good')"]
        run = run_streaming_command(cmd, AIBackend.CLAUDE, tmp_path, None, timeout=30)
        assert run.max_turns_hit is False


class TestLineSignalsMaxTurns:
    def test_matches_subtype(self):
        from skillnir.backends import _line_signals_max_turns

        assert _line_signals_max_turns('{"subtype": "error_max_turns"}')

    def test_matches_human_text(self):
        from skillnir.backends import _line_signals_max_turns

        assert _line_signals_max_turns("Reached maximum number of turns (30)")

    def test_ignores_normal_lines(self):
        from skillnir.backends import _line_signals_max_turns

        assert not _line_signals_max_turns('{"type": "assistant"}')
        assert not _line_signals_max_turns("")
