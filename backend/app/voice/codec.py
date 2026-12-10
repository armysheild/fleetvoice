"""Pure-Python G.711 mu-law <-> 16-bit linear PCM codec.

Compatible with Python 3.12+ (no audioop). Lookup tables are generated once
at module import following ITU-T G.711.
"""

# ---- mu-law decode table: byte -> 16-bit signed PCM ----

_BIAS = 0x84  # 132
_CLIP = 32635


def _build_decode_table() -> list[int]:
    table = []
    for i in range(256):
        u = ~i & 0xFF
        sign = u & 0x80
        exponent = (u >> 4) & 0x07
        mantissa = u & 0x0F
        sample = ((mantissa << 3) + _BIAS) << exponent
        sample -= _BIAS
        if sign:
            sample = -sample
        # clamp to int16
        table.append(max(-32768, min(32767, sample)))
    return table


MULAW_DECODE_TABLE = _build_decode_table()


def mulaw_to_pcm16(data: bytes) -> bytes:
    """Convert mu-law bytes to little-endian 16-bit PCM bytes."""
    out = bytearray(len(data) * 2)
    for idx, b in enumerate(data):
        s = MULAW_DECODE_TABLE[b]
        out[idx * 2] = s & 0xFF
        out[idx * 2 + 1] = (s >> 8) & 0xFF
    return bytes(out)


def mulaw_to_samples(data: bytes) -> list[int]:
    return [MULAW_DECODE_TABLE[b] for b in data]


def _linear_to_mulaw_sample(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    if sample < 0:
        sample = -sample
    if sample > _CLIP:
        sample = _CLIP
    sample += _BIAS
    exponent = 7
    mask = 0x4000
    while exponent > 0 and not (sample & mask):
        exponent -= 1
        mask >>= 1
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


# Precompute encode table for all 65536 int16 values at import for O(1) encode.
def _build_encode_table() -> bytes:
    return bytes(_linear_to_mulaw_sample(s - 65536 if s >= 32768 else s) for s in range(65536))


PCM16_TO_MULAW_TABLE = _build_encode_table()


def pcm16_to_mulaw(pcm: bytes) -> bytes:
    """Convert little-endian 16-bit PCM bytes to mu-law bytes."""
    out = bytearray(len(pcm) // 2)
    for i in range(0, len(pcm) - 1, 2):
        idx = pcm[i] | (pcm[i + 1] << 8)
        out[i // 2] = PCM16_TO_MULAW_TABLE[idx]
    return bytes(out)


def samples_to_mulaw(samples: list[int]) -> bytes:
    out = bytearray(len(samples))
    for i, s in enumerate(samples):
        s = max(-32768, min(32767, s))
        out[i] = PCM16_TO_MULAW_TABLE[s & 0xFFFF]
    return bytes(out)
