# Scraper de noticias centroamericanas

Herramienta de Python para localizar y comparar noticias de **14 medios de los siete países de Centroamérica**. Se diseñó para investigar accidentes y muertes relacionados con el trabajo. También admite búsquedas por otros temas.

Por ejemplo, podés buscar noticias que mencionen accidentes de motoristas en Honduras durante 2025, revisar los titulares y consultar las fuentes originales. Los scripts filtran las noticias, detectan posibles duplicados y generan informes PDF. Una noticia no equivale necesariamente a un incidente distinto.

## 1. Elegí el script

| País | Medios configurados | Script |
| --- | --- | --- |
| Honduras | La Prensa y La Tribuna | [Honduras](scraper_noticias_honduras.py) |
| Guatemala | La Hora y Plaza Pública | [Regional](scraper_centroamerica.py) |
| El Salvador | La Página y Diario El Salvador | Regional |
| Nicaragua | Divergentes y Confidencial Digital | Regional |
| Costa Rica | Diario Extra y Semanario Universidad | Regional |
| Panamá | La Prensa y Panamá América | Regional |
| Belice | Breaking Belize News y Amandala | Regional |

**Para consultar los siete países, ejecutá ambos scripts.** Honduras tiene un flujo independiente que permite filtrar por ciudad. Cada script produce su propio informe.

## 2. Instalación

Necesitás conexión a Internet y Python 3.11 o posterior recomendado. Git es opcional si descargás el proyecto desde **Code → Download ZIP** y descomprimís la carpeta. En ese caso abrí una terminal dentro de la carpeta que contiene `requirements.txt` y omití los dos comandos siguientes.

```bash
git clone https://github.com/LeMora12/Scraper_Noticias_Centroamericanas.git
cd Scraper_Noticias_Centroamericanas
```

### Windows (PowerShell)

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scraper_noticias_honduras.py
```

Para consultar los otros seis países, ejecutá `.\.venv\Scripts\python.exe scraper_centroamerica.py`. Si Windows reconoce `python` en lugar de `py`, usá `python -m venv .venv` en el primer paso.

### macOS y Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scraper_noticias_honduras.py
```

Las dependencias son **Requests** para las solicitudes HTTP, **Beautiful Soup** para procesar HTML y **ReportLab** para crear los PDF. Para verificar la instalación, ejecutá lo siguiente con el mismo intérprete que usaste para instalar las dependencias.

```bash
python -c "import requests, bs4, reportlab; print('Dependencias disponibles')"
```

En los ejemplos siguientes, reemplazá `python` por `.\.venv\Scripts\python.exe` en PowerShell si el entorno no está activado.

## 3. Primera búsqueda interactiva

Ejecutá `python scraper_noticias_honduras.py` sin argumentos. Para probar una búsqueda concreta, ingresá estos valores cuando el programa los solicite.

| Campo | Ejemplo | Cómo funciona |
| --- | --- | --- |
| Palabras clave | `accidente,choque` | Separá los términos alternativos con comas. |
| Fecha inicial | `2025-01-01` | Usá el formato AAAA-MM-DD. |
| Fecha final | `2025-12-31` | Elegí una fecha igual o posterior a la inicial. |
| Ciudad | `0` | Elegí un número del menú o presioná Enter para todo Honduras. |
| Ocupaciones | `motorista,conductor` | Presioná Enter para omitir este filtro. |

Para buscar en los otros seis países, ejecutá `python scraper_centroamerica.py`. El programa solicita los mismos campos excepto la ciudad. Para Belice conviene incluir palabras en inglés como `accident,worker,driver`.

**Fechas predeterminadas:** si presionás Enter en ambos campos, los dos scripts usan del 1 de enero de 2022 al 31 de diciembre de 2025. Para buscar noticias posteriores, indicá las fechas explícitamente.

## 4. Ejecución con argumentos

Los argumentos son posicionales. Usá comillas para valores con espacios y separá las palabras clave con comas.

