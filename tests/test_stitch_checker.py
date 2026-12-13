import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.stitch_checker import (
    check_stitch_compatibility,
    collect_metadata_stub,
    summarize_checks,
)


def clip(**over):
    base = {
        "codec": "h264", "width": 1920, "height": 1080, "fps": 30.0,
        "pix_fmt": "yuv420p", "color_space": "bt709", "time_base": "1/90000",
        "has_audio": True, "audio_codec": "aac", "sample_rate": 48000,
        "channels": 2, "duration_seconds": 10.0,
    }
    base.update(over)
    return base


def codes(result):
    return [r["code"] for r in result["reasons"]]


class TestVerdicts(unittest.TestCase):
    def test_identical_direct(self):
        r = check_stitch_compatibility([clip(), clip()])
        self.assertEqual(r["verdict"], "direct_concat")
        self.assertEqual(r["reasons"], [])
        self.assertEqual(r["clip_count"], 2)

    def test_single_clip_direct_with_warning(self):
        r = check_stitch_compatibility([clip()])
        self.assertEqual(r["verdict"], "direct_concat")
        self.assertIn("single_clip", r["warnings"])

    def test_codec_alias_and_case(self):
        r = check_stitch_compatibility([clip(codec="avc1"), clip(codec="H264")])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_hevc_alias(self):
        r = check_stitch_compatibility(
            [clip(codec="hev1"), clip(codec="h265")])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_codec_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(codec="hevc")])
        self.assertEqual(r["verdict"], "needs_transcode")
        self.assertIn("codec_mismatch", codes(r))
        self.assertEqual(r["reasons"][0]["clip_indexes"], [1])

    def test_resolution_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(width=1280, height=720)])
        self.assertIn("resolution_mismatch", codes(r))

    def test_orientation_mix(self):
        r = check_stitch_compatibility(
            [clip(), clip(width=1080, height=1920)])
        self.assertIn("orientation_mismatch", codes(r))
        self.assertIn("resolution_mismatch", codes(r))

    def test_square_plus_landscape_no_orientation_reason(self):
        r = check_stitch_compatibility([clip(width=1080), clip()])
        self.assertNotIn("orientation_mismatch", codes(r))
        self.assertIn("resolution_mismatch", codes(r))

    def test_fps_within_tolerance(self):
        r = check_stitch_compatibility([clip(fps=30.0), clip(fps=30.005)])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_fps_beyond_tolerance(self):
        r = check_stitch_compatibility([clip(fps=30.0), clip(fps=24.0)])
        self.assertIn("fps_mismatch", codes(r))

    def test_fps_spread_across_reference(self):
        # Each extreme is within tolerance of the middle clip, but the total
        # spread is not; the extreme clips must be named.
        r = check_stitch_compatibility(
            [clip(fps=30.0), clip(fps=29.995), clip(fps=30.006)],
            fps_tolerance=0.01)
        self.assertIn("fps_mismatch", codes(r))
        reason = [x for x in r["reasons"] if x["code"] == "fps_mismatch"][0]
        self.assertEqual(reason["clip_indexes"], [1, 2])

    def test_custom_tolerance(self):
        r = check_stitch_compatibility(
            [clip(fps=29.97), clip(fps=30.0)], fps_tolerance=0.05)
        self.assertEqual(r["verdict"], "direct_concat")

    def test_pix_fmt_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(pix_fmt="yuv422p")])
        self.assertIn("pix_fmt_mismatch", codes(r))

    def test_color_space_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(color_space="bt2020")])
        self.assertIn("color_space_mismatch", codes(r))

    def test_time_base_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(time_base="1/30")])
        self.assertIn("time_base_mismatch", codes(r))

    def test_optional_missing_everywhere_warns_only(self):
        a, b = clip(), clip()
        for c in (a, b):
            del c["pix_fmt"], c["color_space"], c["time_base"]
        r = check_stitch_compatibility([a, b])
        self.assertEqual(r["verdict"], "direct_concat")
        self.assertIn("pix_fmt_not_provided", r["warnings"])

    def test_optional_missing_on_some_needs_transcode(self):
        b = clip()
        del b["pix_fmt"]
        r = check_stitch_compatibility([clip(), b])
        self.assertEqual(r["verdict"], "needs_transcode")
        self.assertIn("pix_fmt_unknown", codes(r))

    def test_audio_presence_mismatch(self):
        silent = clip(has_audio=False, audio_codec=None, sample_rate=None,
                      channels=None)
        r = check_stitch_compatibility([clip(), silent])
        self.assertIn("audio_presence_mismatch", codes(r))
        self.assertEqual(r["verdict"], "needs_transcode")

    def test_audio_codec_alias(self):
        r = check_stitch_compatibility(
            [clip(audio_codec="mp4a"), clip(audio_codec="AAC")])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_sample_rate_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(sample_rate=44100)])
        self.assertIn("sample_rate_mismatch", codes(r))

    def test_channels_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(channels=1)])
        self.assertIn("channels_mismatch", codes(r))

    def test_audio_codec_mismatch(self):
        r = check_stitch_compatibility([clip(), clip(audio_codec="opus")])
        self.assertIn("audio_codec_mismatch", codes(r))

    def test_incomplete_audio_incompatible(self):
        r = check_stitch_compatibility([clip(), clip(sample_rate=None)])
        self.assertEqual(r["verdict"], "incompatible")
        self.assertIn("audio_metadata_incomplete", codes(r))

    def test_contradictory_audio_incompatible(self):
        r = check_stitch_compatibility([clip(), clip(has_audio=False)])
        self.assertEqual(r["verdict"], "incompatible")
        self.assertIn("audio_metadata_contradiction", codes(r))

    def test_incompatible_wins_over_transcode(self):
        r = check_stitch_compatibility(
            [clip(), clip(codec="hevc", sample_rate=None)])
        self.assertEqual(r["verdict"], "incompatible")
        self.assertIn("codec_mismatch", codes(r))

    def test_duration_difference_is_fine(self):
        r = check_stitch_compatibility(
            [clip(duration_seconds=3.0), clip(duration_seconds=99.0)])
        self.assertEqual(r["verdict"], "direct_concat")


