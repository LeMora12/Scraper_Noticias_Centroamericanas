@echo off
REM ==================================================================
REM  Lanzador del scraper de noticias (doble clic para ejecutar)
REM ==================================================================
chcp 65001 >nul
cd /d "%~dp0"

echo ============================================================
echo   SCRAPER DE NOTICIAS - La Prensa
echo ============================================================
echo.
set /p TERMINO=Palabra clave a buscar (ej: muerto, tiroteo):
echo.
set /p FILTRO=Filtrar por ciudad/tema en el titulo (ej: San Pedro Sula) o Enter para no filtrar:
echo.
set /p USARFECHAS=Desea filtrar por fechas? (S/N):

if /I "%USARFECHAS%"=="S" (
    set /p INICIO=Fecha inicio (AAAA-MM-DD):
    set /p FIN=Fecha fin (AAAA-MM-DD):
    py scraper_noticias_honduras.py "%TERMINO%" "%INICIO%" "%FIN%" "%FILTRO%"
) else (
    py scraper_noticias_honduras.py "%TERMINO%" "" "" "%FILTRO%"
)

echo.
echo ============================================================
echo   Listo. Revise: Noticias_Filtradas\noticias_filtradas.pdf
echo ============================================================
pause
