"""
Reporte Desmatamento — Interface Web
Detecção mensal de desmatamento em áreas protegidas usando Sentinel-2 / Google Earth Engine.
"""

import os
import re
import sys
import subprocess
import threading
import tempfile
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import streamlit as st

APP_ROOT = Path(__file__).parent
RESULTS_DIR = APP_ROOT / "results"
AOI_DIR = APP_ROOT / "data" / "aoi"
LAYOUT_DIR = APP_ROOT / "layout"
TIMELAPSE_DIR = APP_ROOT / "Timelapse"

MESES = {
    1: "Janeiro", 2: "Fevereiro", 3: "Março", 4: "Abril",
    5: "Maio", 6: "Junho", 7: "Julho", 8: "Agosto",
    9: "Setembro", 10: "Outubro", 11: "Novembro", 12: "Dezembro",
}
MESES_INV = {v: k for k, v in MESES.items()}

AOI_PRESETS = {
    "Parques Limpopo, Banhine e Zinave": "parks_limpopo_banhine_zinave.gpkg",
    "Mapai": "mapai.gpkg",
    "Apenas Limpopo": "limpopo_only.gpkg",
    "AOI Geral": "aoi.gpkg",
}

# ── session state defaults ────────────────────────────────────────────────────
def _init_state():
    defaults = {
        "aoi_path": str(AOI_DIR / "parks_limpopo_banhine_zinave.gpkg"),
        "start_year": 2025, "start_month": 1,
        "end_year": date.today().year, "end_month": date.today().month,
        "export_tiff": False, "tiff_scale": 30,
        "output_csv": "",
        "gee_project": os.environ.get("GEE_PROJECT", ""),
        "run_log": [], "run_active": False, "run_proc": None,
        "run_success": None, "progress_done": 0, "progress_total": 0,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

_init_state()

# ── helpers ───────────────────────────────────────────────────────────────────
def _list_preset_gpkgs():
    return {label: str(AOI_DIR / fname)
            for label, fname in AOI_PRESETS.items()
            if (AOI_DIR / fname).exists()}

def _list_result_csvs():
    RESULTS_DIR.mkdir(exist_ok=True)
    return sorted(RESULTS_DIR.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)

def _count_months(sy, sm, ey, em):
    total = 0
    y, m = sy, sm
    while (y < ey) or (y == ey and m <= em):
        total += 1
        m = m + 1 if m < 12 else 1
        if m == 1:
            y += 1
    return total

def _auto_csv_name(aoi_path, sy, sm, ey, em):
    base = Path(aoi_path).stem
    return str(RESULTS_DIR / f"{base}_{sy}_{sm:02d}_to_{ey}_{em:02d}.csv")

def _check_gee():
    try:
        result = subprocess.run(
            [sys.executable, "-c", "import ee; ee.Initialize(); print('ok')"],
            capture_output=True, text=True, timeout=15, cwd=str(APP_ROOT)
        )
        return result.returncode == 0
    except Exception:
        return False

def _n_parks(aoi_path):
    try:
        gdf = gpd.read_file(aoi_path)
        return len(gdf)
    except Exception:
        return 1

# ── streaming runner ──────────────────────────────────────────────────────────
def _stream_process(cmd, log_list, state_dict):
    env = os.environ.copy()
    if state_dict.get("gee_project"):
        env["GEE_PROJECT"] = state_dict["gee_project"]

    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, cwd=str(APP_ROOT), env=env, bufsize=1
    )
    st.session_state["run_proc"] = proc

    done = 0
    pattern = re.compile(r"Processing \d{4}-\d{2} / .+")
    for line in proc.stdout:
        line = line.rstrip()
        log_list.append(line)
        if pattern.search(line):
            done += 1
            st.session_state["progress_done"] = done

    proc.wait()
    st.session_state["run_success"] = (proc.returncode == 0)
    st.session_state["run_active"] = False


