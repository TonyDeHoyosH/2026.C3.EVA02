# EVA02: MongoDB y PostgreSQL JSONB

Proyecto reproducible para comparar consultas sobre órdenes sintéticas en MongoDB y PostgreSQL JSONB, con límites de recursos, telemetría, planes de ejecución e informe.

## Alcance y decisiones fijadas

- Dominio: órdenes de comercio electrónico sintéticas, con tres niveles anidados y tres artículos por orden, conforme al playbook.
- Dataset predeterminado: 500,000 órdenes, semilla `20261205`; se guarda como NDJSON y se registra SHA-256.
- MongoDB conserva cada orden como documento. PostgreSQL usa una fila por orden y un objeto JSONB `data`.
- Mismos filtros, agregaciones y ordenación en ambos motores. El Top 1000 de Q2 desempata por `order_id ASC` para que la selección sea reproducible.
- El esquema del playbook menciona `payment.final_total`, pero define `payment.totals.total`; se usa el campo definido por el esquema, `payment.totals.total`.
- La matriz distingue Q2 sin/con spill: MongoDB `allowDiskUse=false/true`; PostgreSQL `work_mem=4MB/64MB`. Son 54 celdas y 162 corridas (3 repeticiones), conservando intacto el CSV fijo de 14 columnas.
- `extra_metrics.csv` conserva CPU-segundos normalizados para M3 sin agregar columnas al CSV requerido.

## Requisitos

Docker Desktop con el motor iniciado e integración WSL2 habilitada para Ubuntu; Git; Python 3.10 o posterior; y espacio libre suficiente para imágenes, seis volúmenes de bases y el dataset. MongoDB y PostgreSQL se ejecutan como contenedores: no hace falta instalarlos en Ubuntu ni en Windows.

Conviene clonar o copiar el repo dentro del sistema de archivos Linux de Ubuntu (`~/...`), para que la creación y lectura del dataset no pase por `/mnt/c` o `/mnt/d`. El acceso de Docker desde Ubuntu debe funcionar con `docker ps` sin error.

## Preparación en Ubuntu (WSL)

```bash
cd ~/2026.C3.EVA02
cp .env.example .env
nano .env   # cambia POSTGRES_PASSWORD por una contraseña local
mkdir -p ~/.venvs
python3 -m venv ~/.venvs/eva02
source ~/.venvs/eva02/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

El entorno virtual queda en el sistema de archivos Linux de Ubuntu, incluso si el checkout está bajo `/mnt/c` o `/mnt/d`. Si abres una terminal nueva, actívalo de nuevo con `source ~/.venvs/eva02/bin/activate`.

Si `venv` falla con un mensaje de que falta `ensurepip`, instala el paquete de Ubuntu para la versión de Python activa y vuelve a crear el entorno:

```bash
sudo apt update
sudo apt install -y python3.14-venv
python3 -m venv --clear ~/.venvs/eva02
```

Usa una contraseña local sin espacios ni caracteres que requieran escape en un archivo `.env`. El `.env` no se versiona. Verifica el tamaño de la matriz y la duración antes de preparar las bases:

```bash
python orchestration.py --dry-run
```

La corrida completa mide aproximadamente 18.9 horas, sin contar preparación de datos/carga y captura de planes. Los tiempos se configuran en `.env`; para desarrollo se recomienda empezar con `DATASET_COUNT=10000`, `WARMUP_SECONDS=2`, `MEASURE_SECONDS=5`, `COOLDOWN_SECONDS=1`, que solo generan una matriz de prueba reducida en tiempo, no resultados comparables con el protocolo del playbook.

## Flujo de trabajo

1. Preparar y cargar los seis perfiles (la generación inicial de 500k puede tardar):

   ```bash
   python orchestration.py --prepare-only
   ```

2. Ejecutar un piloto aislado de MongoDB, perfil A, Q1, concurrencia 1:

   ```bash
   bash run_benchmarks.sh --pilot --skip-prepare
   ```

3. Ejecutar la matriz oficial desde Ubuntu:

   ```bash
   bash run_benchmarks.sh --skip-prepare
   ```

   El script solicita una vez la contraseña de `sudo` para vaciar las cachés del sistema antes de cada celda y mantiene esa autorización solo durante el proceso. Si se interrumpe, conserva las filas ya guardadas; continuar con:

   ```bash
   bash run_benchmarks.sh --resume --skip-prepare
   ```

4. Si solo se necesita reconstruir el análisis desde resultados existentes:

   ```bash
   python analyze_results.py
   ```

## Artefactos

- `results/benchmark_results.csv`: esquema fijo de 14 columnas del playbook.
- `results/extra_metrics.csv`: mediciones auxiliares para M3.
- `results/run_metadata.json`: host, versiones, imágenes, límites efectivos y resumen del dataset.
- `results/plans/`: planes MongoDB `executionStats` y PostgreSQL `EXPLAIN ANALYZE` para perfiles A/C, fuera de las ventanas de medición.
- `results/figures/` y `results/reports/final-report.md`: gráficos e informe de siete secciones.
- `main.tex` y `output/pdf/reporte-eva02.pdf`: reporte elaborado con la plantilla de la práctica.
- `results/logs/execution.log`: registro local de preparación y matriz; no se publica.

Se versionan el CSV agregado de la matriz, las métricas auxiliares, metadatos saneados, planes, figuras y reportes. El dataset, `.env`, logs detallados, pilotos y materiales PDF del curso permanecen locales. El informe distingue corridas con `ok`, `spill`, `oom` y `error`; no sustituye mediciones ausentes por cero. Las capturas de planes son diagnósticas y no forman parte de los tiempos medidos.

## Validación de equivalencia y especificación

```bash
docker compose --profile profile-a up -d --wait mongodb-a postgresql-a
python validate_equivalence.py --profile a
docker compose --profile profile-a stop mongodb-a postgresql-a
```

La validación de equivalencia ejecuta Q1 y Q2 en ambos motores sobre el perfil elegido y compara los resultados; requiere que los volúmenes estén cargados con `--prepare-only` y que ambos servicios estén activos. No ejecuta la matriz.

Después de iniciar una matriz o un piloto, valida sus filas con:

```bash
python check_spec.py --partial results/benchmark_results.csv
```

## Seguridad y alcance

Los puertos de bases y telemetría se publican solo en `127.0.0.1`. cAdvisor requiere acceso privilegiado al host Docker para exponer métricas de contenedores. Ejecuta el experimento únicamente en tu máquina local controlada y detén la telemetría con `docker compose down` al terminar.