class TestValidation(unittest.TestCase):
    def test_empty_list(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([])

    def test_clips_not_list(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility((clip(),))

    def test_clip_not_dict(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility(["nope"])

    def test_unknown_field(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(bitrate=1000)])

    def test_missing_required(self):
        c = clip()
        del c["codec"]
        with self.assertRaises(ValueError):
            check_stitch_compatibility([c])

    def test_bool_width_rejected(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility([clip(width=True)])

    def test_bool_fps_rejected(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility([clip(fps=True)])

    def test_nonpositive_dimensions(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(height=0)])

    def test_nan_fps_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(fps=math.nan)])

    def test_inf_duration_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(duration_seconds=math.inf)])

    def test_empty_codec_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(codec="  ")])

    def test_has_audio_must_be_bool(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility([clip(has_audio="yes")])

    def test_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip()], fps_tolerance=-1)

    def test_bool_tolerance_rejected(self):
        with self.assertRaises(TypeError):
            check_stitch_compatibility([clip()], fps_tolerance=True)

    def test_error_does_not_echo_value(self):
        try:
            check_stitch_compatibility([clip(codec=12345)])
        except TypeError as exc:
            self.assertNotIn("12345", str(exc))
        else:
            self.fail("expected TypeError")


class TestSummarizeAndStub(unittest.TestCase):
    def test_summarize(self):
        results = [
            check_stitch_compatibility([clip(), clip()]),
            check_stitch_compatibility([clip(), clip(codec="hevc")]),
            check_stitch_compatibility([clip(), clip(sample_rate=None)]),
        ]
        self.assertEqual(
            summarize_checks(results),
            {"total": 3, "direct_concat": 1, "needs_transcode": 1,
             "incompatible": 1})

    def test_summarize_empty(self):
        self.assertEqual(summarize_checks([])["total"], 0)

    def test_summarize_rejects_bad_verdict(self):
        bad = {"verdict": "maybe", "reasons": [], "clip_count": 1,
               "warnings": []}
        with self.assertRaises(ValueError):
            summarize_checks([bad])

    def test_summarize_rejects_missing_fields(self):
        with self.assertRaises(ValueError):
            summarize_checks([{"verdict": "direct_concat"}])

    def test_stub_raises(self):
        with self.assertRaises(NotImplementedError):
            collect_metadata_stub()



class TestReviewRegressions(unittest.TestCase):
    def test_codec_internal_space_normalised(self):
        r = check_stitch_compatibility([clip(codec="h 264"), clip()])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_time_base_equivalent_fractions(self):
        r = check_stitch_compatibility(
            [clip(time_base="1/90000"), clip(time_base="2/180000")])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_time_base_invalid_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(time_base="soon")])

    def test_time_base_zero_denominator_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(time_base="1/0")])

    def test_absurd_fps_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(fps=10 ** 20)])

    def test_absurd_dimensions_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(width=10 ** 9)])

    def test_summarize_rejects_malformed_reason(self):
        bad = {"verdict": "direct_concat",
               "reasons": [{"unexpected_key": 123}],
               "clip_count": 1, "warnings": []}
        with self.assertRaises(ValueError):
            summarize_checks([bad])

    def test_summarize_rejects_bad_clip_indexes(self):
        bad = {"verdict": "needs_transcode",
               "reasons": [{"code": "x", "clip_indexes": [-1],
                            "detail": "y"}],
               "clip_count": 2, "warnings": []}
        with self.assertRaises(ValueError):
            summarize_checks([bad])


class TestReviewR3Regressions(unittest.TestCase):
    def test_separator_only_codec_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(codec="---"), clip(codec="___")])

    def test_separator_only_audio_codec_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(audio_codec="---")])

    def test_huge_int_fps_raises_value_error(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(fps=10 ** 1000)])

    def test_huge_int_duration_raises_value_error(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(duration_seconds=10 ** 1000)])

    def test_huge_int_tolerance_raises_value_error(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip()], fps_tolerance=10 ** 1000)

    def test_fps_tolerance_boundary_float_error(self):
        r = check_stitch_compatibility([clip(fps=30.0), clip(fps=30.01)])
        self.assertEqual(r["verdict"], "direct_concat")

    def test_zero_tolerance_is_strict(self):
        r = check_stitch_compatibility(
            [clip(fps=30.0), clip(fps=30.0000001)], fps_tolerance=0)
        self.assertIn("fps_mismatch", codes(r))

    def test_summarize_rejects_index_beyond_clip_count(self):
        bad = {"verdict": "needs_transcode",
               "reasons": [{"code": "x", "clip_indexes": [999],
                            "detail": "y"}],
               "clip_count": 1, "warnings": []}
        with self.assertRaises(ValueError):
            summarize_checks([bad])

    def test_time_base_exponent_form_rejected(self):
        with self.assertRaises(ValueError):
            check_stitch_compatibility([clip(time_base="1e999999999")])


if __name__ == "__main__":
    unittest.main()