# ═══════════════════════════════════════════════════════════════════════════════
st.set_page_config(
    page_title="Reporte Desmatamento",
    page_icon="🌿",
    layout="wide",
)

st.title("🌿 Reporte Mensal de Desmatamento")
st.caption("Detecção de perda de vegetação em áreas protegidas — Sentinel-2 / Google Earth Engine")

tab1, tab2, tab3 = st.tabs(["⚙️ Configuração", "▶ Executar", "📊 Resultados"])


# ═══════════════════════════════════════════════════════════════════════════════
# TAB 1 — CONFIGURAÇÃO
# ═══════════════════════════════════════════════════════════════════════════════
with tab1:
    st.subheader("Área de Interesse (AOI)")

    aoi_mode = st.radio(
        "Fonte do arquivo AOI",
        ["Usar arquivo predefinido", "Carregar arquivo"],
        horizontal=True,
        label_visibility="collapsed",
    )

    if aoi_mode == "Usar arquivo predefinido":
        presets = _list_preset_gpkgs()
        if presets:
            chosen_label = st.selectbox("Selecione a área", list(presets.keys()))
            st.session_state["aoi_path"] = presets[chosen_label]
            st.success(f"📂 `{Path(st.session_state['aoi_path']).name}`")
        else:
            st.error("Nenhum arquivo `.gpkg` encontrado em `data/aoi/`.")
    else:
        uploaded = st.file_uploader(
            "Carregar arquivo de limite (GPKG, ZIP com shapefile)",
            type=["gpkg", "zip"],
        )
        if uploaded:
            suffix = Path(uploaded.name).suffix
            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
            tmp.write(uploaded.read())
            tmp.close()
            st.session_state["aoi_path"] = tmp.name
            st.success(f"✅ Arquivo carregado: `{uploaded.name}`")

    st.divider()
    st.subheader("Período")

    today = date.today()
    col_s, col_e = st.columns(2)

    with col_s:
        st.markdown("**Início**")
        sm_label = st.selectbox("Mês inicial", list(MESES.values()),
                                index=st.session_state["start_month"] - 1, key="sm_sel")
        sy = st.number_input("Ano inicial", min_value=2017, max_value=today.year,
                              value=st.session_state["start_year"], step=1, key="sy_in")

    with col_e:
        st.markdown("**Fim**")
        em_label = st.selectbox("Mês final", list(MESES.values()),
                                index=st.session_state["end_month"] - 1, key="em_sel")
        ey = st.number_input("Ano final", min_value=2017, max_value=today.year,
                              value=st.session_state["end_year"], step=1, key="ey_in")

    sm = MESES_INV[sm_label]
    em = MESES_INV[em_label]

    if (ey, em) < (sy, sm):
        st.error("⚠️ A data final deve ser igual ou posterior à data inicial.")
    else:
        st.session_state.update(
            start_year=int(sy), start_month=sm,
            end_year=int(ey), end_month=em,
        )
        n_months = _count_months(int(sy), sm, int(ey), em)
        n_parks = _n_parks(st.session_state["aoi_path"])
        st.info(f"🗓️ **{n_months} mês(es)** × **{n_parks} parque(s)** = **{n_months * n_parks} combinações** a processar")

    st.divider()
    with st.expander("⚙️ Opções avançadas"):
        export_tiff = st.toggle("Exportar mapas de mudança (GeoTIFF)", value=st.session_state["export_tiff"])
        tiff_scale = 30
        if export_tiff:
            tiff_scale = st.select_slider(
                "Resolução do GeoTIFF (metros/pixel)",
                options=[10, 20, 30, 60],
                value=st.session_state["tiff_scale"],
            )
        st.session_state["export_tiff"] = export_tiff
        st.session_state["tiff_scale"] = tiff_scale

        gee_proj = st.text_input(
            "Projeto GEE (opcional)",
            value=st.session_state["gee_project"],
            placeholder="ex: my-gee-project-id",
            help="Deixe em branco se você usa a conta padrão.",
        )
        st.session_state["gee_project"] = gee_proj

        default_csv = _auto_csv_name(
            st.session_state["aoi_path"],
            int(sy), sm, int(ey), em,
        )
        out_csv = st.text_input("Arquivo de saída (CSV)", value=default_csv)
        st.session_state["output_csv"] = out_csv


