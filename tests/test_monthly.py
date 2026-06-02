import sys
import os
from avocado import Test

# Adiciona o diretório src ao path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from src.processor import calculate_deforestation_gee, vector_to_gee


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}

class DeforestationReport(Test):
    """
    Teste de integração GEE + Sentinel-2 usando AOI de arquivo vetorial.
    """

    def setUp(self):
        self.month = self.params.get('month', default='05')
        self.year = self.params.get('year', default='2024')
        self.alert_threshold = float(self.params.get('alert_threshold', default='10'))
        self.export_change_map = _as_bool(self.params.get('export_change_map', default=False))
        self.export_timestamped = _as_bool(self.params.get('export_timestamped', default=True))
        self.export_dir = self.params.get('export_dir', default=os.environ.get('AVOCADO_TEST_LOGDIR'))
        self.whiteboard = ""
        
        # Localiza o arquivo de AOI na pasta data/aoi
        aoi_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data', 'aoi'))
        # Busca por .gpkg ou .shp
        aoi_files = sorted(f for f in os.listdir(aoi_dir) if f.endswith(('.gpkg', '.shp')))
        
        if not aoi_files:
            self.fail(f"Nenhum arquivo de AOI (.gpkg ou .shp) encontrado em {aoi_dir}")
        
        self.aoi_path = os.path.join(aoi_dir, aoi_files[0])
        self.log.info(f"Usando AOI do arquivo: {self.aoi_path}")

    def test_gee_process(self):
        self.log.info(f"Processando GEE para {self.month}/{self.year}")

        # 1. Converte o arquivo vetorial para geometria do GEE
        roi = vector_to_gee(self.aoi_path)

        # 2. Executa o cálculo
        result = calculate_deforestation_gee(
            roi,
            self.month,
            self.year,
            export_change_map=self.export_change_map,
            export_dir=self.export_dir,
            export_timestamped=self.export_timestamped,
        )

        # Validações
        self.assertEqual(result['status'], "success")

        area = result['area_ha']
        self.log.info(f"Resultado GEE: {area:.2f} ha detectados.")

        self.assertGreaterEqual(area, 0)

        if area > self.alert_threshold:
            self.whiteboard = f"ALERTA: Perda de {area:.2f} ha detectada na AOI."

        if self.export_change_map:
            self.assertIsNotNone(result.get('change_map_path'))
            self.log.info(f"Change map exportado em: {result['change_map_path']}")
