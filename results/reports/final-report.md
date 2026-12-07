# Informe de métricas: MongoDB frente a PostgreSQL JSONB

## 1. Especificaciones del host y del entorno Docker

- Host visible desde WSL: `Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43`; kernel `6.18.58.1-microsoft-standard-WSL2`.
- CPU lógico visible: 12; memoria: `{'MemTotal': 8165011456, 'MemAvailable': 6479433728}`.
- Motores declarados: MongoDB `mongo:9.0.8` y PostgreSQL `postgres:18.7`.
- Perfiles efectivos registrados: 5 contenedores.
- Dataset: 500000 órdenes; SHA-256 `6f4b12211b37e449b686c6990211b7f7d25eb624f4624cb7129ecde1595ea3d2`.

## 2. Método de medición y verificación del baseline

Se usaron órdenes sintéticas determinísticas, las mismas consultas en ambos motores, tres perfiles de CPU/memoria y concurrencias de 1, 10 y 50. Cada celda tuvo tres repeticiones. Q2 se separó en `query_id` para distinguir allowDiskUse/work_mem sin cambiar las columnas del CSV.

La matriz completa tiene 162 filas (54 celdas × 3 repeticiones). El ciclo fue flush de caché, warmup 60 s, medición 300 s y cooldown 60 s.
El generador, runner y validador se conservan en este repositorio; el CSV de métricas permanece en el esquema fijo de 14 columnas.

## 3. Resultados consolidados

Estados de corrida: `{'ok': 27, 'spill': 6, 'error': 87, 'oom': 42}`. Spill observado: `{'false': 144, 'true': 18}`.
Muestras válidas para resumir rendimiento (`ok` o `spill`): 33 de 162. Las demás quedan fuera de medianas y gráficas.

| Motor | Corridas | ok | spill | oom | error | Mediana QPS | Mediana P95 (ms) | Mediana P99 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| mongodb | 81 | 27 | 0 | 0 | 54 | 1.17 | 7016.487 | 7732.979 |
| postgresql | 81 | 0 | 6 | 42 | 33 | 0.065 | 108224.176 | 109117.4915 |

Las tablas y figuras describen solo valores capturados. Los errores se cuentan por separado y no se convierten en ceros ni en éxitos.
Medianas y gráficas usan únicamente corridas con `status=ok` o `status=spill`; las corridas `error` y `oom` quedan en los conteos de estado, fuera de comparaciones de rendimiento.

## 4. Análisis gráfico

### P99 frente a concurrencia

![P99 vs concurrencia](../figures/p99-vs-concurrency.svg)

### Throttling frente a throughput

![Throttling vs QPS](../figures/throttling-vs-qps.svg)

### RSS frente a concurrencia

![RSS vs concurrencia](../figures/rss-vs-concurrency.svg)

## 5. Planes de ejecución

Los planes se ejecutan fuera de las ventanas medidas y son evidencia diagnóstica; sus tiempos no se mezclan con las métricas de la matriz.
`mongodb-A-Q1.json`: 3635 ms, 500000 documentos examinados, 500000 devueltos, spill=false, etapas COLLSCAN, PROJECTION_DEFAULT.
`mongodb-A-Q2_DISK_OFF.json`: 1144 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-A-Q2_DISK_ON.json`: 1138 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-C-Q1.json`: 3390 ms, 500000 documentos examinados, 500000 devueltos, spill=false, etapas COLLSCAN, PROJECTION_DEFAULT.
`mongodb-C-Q2_DISK_OFF.json`: 10036 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-C-Q2_DISK_ON.json`: 9950 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`postgresql-A-Q1.json`: nodo raíz Aggregate, 23067.719 ms, filas 30.0, temp leído/escrito 190035/190261 bloques; nodos Aggregate, Function Scan, Gather Merge, Incremental Sort, Nested Loop, Seq Scan, Sort.
`postgresql-A-Q2_WM4MB.json`: nodo raíz Limit, 351.592 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-A-Q2_WM64MB.json`: nodo raíz Limit, 448.353 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-C-Q1.json`: nodo raíz Aggregate, 10357.61 ms, filas 30.0, temp leído/escrito 190034/190260 bloques; nodos Aggregate, Function Scan, Gather Merge, Incremental Sort, Nested Loop, Seq Scan, Sort.
`postgresql-C-Q2_WM4MB.json`: nodo raíz Limit, 1758.762 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-C-Q2_WM64MB.json`: nodo raíz Limit, 1132.056 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.

