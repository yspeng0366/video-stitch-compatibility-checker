"""Top-level package for video-stitch-compatibility-checker."""

from .stitch_checker import (
    VERDICTS,
    check_stitch_compatibility,
    collect_metadata_stub,
    summarize_checks,
)

__all__ = [
    "VERDICTS",
    "check_stitch_compatibility",
    "collect_metadata_stub",
    "summarize_checks",
]
