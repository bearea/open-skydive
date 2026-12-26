"""Doubao IME streaming ASR, adapted from Scribe's live_bridge.py.

The Brain owns the gateway. Only speech starts a remote session. No local
listening port, recorded audio files, IME process or external checkout needed.
"""

import array
import asyncio
import base64
import ctypes as ct
import ctypes.util
import json
import logging
import plistlib
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from websockets.asyncio.client import connect

from .doubao_phrases import phrases, repair_app
from .doubao_protocol import HOST, parse, request

SPEC = "doubao:ime"
STATE = Path.home() / "Library/Application Support/Local Skydive/Doubao"


# Opus input and output rates are independent. The microphone clock sets
# packet size; the remote recognizer decodes the same 20 ms at 16 kHz.
DECODE_RATE = 16_000
OPUS_RATES = (8000, 12000, 16000, 24000, 48000)


def float_speech(data):
    samples = array.array("f")
    samples.frombytes(data)
    return bool(samples) and sum(x * x for x in samples) > len(samples) * 10 ** (-55 / 10)


def fallback_pcm16(data, width):
    if width == 2:
        return data
    # Only the offline fallback needs signed 16-bit samples.
    import numpy as np

    return np.clip(np.frombuffer(data, dtype="<f4") * 32768, -32768, 32767).astype("<i2").tobytes()


def ime_user_agent():
    """Re-read installed bundles for each new session, including after IME upgrades."""
    versions = []
    for base in (Path("/Library"), Path.home() / "Library"):
        path = base / "Input Methods/DoubaoIme.app/Contents/Info.plist"
        try:
            version = plistlib.loads(path.read_bytes()).get("CFBundleShortVersionString")
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        if isinstance(version, str) and re.fullmatch(r"[0-9]{1,9}(?:[.][0-9]{1,9}){0,4}", version):
            versions.append(version)
    if not versions:
        return "LocalSkydive"
    return "DoubaoIme/" + max(versions, key=lambda v: tuple(map(int, v.split("."))))


class Gateway:
    lib = None

    def start(self):
        if self.lib is not None:
            return
        bundled = Path(__file__).with_name("libopus.0.dylib")
        path = bundled if bundled.exists() else ct.util.find_library("opus") or "/opt/homebrew/lib/libopus.dylib"
        lib = ct.CDLL(str(path))
        lib.opus_encoder_create.argtypes = [ct.c_int, ct.c_int, ct.c_int, ct.POINTER(ct.c_int)]
        lib.opus_encoder_create.restype = ct.c_void_p
        lib.opus_encode.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_int, ct.c_char_p, ct.c_int]
        lib.opus_encode_float.argtypes = lib.opus_encode.argtypes
        lib.opus_encoder_destroy.argtypes = [ct.c_void_p]
        cfg = json.loads((STATE / "mac-settings.json").read_text())
        identity = json.loads((STATE / "mac-identity.json").read_text())
        self.device = identity["device_id"]
        self.token = cfg["app_key"]
        self.rate = cfg["cell_compress_rate"]
        self.lib = lib

    def session(self, hotwords=()):
        payload = {
            "audio_info": {"channel": 1, "format": "speech_opus", "sample_rate": DECODE_RATE},
            "enable_punctuation": True,
            "enable_speech_rejection": False,
            "extra": {
                "app_name": "cn.bearea.openskydive.local",
                "did": self.device,
                "aid": "685343",
                "cell_compress_rate": self.rate,
                "enable_asr_twopass": True,
                "enable_asr_threepass": True,
                "enable_homophone_fast_modify": True,
                "enable_text_post_process": True,
                "asr_text_post_process_type": "last_post_process",
                "input_mode": "tool",
            },
        }
        if hotwords:
            payload["extra"]["disable_user_words"] = False
            # The IME's session context is base64-encoded UTF-8 JSON. The
            # account-level vocabulary upload uses a different schema.
            context = {
                "chat": [],
                "ime_info": {"inputType": "default", "app_apk_name": payload["extra"]["app_name"]},
                "hotwords": hotwords,
                "trackingInfo": {},
            }
            data = json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode()
            payload["extra"]["context"] = base64.b64encode(data).decode("ascii")
        return payload


gateway = Gateway()


async def receive(ws):
    raw = await ws.recv()
    if isinstance(raw, str):
        return json.loads(raw)
    fields = parse(raw)
    event = {key: fields[n].decode() for n, key in [(4, "event"), (7, "result")] if n in fields}
    if isinstance(fields.get(5), int):
        event["code"] = fields[5]
    # Whitelist a single transient condition. Never log backend payloads.
    detail = fields.get(6)
    if event.get("code") == 50700000 and isinstance(detail, bytes) and b"service discovery failure" in detail:
        event["discovery_failed"] = True
    return event


class RecognitionError(RuntimeError):
    def __init__(self, code):
        super().__init__("Doubao recognition failed")
        self.code = code if isinstance(code, int) else None


class DiscoveryFailure(RecognitionError):
    """The service could not locate a recognition backend."""


def check_failure(event):
    if event.get("event") in ("TaskFailed", "SessionFailed"):
        error = DiscoveryFailure if event.get("discovery_failed") else RecognitionError
        raise error(event.get("code"))


