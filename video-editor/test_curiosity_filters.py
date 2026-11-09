import unittest
from curiosity_filters import picture_filters

class CuriosityBranding(unittest.TestCase):
    def test_curiosity_output_has_no_watermark(self):
        filters = picture_filters("captions.srt", 15)
        self.assertNotIn("drawtext=", filters)
        self.assertNotIn("ezio", filters.lower())
        self.assertIn("subtitles=captions.srt", filters)
        self.assertIn("fade=t=out:st=14.4:d=0.6", filters)

if __name__ == "__main__": unittest.main()