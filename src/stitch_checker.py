"""Offline stitch-compatibility precheck for video clip metadata.

Pure functions only: the caller supplies clip metadata dicts (for example
collected earlier by ffprobe or a media library) and gets back a verdict on
whether the clips can be joined with a lossless stream-copy concat, need a
transcode / crossfade pass first, or cannot be judged because the metadata
contradicts itself. This module never calls ffmpeg, never reads media files,
and never performs any stitching.
"""

import math
import re
from fractions import Fraction

VERDICTS = ("direct_concat", "needs_transcode", "incompatible")

_REQUIRED = ("codec", "width", "height", "fps")
_OPTIONAL_STR = ("pix_fmt", "color_space", "time_base")
_AUDIO_FIELDS = ("audio_codec", "sample_rate", "channels")
_KNOWN_FIELDS = frozenset(
    _REQUIRED + _OPTIONAL_STR + _AUDIO_FIELDS + ("has_audio", "duration_seconds")
)

# Container tag spellings that denote the same codec as the canonical name.
_CODEC_ALIASES = {
    "avc1": "h264",
    "avc": "h264",
    "hev1": "hevc",
    "hvc1": "hevc",
    "h265": "hevc",
    "mp4a": "aac",
}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _norm_str(value, field):
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    text = value.strip().lower()
    if not text:
        raise ValueError(f"{field} must not be empty")
    return text


def _norm_codec(value, field):
    text = _norm_str(value, field).replace("-", "").replace("_", "").replace(" ", "")
    if not text:
        raise ValueError(f"{field} must not be empty")
    return _CODEC_ALIASES.get(text, text)


def _positive_int(value, field, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field} must be an integer")
    if value <= 0:
        raise ValueError(f"{field} must be positive")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds the supported maximum")
    return value


def _norm_time_base(value):
    text = _norm_str(value, "time_base").replace(" ", "")
    # Bounded integer fraction only: rejects exponent forms that could make
    # Fraction construct enormous integers from a short string.
    if not re.fullmatch(r"[0-9]{1,10}/[0-9]{1,10}", text):
        raise ValueError("time_base must be a positive fraction")
    numerator, denominator = (int(part) for part in text.split("/"))
    if numerator <= 0 or denominator <= 0:
        raise ValueError("time_base must be a positive fraction")
    frac = Fraction(numerator, denominator)
    if frac <= 0:
        raise ValueError("time_base must be a positive fraction")
    return f"{frac.numerator}/{frac.denominator}"


def _positive_number(value, field):
    if not _is_number(value):
        raise TypeError(f"{field} must be a number")
    if isinstance(value, int) and abs(value) > 10 ** 15:
        raise ValueError(f"{field} exceeds the supported maximum")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{field} must be finite and positive")
    return float(value)


# Sanity bounds: metadata beyond these is treated as corrupt input rather
# than silently losing float precision on absurd magnitudes.
_MAX_DIMENSION = 100000
_MAX_FPS = 10000.0
_MAX_SAMPLE_RATE = 768000
_MAX_CHANNELS = 64


def _bounded_fps(value):
    fps = _positive_number(value, "fps")
    if fps > _MAX_FPS:
        raise ValueError("fps exceeds the supported maximum")
    return fps


def _validate_clip(clip):
    if not isinstance(clip, dict):
        raise TypeError("each clip must be a dict")
    unknown = set(clip) - _KNOWN_FIELDS
    if unknown:
        raise ValueError("clip has unknown fields")
    for field in _REQUIRED:
        if clip.get(field) is None:
            raise ValueError(f"clip is missing required field: {field}")
    out = {
        "codec": _norm_codec(clip["codec"], "codec"),
        "width": _positive_int(clip["width"], "width", _MAX_DIMENSION),
        "height": _positive_int(clip["height"], "height", _MAX_DIMENSION),
        "fps": _bounded_fps(clip["fps"]),
    }
    for field in _OPTIONAL_STR:
        value = clip.get(field)
        if value is None:
            out[field] = None
        elif field == "time_base":
            out[field] = _norm_time_base(value)
        else:
            out[field] = _norm_str(value, field)
    has_audio = clip.get("has_audio", False)
    if not isinstance(has_audio, bool):
        raise TypeError("has_audio must be a bool")
    out["has_audio"] = has_audio
    audio_codec = clip.get("audio_codec")
    out["audio_codec"] = (
        None if audio_codec is None else _norm_codec(audio_codec, "audio_codec")
    )
    for field, maximum in (("sample_rate", _MAX_SAMPLE_RATE),
                           ("channels", _MAX_CHANNELS)):
        value = clip.get(field)
        out[field] = (
            None if value is None else _positive_int(value, field, maximum)
        )
    duration = clip.get("duration_seconds")
    out["duration_seconds"] = (
        None
        if duration is None
        else _positive_number(duration, "duration_seconds")
    )
    return out