### Honduras

Orden: palabras clave, inicio, fin, ciudad y ocupaciones. En este modo la ciudad se escribe por nombre.

```bash
python scraper_noticias_honduras.py "accidente,choque" 2025-01-01 2025-12-31 "San Pedro Sula" "motorista,conductor"
```

Para consultar todo Honduras sin restringir la ocupación, omití los dos últimos argumentos.

```bash
python scraper_noticias_honduras.py "accidente" 2025-01-01 2025-12-31
```

### Guatemala, El Salvador, Nicaragua, Costa Rica, Panamá y Belice

Orden: palabras clave, inicio, fin y ocupaciones. El cuarto argumento corresponde a ocupaciones, no a una ciudad.

```bash
python scraper_centroamerica.py "accidente,choque,accident" 2025-01-01 2025-12-31 "conductor,motorista,driver"
```

Para buscar con las fechas predeterminadas y sin filtrar por ocupación:

```bash
python scraper_centroamerica.py "accidente,accident"
```

En Windows, `Ejecutar_scraper.bat` es un lanzador adicional para Honduras que usa `py`. Para ver el menú de ciudades y elegir ocupaciones, ejecutá directamente el script de Python.

## 5. Cómo se obtienen los datos

1. El script regional prueba la API de WordPress de cada medio. Si la prueba falla, consulta su canal RSS, que suele contener solo noticias recientes.
2. En Honduras, el script consulta el mapa del sitio de La Prensa y extrae datos estructurados JSON-LD. Para La Tribuna utiliza la API de WordPress.
3. Cada script normaliza el texto, aplica los filtros y compara noticias similares para reducir duplicados.
4. El programa muestra un resumen en la terminal y genera el informe. El resumen regional desglosa los resultados por país.

## 6. Resultados

Las carpetas de salida se crean junto a los scripts. **Guardá una copia de los PDF antes de repetir una búsqueda**, porque los nombres son fijos.

| Script | Archivo generado |
| --- | --- |
| Honduras | `Noticias_Filtradas/noticias_filtradas.pdf` |
| Regional | `Noticias_Centroamerica/noticias_centroamerica.pdf` |

Los documentos de Word incluidos en el proyecto son ejemplos de consultas anteriores. Los scripts actuales generan PDF. Para comparar búsquedas, registrá los términos, las fechas, los filtros y los medios que respondieron en cada ejecución.

## 7. Solución de problemas

| Problema | Qué revisar |
| --- | --- |
| No se reconoce Python | Probá `py -3 --version` en Windows o `python3 --version` en macOS y Linux. |
| Aparece `ModuleNotFoundError` | Volvé a instalar las dependencias con el mismo intérprete que ejecuta el script. El paquete de `bs4` se llama `beautifulsoup4`. |
| No hay resultados | Probá una palabra clave sin ciudad ni ocupación. Revisá las fechas y el idioma de cada medio. |
| Faltan noticias antiguas | El RSS tiene cobertura limitada. El script de Honduras considera La Tribuna desde enero de 2024 y el mapa de La Prensa puede tener vacíos. |
| Un medio devuelve un error o tarda demasiado | Comprobá la conexión y la disponibilidad de la fuente. Si el sitio limita solicitudes, esperá antes de volver a intentarlo. |
| El PDF no se guarda | Cerrá el documento si lo tenés abierto y verificá los permisos de escritura de la carpeta. |

## 8. Alcance y uso responsable

Los 14 medios son fuentes configuradas. Su disponibilidad y la cantidad de resultados varían según sus archivos, límites de paginación y cambios en cada sitio. Dos titulares parecidos pueden describir hechos distintos, y varias notas pueden corresponder a un mismo evento. Verificá cada caso en la fuente original antes de producir estadísticas.

Respetá las condiciones de los medios, las pausas entre solicitudes y la privacidad de las personas mencionadas. Citá la fuente original al utilizar los resultados.
