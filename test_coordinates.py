import json
import os
import unittest
from unittest.mock import patch

import cloud_runner
from coordinates import to_gcj02


class CoordinateTests(unittest.TestCase):
    def test_configured_coordinates(self):
        self.assertEqual(to_gcj02(110, 30, "gcj02"), (110, 30))

    def test_local_conversion(self):
        for system in ("bd09", "wgs84"):
            lng, lat = to_gcj02(110, 30, system)
            self.assertNotEqual((lng, lat), (110, 30))
            self.assertAlmostEqual(lng, 110, delta=0.02)
            self.assertAlmostEqual(lat, 30, delta=0.02)

    def test_cloud_query_does_not_export_location(self):
        for settings in ({}, {"lng": 110, "lat": 30, "dkdz": "demo"}):
            with patch.dict(os.environ, clear=True), patch.object(cloud_runner.runner, "write_json"), patch.object(cloud_runner, "mask"):
                cloud_runner.prepare(json.dumps(dict(credentials=dict(username="u", password="p"), settings=settings)))
                self.assertEqual(dict(os.environ), {"CHECKIN_DKLB": "PA"})

    def test_cloud_submit_keeps_configuration(self):
        with patch.dict(os.environ, clear=True), patch.object(cloud_runner.runner, "write_json"), patch.object(cloud_runner, "mask"):
            raw = dict(credentials=dict(username="u", password="p"), settings=dict(lng=110, lat=30))
            cloud_runner.prepare(json.dumps(raw), submit=True)
            self.assertEqual(os.environ["CHECKIN_LNG"], "110.0")
            self.assertEqual(os.environ["CHECKIN_LAT"], "30.0")
