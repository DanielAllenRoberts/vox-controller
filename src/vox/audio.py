"""Microphone capture. Yields fixed-size int16 frames from the default input device."""

import queue
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd


class MicStreamDead(Exception):
    """Raised by ``frames()`` when the input has been starved of audio long enough that in-process
    recovery isn't bringing it back — typically a macOS audio-device change PortAudio can't re-bind
    to. The daemon catches this and does a clean self-restart (a fresh process reliably re-acquires
    the mic) instead of wedging silently in ``queue.get`` — the "freezes after a while" bug."""


class NoInputDevice(Exception):
    """Raised by ``open_mic_stream`` when no microphone can be opened at all — not the configured one
    and not the system default (a Mac mini with its AirPods switched off has NO input). The daemon
    catches this and waits for a mic to appear instead of dying at startup."""


# Most audio the mic queue holds before dropping the OLDEST frame. The loop flushes after every reply
# and idle transcription, so normal use never gets near this; it only bites when the consumer stalls
# (CPU starvation, issues O15/O17), where an unbounded queue grew ~32 KB/s and then got replayed as
# stale "speech". 30 s of 80 ms frames is ~1 MB.
_MAX_QUEUE_SECONDS = 30.0


# The latest mic loudness, for the live level meter (onboarding's mic check, the dashboard). Updated
# for every frame either backend produces, whether or not Vox is listening for commands, so the bar
# shows what Vox actually hears from the mic it actually opened.
_level = {"rms": 0.0, "at": 0.0}


def level() -> dict:
    """{"rms": float, "age": seconds since the last frame}. A large age means no audio is arriving."""
    return {"rms": _level["rms"], "age": time.monotonic() - _level["at"] if _level["at"] else None}


def _put_latest(q: "queue.Queue[np.ndarray]", frame: np.ndarray) -> None:
    """Queue `frame` from the audio thread without ever blocking it: when full, drop the oldest."""
    _level["rms"] = rms(frame)
    _level["at"] = time.monotonic()
    try:
        q.put_nowait(frame)
    except queue.Full:
        try:
            q.get_nowait()
        except queue.Empty:
            pass
        try:
            q.put_nowait(frame)
        except queue.Full:
            pass