class Stream:
    # Retain at most one second of consumed audio until the first response.
    _prefix = None
    retries = 0
    hotwords = ()
    sent_words = 0
    rate = 24000
    width = 2

    def __init__(self, preview, rate=24000, width=2, *, app_names=()):
        self.app_names = app_names
        self.local_repair = False
        self.rate, self.width = rate, width
        self.queue = asyncio.Queue()
        self._prefix = bytearray()
        self._ended = False
        self.second_pass = False
        self.final_received = False
        self.preview = preview
        self.task = asyncio.create_task(self.run())

    async def send(self, ws, rid):
        lib = gateway.lib
        err = ct.c_int()
        frame_samples = self.rate // 50
        frame_bytes = frame_samples * self.width
        encode = lib.opus_encode_float if self.width == 4 else lib.opus_encode
        encoder = lib.opus_encoder_create(self.rate, 1, 2049, ct.byref(err))
        if not encoder or err.value:
            raise RuntimeError("Opus encoder unavailable")
        output = ct.create_string_buffer(4096)
        start = int(time.time() * 1000)
        index = 0

        async def audio(frame, last):
            nonlocal index
            size = encode(encoder, frame, frame_samples, output, len(output))
            if size <= 0:
                raise RuntimeError("Opus encoding failed")
            extra = {"finish_audio": True, "force_asr_twopass": True} if last else {}
            await ws.send(
                request(
                    "TaskRequest",
                    "",
                    rid,
                    {"extra": extra, "timestamp_ms": start + index * 20},
                    output.raw[:size],
                    9 if last else 1 if index == 0 else 3,
                )
            )
            index += 1

        try:
            pending = bytearray()
            while True:
                chunk = await self.queue.get()
                if chunk is None:
                    self._ended = True
                    break
                if self._prefix is not None:
                    if len(self._prefix) + len(chunk) <= self.rate * self.width:
                        self._prefix.extend(chunk)
                    else:
                        self._prefix = None
                pending.extend(chunk)
                # Carry partial frames across arbitrary microphone buffer boundaries.
                while len(pending) >= frame_bytes:
                    await audio(bytes(pending[:frame_bytes]), False)
                    del pending[:frame_bytes]
            await audio(bytes(pending).ljust(frame_bytes, b"\0"), True)
            await ws.send(request("FinishSession", gateway.token, rid))
        finally:
            lib.opus_encoder_destroy(encoder)

    async def results(self, ws):
        corrected = final = last = ""
        saw_interim = False
        while True:
            event = await receive(ws)
            check_failure(event)
            body = json.loads(event.get("result") or "{}")
            for item in body.get("results") or []:
                self._prefix = None
                text = item.get("text", "").strip()
                if not text:
                    continue
                if item.get("is_interim") is False:
                    final = text
                    self.final_received = True
                elif item.get("is_interim") is True:
                    saw_interim = True
                if (item.get("extra") or {}).get("nonstream_result") in (True, "true", "1"):
                    self.second_pass = True
                    corrected = text
                if text != last and not corrected and not final:
                    await self.preview(text)
                last = text
            if event.get("event") == "SessionFinished":
                if saw_interim and not (corrected or final):
                    # A preview is never an executable instruction.
                    raise RecognitionError(None)
                return corrected or final or last

    async def run(self):
        try:
            try:
                return await self.attempt()
            except DiscoveryFailure:
                if self._prefix is None:
                    raise
                # The previous sender has been joined. Preserve the consumed
                # prefix, queued tail and end marker in their original order.
                old = self.queue
                self.queue = asyncio.Queue()
                if self._prefix:
                    self.queue.put_nowait(bytes(self._prefix))
                while not old.empty():
                    self.queue.put_nowait(old.get_nowait())
                if self._ended:
                    self.queue.put_nowait(None)
                self._prefix = None
                self.retries = 1
                logging.getLogger(__name__).warning("Doubao IME: retrying early service discovery failure once")
                await asyncio.sleep(0.08)
                return await self.attempt()
        finally:
            self._prefix = None

    async def attempt(self):
        gateway.start()
        # Overlap a possible snapshot refresh with the WebSocket handshake.
        pending = asyncio.get_running_loop().run_in_executor(None, phrases.current)
        rid = str(uuid.uuid4())
        query = urlencode({"aid": "685343", "device_id": gateway.device})
        async with connect(
            f"wss://{HOST}/ocean/api/v1/ws?{query}",
            proxy=None,
            compression=None,
            user_agent_header=ime_user_agent(),
            open_timeout=4,
            close_timeout=0.2,
            additional_headers={"proto-version": "v2", "x-custom-keepalive": "true"},
        ) as ws:
            for method, expected in (("StartTask", "TaskStarted"), ("StartSession", "SessionStarted")):
                payload = None
                if method == "StartSession":
                    try:
                        self.hotwords = await asyncio.wait_for(pending, 0.35)
                    except TimeoutError:
                        self.hotwords = ()
                    # Prioritize existing IME words without uploading additional names.
                    if self.app_names:
                        self.hotwords = tuple(sorted(self.hotwords, key=lambda h: h["word"] not in self.app_names))
                    payload = gateway.session(self.hotwords)
                await ws.send(request(method, gateway.token, rid, payload))
                if method == "StartSession":
                    self.sent_words = len(self.hotwords)
                event = await asyncio.wait_for(receive(ws), 4)
                check_failure(event)
                if event.get("event") != expected:
                    raise RuntimeError("Doubao initialization failed")
            sender = asyncio.create_task(self.send(ws, rid))
            try:
                result = await self.results(ws)
                await sender
                return result
            finally:
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)

    async def finish(self):
        self.queue.put_nowait(None)
        text = await asyncio.wait_for(self.task, 5)
        if not (text and self.final_received and self.app_names and self.hotwords) or self.second_pass:
            return text
        result = await asyncio.to_thread(repair_app, text, self.hotwords, self.app_names)
        self.local_repair = result != text
        return result

    async def cancel(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
