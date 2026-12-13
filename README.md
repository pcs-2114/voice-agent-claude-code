# Hands-free voice agent for Claude Code

![tests](https://github.com/pcs-2114/voice-agent-claude-code/actions/workflows/ci.yml/badge.svg)

Talk to Claude Code instead of typing: say a wake word, speak a request, and hear the answer. Speech recognition, wake-word detection and text-to-speech all run **locally** (openWakeWord, faster-whisper, pyttsx3). A small authenticated Flask bridge lets your phone use the same setup over Tailscale.

```
mic ─► openWakeWord ("Hey Jarvis") ─► record until silence ─► faster-whisper ─► claude -p "…" ─► pyttsx3 ─► speaker
phone (Siri Shortcut / Tasker) ─► HTTPS over Tailscale ─► bridge_server.py (token auth) ─► claude -p "…" ─► phone speaks reply
```

Two pieces:

1. **`voice_agent.py`** — runs on your desktop/laptop. Say a wake word, speak
   your request, Claude Code does the work, and the answer is read back to
   you. Fully local: no API keys, no cloud costs.
2. **`bridge_server.py`** — also runs on your desktop, but lets your *phone*
   reach the same Claude Code install over your private network, so you can
   talk to it while away from your desk.

Both drive your existing `claude` (Claude Code) CLI, so it can read/edit
files, run commands, and do everything Claude Code normally does — you're
just controlling it by voice instead of a keyboard.

## Contents

- [How it works](#how-it-works)
- [Prerequisites](#prerequisites)
- [1. Install dependencies](#1-install-dependencies)
- [2. Desktop wake-word agent](#2-desktop-wake-word-agent)
- [3. Phone access (bridge server)](#3-phone-access-bridge-server)
- [Bridge API reference](#bridge-api-reference)
- [Tuning](#tuning)
- [Security](#security)
- [Project structure](#project-structure)
- [Troubleshooting](#troubleshooting)
- [Cost and privacy](#cost-and-privacy)
- [Known limitations](#known-limitations)
- [Tests](#tests)

## How it works

```mermaid
sequenceDiagram
    participant U as You
    participant W as openWakeWord
    participant R as Recorder (VAD)
    participant S as faster-whisper
    participant C as claude -p
    participant T as pyttsx3
    U->>W: "Hey Jarvis"
    W-->>T: wake score > 0.5 → "Yes?"
    U->>R: speak request
    R->>R: stop after 1.2 s of silence (max 30 s)
    R->>S: 16 kHz mono WAV
    S->>C: transcript (or "stop" → exit)
    C-->>T: Claude Code's answer
    T-->>U: spoken reply
```

1. **Wake word:** the microphone is read in 80 ms frames (1,280 samples at 16 kHz) and scored by an openWakeWord ONNX model. A score above 0.5 triggers.
2. **Recording:** a simple energy-based voice activity detector records until the RMS level stays below a threshold for 1.2 seconds, with a 30-second cap.
3. **Transcription:** faster-whisper (CPU, int8) turns the audio into English text.
4. **Claude Code:** the text is passed to `claude -p "<text>"`, with `--continue` after the first turn if `--continue-session` is on. Claude Code can read and edit files and run commands, exactly as in the terminal.
5. **Reply:** stdout is spoken with the operating system's text-to-speech voice.

The phone path skips steps 1–3: the phone does its own dictation and sends text to `bridge_server.py`, which runs step 4 and returns JSON.

## Prerequisites

- Claude Code CLI installed and working (`claude` on your PATH). Test with
  `claude -p "say hello"` in a terminal first.
- Python 3.10 or 3.11 on Linux (openWakeWord depends on `tflite-runtime`, which has no wheels for 3.12+ on Linux). Python 3.10+ on macOS and Windows.
- A working microphone and speakers.
- macOS/Linux/Windows all work, but `pyttsx3` (text-to-speech) quality
  varies by OS — macOS's built-in voices sound best out of the box.

## 1. Install dependencies

```bash
cd voice_agent
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

On Linux you may also need PortAudio for `sounddevice`:
`sudo apt install portaudio19-dev`

## 2. Desktop wake-word agent

```bash
python voice_agent.py
```

Then just talk: say **"Hey Jarvis"**, wait for it to say "Yes?", then speak
your request — e.g. "summarize the changes in my last commit" or "create a
new file called notes dot txt with today's date." Claude Code runs it and
the response is spoken back.

Options:

- `--wake-word` — pick a different pretrained wake word: `hey_jarvis`
  (default), `alexa`, `hey_mycroft`, `hey_rhasspy`. There's no
  ready-made "Hey Claude" model without custom training, so pick whichever
  of these feels natural to say.
- `--whisper-model` — `tiny`/`base`/`small`/`medium`. `base` is a good
  default. Go up to `small`/`medium` if it's mis-hearing you and your
  machine can handle the extra CPU load.
- `--continue-session` — keeps conversational context between requests
  (so "now undo that" works), using `claude --continue`.

Say "stop", "goodbye", "exit", or "quit" any time to end the session, or
just Ctrl+C.

**Run it automatically at login** (so it's always available without you
opening a terminal):
- macOS: create a LaunchAgent plist that runs
  `venv/bin/python /path/to/voice_agent.py` at login.
- Windows: add a shortcut to it in the Startup folder.
- Linux: add a systemd `--user` service.


## 3. Phone access (bridge server)

This is what lets you talk to Claude Code from your phone, hands-free,
without sitting at your computer.

### 3a. Start the bridge on your desktop

```bash
export VOICE_AGENT_TOKEN="pick-a-long-random-string-here"
python bridge_server.py --port 8765
```

This exposes:
- `POST /ask` — body `{"text": "...", "continue_session": true}`, header
  `X-Auth-Token: <your token>` → returns `{"response": "..."}`
- `POST /reset` — clears conversation context
- `GET /health` — check it's alive

### 3b. Make it reachable from your phone — use Tailscale

Don't port-forward this to the public internet. Instead install
[Tailscale](https://tailscale.com) (free for personal use) on both your
desktop and your phone. It creates a private network between just your own
devices, so only your phone can reach the bridge, over an encrypted tunnel,
from anywhere.

Once both devices are on your Tailscale network, your desktop gets a stable
address like `desktop-name.your-tailnet.ts.net` — use that as the host in
the requests below instead of a local IP.

### 3c. iPhone: "Hey Siri, ask Claude" via Shortcuts

In the Shortcuts app, create a new shortcut:

1. **Dictate Text** — captures your spoken request.
2. **Get Contents of URL**:
   - URL: `http://desktop-name.your-tailnet.ts.net:8765/ask`
   - Method: `POST`
   - Headers: `X-Auth-Token: <your token>`, `Content-Type: application/json`
   - Request Body (JSON): `{"text": [Dictated Text], "continue_session": true}`
3. **Get Dictionary Value** — key `response`, from the previous step's output.
4. **Speak Text** — speaks the response aloud.

Name the shortcut "Ask Claude" and add it to Siri with the phrase
"Ask Claude." Now "Hey Siri, ask Claude" → speak your request → it's sent
to your desktop's Claude Code → the answer is read back to you, entirely
hands-free, from anywhere your phone has a connection.

### 3d. Android equivalent

Android doesn't have an exact Shortcuts equivalent, but **Tasker** (paid,
~$3.50) + the **AutoVoice** or **HTTP Request** plugins does the same
thing: voice input → HTTP POST to the bridge → text-to-speech the
response.

## Bridge API reference

All endpoints except `/health` need the header `X-Auth-Token: $VOICE_AGENT_TOKEN`.

| Method & path | Body | Success | Errors |
|---|---|---|---|
| `GET /health` | – | `200 {"status": "ok"}` | – |
| `POST /ask` | `{"text": "...", "continue_session": false}` | `200 {"response": "..."}` | `400` no text · `401` bad token · `500` CLI missing or failed · `504` timed out (300 s) |
| `POST /reset` | – | `200 {"status": "conversation reset"}` | `401` bad token |

```bash
curl -s -X POST http://localhost:8765/ask \
  -H "X-Auth-Token: $VOICE_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"text": "what files changed in my last commit?"}'
```

## Tuning

Constants at the top of `voice_agent.py`:

| Constant | Default | Effect |
|---|---|---|
| `SILENCE_THRESHOLD` | `300` | RMS level counted as silence. Raise it in a noisy room, lower it if you get cut off |
| `SILENCE_DURATION` | `1.2` s | Pause length that ends your request |
| `MAX_UTTERANCE_SECONDS` | `30` | Hard cap on one recording |
| `STOP_WORDS` | stop, goodbye, exit, quit | Phrases that end the session (punctuation and case are ignored) |

Command-line flags: `--wake-word {hey_jarvis,alexa,hey_mycroft,hey_rhasspy}`, `--whisper-model {tiny,base,small,medium}`, `--continue-session`.

## Security

- **Claude Code runs with your permissions.** Anything you can say, it can try to do on your machine. Use Claude Code's own permission settings to limit what it can run without asking.
- **The bridge is protected by a shared token only.** Use a long random value (e.g. `openssl rand -hex 32`). The token is compared in constant time.
- **Never expose the bridge to the public internet.** It binds to `0.0.0.0` so Tailscale can reach it. Keep it behind Tailscale or a VPN, or pass `--host 127.0.0.1` to keep it local-only.
- Conversation state is a single in-memory counter, so the bridge assumes one user.

## Project structure

```
voice-agent-claude-code/
├── voice_agent.py           # desktop loop: wake word → record → transcribe → claude → speak
├── bridge_server.py         # Flask HTTP bridge for phones (token auth)
├── tests/test_agent.py      # tests with a stub `claude` CLI and no audio hardware
├── requirements.txt
└── .github/workflows/ci.yml
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `PortAudio library not found` | Linux: `sudo apt install portaudio19-dev`, then reinstall `sounddevice`. macOS: `brew install portaudio` |
| No reaction to the wake word | Check the microphone permission for your terminal (macOS: System Settings → Privacy & Security → Microphone). Speak closer, or try another `--wake-word` |
| Recording cuts you off / never stops | Adjust `SILENCE_THRESHOLD` (see [Tuning](#tuning)) |
| Wrong words transcribed | Use `--whisper-model small` or `medium` |
| "I couldn't find the claude command" | Install Claude Code and check `claude -p "say hello"` works in the same terminal |
| `No matching distribution found for tflite-runtime` | You're on Linux with Python 3.12+. Use Python 3.10 or 3.11 |
| Bridge returns `401` | The `X-Auth-Token` header doesn't match `VOICE_AGENT_TOKEN` |
| Phone can't reach the bridge | Both devices must be on the same Tailscale network. Use the `*.ts.net` name and port `8765` |

## Cost and privacy

Everything here — wake word, transcription, text-to-speech — runs locally
on your machine. There are no per-request costs and no audio leaves your
network except the text sent from phone to desktop over your private
Tailscale tunnel. The only thing "in the cloud" is whatever Claude Code
itself does when it calls the Claude API, same as normal.

## Known limitations

- No pretrained "Hey Claude" wake word exists yet — training a custom one
  with openWakeWord is possible (needs a few hundred sample recordings or
  synthetic TTS-generated ones).
- `claude -p` runs one-shot; for genuinely long-running tasks you may want
  to increase the timeout in both scripts (currently 300s).
- Local Whisper transcription accuracy on `base` is good but not perfect,
  especially with background noise — bump `--whisper-model` up if needed.

## Tests

```bash
pip install pytest && pytest -q
```

The tests run without a microphone, speakers or the real `claude` CLI. A stub CLI and the Flask test client cover stop-word handling, `--continue` session handling, token auth and the bridge endpoints.