class MicStream:
    """Streams mono int16 audio frames from the microphone via a callback queue."""

    def __init__(self, sample_rate: int, frame_samples: int, device: int | None = None,
                 on_log=None, stall_restart_seconds: float = 12.0, release_grace: float = 1.5):
        self._sample_rate = sample_rate
        self._frame_samples = frame_samples
        self._device = device
        self._on_log = on_log                    # surface recovery events to vox.log, not just stdout
        self._stall_restart_seconds = stall_restart_seconds
        self._queue: "queue.Queue[np.ndarray]" = queue.Queue(
            maxsize=int(_MAX_QUEUE_SECONDS * sample_rate / frame_samples))
        self._stall_since: float | None = None   # monotonic time the current stall began (None = healthy)
        self._ever_healthy = False               # have we EVER received a frame? (guards restart loops)
        self._recovering = False                 # a background re-open is in flight
        self._recover_attempts = 0
        # Paused → the stream is CLOSED, not just ignored (see frames()). `release_grace` keeps it
        # open a moment after the talk key comes up, so a quick second press doesn't re-open it.
        self._release_grace = release_grace
        self._released = False
        self._last_wanted = time.monotonic()
        self._frame_seconds = frame_samples / sample_rate
        self._silence = np.zeros(frame_samples, dtype=np.int16)
        self._stream = self._make_stream()

    def _log(self, msg: str) -> None:
        print(msg, flush=True)
        try:
            if self._on_log:
                self._on_log(msg)
        except Exception:
            pass

    def _make_stream(self):
        return sd.InputStream(
            samplerate=self._sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self._frame_samples,
            device=self._device,
            callback=self._callback,
        )

    def _callback(self, indata, frames, time_info, status) -> None:
        # indata: shape (frame_samples, 1) int16 — copy out of the driver buffer.
        _put_latest(self._queue, indata[:, 0].copy())

    def frames(self):
        """Generator yielding one int16 frame at a time. Healthy streams deliver a frame every
        ~80 ms (even in silence). If nothing arrives for a few seconds the input stalled (commonly an
        audio-device change — opening an app that grabs audio, a Bluetooth/headphone switch): we
        re-open the stream in the background, and if audio still doesn't return within
        ``stall_restart_seconds`` we raise ``MicStreamDead`` so the daemon self-restarts, instead of
        hanging silently in ``queue.get`` forever.

        While paused (and the talk key isn't held) the microphone is RELEASED: the stream is closed,
        so Bluetooth headphones drop out of hands-free call mode and macOS's mic indicator goes out.
        The loop is fed silent frames at the normal rate meanwhile, so typed input keeps working and
        nothing looks like a stall. Unpausing, or holding the talk key, opens the mic again."""
        while True:
            if not self._mic_wanted():
                if not self._released and time.monotonic() - self._last_wanted >= self._release_grace:
                    self._release()
                if self._released:
                    time.sleep(self._frame_seconds)
                    yield self._silence
                    continue
            elif self._released:
                self._reacquire()
            try:
                frame = self._queue.get(timeout=3.0)
            except queue.Empty:
                self._on_stall()
                continue
            self._stall_since = None
            self._ever_healthy = True
            self._recover_attempts = 0
            yield frame

    def _mic_wanted(self) -> bool:
        from vox import runtime
        if not runtime.paused or runtime.ptt_down():
            self._last_wanted = time.monotonic()
            return True
        return False

    def _release(self) -> None:
        """Let go of the microphone while paused. Torn down off the main loop, like _recover."""
        self._released = True
        self._stall_since = None
        old, self._stream = self._stream, None
        self.flush()

        def close() -> None:
            try:
                if old is not None:
                    old.abort()
                    old.close()
            except Exception:
                pass
        threading.Thread(target=close, daemon=True).start()
        self._log("🎙️  mic paused — microphone released.")

    def _reacquire(self) -> None:
        """Open the microphone again after a pause (or for the talk key while paused)."""
        self._released = False
        self._stall_since = None
        self._log("🎙️  mic on.")
        if not self._recovering:
            self._recovering = True
            threading.Thread(target=self._recover, kwargs={"announce": False}, daemon=True).start()

    def _on_stall(self) -> None:
        now = time.monotonic()
        if self._stall_since is None:
            self._stall_since = now
        self._kick_recovery()
        # If the mic had been working and we've now been starved past the budget, in-process recovery
        # isn't working (PortAudio can't re-bind the changed device) → ask for a clean process restart.
        # Guarded by _ever_healthy so a mic that NEVER produced audio (permission/config) can't loop.
        if self._ever_healthy and now - self._stall_since >= self._stall_restart_seconds:
            raise MicStreamDead(f"no mic audio for {now - self._stall_since:.0f}s "
                                f"after {self._recover_attempts} re-open attempt(s)")

    def _kick_recovery(self) -> None:
        if self._recovering:
            return  # one re-open at a time; a stuck teardown can't block the main loop (daemon thread)
        self._recovering = True
        self._recover_attempts += 1
        self._log(f"⚠️  mic input stalled — re-opening the audio stream (attempt {self._recover_attempts})…")
        threading.Thread(target=self._recover, daemon=True).start()

    def _recover(self, announce: bool = True) -> None:
        """Re-open the input stream OFF the main loop. Tearing the old stream down (Pa_StopStream →
        CoreAudio DeviceStop) can deadlock on a device change, so we do it on a daemon thread — if it
        wedges, the main loop is unaffected and the watchdog in _on_stall still triggers a restart."""
        try:
            old, self._stream = self._stream, None
            try:
                if old is not None:
                    old.abort()  # Pa_AbortStream — doesn't wait for buffers to drain like stop()
                    old.close()
            except Exception:
                pass
            try:
                sd._terminate(); sd._initialize()  # re-enumerate devices after a device change
            except Exception:
                pass
            try:
                stream = self._make_stream()
                stream.start()
                if self._released:   # paused while we were opening it: don't hold the mic
                    stream.abort()
                    stream.close()
                    return
                self._stream = stream
                if announce:
                    self._log("🎙️  mic stream re-opened — listening again.")
            except Exception as exc:
                self._log(f"⚠️  couldn't re-open mic ({exc}); will retry…")
        finally:
            self._recovering = False

    def switch_device(self, device) -> None:
        """Listen to another microphone from now on (the menu bar's mic picker), without restarting.
        Runs off the main loop like ``_recover``. If the new mic won't open, it goes back to the
        one that was working and says so."""
        threading.Thread(target=self._switch, args=(device,), daemon=True).start()

    def _switch(self, device) -> None:
        while self._recovering:          # let an in-flight re-open finish first
            time.sleep(0.05)
        if self._released:               # paused: remember the choice, open it when unpaused
            self._device = device
            self._log(f"🎙️  mic set to {device!r}; it opens when you unpause.")
            return
        self._recovering = True
        try:
            previous = self._device
            old, self._stream = self._stream, None
            try:
                if old is not None:
                    old.abort()
                    old.close()
            except Exception:
                pass
            try:
                sd._terminate(); sd._initialize()  # pick up AirPods etc. connected since start-up
            except Exception:
                pass
            for dev in ([device, previous] if device != previous else [device]):
                try:
                    self._device = dev
                    stream = self._make_stream()
                    stream.start()
                    self._stream = stream
                    self._stall_since = None
                    try:
                        name = sd.query_devices(dev, kind="input")["name"]
                    except Exception:
                        name = str(dev)
                    if dev == device:
                        self._log(f"🎙️  mic switched to {name!r}"
                                  + (" (system default)" if dev is None else ""))
                    else:
                        self._log(f"🎙️  kept {name!r}")
                    return
                except Exception as exc:
                    self._log(f"⚠️  couldn't open mic {dev!r} ({exc})")
        finally:
            self._recovering = False

    def flush(self) -> None:
        """Drop buffered frames (e.g. audio captured while Vox was speaking) so the next read
        starts fresh — stops Vox from hearing and re-processing its own TTS."""
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def __enter__(self) -> "MicStream":
        self._stream.start()
        return self

    def __exit__(self, *exc) -> None:
        s = self._stream
        if s is not None:
            try:
                s.abort()  # abort (non-blocking), not stop() — avoids the CoreAudio teardown deadlock
                s.close()
            except Exception:
                pass


