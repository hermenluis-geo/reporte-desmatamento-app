import unittest
import os
from unittest.mock import MagicMock, patch

import geopandas as gpd
from shapely.geometry import Polygon

from src import processor


class ProcessorFunctionalityTests(unittest.TestCase):
    def test_month_date_range_covers_full_month(self):
        start_2024_02, end_2024_02 = processor.month_date_range(2024, 2)
        start_2025_12, end_2025_12 = processor.month_date_range(2025, 12)

        self.assertEqual(start_2024_02, "2024-02-01")
        self.assertEqual(end_2024_02, "2024-03-01")
        self.assertEqual(start_2025_12, "2025-12-01")
        self.assertEqual(end_2025_12, "2026-01-01")

    def test_month_date_range_rejects_invalid_month(self):
        with self.assertRaises(ValueError):
            processor.month_date_range(2024, 13)

    @patch("src.processor.gpd.read_file")
    @patch("src.processor.ee.Geometry")
    def test_vector_to_gee_unions_all_geometries(self, mock_ee_geometry, mock_read_file):
        gdf = gpd.GeoDataFrame(
            geometry=[
                Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
                Polygon([(2, 0), (3, 0), (3, 1), (2, 1)]),
            ],
            crs="EPSG:4326",
        )
        mock_read_file.return_value = gdf
        mock_ee_geometry.side_effect = lambda geom: geom

        ee_geom = processor.vector_to_gee("dummy.gpkg")

        self.assertEqual(ee_geom["type"], "MultiPolygon")
        self.assertEqual(len(ee_geom["coordinates"]), 2)

    @patch("src.processor.ee.Image.pixelArea")
    @patch("src.processor.ee.Reducer.sum")
    @patch("src.processor.get_sentinel_mosaic")
    @patch("src.processor.init_gee")
    @patch("src.processor.export_change_map_tif")
    def test_calculate_deforestation_gee_uses_month_boundaries(
        self,
        mock_export_change_map_tif,
        mock_init_gee,
        mock_get_sentinel_mosaic,
        mock_reducer_sum,
        mock_pixel_area,
    ):
        mock_reducer_sum.return_value = "sum"
        mock_pixel_area.return_value = "pixel-area"

        fake_reduce = MagicMock()
        fake_reduce.getInfo.return_value = {"loss": 12.5}

        fake_mask = MagicMock()
        fake_mask.multiply.return_value.divide.return_value.reduceRegion.return_value = fake_reduce

        fake_diff = MagicMock()
        fake_diff.gt.return_value.rename.return_value = fake_mask

        fake_curr = MagicMock()
        fake_prev = MagicMock()
        fake_prev.subtract.return_value = fake_diff

        mock_get_sentinel_mosaic.side_effect = [fake_curr, fake_prev]

        result = processor.calculate_deforestation_gee("roi", "03", "2026")

        self.assertTrue(mock_init_gee.called)
        self.assertEqual(mock_get_sentinel_mosaic.call_count, 2)
        self.assertEqual(
            mock_get_sentinel_mosaic.call_args_list[0].args,
            ("roi", "2026-03-01", "2026-04-01"),
        )
        self.assertEqual(
            mock_get_sentinel_mosaic.call_args_list[1].args,
            ("roi", "2026-02-01", "2026-03-01"),
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["area_ha"], 12.5)
        self.assertIsNone(result["change_map_path"])
        mock_export_change_map_tif.assert_not_called()

    @patch("src.processor.ee.Image.pixelArea")
    @patch("src.processor.ee.Reducer.sum")
    @patch("src.processor.get_sentinel_mosaic")
    @patch("src.processor.init_gee")
    @patch("src.processor.export_change_map_tif")
    def test_calculate_deforestation_gee_handles_missing_stats(
        self,
        mock_export_change_map_tif,
        _mock_init_gee,
        mock_get_sentinel_mosaic,
        mock_reducer_sum,
        mock_pixel_area,
    ):
        mock_reducer_sum.return_value = "sum"
        mock_pixel_area.return_value = "pixel-area"

        fake_reduce = MagicMock()
        fake_reduce.getInfo.return_value = None

        fake_mask = MagicMock()
        fake_mask.multiply.return_value.divide.return_value.reduceRegion.return_value = fake_reduce

        fake_diff = MagicMock()
        fake_diff.gt.return_value.rename.return_value = fake_mask

        fake_curr = MagicMock()
        fake_prev = MagicMock()
        fake_prev.subtract.return_value = fake_diff

        mock_get_sentinel_mosaic.side_effect = [fake_curr, fake_prev]

        result = processor.calculate_deforestation_gee("roi", "01", "2026")

        self.assertEqual(result["area_ha"], 0)
        self.assertIsNone(result["change_map_path"])
        mock_export_change_map_tif.assert_not_called()

    @patch("src.processor.ee.Image.pixelArea")
    @patch("src.processor.ee.Reducer.sum")
    @patch("src.processor.get_sentinel_mosaic")
    @patch("src.processor.init_gee")
    @patch("src.processor.export_change_map_tif")
    def test_calculate_deforestation_gee_exports_change_map_when_enabled(
        self,
        mock_export_change_map_tif,
        _mock_init_gee,
        mock_get_sentinel_mosaic,
        mock_reducer_sum,
        mock_pixel_area,
    ):
        mock_reducer_sum.return_value = "sum"
        mock_pixel_area.return_value = "pixel-area"

        fake_reduce = MagicMock()
        fake_reduce.getInfo.return_value = {"loss": 3.2}

        fake_mask = MagicMock()
        fake_mask.multiply.return_value.divide.return_value.reduceRegion.return_value = fake_reduce

        fake_diff = MagicMock()
        fake_diff.gt.return_value.rename.return_value = fake_mask

        fake_curr = MagicMock()
        fake_prev = MagicMock()
        fake_prev.subtract.return_value = fake_diff

        mock_get_sentinel_mosaic.side_effect = [fake_curr, fake_prev]

        result = processor.calculate_deforestation_gee(
            "roi",
            "04",
            "2026",
            export_change_map=True,
            export_dir="results",
        )

        self.assertTrue(result["change_map_path"].startswith(os.path.join("results", "change_map_2026_04_")))
        self.assertRegex(
            os.path.basename(result["change_map_path"]),
            r"^change_map_2026_04_\d{8}T\d{6}Z\.tif$",
        )
        mock_export_change_map_tif.assert_called_once_with(
            fake_mask,
            "roi",
            result["change_map_path"],
            scale=10,
        )

    @patch("src.processor.ee.Image.pixelArea")
    @patch("src.processor.ee.Reducer.sum")
    @patch("src.processor.get_sentinel_mosaic")
    @patch("src.processor.init_gee")
    @patch("src.processor.export_change_map_tif")
    def test_calculate_deforestation_gee_exports_non_timestamped_when_disabled(
        self,
        mock_export_change_map_tif,
        _mock_init_gee,
        mock_get_sentinel_mosaic,
        mock_reducer_sum,
        mock_pixel_area,
    ):
        mock_reducer_sum.return_value = "sum"
        mock_pixel_area.return_value = "pixel-area"

        fake_reduce = MagicMock()
        fake_reduce.getInfo.return_value = {"loss": 1.0}

        fake_mask = MagicMock()
        fake_mask.multiply.return_value.divide.return_value.reduceRegion.return_value = fake_reduce

        fake_diff = MagicMock()
        fake_diff.gt.return_value.rename.return_value = fake_mask

        fake_curr = MagicMock()
        fake_prev = MagicMock()
        fake_prev.subtract.return_value = fake_diff

        mock_get_sentinel_mosaic.side_effect = [fake_curr, fake_prev]

        result = processor.calculate_deforestation_gee(
            "roi",
            "04",
            "2026",
            export_change_map=True,
            export_dir="results",
            export_timestamped=False,
        )

        expected_path = os.path.join("results", "change_map_2026_04.tif")
        self.assertEqual(result["change_map_path"], expected_path)
        mock_export_change_map_tif.assert_called_once_with(
            fake_mask,
            "roi",
            expected_path,
            scale=10,
        )


if __name__ == "__main__":
    unittest.main()