def _orientation(clip):
    if clip["width"] > clip["height"]:
        return "landscape"
    if clip["height"] > clip["width"]:
        return "portrait"
    return "square"


def check_stitch_compatibility(clips, fps_tolerance=0.01):
    """Judge whether clips can be stitched without re-encoding.

    ``clips`` is a non-empty list of metadata dicts (see README for fields).
    ``fps_tolerance`` is the largest frame-rate spread still treated as equal
    (example default 0.01 fps, covering 29.97 vs 30 style rounding only when
    the caller widens it). Returns a dict with ``verdict`` (one of
    ``direct_concat`` / ``needs_transcode`` / ``incompatible``), ``reasons``
    (list of ``{code, clip_indexes, detail}``; indexes are the clips involved,
    for reference-relative mismatches the clips differing from clip 0),
    ``clip_count``, ``reference_index`` (always 0) and ``warnings``.

    ``incompatible`` is reserved for self-contradictory audio metadata that
    makes any verdict unsafe; every plain mismatch is fixable by transcoding
    and therefore yields ``needs_transcode``. Invalid input raises
    ``TypeError``/``ValueError`` without echoing input values.
    """
    if not _is_number(fps_tolerance):
        raise TypeError("fps_tolerance must be a number")
    if isinstance(fps_tolerance, int) and abs(fps_tolerance) > 10 ** 15:
        raise ValueError("fps_tolerance exceeds the supported maximum")
    if not math.isfinite(fps_tolerance) or fps_tolerance < 0:
        raise ValueError("fps_tolerance must be finite and non-negative")
    if not isinstance(clips, list):
        raise TypeError("clips must be a list")
    if not clips:
        raise ValueError("clips must not be empty")
    norm = [_validate_clip(clip) for clip in clips]
    ref = norm[0]
    reasons = []
    incompatible = False

    def add(code, indexes, detail, fatal=False):
        nonlocal incompatible
        if indexes:
            reasons.append(
                {"code": code, "clip_indexes": list(indexes), "detail": detail}
            )
            incompatible = incompatible or fatal

    # Audio metadata self-contradictions: no safe verdict is possible.
    incomplete = [
        i
        for i, c in enumerate(norm)
        if c["has_audio"] and any(c[f] is None for f in _AUDIO_FIELDS)
    ]
    add(
        "audio_metadata_incomplete",
        incomplete,
        "has_audio is true but audio_codec/sample_rate/channels are missing",
        fatal=True,
    )
    contradiction = [
        i
        for i, c in enumerate(norm)
        if not c["has_audio"] and any(c[f] is not None for f in _AUDIO_FIELDS)
    ]
    add(
        "audio_metadata_contradiction",
        contradiction,
        "has_audio is false but audio fields are present",
        fatal=True,
    )

    orientations = [_orientation(c) for c in norm]
    if "portrait" in orientations and "landscape" in orientations:
        add(
            "orientation_mismatch",
            [i for i, o in enumerate(orientations) if o != "square"],
            "portrait and landscape clips are mixed",
        )
    add(
        "codec_mismatch",
        [i for i, c in enumerate(norm) if c["codec"] != ref["codec"]],
        "video codec differs from the reference clip",
    )
    add(
        "resolution_mismatch",
        [
            i
            for i, c in enumerate(norm)
            if (c["width"], c["height"]) != (ref["width"], ref["height"])
        ],
        "resolution differs from the reference clip",
    )
    fps_values = [c["fps"] for c in norm]
    spread = max(fps_values) - min(fps_values)
    # Tolerate float subtraction error at the boundary (30.01 - 30.0 is
    # slightly over 0.01); zero tolerance stays strictly exact.
    over = spread > fps_tolerance and not (
        fps_tolerance > 0
        and math.isclose(spread, fps_tolerance, rel_tol=1e-9, abs_tol=1e-12)
    )
    if over:
        extremes = sorted(
            {fps_values.index(min(fps_values)), fps_values.index(max(fps_values))}
        )
        add(
            "fps_mismatch",
            extremes,
            "frame-rate spread exceeds fps_tolerance",
        )
    warnings = []
    for field in _OPTIONAL_STR:
        present = [c[field] is not None for c in norm]
        if not any(present):
            warnings.append(f"{field}_not_provided")
        elif not all(present):
            add(
                f"{field}_unknown",
                [i for i, p in enumerate(present) if not p],
                f"{field} is missing on some clips and cannot be verified",
            )
        else:
            add(
                f"{field}_mismatch",
                [i for i, c in enumerate(norm) if c[field] != ref[field]],
                f"{field} differs from the reference clip",
            )
    if len({c["has_audio"] for c in norm}) > 1:
        add(
            "audio_presence_mismatch",
            [i for i, c in enumerate(norm) if c["has_audio"] != ref["has_audio"]],
            "some clips have an audio track and others do not",
        )
    audio_clips = [(i, c) for i, c in enumerate(norm) if c["has_audio"]]
    if len(audio_clips) > 1:
        audio_ref = audio_clips[0][1]
        for field in _AUDIO_FIELDS:
            if audio_ref[field] is None:
                continue
            add(
                f"{field}_mismatch",
                [
                    i
                    for i, c in audio_clips
                    if c[field] is not None and c[field] != audio_ref[field]
                ],
                f"{field} differs among clips with audio",
            )
    if len(norm) == 1:
        warnings.append("single_clip")

    if incompatible:
        verdict = "incompatible"
    elif reasons:
        verdict = "needs_transcode"
    else:
        verdict = "direct_concat"
    return {
        "verdict": verdict,
        "reasons": reasons,
        "clip_count": len(norm),
        "reference_index": 0,
        "warnings": warnings,
    }


