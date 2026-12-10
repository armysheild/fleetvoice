"""Dual-channel stereo WAV recorder clocked at 20ms frames.

Left channel  = inbound passenger audio (from telephony).
Right channel = outbound AI audio (zero-padded during silence).

A strict 20ms timer drains both jitter buffers so the channels stay
sample-aligned regardless of network arrival jitter. 8kHz, 16-bit PCM:
160 samples = 320 bytes per channel per 20ms frame.
"""
import asyncio
import io
import wave

FRAME_MS = 20
SAMPLE_RATE = 8000
SAMPLES_PER_FRAME = SAMPLE_RATE * FRAME_MS // 1000  # 160
BYTES_PER_FRAME = SAMPLES_PER_FRAME * 2  # 320 (16-bit)


class StereoRecorder:
    def __init__(self):
        self._inbound = bytearray()   # pcm16 jitter buffer (passenger)
        self._outbound = bytearray()  # pcm16 jitter buffer (agent)
        self._left = bytearray()      # finalized channel streams
        self._right = bytearray()
        self._tick_task: asyncio.Task | None = None
        self._running = False
        self._lock = asyncio.Lock()

    async def start(self):
        self._running = True
        self._tick_task = asyncio.create_task(self._clock_loop())

    async def add_inbound(self, pcm16: bytes):
        async with self._lock:
            self._inbound.extend(pcm16)

    async def add_outbound(self, pcm16: bytes):
        async with self._lock:
            self._outbound.extend(pcm16)

    async def _clock_loop(self):
        while self._running:
            await asyncio.sleep(FRAME_MS / 1000)
            await self._tick()

    async def _tick(self):
        async with self._lock:
            in_frame = bytes(self._inbound[:BYTES_PER_FRAME])
            del self._inbound[:BYTES_PER_FRAME]
            out_frame = bytes(self._outbound[:BYTES_PER_FRAME])
            del self._outbound[:BYTES_PER_FRAME]
            # zero-pad whichever channel underflowed
            in_frame = in_frame.ljust(BYTES_PER_FRAME, b"\x00")
            out_frame = out_frame.ljust(BYTES_PER_FRAME, b"\x00")
            self._left.extend(in_frame)
            self._right.extend(out_frame)

    async def stop(self):
        self._running = False
        if self._tick_task:
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
        # flush partial residue as one final frame
        async with self._lock:
            if self._inbound or self._outbound:
                in_frame = bytes(self._inbound).ljust(BYTES_PER_FRAME, b"\x00")
                out_frame = bytes(self._outbound).ljust(BYTES_PER_FRAME, b"\x00")
                self._left.extend(in_frame)
                self._right.extend(out_frame)
                self._inbound.clear()
                self._outbound.clear()

    def encode_wav(self) -> bytes:
        """Encode buffered channels as an interleaved stereo WAV file."""
        n_frames = min(len(self._left), len(self._right)) // BYTES_PER_FRAME
        interleaved = bytearray()
        for f in range(n_frames):
            start = f * BYTES_PER_FRAME
            end = start + BYTES_PER_FRAME
            left_samples = self._left[start:end]
            right_samples = self._right[start:end]
            # interleave sample-by-sample (2 bytes each)
            for i in range(0, BYTES_PER_FRAME, 2):
                interleaved += left_samples[i:i + 2]
                interleaved += right_samples[i:i + 2]

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(bytes(interleaved))
        return buf.getvalue()

    @property
    def duration_seconds(self) -> float:
        frames = len(self._left) / BYTES_PER_FRAME
        return frames * FRAME_MS / 1000
