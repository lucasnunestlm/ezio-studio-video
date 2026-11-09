import math
import unittest
from curiosity_quality import safe_layout, object_radius, sample_frames, verify_video

class VisualQuality(unittest.TestCase):
    def test_conflicting_shapes_are_separated_without_changing_proportions(self):
        original = {"shape": "cube", "color": "blue", "scale": 2, "x": 0, "y": 0, "z": 0}
        objects = safe_layout([original, original, original])
        self.assertEqual(objects, safe_layout([original, original, original]))
        for i, item in enumerate(objects):
            self.assertEqual(item["scale"], 2)
            for other in objects[:i]:
                self.assertGreaterEqual(math.dist(tuple(item[k] for k in ("x", "y", "z")), tuple(other[k] for k in ("x", "y", "z"))), object_radius(item) + object_radius(other) + 0.19)

    def test_contact_samples_every_two_seconds(self):
        self.assertEqual(sample_frames(151), [1, 61, 121, 151])

    def test_native_vertical_output_is_required(self):
        probe = {"streams": [{"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "avg_frame_rate": "30/1"}, {"codec_type": "audio", "codec_name": "aac"}], "format": {"duration": "5.000"}}
        self.assertTrue(verify_video(probe, 5)["format_verified"])
        for key, value in (("width", 720), ("height", 1280), ("avg_frame_rate", "24/1")):
            with self.assertRaises(ValueError):
                verify_video({**probe, "streams": [{**probe["streams"][0], key: value}, probe["streams"][1]]}, 5)

if __name__ == "__main__": unittest.main()