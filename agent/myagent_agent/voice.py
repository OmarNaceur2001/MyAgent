"""Voice: hearing (faster-whisper), MyAgent's voice (Piper) and the "Hey MyAgent" wake word.

Everything runs offline on the CPU, so the GPU stays free for the LLM.

Setup on your PC (once):
    pip install -r requirements-voice.txt
    python -m piper.download_voices en_US-ryan-high --download-dir voices
Whisper models download themselves the first time (~150 MB base.en, ~75 MB tiny.en).

How hearing works:
  • Level        tells speech from room noise (adapts to your room continuously)
  • Ears         records one request, stops when you stop talking, transcribes it
  • WakeListener waits for "Hey MyAgent": it only transcribes SHORT bursts of speech
                 with the tiny model, so silence costs (almost) nothing
  • Voice        ties it together: conversation mode, speaking, pausing the wake
                 word while MyAgent talks so he never wakes himself up
"""

from __future__ import annotations

import asyncio
import collections
import importlib.util
import logging
import os
import re
import threading
import time
from pathlib import Path, PureWindowsPath
from typing import Awaitable, Callable

log = logging.getLogger("myagent.voice")

SAMPLE_RATE = 16_000
BLOCK = 1600  # 100 ms of audio per chunk
MAX_SECONDS = 30  # a request never records forever
END_SILENCE_S = 1.3  # you stopped talking for this long → done (natural pauses are shorter)
WAIT_FOR_SPEECH_S = 8  # pressed the mic but said nothing → give up
FOLLOW_UP_WAIT_S = 6  # in a conversation, how long MyAgent waits for your reply
VOICES_DIR = Path(__file__).resolve().parent.parent / "voices"

WHISPER_MODEL = os.environ.get("MYAGENT_WHISPER_MODEL", os.environ.get("MIMO_WHISPER_MODEL", "base.en"))  # "small.en" = better, slower
WAKE_MODEL = os.environ.get("MYAGENT_WAKE_MODEL", os.environ.get("MIMO_WAKE_MODEL", "tiny.en"))
PIPER_VOICE = os.environ.get("MYAGENT_PIPER_VOICE", os.environ.get("MIMO_PIPER_VOICE", "en_US-ryan-high"))
MIC_THRESHOLD = float(os.environ.get("MYAGENT_MIC_THRESHOLD", os.environ.get("MIMO_MIC_THRESHOLD", "0.012")))  # raise if a noisy room wakes him


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _portaudio_ok() -> bool:
    try:
        import sounddevice  # noqa: F401  (needs the PortAudio system library)

        return True
    except (ImportError, OSError):
        return False


def _rms(block) -> float:
    return float((block ** 2).mean() ** 0.5)


def _available_input_devices(sd) -> list[tuple[int, dict]]:
    """Return real input-capable PortAudio devices; -1 means no default device."""
    try:
        devices = sd.query_devices()
    except Exception as exc:
        raise RuntimeError(f"Could not enumerate microphone devices: {exc}") from exc
    return [
        (index, dict(info))
        for index, info in enumerate(devices)
        if int(info.get("max_input_channels") or 0) > 0
    ]


def _input_device_available() -> bool:
    try:
        import sounddevice as sd
        return bool(_available_input_devices(sd))
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def _input_stream(sd, callback):
    """Open the selected input-capable mic and resample its native rate to 16 kHz."""
    import numpy as np

    inputs = _available_input_devices(sd)
    if not inputs:
        raise RuntimeError("No microphone/input device is available. Connect or enable a microphone and check Windows microphone privacy settings.")

    default_input = None
    try:
        raw_default = sd.default.device[0]
        if raw_default is not None and int(raw_default) >= 0:
            default_input = int(raw_default)
    except (AttributeError, IndexError, TypeError, ValueError):
        pass

    device_info = next(((idx, info) for idx, info in inputs if idx == default_input), inputs[0])
    device, info = device_info
    native_rate = int(round(info.get("default_samplerate") or SAMPLE_RATE))
    try:
        sd.check_input_settings(device=device, channels=1, dtype="float32", samplerate=SAMPLE_RATE)
        capture_rate = SAMPLE_RATE
    except Exception:
        capture_rate = native_rate
    frames = max(1, int(round(capture_rate * 0.1)))

    def adapted(data, _frames, timing, status):
        mono = data[:, 0] if getattr(data, "ndim", 1) > 1 else data
        if capture_rate != SAMPLE_RATE and len(mono):
            count = max(1, int(round(len(mono) * SAMPLE_RATE / capture_rate)))
            old = np.arange(len(mono), dtype=np.float32)
            new = np.linspace(0, max(0, len(mono) - 1), count, dtype=np.float32)
            mono = np.interp(new, old, mono).astype(np.float32)
        callback(mono.reshape(-1, 1), len(mono), timing, status)
    log.info("Opening microphone input device=%s at %s Hz (MyAgent uses %s Hz)", device, capture_rate, SAMPLE_RATE)
    return sd.InputStream(
        device=device,
        samplerate=capture_rate,
        channels=1,
        dtype="float32",
        blocksize=frames,
        callback=adapted,
    )


