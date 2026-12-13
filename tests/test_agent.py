"""Tests that run without a microphone, speakers or the real Claude CLI."""
import importlib
import os
import stat
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A stand-in `claude` CLI that echoes its arguments."""
    exe = tmp_path / "claude"
    exe.write_text('#!/bin/sh\necho "claude got: $*"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return exe


@pytest.fixture
def voice_agent(monkeypatch):
    # sounddevice needs PortAudio, which CI machines don't have
    monkeypatch.setitem(sys.modules, "sounddevice", types.ModuleType("sounddevice"))
    return importlib.import_module("voice_agent")


@pytest.mark.parametrize("said", ["Stop.", "goodbye!", " Exit ", "QUIT"])
def test_stop_words_match_whisper_output(voice_agent, said):
    assert voice_agent.is_stop_command(said)


@pytest.mark.parametrize("said", ["stop the server", "Quit smoking tips?", ""])
def test_normal_requests_are_not_stop_words(voice_agent, said):
    assert not voice_agent.is_stop_command(said)


def test_ask_claude_passes_prompt_and_continue(voice_agent, fake_claude):
    agent = voice_agent.VoiceAgent.__new__(voice_agent.VoiceAgent)   # skip model loading
    agent.claude_cmd, agent.continue_session, agent.turn_count = ["claude", "-p"], True, 0
    assert agent.ask_claude("hello") == "claude got: -p hello"
    assert agent.ask_claude("again") == "claude got: -p --continue again"


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setenv("VOICE_AGENT_TOKEN", "secret")
    sys.modules.pop("bridge_server", None)
    mod = importlib.import_module("bridge_server")
    return mod.app.test_client()


def test_bridge_health(bridge):
    assert bridge.get("/health").json == {"status": "ok"}


def test_bridge_rejects_bad_token(bridge):
    assert bridge.post("/ask", json={"text": "hi"}, headers={"X-Auth-Token": "nope"}).status_code == 401


def test_bridge_requires_text(bridge):
    assert bridge.post("/ask", json={}, headers={"X-Auth-Token": "secret"}).status_code == 400


def test_bridge_ask_and_continue(bridge, fake_claude):
    h = {"X-Auth-Token": "secret"}
    assert bridge.post("/ask", json={"text": "hi"}, headers=h).json == {"response": "claude got: -p hi"}
    r = bridge.post("/ask", json={"text": "more", "continue_session": True}, headers=h)
    assert r.json == {"response": "claude got: -p --continue more"}
    assert bridge.post("/reset", headers=h).json == {"status": "conversation reset"}
