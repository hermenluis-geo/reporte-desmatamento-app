# Monitoramento Mensal de Desmatamento com Avocado

Este projeto utiliza o **Avocado Framework** para automatizar a detecção de mudanças florestais.

## Como Executar

1. **Instale as dependências:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Execute o teste (Reporte Mensal):**
   ```bash
   avocado run tests/test_monthly.py
   ```

3. **Passando parâmetros (Mês/Ano):**
   ```bash
   avocado run tests/test_monthly.py -p month=06 year=2026
   ```

4. **Exportar mapa de mudança (GeoTIFF):**
   ```bash
   avocado run tests/test_monthly.py -p month=06 -p year=2026 -p export_change_map=True
   ```
   O nome do arquivo e timestampado por padrao para evitar sobrescrita (exemplo: `change_map_2026_06_20260525T101500Z.tif`).

   Para desativar timestamp no nome:
   ```bash
   avocado run tests/test_monthly.py -p month=06 -p year=2026 -p export_change_map=True -p export_timestamped=False
   ```

   Para definir a pasta de saída:
   ```bash
   avocado run tests/test_monthly.py -p month=06 -p year=2026 -p export_change_map=True -p export_dir=results
   ```

5. **Ver os resultados:**
   O Avocado gera um diretório em `~/avocado/job-results/`. Para ver o último log:
   ```bash
   avocado show
   ```

## Estrutura
- `src/processor.py`: Contém a lógica de processamento de imagem.
- `tests/test_monthly.py`: Define os critérios de aceitação e fluxo do Avocado.

## Executar App (CSV + TIFF mensal)

1. **Ativar o ambiente virtual (PowerShell):**
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

2. **Rodar o processamento completo (2025-01 a 2026-05):**
   ```powershell
   .\.venv\Scripts\python.exe src/run_monthly_report.py --aoi data/aoi/parks_limpopo_banhine_zinave.gpkg --start-year 2025 --start-month 1 --end-year 2026 --end-month 5 --output results/monthly_deforestation_parks_by_name_2025_01_to_2026_05.csv --tiff-dir results/monthly_tiff_parks --tiff-scale 60
   ```

Esse comando gera:
- CSV mensal por parque em `results/monthly_deforestation_parks_by_name_2025_01_to_2026_05.csv`.
- GeoTIFFs mensais em subpastas de `results/monthly_tiff_parks`.