## 6. Interpretación de M1, M2 y M3

### M1. Latencia bajo límites

Comparar P95/P99 por motor manteniendo fija consulta, perfil y concurrencia. La matriz reduce CPU y memoria juntas, así que no separa el efecto causal de cada recurso.

| Motor | Perfil | Query | Clientes | QPS mediana | P95 ms | P99 ms | Estado de repeticiones |
|---|---|---|---:|---:|---:|---:|---|
| mongodb | PROFILE_A_BASELINE | Q1 | 1 | 0.583 | 1869.951 | 2000.118 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 10 | 0.967 | 10711.69 | 11007.591 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 50 | 0.54 | 106080.557 | 110430.582 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 1 | 1.17 | 1053.972 | 1273.739 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 10 | 1.963 | 6809.301 | 7732.979 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 50 | 1.997 | 28982.452 | 30989.926 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 1 | 1.143 | 1067.739 | 1182.045 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 10 | 2.137 | 5406.402 | 6188.907 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 50 | 2.02 | 28782.892 | 31174.117 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 1 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 10 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 50 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 1 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 10 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 50 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 1 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 10 | — | — | — | error:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 50 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 1 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 10 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 50 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 1 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 10 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 50 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 1 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 10 | — | — | — | error:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 50 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 1 | 0.103 | 15612.034 | 17230.084 | spill:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 10 | 0.033 | 202267.463 | 202267.463 | spill:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 50 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 1 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 10 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 50 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 1 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 10 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 50 | — | — | — | error:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 1 | — | — | — | error:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 10 | — | — | — | error:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 50 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 1 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 10 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 50 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 1 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 10 | — | — | — | oom:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 50 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q1 | 1 | — | — | — | error:3 |
| postgresql | PROFILE_C_SEVERE | Q1 | 10 | — | — | — | error:3 |
| postgresql | PROFILE_C_SEVERE | Q1 | 50 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 1 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 10 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 50 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 1 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 10 | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 50 | — | — | — | oom:3 |

### M2. Buffers, spill y OOM

El CSV contiene `{'false': 144, 'true': 18}` valores de `disk_spill`. `status=oom` se usa para el OOMKill del contenedor; no se infiere OOM a partir de una consulta lenta.
Hay 87 corridas `error` y 42 corridas `oom`; consulta `logs/execution.log` para los detalles y evita usarlas como muestras de latencia o QPS.

### M3. Recursos por cada 1,000 documentos

Se definió un documento procesado como una orden fuente que cumple el filtro inicial de la consulta: Q1 usa el corpus completo (500000 órdenes); Q2 usa el conteo reproducible del filtro de estado/fecha (200274). El archivo auxiliar registra CPU/consulta y RSS normalizados. Mediana CPU-segundos/1,000: 0.01; mediana RSS-MiB/1,000 órdenes del corpus: 4.907.
La normalización de RSS expresa el pico residente respecto al tamaño de la población consultada; no representa bytes asignados a cada orden.

## 7. Recomendaciones técnicas para despliegues documentales en la nube

1. Interpretar latencia y QPS solo junto al estado, cobertura de telemetría y evidencia de spill de cada repetición.
2. Considerar los resultados de este host como comparativos del entorno medido; repetir en hardware aislado antes de dimensionar producción.
3. Mantener imágenes, semilla, SHA-256 del dataset, límites efectivos y planes junto con el CSV para conservar reproducibilidad.

## Artefactos de trazabilidad

- CSV de matriz: `benchmark_results.csv`.
- Métricas auxiliares M3: `extra_metrics.csv` (si está presente).
- Metadatos: `run_metadata.json`; ejecución: `logs/execution.log`.
- Planes: `plans/`; figuras SVG: `figures/`.
