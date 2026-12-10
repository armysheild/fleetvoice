import struct

from app.voice.codec import (MULAW_DECODE_TABLE, mulaw_to_pcm16, mulaw_to_samples,
                             pcm16_to_mulaw, samples_to_mulaw)


def test_known_mulaw_vectors():
    # ITU-T G.711 reference points
    assert MULAW_DECODE_TABLE[0xFF] == 0          # positive zero
    assert MULAW_DECODE_TABLE[0x00] < -30000      # maximum negative magnitude
    assert MULAW_DECODE_TABLE[0x80] == 32124 or MULAW_DECODE_TABLE[0x80] > 30000  # max positive
    # monotonic magnitude: |decode(i)| increases as we move from 0xFF down to 0x80
    mags = [abs(MULAW_DECODE_TABLE[i]) for i in range(0xFF, 0x80, -1)]
    assert mags == sorted(mags)


def test_decode_sign_symmetry():
    # bytes b and (b - 0x80) are sign-flipped counterparts with equal magnitude
    for byte in (0x90, 0xA0, 0xB0, 0xC0, 0xFE):
        pos = MULAW_DECODE_TABLE[byte]
        neg = MULAW_DECODE_TABLE[byte - 0x80]
        assert pos > 0 and neg < 0
        assert abs(pos) == abs(neg)


def test_pcm_silence_roundtrip():
    silence = b"\x00" * 320  # 160 samples pcm16
    mulaw = pcm16_to_mulaw(silence)
    assert len(mulaw) == 160
    back = mulaw_to_pcm16(mulaw)
    assert len(back) == 320
    samples = struct.unpack("<160h", back)
    assert all(abs(s) < 50 for s in samples)  # decodes back to near-zero


def test_full_scale_roundtrip_tolerance():
    # mu-law is lossy (8-bit); verify roundtrip stays within quantization tolerance
    samples = [0, 1000, -1000, 8000, -8000, 20000, -20000, 30000, -30000, 32767, -32768]
    mulaw = samples_to_mulaw(samples)
    back = mulaw_to_samples(mulaw)
    for orig, decoded in zip(samples, back):
        if orig == 0:
            assert abs(decoded) < 50
        else:
            # G.711 mu-law quantization error is within ~6% of magnitude for large signals
            tol = max(abs(orig) * 0.08, 100)
            assert abs(decoded - orig) <= tol, f"{orig} -> {decoded}"


def test_byte_lengths():
    pcm = bytes(1600)  # 800 samples = 100ms at 8kHz
    mulaw = pcm16_to_mulaw(pcm)
    assert len(mulaw) == 800
    assert len(mulaw_to_pcm16(mulaw)) == 1600
