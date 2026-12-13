# video-stitch-compatibility-checker

Offline, pure-function precheck: given the metadata of several video clips,
decide whether they can be stitched with a lossless stream-copy concat, need
a transcode / crossfade pass first, or cannot be judged because the metadata
contradicts itself — with a machine-readable reason for every mismatch.

It never calls ffmpeg, never reads media files, and never stitches anything.
You collect clip metadata with your own tooling (ffprobe, a media library, an
upload pipeline) and pass plain dicts in. That makes the check usable in CI,
in an upload form before any file is processed, or over a metadata database
where the media files themselves are not at hand.

## How this differs from ffmpeg stitching tools

| | ffmpeg concat / stitcher scripts | this project |
|---|---|---|
| Input | actual media files | metadata dicts only |
| Runs | demuxes, decodes or stream-copies, writes output | pure function, no I/O |
| Failure mode | fails mid-job, or silently produces broken output (mixed portrait/landscape, mismatched time bases) | verdict plus per-item reasons *before* any job starts |
| Dependencies | ffmpeg binary and the files themselves | Python standard library only |

Use this to decide *which* stitching strategy a batch needs; use ffmpeg (or
anything else) to execute it.

## Interface

```python
from src.stitch_checker import (
    check_stitch_compatibility,
    summarize_checks,
    collect_metadata_stub,
)
```

### `check_stitch_compatibility(clips, fps_tolerance=0.01)`

`clips` is a non-empty list of dicts. `fps_tolerance` (example default
`0.01`) is the largest frame-rate spread still treated as equal.

| Field | Type | Required | Notes |
|---|---|---|---|
| `codec` | str | yes | aliases normalised: `avc1`/`avc` -> `h264`, `hev1`/`hvc1`/`h265` -> `hevc`, `mp4a` -> `aac`; case-insensitive |
| `width`, `height` | int > 0 | yes | pixels |
| `fps` | number > 0 | yes | finite |
| `pix_fmt` | str | no | e.g. `yuv420p` |
| `color_space` | str | no | e.g. `bt709` |
| `time_base` | str | no | positive fraction, e.g. `1/90000`; equivalent fractions (`2/180000`) compare equal |
| `has_audio` | bool | no | default `False` |
| `audio_codec` | str | if `has_audio` | aliases normalised like `codec` |
| `sample_rate` | int > 0 | if `has_audio` | Hz |
| `channels` | int > 0 | if `has_audio` | |
| `duration_seconds` | number > 0 | no | differing durations never block stitching |

Optional fields may be omitted or `None`. Returns:

| Key | Meaning |
|---|---|
| `verdict` | `direct_concat`, `needs_transcode`, or `incompatible` |
| `reasons` | list of `{code, clip_indexes, detail}` |
| `clip_count` | number of clips checked |
| `reference_index` | always `0`; reference-relative reasons name the clips differing from clip 0 |
| `warnings` | non-blocking notes, e.g. `single_clip`, `pix_fmt_not_provided` |

### Verdict rules

- `direct_concat` — everything that was provided matches: codec, resolution,
  orientation, frame rate within tolerance, pixel format, colour space, time
  base, audio presence and audio parameters. A stream-copy concat should work.
- `needs_transcode` — at least one plain mismatch, each reported as a reason:
  `orientation_mismatch` (portrait mixed with landscape), `codec_mismatch`,
  `resolution_mismatch`, `fps_mismatch` (spread beyond tolerance; the extreme
  clips are named), `pix_fmt_mismatch`, `color_space_mismatch`,
  `time_base_mismatch`, `audio_presence_mismatch`, `audio_codec_mismatch`,
  `sample_rate_mismatch`, `channels_mismatch`. An optional field present on
  some clips but missing on others yields `<field>_unknown`, because equality
  cannot be verified; missing on *all* clips only warns. All of these are
  fixable by re-encoding to a common profile (or crossfading with a filter
  graph), hence not `incompatible`.
- `incompatible` — the metadata contradicts itself, so no verdict is safe:
  `audio_metadata_incomplete` (`has_audio` true but audio fields missing) or
  `audio_metadata_contradiction` (`has_audio` false but audio fields present).
  Fix the metadata first. This verdict wins over `needs_transcode`, and all
  other reasons are still listed.

### `summarize_checks(results)`

Counts verdicts across result dicts:
`{"total": n, "direct_concat": n, "needs_transcode": n, "incompatible": n}`.

### `collect_metadata_stub()`

Placeholder that raises `NotImplementedError`. Real metadata collection
(running ffprobe etc.) is deliberately out of scope for this shell.

## Example

All numbers below are examples.

```python
from src.stitch_checker import check_stitch_compatibility

clips = [
    {"codec": "h264", "width": 1920, "height": 1080, "fps": 30.0,
     "pix_fmt": "yuv420p", "has_audio": True, "audio_codec": "aac",
     "sample_rate": 48000, "channels": 2},
    {"codec": "avc1", "width": 1080, "height": 1920, "fps": 30.0,
     "pix_fmt": "yuv420p", "has_audio": True, "audio_codec": "mp4a",
     "sample_rate": 48000, "channels": 2},
]
result = check_stitch_compatibility(clips)
print(result["verdict"])                    # needs_transcode
print([r["code"] for r in result["reasons"]])
# ['orientation_mismatch', 'resolution_mismatch']
```

## Input contract and errors

- Sanity bounds reject corrupt metadata instead of judging it: width/height
  at most 100000, fps at most 10000, sample_rate at most 768000, channels at
  most 64 (example-scale limits, far above real media).
- Invalid input raises instead of returning a verdict: `clips` not a list or
  a clip not a dict raises `TypeError`; an empty list, unknown fields, missing
  required fields, empty strings, non-positive or non-finite numbers raise
  `ValueError`. `bool` is not accepted as a number. `has_audio` must be a bool.
- Exception messages never echo input values, and reason details never embed
  caller-supplied strings, so metadata cannot leak into logs through results.
- The check is only as complete as the metadata: fields omitted everywhere
  (e.g. no `pix_fmt` at all) cannot be verified and only produce a warning,
  so `direct_concat` means "no known obstacle", not a guarantee about
  properties nobody reported (container quirks, codec profile/level, B-frame
  structure). Report those fields if your pipeline can see them.

## Layout

- `src/stitch_checker.py` — the pure functions plus the collection stub
- `tests/test_stitch_checker.py` — unit tests (`python3 -m unittest discover -s tests`)
- `config.example.yaml` — example configuration; every number is an example

## License

MIT, see `LICENSE`.