# ------------------------------------------------------------------ speech vs. silence

class Level:
    """Tells speech from silence by loudness, relative to the room's own noise.

    The noise floor is a low percentile of the last ~3 s, so it follows the room
    (a fan turning on) and is never fooled by you talking right from the start:
    it's capped, so your voice can't become "the floor". Speech must last at
    least two chunks (200 ms), so a click or a knock doesn't count.
    """

    PRIOR_FLOOR = 0.004
    FLOOR_CAP = 0.01

    def __init__(self, now: Callable[[], float] = time.monotonic, threshold: float = MIC_THRESHOLD) -> None:
        self.now = now
        self.threshold = threshold
        self.started = now()
        self.last_loud: float | None = None
        self._history: collections.deque[float] = collections.deque(maxlen=30)
        self._run = 0

    @property
    def floor(self) -> float:
        if len(self._history) < 5:
            return self.PRIOR_FLOOR
        ordered = sorted(self._history)
        return min(ordered[len(ordered) // 5], self.FLOOR_CAP)

    def is_loud(self, rms: float) -> bool:
        return rms > max(self.threshold, self.floor * 2.5)

    def feed(self, rms: float) -> bool:
        """Returns True if this chunk counts as speech."""
        loud = self.is_loud(rms)
        self._history.append(rms)
        self._run = self._run + 1 if loud else 0
        if loud and (self._run >= 2 or self.last_loud is not None):
            self.last_loud = self.now()
            return True
        return False

    @property
    def heard_speech(self) -> bool:
        return self.last_loud is not None

    def silent_for(self) -> float:
        return self.now() - (self.last_loud if self.last_loud is not None else self.started)

    def elapsed(self) -> float:
        return self.now() - self.started


# ------------------------------------------------------------------ speech to text

def whisper_prompt(user_name: str) -> str:
    """Words MyAgent hears often. Whisper spells names and game words right far more often with this."""
    return (f"Hey MyAgent. {user_name}. Tic-tac-toe, rock paper scissors, memory game, Pomodoro, "
            "timer, YouTube, play lofi music, tell me a joke.")


class Transcriber:
    """A lazily loaded faster-whisper model (thread-safe)."""

    def __init__(self, model: str, prompt: str) -> None:
        self.name = model
        self.prompt = prompt
        self._model = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                log.info("loading Whisper %s…", self.name)
                self._model = WhisperModel(self.name, device="cpu", compute_type="int8")
                log.info("Whisper %s ready", self.name)

    def __call__(self, audio) -> str:
        self.load()
        segments, _ = self._model.transcribe(
            audio, beam_size=1, vad_filter=True, initial_prompt=self.prompt, condition_on_previous_text=False
        )
        return " ".join(s.text.strip() for s in segments).strip()


class Ears:
    """Captures one local request or streams 16 kHz PCM through a supplied callback."""

    def __init__(self, user_name: str = "friend") -> None:
        self.transcribe = Transcriber(WHISPER_MODEL, whisper_prompt(user_name))
        self._chunks: list = []
        self._stream = None
        self._on_pcm: Callable[[bytes], None] | None = None
        self._lock = threading.Lock()
        self.level = Level()

    @staticmethod
    def available() -> bool:
        return _has("faster_whisper") and _portaudio_ok() and _input_device_available()

    @staticmethod
    def device_available() -> bool:
        return _portaudio_ok() and _input_device_available()

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self, on_pcm: Callable[[bytes], None] | None = None) -> None:
        import sounddevice as sd
        import numpy as np

        if self._stream:
            return
        self._chunks = []
        self.level = Level()
        self._on_pcm = on_pcm

        def on_audio(data, _frames, _time, _status):
            callback = self._on_pcm
            if callback is None:
                with self._lock:
                    if len(self._chunks) * BLOCK < SAMPLE_RATE * MAX_SECONDS:
                        self._chunks.append(data.copy())
            else:
                pcm = (np.clip(data.reshape(-1), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                callback(pcm)
            self.level.feed(_rms(data))

        stream = _input_stream(sd, on_audio)
        try:
            stream.start()
        except Exception:
            try:
                stream.close()
            except Exception:
                pass
            self._stream = None
            self._on_pcm = None
            raise
        self._stream = stream

    def stop(self):
        """Stop recording and return the audio as a 1-D float32 array (or None)."""
        import numpy as np

        if not self._stream:
            return None
        self._stream.stop()
        self._stream.close()
        self._stream = None
        self._on_pcm = None
        with self._lock:
            chunks, self._chunks = self._chunks, []
        if not chunks or not self.level.heard_speech:
            return None  # nothing but room noise: don't waste time transcribing
        audio = np.concatenate(chunks).reshape(-1)
        return audio if len(audio) > SAMPLE_RATE * 0.3 else None


# ------------------------------------------------------------------ "Hey MyAgent"

# How Whisper tends to spell "MyAgent" (or legacy "MIMO") when it hears it.
_NAME = r"(?:my\s*agent|myagent|my-agent|my\s*agant|mimo|mimoh|mimmo|meemo|mee-?mo|mi-?mo|me-?mo|memo|nimo|nemo|neemo|mino|mimo's)"
_WAKE = re.compile(rf"^\W*(?:(?:hey|hi|hello|okay|ok|yo|oh)\W+)?{_NAME}\b\W*(.*)$", re.IGNORECASE)


def wake_match(text: str) -> str | None:
    """'Hey MyAgent, play lofi' → 'play lofi'; 'Hey MyAgent.' → ''; anything else → None.

    The name must come first, so a sentence that merely contains "memo"
    never wakes him.
    """
    m = _WAKE.match(text.strip())
    if not m:
        return None
    return m.group(1).strip(" .,!?")


class WakeListener:
    """Listens in the background for short bursts of speech and checks them for "Hey MyAgent".

    Cost: the mic stream plus a loudness check every 100 ms. Whisper (tiny)
    only runs on bursts of 0.4–4 s of speech, never on silence.
    """

    PRE_ROLL = 3  # chunks kept from before speech starts (so "hey" isn't cut off)
    END_SILENCE_S = 0.6
    MIN_S, MAX_S = 0.4, 4.0

    def __init__(self, transcribe: Callable, allowed: Callable[[], bool], on_wake: Callable[[str], None]) -> None:
        self.transcribe = transcribe
        self.allowed = allowed
        self.on_wake = on_wake
        self._thread: threading.Thread | None = None
        self._running = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._running.set()
        self._thread = threading.Thread(target=self._loop, name="myagent-wake", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running.clear()

    def _loop(self) -> None:
        import queue

        import numpy as np
        import sounddevice as sd

        blocks: queue.Queue = queue.Queue()
        stream = None
        level = Level()
        pre: collections.deque = collections.deque(maxlen=self.PRE_ROLL)
        burst: list = []
        quiet = 0  # quiet chunks since the last speech, counted in AUDIO time, not wall time:
        #            after a slow transcription, queued audio is processed in a burst,
        #            and a wall clock would say "no time passed".

        def reset():
            nonlocal level, burst, quiet
            level, burst, quiet = Level(), [], 0
            pre.clear()

        while self._running.is_set():
            if not self.allowed():
                if stream is not None:
                    stream.stop()
                    stream.close()
                    stream = None
                    reset()
                time.sleep(0.15)
                continue
            if stream is None:
                try:
                    stream = _input_stream(sd, lambda d, *_: blocks.put(d.copy()))
                    stream.start()
                except Exception as exc:  # mic busy or missing: try again later
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                    log.warning("wake word can't open the mic: %s", exc)
                    stream = None
                    time.sleep(3)
                    continue
            try:
                block = blocks.get(timeout=0.3)
            except queue.Empty:
                continue
            speaking = level.feed(_rms(block))
            if not burst:
                pre.append(block)
                if speaking:
                    burst = list(pre)
                continue
            burst.append(block)
            quiet = 0 if speaking else quiet + 1
            seconds = len(burst) * BLOCK / SAMPLE_RATE
            if quiet * BLOCK / SAMPLE_RATE >= self.END_SILENCE_S or seconds >= self.MAX_S:
                audio = np.concatenate(burst).reshape(-1)
                spoken = seconds - quiet * BLOCK / SAMPLE_RATE
                reset()
                if self.MIN_S <= spoken <= self.MAX_S + 0.2:
                    try:
                        heard = self.transcribe(audio)
                    except Exception as exc:
                        log.warning("wake transcription failed: %s", exc)
                        continue
                    rest = wake_match(heard)
                    if rest is not None:
                        log.info("wake word: %r", heard)
                        if stream is not None:  # free the mic for the request
                            stream.stop()
                            stream.close()
                            stream = None
                        self.on_wake(rest)
        if stream is not None:
            stream.stop()
            stream.close()


# ------------------------------------------------------------------ text to speech

class Mouth:
    """Speaks MyAgent's replies with Piper, as one smooth clip (no gaps between sentences)."""

    def __init__(self) -> None:
        self._voice = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @staticmethod
    def voice_file() -> Path:
        return VOICES_DIR / f"{PIPER_VOICE}.onnx"

    @classmethod
    def available(cls) -> bool:
        return _has("piper") and _portaudio_ok() and cls.voice_file().exists()

    def load(self) -> None:
        with self._lock:
            if self._voice is None:
                from piper import PiperVoice

                self._voice = PiperVoice.load(self.voice_file())

    def speak(self, text: str) -> None:
        """Blocking: synthesise everything, then play once. Call from a worker thread."""
        import numpy as np
        import sounddevice as sd

        self.load()
        self._stop.clear()
        parts, rate = [], 22050
        for chunk in self._voice.synthesize(_speakable(text)):
            if self._stop.is_set():
                return
            parts.append(chunk.audio_float_array)
            rate = chunk.sample_rate
        if not parts or self._stop.is_set():
            return
        lead_in = np.zeros(int(rate * 0.06), dtype=np.float32)  # avoids a clipped first syllable
        sd.play(np.concatenate([lead_in, *parts]).astype(np.float32), rate)
        sd.wait()

    def interrupt(self) -> None:
        import sounddevice as sd

        self._stop.set()
        sd.stop()


def _speakable(text: str) -> str:
    """Drop things that sound bad read aloud (long paths, markdown symbols)."""
    words = []
    for w in text.split():
        if ("\\" in w or "/" in w) and len(w) > 25:
            w = PureWindowsPath(w.strip("“”\"'.,")).name or "that file"  # handles / and \\
        words.append(w.strip("*_`#"))
    return " ".join(words)


class LiveSpeaker:
    """Queues 24 kHz mono PCM on the default output device without using Piper."""

    SAMPLE_RATE = 24_000
    MAX_BUFFERED_BYTES = SAMPLE_RATE * 2 * 8

    def __init__(self) -> None:
        self._stream = None
        self._queue: collections.deque[bytes] = collections.deque()
        self._current: bytes | None = None
        self._offset = 0
        self._playing = False
        self._lock = threading.Lock()
        self._buffered_bytes = 0

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def enqueue(self, pcm: bytes) -> None:
        if not pcm:
            return
        if len(pcm) % 2:
            raise ValueError("Gemini Live output must be even-length 16-bit PCM bytes.")
        import sounddevice as sd

        with self._lock:
            if self._buffered_bytes + len(pcm) > self.MAX_BUFFERED_BYTES:
                raise RuntimeError("Gemini Live speaker playback queue is full.")
            if self._stream is None:
                stream = sd.OutputStream(
                    samplerate=self.SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    callback=self._output_callback,
                )
                self._stream = stream
                try:
                    stream.start()
                except Exception:
                    self._stream = None
                    try:
                        stream.close()
                    except Exception:
                        pass
                    raise
            self._queue.append(pcm)
            self._buffered_bytes += len(pcm)
            self._playing = True

    def clear(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
            self._queue.clear()
            self._current = None
            self._offset = 0
            self._buffered_bytes = 0
            self._playing = False
        if stream is not None:
            try:
                stream.abort()
            finally:
                stream.close()

    def close(self) -> None:
        self.clear()

    def _output_callback(self, outdata, _frames, _time_info, _status) -> None:
        import numpy as np

        with self._lock:
            output = outdata.reshape(-1)
            output.fill(0)
            written = 0
            while written < len(output):
                if self._current is None:
                    if not self._queue:
                        break
                    self._current = self._queue.popleft()
                    self._offset = 0
                remaining = len(self._current) - self._offset
                count = min(len(output) - written, remaining // 2)
                if count <= 0:
                    self._current = None
                    continue
                chunk = np.frombuffer(
                    self._current,
                    dtype="<i2",
                    count=count,
                    offset=self._offset,
                )
                output[written:written + count] = chunk
                written += count
                self._offset += count * 2
                self._buffered_bytes -= count * 2
                if self._offset >= len(self._current):
                    self._current = None
                    self._offset = 0
            self._playing = self._current is not None or bool(self._queue)


# ------------------------------------------------------------------ glue

Emit = Callable[[dict], Awaitable[None]]


class Voice:
    """Glue between the mic/speaker and the agent's event loop."""

    def __init__(self, emit: Emit, on_text: Callable[[str], Awaitable[None]],
                 is_busy: Callable[[], bool] = lambda: False, user_name: str = "friend"):
        self.emit = emit
        self.on_text = on_text
        self.is_busy = is_busy
        # Conversation mode: after you talk to MyAgent and he answers out loud,
        # he listens for your reply without you pressing anything. It ends
        # when you don't say anything for a few seconds, or when you type.
        self.conversation = False
        self.speak_replies = True
        self.wake_enabled = True
        self._watch: asyncio.Task | None = None
        self._speaking: asyncio.Task | None = None
        self._quiet_until = 0.0  # wake word stays off until then (MyAgent just spoke)
        self._loop: asyncio.AbstractEventLoop | None = None
        self.ears = Ears(user_name) if Ears.device_available() else None
        self.mouth = Mouth() if Mouth.available() else None
        self.live_speaker = LiveSpeaker()
        self._live_engine = None
        self._live_audio_state: Callable[[bool], Awaitable[None]] | None = None
        self.live_audio_allowed = False
        self._live_audio_queue: asyncio.Queue[bytes | None] | None = None
        self._live_audio_task: asyncio.Task | None = None
        self._live_streaming = False
        self._live_overflow_task: asyncio.Task | None = None
        self._live_output_suppressed = False
        self.wake: WakeListener | None = None
        if self.ears and Ears.available():
            self._wake_transcribe = Transcriber(WAKE_MODEL, "Hey MyAgent.")
            self.wake = WakeListener(self._wake_transcribe, self._wake_allowed, self._on_wake_thread)

    def features(self) -> dict[str, bool]:
        live_input = bool(
            self.live_audio_allowed
            and self._live_engine
            and getattr(self._live_engine, "available", False)
        )
        return {
            "voice": self.ears is not None and (Ears.available() or live_input),
            "tts": self.mouth is not None or live_input,
            "wake": self.wake is not None,
        }

    # ---------- startup
    def bind_loop(self) -> None:
        self._loop = asyncio.get_running_loop()

    def start_background(self) -> None:
        """Load models in the background (so the first request isn't slow) and start the wake word."""
        self.bind_loop()

        def warm():
            for part in (self.ears.transcribe if self.ears else None,
                         getattr(self, "_wake_transcribe", None),
                         self.mouth):
                if part is None:
                    continue
                try:
                    part.load()
                except Exception as exc:
                    log.warning("could not preload a voice model: %s", exc)

        threading.Thread(target=warm, name="myagent-voice-warmup", daemon=True).start()
        if self.wake and self.wake_enabled:
            self.wake.start()

    def set_wake(self, enabled: bool) -> None:
        self.wake_enabled = enabled
        if self.wake:
            if enabled and self._loop:
                self.wake.start()
            elif not enabled:
                self.wake.stop()

    def _pause_wake(self) -> None:
        if self.wake:
            self.wake.stop()

    async def wait_for_wake_shutdown(self) -> None:
        thread = self.wake._thread if self.wake else None
        if thread and thread.is_alive() and thread is not threading.current_thread():
            await asyncio.to_thread(thread.join, 1.0)

    def set_live_engine(
        self,
        engine,
        on_audio_state: Callable[[bool], Awaitable[None]] | None = None,
    ) -> None:
        self._live_engine = engine
        self._live_audio_state = on_audio_state

    def shutdown(self) -> None:
        if self.wake:
            self.wake.stop()
        self.live_speaker.close()

    # ---------- wake word
    def _wake_allowed(self) -> bool:
        return (self.wake_enabled and self.ears is not None and not self.ears.recording
                and not self.is_speaking and time.monotonic() >= self._quiet_until)

    def _on_wake_thread(self, rest: str) -> None:
        """Called from the wake thread: hop over to the event loop."""
        if self._loop:
            asyncio.run_coroutine_threadsafe(self.on_wake(rest), self._loop)

    async def on_wake(self, rest: str) -> None:
        from . import events

        await self.emit(events.event("agent.wake"))
        self.conversation = True
        if rest:  # "Hey MyAgent, play lofi" → do it right away
            if self._live_engine and getattr(self._live_engine, "available", False):
                self._pause_wake()
                await self._live_engine.send_text(rest)
            else:
                await self.on_text(rest)
        else:  # just "Hey MyAgent" → listen for the request
            problem = await self.start_listening()
            if problem:
                await self.emit(events.message(problem, tone="confused"))

    # ---------- listening
    async def start_listening(self, follow_up: bool = False) -> str | None:
        """Returns an error message, or None if listening started."""
        from . import events

        if not self.ears:
            return "Voice input is not ready. Connect or enable a microphone, allow MyAgent/Python to use it in Windows microphone privacy settings, and complete the optional voice setup if it is not installed."
        if self.ears.recording:
            return None
        self.stop_speaking()
        if self._live_engine is not None:
            if not self.live_audio_allowed:
                return "Microphone audio sharing with Gemini is disabled in Settings → Permissions."
            return await self._start_live_listening(follow_up)
        if isinstance(self.ears, Ears) and not Ears.available():
            return "Local voice input is not ready. Complete the optional voice setup, including faster-whisper."
        try:
            await asyncio.to_thread(self.ears.start)
        except Exception as exc:  # no microphone, device busy…
            return f"I can't open the microphone: {exc}"
        await self.emit(events.status("listening", "follow-up" if follow_up else None))
        self._watch = asyncio.create_task(self._watch_silence(follow_up))
        return None

    async def _start_live_listening(self, follow_up: bool) -> str | None:
        from . import events

        engine = self._live_engine
        if not engine or not getattr(engine, "available", False):
            return "Gemini Live is not connected. Select it again or use the local engine."
        if not self.live_audio_allowed:
            return "Microphone audio sharing with Gemini is disabled in Settings → Permissions."
        if not self.speak_replies:
            return "Gemini Live audio is muted. Enable spoken replies before starting voice input."
        if not self._loop:
            self.bind_loop()
        self._pause_wake()
        await self.wait_for_wake_shutdown()
        self._live_audio_queue = asyncio.Queue(maxsize=32)
        self._live_streaming = True
        if self._live_audio_state:
            await self._live_audio_state(True)
        await self.emit(events.status("listening", "follow-up" if follow_up else None))
        self._live_audio_task = asyncio.create_task(
            self._forward_live_audio(self._live_audio_queue, engine)
        )
        try:
            await asyncio.to_thread(self.ears.start, self._capture_live_audio)
        except Exception as exc:
            self._live_streaming = False
            await self._stop_live_audio_worker()
            if self._live_audio_state:
                await self._live_audio_state(False)
            await self.emit(events.status("idle"))
            self.set_wake(self.wake_enabled)
            return f"I can't open the microphone: {exc}"
        self.conversation = True
        self._watch = asyncio.create_task(self._watch_silence(follow_up))
        return None

    def _capture_live_audio(self, pcm: bytes) -> None:
        loop = self._loop
        if loop and self._live_streaming:
            loop.call_soon_threadsafe(self._queue_live_audio, pcm)

    def _queue_live_audio(self, pcm: bytes) -> None:
        queue = self._live_audio_queue
        if not self._live_streaming or queue is None:
            return
        try:
            queue.put_nowait(pcm)
        except asyncio.QueueFull:
            if self._live_overflow_task is None or self._live_overflow_task.done():
                self._live_overflow_task = asyncio.create_task(self._stop_after_audio_overflow())

    async def _stop_after_audio_overflow(self) -> None:
        from . import events

        await self.emit(events.error(
            "Gemini Live audio could not keep up with microphone capture; streaming has stopped."
        ))
        await self.stop_live_listening()

    async def _forward_live_audio(self, queue: asyncio.Queue[bytes | None], engine) -> None:
        while True:
            pcm = await queue.get()
            try:
                if pcm is None:
                    return
                if (
                    self._live_engine is engine
                    and self.live_audio_allowed
                    and getattr(engine, "available", False)
                ):
                    try:
                        await engine.send_audio(pcm)
                    except Exception:
                        if getattr(engine, "available", False):
                            from . import events

                            log.warning("Gemini Live audio forwarding stopped after a send failure.")
                            await self.emit(events.error(
                                "Gemini Live could not send microphone audio; streaming has stopped."
                            ))
                            asyncio.create_task(self.stop_live_listening())
            finally:
                queue.task_done()

    async def _stop_live_audio_worker(self, *, discard: bool = False) -> None:
        queue, self._live_audio_queue = self._live_audio_queue, None
        task, self._live_audio_task = self._live_audio_task, None
        if queue is None or task is None:
            return
        if task is asyncio.current_task():
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                queue.task_done()
            queue.put_nowait(None)
            return
        if discard:
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                queue.task_done()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return
        await queue.join()
        await queue.put(None)
        await asyncio.gather(task, return_exceptions=False)

    async def stop_live_listening(self, *, end_conversation: bool = False) -> None:
        if not self._live_streaming and not (self.ears and self.ears.recording and self._live_engine):
            if end_conversation:
                self.conversation = False
            return
        watch = self._watch
        if watch and watch is not asyncio.current_task() and not watch.done():
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        if self.ears and self.ears.recording:
            await asyncio.to_thread(self.ears.stop)
        self._live_streaming = False
        engine = self._live_engine
        await self._stop_live_audio_worker(
            discard=end_conversation or not getattr(engine, "available", False)
        )
        if engine is not None and getattr(engine, "available", False):
            await engine.end_audio()
        if self._live_audio_state:
            await self._live_audio_state(False)
        if end_conversation:
            self.conversation = False

    async def _watch_silence(self, follow_up: bool) -> None:
        """Stop by itself when you finish talking; give up if you never start."""
        from . import events

        wait = FOLLOW_UP_WAIT_S if follow_up else WAIT_FOR_SPEECH_S
        while self.ears and self.ears.recording:
            await asyncio.sleep(0.1)
            lv = self.ears.level
            if lv.heard_speech and lv.silent_for() >= END_SILENCE_S:
                await self.stop_listening()
                return
            if not lv.heard_speech and lv.elapsed() >= wait:
                if self._live_streaming:
                    await self.stop_live_listening()
                else:
                    await asyncio.to_thread(self.ears.stop)
                self.conversation = False  # nobody answered: the conversation is over
                self.set_wake(self.wake_enabled)
                await self.emit(events.status("idle"))
                return
            if lv.elapsed() >= MAX_SECONDS:
                await self.stop_listening()
                return

    async def stop_listening(self) -> None:
        from . import events

        if self._live_streaming:
            heard_speech = bool(self.ears and self.ears.level.heard_speech)
            await self.stop_live_listening(end_conversation=not heard_speech)
            if heard_speech:
                await self.emit(events.status("thinking"))
            else:
                self.set_wake(self.wake_enabled)
                await self.emit(events.status("idle"))
            return
        if not self.ears or not self.ears.recording:
            return
        audio = await asyncio.to_thread(self.ears.stop)
        if audio is None:
            await self.emit(events.status("idle"))
            return
        await self.emit(events.status("thinking", "Listening back…"))
        try:
            text = await asyncio.to_thread(self.ears.transcribe, audio)
        except Exception as exc:
            await self.emit(events.message(f"I couldn't understand the audio: {exc}", tone="sad"))
            await self.emit(events.status("idle"))
            return
        # "Hey MyAgent, …" said into the mic button: drop the greeting, keep the request
        rest = wake_match(text)
        if rest:
            text = rest
        if not text or rest == "":
            await self.emit(events.message("I didn't catch that. Try again?", tone="confused"))
            await self.emit(events.status("idle"))
            return
        self.conversation = True
        await self.emit(events.status("idle"))
        await self.on_text(text)

    # ---------- speaking
    @property
    def is_speaking(self) -> bool:
        return bool(
            (self._speaking and not self._speaking.done())
            or self.live_speaker.is_playing
        )

    async def play_live_audio(self, pcm: bytes) -> None:
        from . import events

        if not self._live_engine or not getattr(self._live_engine, "available", False) or not self.speak_replies:
            return
        if self._live_streaming:
            await self.stop_live_listening()
        if self._live_output_suppressed:
            return
        try:
            self.live_speaker.enqueue(pcm)
        except Exception:
            log.warning("Gemini Live audio playback failed on the selected speaker.")
            await self.emit(events.error("Gemini Live audio could not be played on the selected speaker."))

    async def interrupt_live_audio(self) -> None:
        try:
            self.live_speaker.clear()
        except Exception:
            from . import events

            log.warning("Gemini Live playback stream could not be stopped cleanly.")
            await self.emit(events.error("Gemini Live playback could not be stopped cleanly."))
        self._live_output_suppressed = False

    async def hush_live_audio(self) -> None:
        self._live_output_suppressed = True
        try:
            self.live_speaker.clear()
        except Exception:
            from . import events

            log.warning("Gemini Live playback stream could not be stopped cleanly.")
            await self.emit(events.error("Gemini Live playback could not be stopped cleanly."))

    async def panic_stop(self) -> None:
        """Stop capture, playback, and wake detection without transcribing buffered audio."""
        from . import events

        self.wake_enabled = False
        self.conversation = False
        if self.wake:
            self.wake.stop()
            await self.wait_for_wake_shutdown()
        watch = self._watch
        self._watch = None
        if watch and watch is not asyncio.current_task() and not watch.done():
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        if self.ears and self.ears.recording:
            await asyncio.to_thread(self.ears.stop)
        self._live_streaming = False
        await self._stop_live_audio_worker(discard=True)
        if self._live_audio_state:
            await self._live_audio_state(False)
        self.stop_speaking()
        await self.interrupt_live_audio()
        await self.emit(events.status("idle"))

    async def live_turn_complete(self) -> None:
        while self.live_speaker.is_playing:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.08)
        try:
            self.live_speaker.close()
        except Exception:
            from . import events

            log.warning("Gemini Live playback stream could not be closed cleanly.")
            await self.emit(events.error("Gemini Live playback could not be closed cleanly."))
        self._live_output_suppressed = False
        engine = self._live_engine
        if (
            self.conversation
            and self.speak_replies
            and engine is not None
            and getattr(engine, "available", False)
            and self.ears is not None
            and not self.ears.recording
        ):
            problem = await self.start_listening(follow_up=True)
            if problem:
                from . import events

                await self.emit(events.message(problem, tone="confused"))

    def say(self, text: str) -> None:
        """Speak in the background; never blocks the agent."""
        if not self.mouth or not self.speak_replies or not text:
            return
        self.stop_speaking()
        self._speaking = asyncio.create_task(self._say(text))

    async def _say(self, text: str) -> None:
        from . import events

        finished = False
        try:
            await self.emit(events.status("speaking"))
            await asyncio.to_thread(self.mouth.speak, text)
            finished = True
        except Exception as exc:
            log.warning("speech failed: %s", exc)
        finally:
            self._quiet_until = time.monotonic() + 0.8  # don't let the wake word hear MyAgent's echo
            await self.emit(events.status("idle"))
        # In a conversation, listen for the answer once MyAgent is done talking
        # (and not in the middle of a task that will say more).
        if finished and self.conversation and self.ears and not self.is_busy():
            await asyncio.sleep(0.4)  # let the speaker go quiet so MyAgent doesn't hear himself
            # Only if no newer sentence started meanwhile (this task is still the latest one).
            if self._speaking is asyncio.current_task():
                await self.start_listening(follow_up=True)

    def stop_speaking(self) -> None:
        if self.mouth and self._speaking and not self._speaking.done():
            self.mouth.interrupt()

    def end_conversation(self) -> None:
        self.conversation = False