# ═══════════════════════════════════════════════════════════════════════════════
# TAB 2 — EXECUTAR
# ═══════════════════════════════════════════════════════════════════════════════
with tab2:
    st.subheader("Verificações")

    aoi_ok = bool(st.session_state.get("aoi_path")) and Path(st.session_state["aoi_path"]).exists()
    dates_ok = (st.session_state["end_year"], st.session_state["end_month"]) >= (
        st.session_state["start_year"], st.session_state["start_month"]
    )

    col_c1, col_c2, col_c3 = st.columns(3)
    col_c1.metric("AOI configurado", "✅ Sim" if aoi_ok else "❌ Não")
    col_c2.metric("Período válido", "✅ Sim" if dates_ok else "❌ Datas inválidas")
    col_c3.metric("GEE autenticado", "⏳ Verificando..." if aoi_ok else "—")

    ready = aoi_ok and dates_ok

    st.divider()

    if st.session_state["run_active"]:
        st.warning("⏳ Processamento em andamento...")
        total = st.session_state.get("progress_total", 1) or 1
        done = st.session_state.get("progress_done", 0)
        st.progress(min(done / total, 1.0), text=f"{done} / {total} concluídos")

        log_placeholder = st.empty()
        log_text = "\n".join(st.session_state["run_log"][-60:])
        log_placeholder.code(log_text, language=None)

        if st.button("⛔ Cancelar"):
            proc = st.session_state.get("run_proc")
            if proc:
                proc.terminate()
            st.session_state["run_active"] = False
            st.rerun()

    elif st.session_state["run_success"] is True:
        st.success("✅ Processamento concluído com sucesso! Vá para a aba **Resultados**.")
        log_text = "\n".join(st.session_state["run_log"][-80:])
        with st.expander("📄 Ver log completo"):
            st.code(log_text, language=None)
        if st.button("🔄 Nova execução"):
            st.session_state.update(run_log=[], run_success=None, progress_done=0)
            st.rerun()

    elif st.session_state["run_success"] is False:
        st.error("❌ Houve erros durante o processamento. Verifique o log abaixo.")
        log_text = "\n".join(st.session_state["run_log"])
        with st.expander("📄 Log de erros", expanded=True):
            st.code(log_text, language=None)
        if st.button("🔄 Tentar novamente"):
            st.session_state.update(run_log=[], run_success=None, progress_done=0)
            st.rerun()

    else:
        if not ready:
            st.info("⬅️ Configure a AOI e o período na aba **Configuração** antes de executar.")

        run_btn = st.button(
            "▶ Iniciar Relatório",
            disabled=not ready,
            type="primary",
            use_container_width=True,
        )

        if run_btn and ready:
            sy = st.session_state["start_year"]
            sm = st.session_state["start_month"]
            ey = st.session_state["end_year"]
            em = st.session_state["end_month"]
            aoi_path = st.session_state["aoi_path"]
            out_csv = st.session_state["output_csv"] or _auto_csv_name(aoi_path, sy, sm, ey, em)

            Path(out_csv).parent.mkdir(parents=True, exist_ok=True)

            cmd = [
                sys.executable, str(APP_ROOT / "src" / "run_monthly_report.py"),
                "--aoi", aoi_path,
                "--start-year", str(sy), "--start-month", str(sm),
                "--end-year", str(ey), "--end-month", str(em),
                "--output", out_csv,
            ]
            if st.session_state["export_tiff"]:
                tiff_dir = str(RESULTS_DIR / "monthly_tiff_parks")
                cmd += ["--tiff-dir", tiff_dir, "--tiff-scale", str(st.session_state["tiff_scale"])]

            n_parks = _n_parks(aoi_path)
            n_months = _count_months(sy, sm, ey, em)
            st.session_state.update(
                run_active=True,
                run_log=[],
                run_success=None,
                progress_done=0,
                progress_total=n_parks * n_months,
                output_csv=out_csv,
            )

            thread = threading.Thread(
                target=_stream_process,
                args=(cmd, st.session_state["run_log"], dict(st.session_state)),
                daemon=True,
            )
            thread.start()
            st.rerun()


