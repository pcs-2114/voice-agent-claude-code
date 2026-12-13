#!/usr/bin/env python3
"""
voice_agent.py — Hands-free desktop voice agent for Claude Code.

Say a wake word ("Hey Jarvis" by default), speak your request, and it gets
sent to your local Claude Code CLI. The response is read back aloud.

Everything runs locally and free: openWakeWord for wake-word detection,
faster-whisper for speech-to-text, pyttsx3 for text-to-speech, and your
existing `claude` CLI install for the actual work. No API keys, no cloud
services, no cost per interaction.

Requirements:
    pip install -r requirements.txt
    (Also requires the Claude Code CLI to be installed and on your PATH:
     https://code.claude.com)

Usage:
    python voice_agent.py
    python voice_agent.py --wake-word hey_mycroft --whisper-model small

Press Ctrl+C to stop.
"""

import argparse
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

try:
    import openwakeword
    from openwakeword.model import Model as WakeWordModel
except ImportError:
    print("Missing dependency: openwakeword. Run: pip install openwakeword")
    sys.exit(1)

try:
    from faster_whisper import WhisperModel
except ImportError:
    print("Missing dependency: faster-whisper. Run: pip install faster-whisper")
    sys.exit(1)

try:
    import pyttsx3
except ImportError:
    print("Missing dependency: pyttsx3. Run: pip install pyttsx3")
    sys.exit(1)


SAMPLE_RATE = 16000
FRAME_SIZE = 1280  # openWakeWord expects 80ms chunks at 16kHz
SILENCE_THRESHOLD = 300  # RMS amplitude below this counts as silence
SILENCE_DURATION = 1.2  # seconds of silence that end an utterance
MAX_UTTERANCE_SECONDS = 30
STOP_WORDS = {"stop", "goodbye", "exit", "quit"}


def is_stop_command(text: str) -> bool:
    """Whisper adds punctuation and capitals ("Stop."), so normalise before matching."""
    return re.sub(r"[^a-z ]", "", text.lower()).strip() in STOP_WORDS


class VoiceAgent:
    def __init__(self, wake_word: str, whisper_model_size: str, claude_cmd: list[str],
                 continue_session: bool):
        print(f"Loading wake-word model ({wake_word})...")
        # ONNX works everywhere; the default tflite runtime crashes with NumPy 2.x
        openwakeword.utils.download_models(model_names=[wake_word])
        self.wake_model = WakeWordModel(wakeword_models=[wake_word], inference_framework="onnx")
        self.wake_word_key = wake_word

        print(f"Loading Whisper model ({whisper_model_size})... this can take a moment.")
        self.whisper = WhisperModel(whisper_model_size, device="cpu", compute_type="int8")

        print("Loading text-to-speech engine...")
        self.tts = pyttsx3.init()

        self.claude_cmd = claude_cmd
        self.continue_session = continue_session
        self.turn_count = 0

    def speak(self, text: str):
        print(f"[Claude speaking]: {text}")
        self.tts.say(text)
        self.tts.runAndWait()

    def listen_for_wake_word(self):
        print(f"\nListening for wake word... (say it now)")
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                             blocksize=FRAME_SIZE) as stream:
            while True:
                audio, _ = stream.read(FRAME_SIZE)
                audio = audio.flatten()
                prediction = self.wake_model.predict(audio)
                score = prediction.get(self.wake_word_key, 0)
                if score > 0.5:
                    self.wake_model.reset()
                    return

    def record_utterance(self) -> np.ndarray:
        """Record audio until the user stops talking (simple silence-based VAD)."""
        print("Listening for your request...")
        chunks = []
        silence_chunks_needed = int(SILENCE_DURATION * SAMPLE_RATE / FRAME_SIZE)
        silent_run = 0
        started_talking = False
        max_chunks = int(MAX_UTTERANCE_SECONDS * SAMPLE_RATE / FRAME_SIZE)

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                             blocksize=FRAME_SIZE) as stream:
            for _ in range(max_chunks):
                audio, _ = stream.read(FRAME_SIZE)
                audio = audio.flatten()
                chunks.append(audio)

                rms = np.sqrt(np.mean(audio.astype(np.float32) ** 2))
                if rms > SILENCE_THRESHOLD:
                    started_talking = True
                    silent_run = 0
                elif started_talking:
                    silent_run += 1
                    if silent_run >= silence_chunks_needed:
                        break

        return np.concatenate(chunks) if chunks else np.array([], dtype=np.int16)

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size == 0:
            return ""
        tmp_path = Path("._voice_agent_utterance.wav")
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(audio.tobytes())

        segments, _ = self.whisper.transcribe(str(tmp_path), language="en")
        text = " ".join(seg.text.strip() for seg in segments).strip()
        tmp_path.unlink(missing_ok=True)
        return text

    def ask_claude(self, prompt: str) -> str:
        cmd = list(self.claude_cmd)
        if self.continue_session and self.turn_count > 0:
            cmd.append("--continue")
        cmd.append(prompt)

        print(f"[Sending to Claude Code]: {prompt}")
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            return ("I couldn't find the claude command. Make sure Claude Code "
                    "is installed and on your PATH.")
        except subprocess.TimeoutExpired:
            return "That request timed out after five minutes."

        self.turn_count += 1
        if result.returncode != 0 and not result.stdout.strip():
            return f"Claude returned an error: {result.stderr.strip()[:300]}"
        return result.stdout.strip() or "Done, but Claude didn't print a response."

    def run(self):
        self.speak("Voice agent ready.")
        while True:
            try:
                self.listen_for_wake_word()
                self.speak("Yes?")
                audio = self.record_utterance()
                text = self.transcribe(audio)
                if not text:
                    self.speak("I didn't catch that.")
                    continue
                print(f"[You said]: {text}")

                if is_stop_command(text):
                    self.speak("Goodbye.")
                    break

                response = self.ask_claude(text)
                self.speak(response)
            except KeyboardInterrupt:
                self.speak("Stopping voice agent.")
                break


def main():
    parser = argparse.ArgumentParser(description="Hands-free voice agent for Claude Code")
    parser.add_argument("--wake-word", default="hey_jarvis",
                         choices=["hey_jarvis", "alexa", "hey_mycroft", "hey_rhasspy"],
                         help="Pretrained wake word to listen for (default: hey_jarvis)")
    parser.add_argument("--whisper-model", default="base",
                         choices=["tiny", "base", "small", "medium"],
                         help="faster-whisper model size. Bigger = more accurate, slower. "
                              "'base' is a good default on a laptop CPU.")
    parser.add_argument("--continue-session", action="store_true",
                         help="Keep conversational context between requests via `claude --continue`")
    args = parser.parse_args()

    agent = VoiceAgent(
        wake_word=args.wake_word,
        whisper_model_size=args.whisper_model,
        claude_cmd=["claude", "-p"],
        continue_session=args.continue_session,
    )
    agent.run()


if __name__ == "__main__":
    main()
