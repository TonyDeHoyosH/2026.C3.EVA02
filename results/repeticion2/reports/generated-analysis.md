# Informe de métricas: MongoDB frente a PostgreSQL JSONB

## 1. Especificaciones del host y del entorno Docker

- Host visible desde WSL: `Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43`; kernel `6.18.58.1-microsoft-standard-WSL2`.
- CPU lógico visible: 12; memoria: `{'MemTotal': 8165015552, 'MemAvailable': 7085740032}`.
- Motores declarados: MongoDB `mongo:9.0.8` y PostgreSQL `postgres:18.7`.
- Perfiles efectivos registrados: 2 contenedores.
- Dataset: 500000 órdenes; SHA-256 `6f4b12211b37e449b686c6990211b7f7d25eb624f4624cb7129ecde1595ea3d2`.

## 2. Método de medición y verificación del baseline

Se usaron órdenes sintéticas determinísticas, las mismas consultas en ambos motores, tres perfiles de CPU/memoria y concurrencias de 1, 10 y 50. Cada celda tuvo tres repeticiones. Q2 se separó en `query_id` para distinguir allowDiskUse/work_mem sin cambiar las columnas del CSV.

La matriz completa tiene 162 filas (54 celdas × 3 repeticiones). El ciclo fue flush de caché, warmup 60 s, medición 300 s y cooldown 60 s.
El generador, runner y validador se conservan en este repositorio; el CSV de métricas permanece en el esquema fijo de 14 columnas.

## 3. Resultados consolidados

Estados de corrida: `{'ok': 129, 'error': 7, 'spill': 5, 'oom': 21}`. Spill observado: `{'false': 157, 'true': 5}`.
Las métricas de rendimiento se interpretan por consulta, perfil y concurrencia. Los estados error y OOM se tratan como resultados de estabilidad, no como latencias.

| Motor | Corridas | ok | spill | oom | error |
|---|---:|---:|---:|---:|---:|
| mongodb | 81 | 81 | 0 | 0 | 0 |
| postgresql | 81 | 48 | 5 | 21 | 7 |

Las tablas y figuras describen solo valores capturados. Los errores se cuentan por separado y no se convierten en ceros ni en éxitos.
Medianas y gráficas usan únicamente corridas con `status=ok` o `status=spill`; las corridas `error` y `oom` quedan en los conteos de estado, fuera de comparaciones de rendimiento.

### Lectura aplicada del baseline

En Q1, perfil A y concurrencia 1, MongoDB registró 0,570 QPS y P95 de 1.961,08 ms; PostgreSQL registró 0,463 QPS y P95 de 2.532,75 ms. A concurrencia 10, las P95 fueron 11.620,10 ms y 32.831,72 ms, respectivamente. En los dos puntos comparables, PostgreSQL terminó con spill y MongoDB mostró más throughput y menor latencia de cola.

Para MongoDB Q1, la P95 subió de 1.961,08 ms con un cliente a 64.595,52 ms con cincuenta; el throughput mediano pasó de 0,933 QPS con diez clientes a 0,827 QPS con cincuenta. El patrón apunta a acumulación de espera: más clientes no produjeron más consultas terminadas en la misma proporción.

En MongoDB Q2, las P95 de allowDiskUse apagado/encendido fueron 998,49/591,22 ms a concurrencia 1, 3.506,36/3.498,06 ms a 10 y 18.703,56/27.295,08 ms a 50. El sentido de la diferencia no se mantiene en todos los niveles; además, los planes capturados no indican spill en Q2. En este caso no aparece una mejora estable atribuible a permitir uso de disco.

Aplicación: para agregaciones sobre arreglos anidados similares a Q1, MongoDB es el punto de partida más favorable dentro del perfil base medido. Sin embargo, la P95 con cincuenta clientes aconseja limitar concurrencia o trasladar el cálculo a un proceso por lotes si la aplicación necesita responder rápidamente. PostgreSQL JSONB requiere revisar el costo de expansión y agregación, los temporales y el margen de memoria antes de exponer esta carga bajo límites estrechos.
Esta es una conclusión descriptiva del equipo, dataset, índices y planes ensayados. Como CPU y memoria disminuyeron a la vez entre perfiles, los datos no permiten aislar cuál de los dos recursos explica cada degradación.

## 4. Análisis gráfico

### P99 frente a concurrencia

![P99 vs concurrencia](../figures/p99-vs-concurrency.svg)

### Throttling frente a throughput

![Throttling vs QPS](../figures/throttling-vs-qps.svg)

### RSS frente a concurrencia

![RSS vs concurrencia](../figures/rss-vs-concurrency.svg)

## 5. Planes de ejecución

