"""Audio helpers: a silent WAV for the TTS mock, and the duration of a synthesized line (C2)."""

from __future__ import annotations

import struct


def silent_wav(seconds: float) -> bytes:
    """A short silent WAV, used only when SAWTI_TTS_MOCK=1 (test audio, always flagged as such)."""
    rate = 16000
    n = round(rate * seconds)
    header = b"RIFF" + struct.pack("<I", 36 + n * 2) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    return header + b"data" + struct.pack("<I", n * 2) + bytes(n * 2)


MP3_BITRATES = {
    # kbps by index 1..14: MPEG-1 Layer III, then MPEG-2/2.5 Layer III
    "v1": [32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    "v2": [8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
MP3_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def mp3_seconds(b: bytes) -> float | None:
    """Seconds of an MP3 (Layer III frames, CBR or VBR, with or without ID3v2), or None if unreadable."""
    i = 0
    if len(b) > 10 and b[0:3] == b"ID3":
        i = 10 + ((b[6] << 21) | (b[7] << 14) | (b[8] << 7) | b[9])
    seconds = 0.0
    frames = 0
    while i + 4 <= len(b):
        if b[i] != 0xFF or (b[i + 1] & 0xE0) != 0xE0:
            i += 1
            continue
        version = (b[i + 1] >> 3) & 3
        layer = (b[i + 1] >> 1) & 3
        bitrate_index = b[i + 2] >> 4
        rate_index = (b[i + 2] >> 2) & 3
        padding = (b[i + 2] >> 1) & 1
        if version == 1 or layer != 1 or bitrate_index in (0, 15) or rate_index == 3:
            i += 1
            continue
        kbps = MP3_BITRATES["v1" if version == 3 else "v2"][bitrate_index - 1]
        rate = MP3_RATES[version][rate_index]
        samples = 1152 if version == 3 else 576
        length = ((samples // 8) * kbps * 1000) // rate + padding
        if length < 4:
            break
        seconds += samples / rate
        frames += 1
        i += length
    return seconds if frames else None


def wav_seconds(b: bytes) -> float | None:
    """Seconds of a PCM WAV (from its fmt and data chunks), or None if unreadable."""
    if len(b) < 44 or b[0:4] != b"RIFF":
        return None
    byte_rate = 0
    i = 12
    while i + 8 <= len(b):
        cid = b[i : i + 4]
        size = struct.unpack_from("<I", b, i + 4)[0]
        if cid == b"fmt " and i + 20 <= len(b):
            byte_rate = struct.unpack_from("<I", b, i + 16)[0]
        if cid == b"data":
            return min(size, len(b) - i - 8) / byte_rate if byte_rate else None
        i += 8 + size + (size % 2)
    return None


def audio_seconds(data: bytes, mime: str) -> float | None:
    return wav_seconds(data) if mime == "audio/wav" else mp3_seconds(data)
