#!/usr/bin/env python3
"""
bridge_server.py — Phone-to-Claude-Code bridge.

Runs a small HTTP server on your desktop that wraps the Claude Code CLI.
Your phone (via an iOS Shortcut triggered by Siri, or an Android Tasker
task) sends it text it already transcribed from your voice, and gets back
Claude's response as text, which your phone can then speak aloud.

This is what makes the setup work while you're away from your desk:
the desktop keeps running Claude Code, your phone is just a hands-free
microphone + speaker for it.

SECURITY: This server accepts a shared secret token so random devices on
your network can't use it. Do NOT expose this directly to the public
internet — use Tailscale (recommended, see README.md) or a VPN so only
your own devices can reach it.

Requirements:
    pip install -r requirements.txt

Usage:
    export VOICE_AGENT_TOKEN="pick-a-long-random-string"
    python bridge_server.py --port 8765
"""

import argparse
import hmac
import os
import subprocess
from functools import wraps

from flask import Flask, request, jsonify

app = Flask(__name__)

TOKEN = os.environ.get("VOICE_AGENT_TOKEN")
if not TOKEN:
    raise SystemExit(
        "Set VOICE_AGENT_TOKEN before starting the server, e.g.\n"
        '  export VOICE_AGENT_TOKEN="pick-a-long-random-string"'
    )

# Conversation continuity per simple in-memory flag (single user assumed)
_state = {"turns": 0}


def require_token(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        supplied = request.headers.get("X-Auth-Token", "")
        if not hmac.compare_digest(supplied, TOKEN):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapper


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/ask", methods=["POST"])
@require_token
def ask():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("text") or "").strip()
    continue_session = bool(data.get("continue_session", False))

    if not prompt:
        return jsonify({"error": "no text provided"}), 400

    cmd = ["claude", "-p"]
    if continue_session and _state["turns"] > 0:
        cmd.append("--continue")
    cmd.append(prompt)

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        return jsonify({"error": "claude CLI not found on PATH"}), 500
    except subprocess.TimeoutExpired:
        return jsonify({"error": "request timed out"}), 504

    _state["turns"] += 1

    if result.returncode != 0 and not result.stdout.strip():
        return jsonify({"error": result.stderr.strip()[:500]}), 500

    response_text = result.stdout.strip() or "Done, but Claude didn't print a response."
    return jsonify({"response": response_text})


@app.route("/reset", methods=["POST"])
@require_token
def reset():
    _state["turns"] = 0
    return jsonify({"status": "conversation reset"})


def main():
    parser = argparse.ArgumentParser(description="Phone-to-Claude-Code bridge server")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="0.0.0.0",
                         help="Bind address. Keep this on a private/VPN network only.")
    args = parser.parse_args()
    print(f"Bridge server listening on {args.host}:{args.port}")
    print("Make sure this is only reachable over Tailscale/VPN, not the public internet.")
    app.run(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