class VPIOMicStream:
    """Mic capture via the native macOS VoiceProcessingIO audio unit (voice-upgrade loop 5 / R7).

    Drop-in replacement for `MicStream` — SAME interface (constructor signature, `frames()`
    generator yielding 16 kHz mono int16 frames of `frame_samples`, `flush()`, context manager).
    The difference is the capture path: an `AVAudioEngine` with `setVoiceProcessingEnabled(True)`
    on its input node, which turns on the system's acoustic echo canceller + AGC + noise suppression
    referencing the speaker output. That cancels Vox's own TTS (and other speaker audio) from the
    mic, so Vox stops hearing itself (fixes O1 on speakers + O7).

    Implementation: PyObjC + AVFoundation, imported LAZILY in __init__ (nothing native loads unless
    audio_aec is on). The input node's native format (typically 48 kHz float32) is tapped; each tap
    buffer is resampled to 16 kHz mono float32 via an `AVAudioConverter`, converted to int16, sliced
    into exact `frame_samples` frames, and pushed onto a queue the `frames()` generator drains — so
    downstream code sees byte-identical frames to the sounddevice backend.

    Construction raises if PyObjC/AVFoundation is unavailable or the engine fails to start (e.g. mic
    permission denied); `open_mic_stream` catches that and falls back to the sounddevice MicStream.
    """

    def __init__(self, sample_rate: int, frame_samples: int, device: int | None = None):
        # device is accepted for interface parity; VPIO uses the system default input node.
        self._sample_rate = sample_rate
        self._frame_samples = frame_samples
        # Lazy import — only on the AEC path. Any ImportError propagates to the caller's fallback.
        import AVFoundation as AV

        self._queue: "queue.Queue[np.ndarray]" = queue.Queue(
            maxsize=int(_MAX_QUEUE_SECONDS * sample_rate / frame_samples))
        # Carries leftover int16 samples between tap callbacks so we can emit exact frame_samples frames.
        self._residual = np.empty(0, dtype=np.int16)
        self._residual_lock = __import__("threading").Lock()

        self._engine = AV.AVAudioEngine.alloc().init()
        self._input = self._engine.inputNode()

        ok, err = self._input.setVoiceProcessingEnabled_error_(True, None)
        if not ok:
            raise RuntimeError(f"setVoiceProcessingEnabled failed: {err}")

        # Voice processing DUCKS other audio output (it treats the session like a call) — that's why
        # the speakers go quiet while AEC is on ("loud then softer"). Set ducking to its MINIMUM level
        # so AEC keeps cancelling echo WITHOUT noticeably dimming playback. Guarded: older macOS lacks
        # this API (macOS 14+), and a failure just means the (louder) default ducking stays.
        try:
            duck = AV.AVAudioVoiceProcessingOtherAudioDuckingConfiguration(
                False, AV.AVAudioVoiceProcessingOtherAudioDuckingLevelMin)
            self._input.setVoiceProcessingOtherAudioDuckingConfiguration_(duck)
        except Exception as exc:
            print(f"⚠️  couldn't lower AEC audio ducking ({exc}); speakers may dim while AEC is on")

        self._in_fmt = self._input.outputFormatForBus_(0)
        if self._in_fmt is None or self._in_fmt.sampleRate() == 0:
            raise RuntimeError("VPIO input node has no valid format (mic unavailable?)")
        self._in_sr = float(self._in_fmt.sampleRate())
        self._in_ch = max(1, int(self._in_fmt.channelCount()))
        self._in_interleaved = bool(self._in_fmt.isInterleaved())

        # The input node delivers float32 at the hardware rate, and this device exposes it as MULTIPLE
        # channels (e.g. 6ch @ 48 kHz). We take channel 0 (the primary, echo-cancelled mic) and
        # down-sample to 16 kHz ourselves in numpy (see _resample_to_16k). The previous AVAudioConverter
        # asked it to do 6→1 channels AND 48k→16k in ONE step, which it refused (returned status=Error →
        # all-zero frames: the "AEC captures nothing" bug); doing it directly is simpler and robust.
        self._install_tap()

    def _install_tap(self) -> None:
        def tap_block(buffer, when):
            try:
                frames_in = buffer.frameLength()
                if frames_in == 0:
                    return
                channels = buffer.floatChannelData()
                if channels is None:
                    return
                # Take channel 0 (the primary, echo-cancelled mic). Non-interleaved → channel 0 is a
                # contiguous block of `frames_in` floats; interleaved → stride by the channel count.
                if self._in_interleaved and self._in_ch > 1:
                    inter = np.frombuffer(channels[0].as_buffer(frames_in * self._in_ch * 4),
                                          dtype=np.float32, count=frames_in * self._in_ch)
                    mono = inter[0::self._in_ch].astype(np.float32)
                else:
                    mono = np.frombuffer(channels[0].as_buffer(frames_in * 4),
                                         dtype=np.float32, count=frames_in).astype(np.float32)
                mono = self._resample_to_16k(mono)
                if mono.size == 0:
                    return
                # float32 [-1,1] -> int16, matching sounddevice's int16 capture.
                i16 = np.clip(mono * 32768.0, -32768, 32767).astype(np.int16)
                self._emit(i16)
            except Exception as exc:  # never let an exception escape into the CoreAudio render thread
                print(f"⚠️  VPIO tap error ({exc}); continuing…")

        self._input.installTapOnBus_bufferSize_format_block_(0, 4096, self._in_fmt, tap_block)

    def _resample_to_16k(self, mono: np.ndarray) -> np.ndarray:
        """Down-sample channel-0 float32 audio from the input node's rate to the target 16 kHz. For an
        integer ratio (typically 48k→16k = 3) this box-averages each group of `factor` samples — a
        cheap anti-aliasing decimation that's ample for speech — otherwise it linearly resamples."""
        in_sr, target = self._in_sr, float(self._sample_rate)
        if in_sr == target or mono.size == 0:
            return mono
        factor = in_sr / target
        nearest = int(round(factor))
        if nearest >= 1 and abs(factor - nearest) < 1e-6:  # exact integer ratio (e.g. 48k→16k = 3)
            m = (mono.size // nearest) * nearest
            if m == 0:
                return np.empty(0, dtype=np.float32)
            return mono[:m].reshape(-1, nearest).mean(axis=1).astype(np.float32)
        n = int(round(mono.size * target / in_sr))  # non-integer ratio → linear resample
        if n <= 0:
            return np.empty(0, dtype=np.float32)
        return np.interp(np.linspace(0, mono.size, n, endpoint=False),
                         np.arange(mono.size), mono).astype(np.float32)

    def _emit(self, i16: np.ndarray) -> None:
        """Buffer incoming samples and slice them into exact frame_samples int16 frames."""
        fs = self._frame_samples
        with self._residual_lock:
            buf = np.concatenate((self._residual, i16)) if self._residual.size else i16
            n_full = buf.size // fs
            for k in range(n_full):
                _put_latest(self._queue, buf[k * fs:(k + 1) * fs].copy())
            self._residual = buf[n_full * fs:].copy()

    def frames(self):
        """Generator yielding one 16 kHz mono int16 frame at a time (mirrors MicStream.frames).
        On a multi-second stall the VPIO engine is restarted so Vox keeps listening."""
        while True:
            try:
                yield self._queue.get(timeout=3.0)
            except queue.Empty:
                print("⚠️  VPIO mic input stalled — restarting the audio engine…")
                self._restart()

    def _restart(self) -> None:
        try:
            self._engine.stop()
            self._input.removeTapOnBus_(0)
        except Exception:
            pass
        try:
            self._install_tap()
            self._engine.startAndReturnError_(None)
        except Exception as exc:
            print(f"⚠️  couldn't restart VPIO engine ({exc}); will retry…")

    def flush(self) -> None:
        """Drop buffered frames (e.g. audio captured while Vox was speaking)."""
        with self._residual_lock:
            self._residual = np.empty(0, dtype=np.int16)
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def __enter__(self) -> "VPIOMicStream":
        ok, err = self._engine.startAndReturnError_(None)
        if not ok:
            raise RuntimeError(f"VPIO engine failed to start: {err}")
        return self

    def __exit__(self, *exc) -> None:
        try:
            self._engine.stop()
            self._input.removeTapOnBus_(0)
        except Exception:
            pass


def input_devices() -> list[dict]:
    """Every input-capable audio device, as ``{value, label}`` for the dashboard's mic dropdown.

    Keyed by NAME, not index. Indices shift the moment you plug in headphones or a dock — a saved
    index silently starts pointing at a different microphone, which is exactly the failure this
    setting exists to fix. sounddevice accepts a name and matches it, so the name is both stabler
    and readable in the UI. Fully guarded: no audio backend → an empty list → the dropdown shows
    only "System default" rather than the whole page erroring.
    """
    try:
        devices = sd.query_devices()
    except Exception:
        return []
    out, seen = [], set()
    for d in devices:
        name = (d.get("name") or "").strip()
        if not name or int(d.get("max_input_channels") or 0) < 1 or name in seen:
            continue  # output-only devices can't be a microphone; names can repeat across APIs
        seen.add(name)
        ch = int(d["max_input_channels"])
        out.append({"value": name, "label": f"{name} ({ch} ch)"})
    return out


def resolve_device(value):
    """Turn a stored setting into something sounddevice accepts: None (system default), an int
    index, or a device name. Accepts both because ``input_device`` was an int index before this
    was settable from the dashboard, and an existing config must keep working."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    return int(text) if text.lstrip("-").isdigit() else text


_ACTIVE = None   # the mic stream the daemon is listening on (for switching mics live)


def apply_input_device(value) -> bool:
    """Switch the running daemon to the microphone in ``value`` (a name, or "" for the system
    default) straight away. False when it can't be done live (no stream yet, or the echo-cancelling
    backend), in which case the setting still applies at the next start."""
    stream = _ACTIVE
    if stream is None or not hasattr(stream, "switch_device"):
        return False
    stream.switch_device(resolve_device(value))
    return True


def open_mic_stream(cfg, out=None):
    """Open the mic backend chosen by config, with a hard fallback to the sounddevice MicStream.

    Tries the configured microphone first, then the system default. A saved mic that isn't here
    right now (AirPods switched off, a dock unplugged) must NOT stop Vox launching: it falls back to
    the default and says so loudly. The setting is kept, so the next restart with the device present
    uses it again. If NOTHING can be opened, raises ``NoInputDevice`` so the daemon can wait for a
    mic instead of crashing with a sounddevice traceback.

    When `cfg.audio_aec` is true, try the native VoiceProcessingIO backend (system AEC). On ANY
    failure — PyObjC missing, mic permission denied, engine/tap/convert error — log a warning and
    fall back to the sounddevice `MicStream`, so the daemon never loses its mic. Default
    (`audio_aec` false) returns the sounddevice MicStream directly.

    `out` (the daemon's ConsoleOutput) lets MicStream log stall/recovery events to vox.log, not just
    stdout — so a mic stall is visible after the fact instead of a silent freeze.

    Returns an UNSTARTED stream; the caller enters it as a context manager exactly like MicStream.
    """
    say = out.emit if out is not None else print
    configured = resolve_device(_setting("input_device", cfg.input_device))
    last_exc = None
    for device in ([configured, None] if configured is not None else [None]):
        try:
            name = sd.query_devices(device, kind="input")["name"]
            stream = _open_mic_backend(cfg, out, device, name)
        except Exception as exc:
            last_exc = exc
            if device is not None:
                say(f"⚠️  configured mic {device!r} unavailable ({exc}) — using the system default "
                    f"instead. Pick another in the dashboard → Settings → Voice → Microphone.")
            continue
        global _ACTIVE
        _ACTIVE = stream
        return stream
    raise NoInputDevice(f"no microphone could be opened ({last_exc})")


def _open_mic_backend(cfg, out, device, name: str):
    # ALWAYS name the device, including the system-default case — that is the one that silently
    # changes under you. A headphone connecting can move the default onto AirPods mid-session, and
    # nothing in the log said so; Vox just stopped hearing anything and looked frozen.
    origin = "configured" if device is not None else "SYSTEM DEFAULT (can change under you)"
    print(f"🎙️  mic: {name!r} — {origin}")
    if _setting("audio_aec", cfg.audio_aec):
        try:
            stream = VPIOMicStream(cfg.sample_rate, cfg.frame_samples, device)
            print("🎙️  mic: native VoiceProcessingIO (AEC) backend active")
            return stream
        except Exception as exc:
            print(f"⚠️  VPIO/AEC mic unavailable ({exc}); falling back to sounddevice mic")
    return MicStream(cfg.sample_rate, cfg.frame_samples, device,
                     on_log=(out.emit if out is not None else None),
                     stall_restart_seconds=getattr(cfg, "mic_stall_restart_seconds", 12.0))


def rms(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


def voiced_ms(audio: np.ndarray) -> int:
    """Milliseconds of `audio` (16 kHz int16) that Silero VAD rates as speech (prob >= 0.5, the
    threshold faster-whisper's own vad_filter uses). Reuses faster-whisper's cached single-threaded
    Silero session, so it costs ~14 ms CPU for an 8 s capture."""
    from faster_whisper.vad import get_vad_model
    a = audio.astype(np.float32) / 32768.0
    a = np.pad(a, (0, 512 - a.shape[0] % 512))  # Silero scores 512-sample (32 ms) windows
    return int((get_vad_model()(a) >= 0.5).sum()) * 32


def _talking(recent: list) -> bool:
    """Is there a voice at the end of these frames? Loudness can't tell: in a room louder than the
    release threshold (a fan, music) nothing ever counted as silence, and every command waited out
    the full 15 s cap (measured 2026-12-29). ~1 ms. If it can't tell, says yes, as before."""
    try:
        from faster_whisper.vad import get_vad_model
        a = np.concatenate(recent).astype(np.float32) / 32768.0
        a = a[a.shape[0] % 512:]   # whole 32 ms windows, ending now
        return bool((get_vad_model()(a)[-3:] >= 0.35).any())   # below the usual 0.5: trailing words are soft
    except Exception:
        return True


def _setting(key: str, fallback):
    """Read a runtime override from the dashboard's settings_store, else fall back. Fully guarded
    (mirrors loop/tts/assistant._setting): if vox.web.settings_store is missing or errors, return
    the fallback so capture behaves exactly as before. Lets dashboard toggles apply without restart."""
    try:
        from vox.web import settings_store
        val = settings_store.get(key)
        return fallback if val is None else val
    except Exception:
        return fallback


def _smart_turn_complete(collected, cfg) -> bool | None:
    """Ask the smart-turn model whether the turn captured so far is COMPLETE (loop 4).

    Returns True (complete → end now), False (incomplete → keep listening), or None on ANY problem
    (model unavailable / inference error) so the caller falls back to fixed-silence endpointing. Fully
    lazy + guarded: vox.turn_detector is imported only here, only on the smart_turn path."""
    try:
        from vox import turn_detector
        audio = np.concatenate(collected)
        threshold = float(_setting("smart_turn_threshold", getattr(cfg, "smart_turn_threshold", 0.5)))
        return turn_detector.is_complete(audio, cfg.sample_rate, threshold)
    except Exception:
        return None  # SmartTurnUnavailable or anything else → fall back to fixed silence


def _vox_speaking() -> bool:
    try:
        from vox import tts
        return tts.is_speaking()
    except Exception:
        return False


def capture_utterance(frames, cfg, silence_seconds=None, listen_timeout=None, max_seconds=None):
    """Wait for speech onset (keeping a short pre-roll), then record until trailing
    silence. Returns int16 audio, or None if no speech arrives within listen_timeout.

    `silence_seconds` overrides how long a pause ends the utterance (default: cfg value).
    `listen_timeout` overrides how long to wait for speech to start (default: cfg value) —
    used to be more patient when Vox has just asked the user a question.
    `max_seconds` overrides the hard cap on one utterance (default: cfg.max_utterance_seconds) —
    idle wake-detection passes a shorter cap so it doesn't decode long ambient monologues.
    """
    sr, fs = cfg.sample_rate, cfg.frame_samples
    sil = cfg.silence_seconds if silence_seconds is None else silence_seconds
    wait = cfg.listen_timeout_seconds if listen_timeout is None else listen_timeout
    cap = cfg.max_utterance_seconds if max_seconds is None else max_seconds
    # Hysteresis: onset needs the full speech_rms (below), but once we're collecting, a frame only
    # counts as silence under this LOWER release threshold — so soft/trailing speech doesn't end the
    # turn mid-sentence. end_rms_ratio=1.0 restores the old single-threshold behaviour.
    end_rms = cfg.speech_rms * getattr(cfg, "end_rms_ratio", 1.0)
    silence_limit = int(sil * sr / fs)
    max_frames = int(cap * sr / fs)
    wait_frames = int(wait * sr / fs)

    # Semantic turn-detection (loop 4): when turn_detection=="smart_turn", a trailing pause of
    # >= min_endpointing_delay triggers the smart-turn model on the audio so far. COMPLETE ends the
    # turn now; INCOMPLETE keeps listening up to max_endpointing_delay (a hard cap). DEFAULT "vad"
    # and ANY smart-turn error use the fixed silence_limit logic below, unchanged.
    smart_on = _setting("turn_detection", cfg.turn_detection) == "smart_turn"
    min_silent = max(1, int(_setting("min_endpointing_delay", cfg.min_endpointing_delay) * sr / fs))
    max_silent = max(min_silent, int(_setting("max_endpointing_delay", cfg.max_endpointing_delay) * sr / fs))

    from vox import runtime  # typed input + pause (ideas #68)

    pre_roll = deque(maxlen=cfg.preroll_frames)
    waited = 0
    ptt = False  # hold-to-talk (ideas #69.1): the key, not the volume, decides start and end
    runtime.last_capture_ptt = False
    while True:
        frame = next(frames)
        if runtime.leave_pending():
            return None  # ■ pressed: the mode is ending, don't start a capture
        typed = runtime.take()
        if typed is not None:
            return typed
        if runtime.ptt_down():
            ptt = True
            # The user holds the key for as long as they talk: no 15 s utterance cap (it split long
            # sentences in two, with a click mid-way). runtime.PTT_MAX_HOLD is the only safety net.
            max_frames = int(runtime.PTT_MAX_HOLD * sr / fs)
            break
        if not runtime.paused and rms(frame) >= cfg.speech_rms:
            break
        pre_roll.append(frame)
        waited += 1
        if waited >= wait_frames:
            return None

    # The on-screen indicator shows "Listening…" for a deliberate utterance: the talk key, or any
    # speech while in a mode. Not at idle (every noise in the room starts a capture there), and not
    # while Vox itself is talking (these captures are then mostly its own voice).
    show = ptt or (runtime.mode()[0] != "idle" and not _vox_speaking())
    if show:
        runtime.hud("listening", on=True)
    collected = list(pre_roll) + [frame]
    silent = 0
    next_check = min_silent  # next trailing-silence frame-count at which to consult smart-turn
    runtime.last_capture_ptt = ptt
    while len(collected) < max_frames:
        frame = next(frames)
        collected.append(frame)
        if runtime.leave_pending():
            if show:
                runtime.hud("listening", on=False)
            return None  # ■ pressed mid-utterance: drop it now, not after 15 s of recording
        if ptt:
            # Releasing the key IS the end of the turn: no silence wait, and pausing to think
            # mid-sentence can't cut you off.
            if not runtime.ptt_down():
                break
            continue
        if rms(frame) < end_rms or not _talking(collected[-12:]):   # ~1 s
            silent += 1
            if smart_on:
                if silent >= max_silent:
                    break  # hard cap — end even if the model keeps saying INCOMPLETE
                if silent >= next_check:
                    done = _smart_turn_complete(collected, cfg)
                    if done is None:           # model unavailable/errored → fall back to fixed silence
                        smart_on = False
                        if silent >= silence_limit:
                            break
                    elif done:                 # model says the turn is COMPLETE → end now
                        break
                    else:                      # INCOMPLETE → keep listening, re-check after another min delay
                        next_check = silent + min_silent
            elif silent >= silence_limit:
                break
        else:
            silent = 0
            next_check = min_silent  # speech resumed → reset the smart-turn re-check cadence
    if show:
        runtime.hud("listening", on=False)
    return np.concatenate(collected)