def summarize_checks(results):
    """Count verdicts across ``check_stitch_compatibility`` results."""
    if not isinstance(results, list):
        raise TypeError("results must be a list")
    counts = {"total": 0, "direct_concat": 0, "needs_transcode": 0,
              "incompatible": 0}
    for result in results:
        if not isinstance(result, dict):
            raise TypeError("each result must be a dict")
        if not {"verdict", "reasons", "clip_count", "warnings"} <= set(result):
            raise ValueError("result is missing required fields")
        if result["verdict"] not in VERDICTS:
            raise ValueError("result has an unknown verdict")
        if not isinstance(result["reasons"], list) or not isinstance(
            result["warnings"], list
        ):
            raise TypeError("reasons and warnings must be lists")
        if isinstance(result["clip_count"], bool) or not isinstance(
            result["clip_count"], int
        ):
            raise TypeError("clip_count must be an integer")
        if result["clip_count"] <= 0:
            raise ValueError("clip_count must be positive")
        if not all(isinstance(w, str) for w in result["warnings"]):
            raise TypeError("warnings must be strings")
        for reason in result["reasons"]:
            if not isinstance(reason, dict) or not {
                "code", "clip_indexes", "detail"
            } <= set(reason):
                raise ValueError("each reason needs code/clip_indexes/detail")
            if not isinstance(reason["code"], str) or not reason["code"]:
                raise ValueError("reason code must be a non-empty string")
            if not isinstance(reason["detail"], str):
                raise TypeError("reason detail must be a string")
            indexes = reason["clip_indexes"]
            if not isinstance(indexes, list) or not all(
                isinstance(i, int)
                and not isinstance(i, bool)
                and 0 <= i < result["clip_count"]
                for i in indexes
            ):
                raise ValueError(
                    "clip_indexes must be integers within clip_count"
                )
        counts["total"] += 1
        counts[result["verdict"]] += 1
    return counts


def collect_metadata_stub(*args, **kwargs):
    """Stub: real metadata collection (e.g. running ffprobe) is not included.

    Callers collect clip metadata with their own tooling and pass plain dicts
    to :func:`check_stitch_compatibility`.
    """
    raise NotImplementedError(
        "metadata collection is out of scope; supply clip metadata dicts"
    )