Los planes se ejecutan fuera de las ventanas medidas y son evidencia diagnóstica; sus tiempos no se mezclan con las métricas de la matriz.
`mongodb-A-Q1.json`: 3220 ms, 500000 documentos examinados, 500000 devueltos, spill=false, etapas COLLSCAN, PROJECTION_DEFAULT.
`mongodb-A-Q2_DISK_OFF.json`: 619 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-A-Q2_DISK_ON.json`: 719 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-C-Q1.json`: 2582 ms, 500000 documentos examinados, 500000 devueltos, spill=false, etapas COLLSCAN, PROJECTION_DEFAULT.
`mongodb-C-Q2_DISK_OFF.json`: 8798 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`mongodb-C-Q2_DISK_ON.json`: 9721 ms, 250321 documentos examinados, 1000 devueltos, spill=false, etapas FETCH, IXSCAN, PROJECTION_DEFAULT, SORT.
`postgresql-A-Q1.json`: nodo raíz Aggregate, 1399.551 ms, filas 30.0, temp leído/escrito 0/0 bloques; nodos Aggregate, Function Scan, Gather Merge, Nested Loop, Seq Scan, Sort.
`postgresql-A-Q2_WM4MB.json`: nodo raíz Limit, 357.204 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-A-Q2_WM64MB.json`: nodo raíz Limit, 435.769 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-C-Q1.json`: nodo raíz Aggregate, 9123.116 ms, filas 30.0, temp leído/escrito 190038/190265 bloques; nodos Aggregate, Function Scan, Gather Merge, Incremental Sort, Nested Loop, Seq Scan, Sort.
`postgresql-C-Q2_WM4MB.json`: nodo raíz Limit, 1886.319 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.
`postgresql-C-Q2_WM64MB.json`: nodo raíz Limit, 1040.508 ms, filas 1000.0, temp leído/escrito 0/0 bloques; nodos Gather Merge, Limit, Seq Scan, Sort.

## 6. Interpretación de M1, M2 y M3

### M1. Latencia bajo límites

Para comparar latencia se mantienen fijos motor, consulta, perfil y concurrencia; los resúmenes generales por motor mezclan cargas distintas y no se usan para declarar un ganador. La matriz reduce CPU y memoria juntas, así que no separa el efecto causal de cada recurso.

| Motor | Perfil | Query | Clientes | QPS mediana | P95 ms | P99 ms | Estado de repeticiones |
|---|---|---|---:|---:|---:|---:|---|
| mongodb | PROFILE_A_BASELINE | Q1 | 1 | 0.57 | 1961.084 | 2242.086 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 10 | 0.933 | 11620.1 | 11895.429 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 50 | 0.827 | 64595.519 | 67179.313 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 1 | 1.31 | 998.489 | 1214.82 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 10 | 3.46 | 3506.364 | 4176.671 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 50 | 3.303 | 18703.563 | 20920.201 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 1 | 1.97 | 591.216 | 656.023 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 10 | 3.597 | 3498.056 | 3973.824 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 50 | 2.197 | 27295.078 | 29697.057 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 1 | 0.463 | 2532.749 | 2742.96 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 10 | 0.487 | 32831.716 | 33760.72 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 50 | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 1 | 2.043 | 585.993 | 654.142 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 10 | 2.583 | 7602.736 | 8587.124 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 50 | 1.153 | 60897.879 | 63472.839 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 1 | 1.653 | 793.46 | 929.026 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 10 | 1.33 | 15206.486 | 16330.983 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 50 | 1.633 | 39708.284 | 41374.885 | ok:3 |

### M2. Buffers, spill y OOM

El CSV contiene `{'false': 157, 'true': 5}` valores de `disk_spill`. `status=oom` se usa para el OOMKill del contenedor; no se infiere OOM a partir de una consulta lenta.
Hay 7 corridas `error` y 21 corridas `oom`; consulta `logs/execution.log` para los detalles y evita usarlas como muestras de latencia o QPS.

### M3. Recursos por cada 1,000 documentos

Para mantener comparable el mismo contraste Q1/perfil A de la lectura aplicada, se resumen las concurrencias 1 y 10. CPU mediana por 1,000 documentos: MongoDB 0,006 s y PostgreSQL 0,014 s. RSS pico normalizado por 1,000 documentos del corpus: MongoDB 1,67 MiB y PostgreSQL 0,59 MiB.
En este indicador PostgreSQL mantiene menos RSS residente, pero consume más CPU y presenta más latencia y spill. La combinación es compatible con un intercambio entre memoria residente y trabajo temporal; no prueba que el spill explique por sí solo la diferencia. La normalización de RSS divide el pico entre el tamaño del corpus y no equivale a memoria asignada a cada documento.

## 7. Recomendaciones técnicas para despliegues documentales en la nube

1. Interpretar latencia y QPS solo junto al estado, cobertura de telemetría y evidencia de spill de cada repetición.
2. Considerar los resultados de este host como comparativos del entorno medido; repetir en hardware aislado antes de dimensionar producción.
3. Mantener imágenes, semilla, SHA-256 del dataset, límites efectivos y planes junto con el CSV para conservar reproducibilidad.

## Artefactos de trazabilidad

- CSV de matriz: `benchmark_results_run2_fixed.csv`.
- Métricas auxiliares M3: `benchmark_results_run2_fixed_extra_metrics.csv` (si está presente).
- Metadatos: `run_metadata.json`; ejecución: `logs/execution.log`.
- Planes: `plans/`; figuras SVG: `figures/`.
