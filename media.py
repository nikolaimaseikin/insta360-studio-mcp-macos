"""Decode only local media. Raw previews are not Studio's stitched render."""

import io
import math
import re
from pathlib import Path

import av
import numpy as np
from PIL import Image

HOME = Path.home()
ROOTS = [
    HOME / x
    for x in ("Documents", "Music", "Movies", "Desktop", "Downloads", "Pictures")
]
ROOTS.append(Path("/Volumes"))
VIDEO = {".insv", ".lrv", ".mov", ".mp4", ".m4v"}
AUDIO = {".wav", ".mp3"}


def local(path, extensions):
    p = Path(path).expanduser().resolve()
    if (
        not any(p.is_relative_to(r) for r in ROOTS)
        or p.suffix.lower() not in extensions
    ):
        raise ValueError(
            "Unsupported media or location. See README for allowed folders."
        )
    if not p.is_file():
        raise FileNotFoundError(f"Media offline: {p}")
    return p


def proxy_for(p):
    m = re.fullmatch(r"VID_(\d{8}_\d{6})_\d\d_(\d+)\.insv", p.name, re.IGNORECASE)
    if m:
        file = p.with_name(f"LRV_{m[1]}_01_{m[2]}.lrv")
        if file.is_file() and not file.is_symlink():
            return file
    return p


def container(p):
    fmt = {".mp3": "mp3", ".wav": "wav"}.get(p.suffix.lower(), "mov")
    return av.open(str(p), format=fmt, options={"protocol_whitelist": "file"})


def probe(p):
    with container(p) as src:
        return {
            "path": str(p),
            "bytes": p.stat().st_size,
            "proxy": proxy_for(p) != p,
            "seconds": src.duration / av.time_base if src.duration else None,
            "video": [
                {
                    "codec": s.codec_context.name,
                    "width": s.codec_context.width,
                    "height": s.codec_context.height,
                    "fps": float(s.average_rate or 0),
                }
                for s in src.streams.video
            ],
            "audio": [s.codec_context.name for s in src.streams.audio],
        }


def preview(p, at, lens):
    if lens == "proxy":
        p = proxy_for(p)
    with container(p) as src:
        index = 1 if lens == "second" else 0
        if not 0 <= at < (src.duration or 0) / av.time_base or index >= len(
            src.streams.video
        ):
            raise ValueError("Time outside source or unavailable lens")
        stream = src.streams.video[index]
        if stream.codec_context.width * stream.codec_context.height > 64_000_000:
            raise ValueError("Frame too large")
        start = stream.start_time or 0
        src.seek(start + int(at / stream.time_base), stream=stream)
        for i, frame in enumerate(src.decode(stream)):
            if i > 600:
                break
            if (
                frame.pts is None
                or float((frame.pts - start) * stream.time_base) + 0.02 < at
            ):
                continue
            image = frame.to_image()
            image.thumbnail((1152, 720), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=86)
            return out.getvalue()
    raise ValueError("Could not decode requested frame")


def music_window(path, offset, seconds):
    if not 0 <= offset <= 3600 or not 1 <= seconds <= 180:
        raise ValueError("Use a 1–180 s window with offset 0–3600 s")
    rate = 12000
    with container(path) as src:
        if not src.streams.audio or not src.duration:
            raise ValueError("Missing audio stream or duration")
        total = src.duration / av.time_base
        if offset + seconds > total + 0.001:
            raise ValueError(f"Requested window exceeds track length {total:.3f}s")
        stream = src.streams.audio[0]
        origin = stream.start_time or 0
        if offset > 1:
            src.seek(origin + int((offset - 1) / stream.time_base), stream=stream)
        convert = av.AudioResampler(format="flt", layout="mono", rate=rate)
        wave = np.zeros(round(seconds * rate), dtype=np.float32)
        last = 0
        for frame in src.decode(stream):
            for chunk in convert.resample(frame):
                pos = (
                    round(
                        (
                            float(
                                chunk.pts * chunk.time_base - origin * stream.time_base
                            )
                            - offset
                        )
                        * rate
                    )
                    if chunk.pts is not None
                    else last
                )
                last = pos + chunk.samples
                if last > 0 and pos < len(wave):
                    lo, hi = max(0, pos), min(len(wave), last)
                    wave[lo:hi] = chunk.to_ndarray().ravel()[lo - pos : hi - pos]
            if last >= len(wave):
                break
        if last < len(wave) - rate // 10:
            raise ValueError("Audio ended before the requested window")
        return wave, total


def accents(wave, fps, min_gap):
    """Spectral flux, local adaptive threshold and peak suppression. Times relative to window."""
    if not 0.25 <= min_gap <= 8:
        raise ValueError("min_gap must be 0.25–8 seconds")
    frames = np.lib.stride_tricks.sliding_window_view(wave, 512)[::120]
    window = np.hanning(512).astype(np.float32)
    spectrum = np.log1p(np.abs(np.fft.rfft(frames * window)))
    flux = np.maximum(0, np.diff(spectrum, axis=0)).mean(axis=1)
    baseline = np.convolve(flux, np.ones(41) / 41, mode="same")
    peaks = (
        np.flatnonzero(
            (flux[1:-1] >= flux[:-2])
            & (flux[1:-1] > flux[2:])
            & (flux[1:-1] > baseline[1:-1] * 1.35 + 0.0001)
        )
        + 1
    )
    end = round(len(wave) * fps / 12000)
    gap_frames = max(1, math.ceil(min_gap * fps))
    chosen = [0, end]
    for i in sorted(peaks, key=lambda x: -flux[x]):
        # Flux rises when the transient enters the far half of the Hann window.
        # Localize that attack in samples before rounding to a video frame.
        begin = (int(i) + 1) * 120 + 256
        region = wave[begin : begin + 256]
        attack = 1 + int(np.argmax(np.abs(np.diff(region))))
        t = round((begin + attack) * fps / 12000)
        if 0 < t < end and all(abs(t - j) >= gap_frames for j in chosen):
            chosen.append(t)
    if len(chosen) == 2:
        raise ValueError(
            "No distinct accents. Try another section or decrease min_gap."
        )
    return sorted(chosen)
