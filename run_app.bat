@echo off
cd /d "%~dp0"
echo Iniciando Reporte Desmatamento...
echo O navegador abrira em http://localhost:8501
echo Pressione Ctrl+C para encerrar.
echo.
.venv\Scripts\streamlit.exe run app.py --server.headless false
pause