# ═══════════════════════════════════════════════════════════════════════════════
# TAB 3 — RESULTADOS
# ═══════════════════════════════════════════════════════════════════════════════
with tab3:
    csv_files = _list_result_csvs()

    if not csv_files:
        st.info("Nenhum resultado encontrado ainda. Execute um relatório na aba **Executar**.")
    else:
        col_sel, col_btn = st.columns([4, 1])
        with col_sel:
            chosen_csv = st.selectbox(
                "Arquivo de resultados",
                csv_files,
                format_func=lambda p: p.name,
            )
        with col_btn:
            st.markdown("<br>", unsafe_allow_html=True)
            if st.button("🔄 Atualizar"):
                st.rerun()

        try:
            df = pd.read_csv(chosen_csv)
        except Exception as e:
            st.error(f"Erro ao ler CSV: {e}")
            df = pd.DataFrame()

        if not df.empty:
            # ── Summary cards ────────────────────────────────────────────────
            df_success = df[df["status"] == "success"].copy()
            df_success["area_ha"] = pd.to_numeric(df_success["area_ha"], errors="coerce").fillna(0)

            total_ha = df_success["area_ha"].sum()
            n_parks_res = df["park_name"].nunique() if "park_name" in df.columns else 0
            n_months_res = df["year_month"].nunique() if "year_month" in df.columns else 0

            mc1, mc2, mc3 = st.columns(3)
            mc1.metric("Desmatamento total", f"{total_ha:,.1f} ha")
            mc2.metric("Parques monitorados", n_parks_res)
            mc3.metric("Meses com dados", n_months_res)

            st.divider()

            # ── Chart ────────────────────────────────────────────────────────
            if "year_month" in df_success.columns and not df_success.empty:
                try:
                    import plotly.express as px
                    fig = px.bar(
                        df_success.sort_values("year_month"),
                        x="year_month", y="area_ha",
                        color="park_name" if "park_name" in df_success.columns else None,
                        labels={"year_month": "Mês", "area_ha": "Área (ha)", "park_name": "Parque"},
                        title="Desmatamento mensal por parque (ha)",
                    )
                    fig.update_layout(xaxis_tickangle=-45, legend_title="Parque")
                    st.plotly_chart(fig, use_container_width=True)
                except Exception:
                    pass

            # ── Map ──────────────────────────────────────────────────────────
            aoi_path = st.session_state.get("aoi_path", "")
            if aoi_path and Path(aoi_path).exists():
                try:
                    import folium
                    from streamlit_folium import st_folium

                    gdf = gpd.read_file(aoi_path)
                    if str(gdf.crs) != "EPSG:4326":
                        gdf = gdf.to_crs("EPSG:4326")

                    bounds = gdf.total_bounds  # (minx, miny, maxx, maxy)
                    center = [(bounds[1] + bounds[3]) / 2, (bounds[0] + bounds[2]) / 2]

                    m = folium.Map(location=center, zoom_start=8, tiles="CartoDB positron")

                    for _, row in gdf.iterrows():
                        folium.GeoJson(
                            row.geometry.__geo_interface__,
                            style_function=lambda _: {
                                "fillColor": "#2196F3", "color": "#0D47A1",
                                "weight": 2, "fillOpacity": 0.15,
                            },
                        ).add_to(m)

                    st.subheader("🗺️ Mapa das Áreas de Interesse")
                    st_folium(m, use_container_width=True, height=450)
                except Exception as e:
                    st.caption(f"Mapa não disponível: {e}")

            st.divider()

            # ── Full table ───────────────────────────────────────────────────
            st.subheader("📋 Dados detalhados")
            st.dataframe(df, use_container_width=True, hide_index=True)

            # ── Downloads ────────────────────────────────────────────────────
            st.divider()
            st.subheader("⬇️ Downloads")

            dl1, dl2, dl3 = st.columns(3)

            with dl1:
                with open(chosen_csv, "rb") as f:
                    st.download_button(
                        "⬇️ Baixar CSV",
                        data=f.read(),
                        file_name=chosen_csv.name,
                        mime="text/csv",
                    )

            gpkg_path = chosen_csv.with_suffix("").with_name(chosen_csv.stem + "_summary.gpkg")
            with dl2:
                if gpkg_path.exists():
                    with open(gpkg_path, "rb") as f:
                        st.download_button(
                            "⬇️ Baixar GPKG (resumo)",
                            data=f.read(),
                            file_name=gpkg_path.name,
                            mime="application/geopackage+sqlite3",
                        )
                else:
                    st.button("⬇️ Baixar GPKG", disabled=True, help="GPKG não encontrado")

            # ── Visualizations ───────────────────────────────────────────────
            st.divider()
            st.subheader("🗾 Visualizações adicionais")

            tiff_root = str(RESULTS_DIR / "monthly_tiff_parks")
            has_tiffs = Path(tiff_root).exists() and any(Path(tiff_root).rglob("*.tif"))

            vc1, vc2 = st.columns(2)

            with vc1:
                layout_btn = st.button(
                    "🗺️ Gerar Mapas JPEG",
                    disabled=not has_tiffs,
                    help="Requer GeoTIFFs exportados durante o processamento.",
                )
                if layout_btn:
                    with st.spinner("A gerar mapas JPEG..."):
                        r = subprocess.run(
                            [sys.executable, str(APP_ROOT / "src" / "create_layout_maps.py"),
                             "--tiff-root", tiff_root,
                             "--parks", st.session_state["aoi_path"],
                             "--stats-csv", str(chosen_csv),
                             "--output-dir", str(LAYOUT_DIR)],
                            capture_output=True, text=True, cwd=str(APP_ROOT)
                        )
                    if r.returncode == 0:
                        st.success("✅ Mapas gerados em `layout/`")
                    else:
                        st.error(f"Erro: {r.stderr[-500:]}")

            with vc2:
                timelapse_btn = st.button(
                    "🎞️ Gerar Timelapse GIF",
                    disabled=not has_tiffs,
                    help="Requer GeoTIFFs exportados durante o processamento.",
                )
                if timelapse_btn:
                    with st.spinner("A gerar timelapse..."):
                        r = subprocess.run(
                            [sys.executable, str(APP_ROOT / "src" / "create_timelapse.py"),
                             "--tiff-root", tiff_root,
                             "--parks", st.session_state["aoi_path"],
                             "--stats-csv", str(chosen_csv),
                             "--output-dir", str(TIMELAPSE_DIR)],
                            capture_output=True, text=True, cwd=str(APP_ROOT)
                        )
                    if r.returncode == 0:
                        gif_files = list(TIMELAPSE_DIR.glob("*.gif"))
                        if gif_files:
                            latest_gif = max(gif_files, key=lambda p: p.stat().st_mtime)
                            with open(latest_gif, "rb") as f:
                                st.download_button(
                                    "⬇️ Baixar GIF",
                                    data=f.read(),
                                    file_name=latest_gif.name,
                                    mime="image/gif",
                                )
                        st.success("✅ Timelapse gerado!")
                    else:
                        st.error(f"Erro: {r.stderr[-500:]}")
