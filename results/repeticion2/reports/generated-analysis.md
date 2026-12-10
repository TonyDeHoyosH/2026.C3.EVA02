# Informe de métricas: MongoDB frente a PostgreSQL JSONB

## 1. Especificaciones del host y del entorno Docker

- Host visible desde WSL: `Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43`; kernel `6.18.58.1-microsoft-standard-WSL2`.
- CPU lógico visible: 12; memoria: `{'MemTotal': 8165015552, 'MemAvailable': 7085740032}`.
- Motores declarados: MongoDB `mongo:9.0.8` y PostgreSQL `postgres:18.7`.
- Perfiles presentes en la matriz: PROFILE_A_BASELINE, PROFILE_B_MEDIUM, PROFILE_C_SEVERE.
- Instantánea de contenedores al cierre: mongodb-c, postgresql-c; no verifica límites efectivos por cada celda.
- Dataset: 500000 órdenes; SHA-256 `6f4b12211b37e449b686c6990211b7f7d25eb624f4624cb7129ecde1595ea3d2`.

## 2. Método de medición y verificación del baseline

Se usaron órdenes sintéticas determinísticas, las mismas consultas en ambos motores, tres perfiles de CPU/memoria y concurrencias de 1, 10 y 50. Cada celda tuvo tres repeticiones. Q2 se separó en `query_id` para distinguir allowDiskUse/work_mem sin cambiar las columnas del CSV.

La matriz completa tiene 162 filas (54 celdas × 3 repeticiones). El ciclo fue flush de caché, warmup 60 s, medición 300 s y cooldown 60 s.
El generador, runner y validador del esquema se conservan en este repositorio; el CSV de métricas permanece en el esquema fijo de 14 columnas.
El script `validate_equivalence.py` permite comparar los resultados de Q1 y Q2 en el perfil A, pero no se encontró una salida de esa validación en los artefactos de esta repetición. Por ello se describe el mismo corpus y la intención equivalente de las consultas, sin afirmar que una comprobación de igualdad de resultados haya quedado documentada.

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

En Q1, perfil A y concurrencia 1, MongoDB registró 0,570 QPS y P95 de 1.961,08 ms; PostgreSQL registró 0,463 QPS y P95 de 2.532,75 ms. A concurrencia 10, las P95 fueron 11.620,10 ms y 32.831,72 ms, respectivamente. En ambos puntos las tres repeticiones de cada motor terminaron `ok`; MongoDB mostró mayor throughput y menor latencia de cola.

Para MongoDB Q1, la P95 subió de 1.961,08 ms con un cliente a 64.595,52 ms con cincuenta; el throughput mediano pasó de 0,933 QPS con diez clientes a 0,827 QPS con cincuenta. El patrón apunta a acumulación de espera: más clientes no produjeron más consultas terminadas en la misma proporción.

En MongoDB Q2, las P95 de allowDiskUse apagado/encendido fueron 998,49/591,22 ms a concurrencia 1, 3.506,36/3.498,06 ms a 10 y 18.703,56/27.295,08 ms a 50. El sentido de la diferencia no se mantiene en todos los niveles; además, los planes capturados no indican spill en Q2. En este caso no aparece una mejora estable atribuible a permitir uso de disco.

Aplicación: para agregaciones sobre arreglos anidados similares a Q1, MongoDB es el punto de partida más favorable dentro del perfil base medido. Sin embargo, la P95 con cincuenta clientes aconseja limitar concurrencia o trasladar el cálculo a un proceso por lotes si la aplicación necesita responder rápidamente. PostgreSQL JSONB requiere revisar el costo de expansión y agregación, los temporales y el margen de memoria antes de exponer esta carga bajo límites estrechos.
Esta es una conclusión descriptiva del equipo, dataset, índices y planes ensayados. Como CPU y memoria disminuyeron a la vez entre perfiles, los datos no permiten aislar cuál de los dos recursos explica cada degradación.

## 4. Análisis gráfico

### Tiempo de respuesta que cubre al 99% de las consultas

![Tiempo de respuesta que cubre al 99% de las consultas de Q1, por concurrencia y perfil](../figures/p99-q1-vs-concurrency.png)
### Q2: comparación de las configuraciones de memoria
La figura mantiene Q2 fija y compara cada ajuste dentro de su motor y perfil. Los resultados resumen las repeticiones válidas; en PostgreSQL C todas las variantes terminaron en OOM, así que se indica ese estado sin inventar latencias.
![Q2: latencia que cubre al 99% de las consultas, por motor, perfil y configuración](../figures/q2-latency-by-profile.png)

### Throttling frente a throughput

![Throttling CFS de Q1 frente a QPS](../figures/cfs-q1-vs-qps.png)

### RSS frente a concurrencia

![RSS de Q1 por concurrencia y perfil](../figures/rss-q1-vs-concurrency.png)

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

Cada celda resume la mediana de las tres repeticiones que terminaron como `ok` o `spill`. La columna Mediana indica el tiempo central de respuesta; las columnas 95% y 99% indican el tiempo en que terminó ese porcentaje de consultas o menos. Los valores están en milisegundos.

| Motor | Perfil | Query | Clientes | QPS mediana | Mediana ms | Hasta 95% ms | Hasta 99% ms | Estado de repeticiones |
|---|---|---|---:|---:|---:|---:|---:|---|
| mongodb | PROFILE_A_BASELINE | Q1 | 1 | 0,570 | 1.721,268 | 1.961,084 | 2.242,086 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 10 | 0,933 | 10.506,080 | 11.620,100 | 11.895,429 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q1 | 50 | 0,827 | 57.531,800 | 64.595,519 | 67.179,313 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 1 | 1,310 | 752,250 | 998,489 | 1.214,820 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 10 | 3,460 | 2.824,937 | 3.506,364 | 4.176,671 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_OFF | 50 | 3,303 | 14.798,760 | 18.703,563 | 20.920,201 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 1 | 1,970 | 495,556 | 591,216 | 656,023 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 10 | 3,597 | 2.614,845 | 3.498,056 | 3.973,824 | ok:3 |
| mongodb | PROFILE_A_BASELINE | Q2_DISK_ON | 50 | 2,197 | 22.101,817 | 27.295,078 | 29.697,057 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 1 | 0,347 | 2.850,566 | 3.241,195 | 3.441,928 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 10 | 0,457 | 20.700,712 | 26.392,518 | 27.012,223 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q1 | 50 | 0,333 | 121.408,465 | 137.419,171 | 140.599,687 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 1 | 0,367 | 2.771,198 | 3.413,252 | 3.644,056 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 10 | 0,633 | 15.102,254 | 17.492,117 | 17.803,205 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_OFF | 50 | 0,497 | 92.200,770 | 113.497,380 | 118.103,826 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 1 | 0,330 | 2.976,313 | 3.511,917 | 3.833,265 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 10 | 0,633 | 15.234,518 | 17.393,507 | 17.589,238 | ok:3 |
| mongodb | PROFILE_B_MEDIUM | Q2_DISK_ON | 50 | 0,500 | 67.595,540 | 110.008,506 | 116.400,184 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 1 | 0,283 | 3.638,246 | 4.406,930 | 4.980,083 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 10 | 0,180 | 50.005,133 | 53.601,548 | 57.095,156 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q1 | 50 | 0,167 | 256.499,282 | 286.537,595 | 296.994,583 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 1 | 0,077 | 13.061,736 | 14.210,679 | 14.943,732 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 10 | 0,133 | 65.693,418 | 69.699,249 | 69.700,799 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_OFF | 50 | 0,167 | 182.014,376 | 182.119,624 | 182.212,387 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 1 | 0,073 | 12.895,574 | 14.348,488 | 14.998,484 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 10 | 0,133 | 65.003,572 | 75.509,596 | 75.510,450 | ok:3 |
| mongodb | PROFILE_C_SEVERE | Q2_DISK_ON | 50 | 0,167 | 175.082,262 | 175.185,606 | 175.255,066 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 1 | 0,463 | 2.107,490 | 2.532,749 | 2.742,960 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 10 | 0,487 | 12.995,973 | 32.831,716 | 33.760,720 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q1 | 50 | — | — | — | — | error:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 1 | 2,043 | 478,659 | 585,993 | 654,142 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 10 | 2,583 | 2.877,186 | 7.602,736 | 8.587,124 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM4MB | 50 | 1,153 | 43.180,513 | 60.897,879 | 63.472,839 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 1 | 1,653 | 589,463 | 793,460 | 929,026 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 10 | 1,330 | 6.098,717 | 15.206,486 | 16.330,983 | ok:3 |
| postgresql | PROFILE_A_BASELINE | Q2_WM64MB | 50 | 1,633 | 31.410,477 | 39.708,284 | 41.374,885 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 1 | 0,383 | 2.535,682 | 2.987,090 | 3.797,375 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 10 | 0,347 | 22.296,995 | 45.186,781 | 47.154,718 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q1 | 50 | — | — | — | — | error:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 1 | 1,607 | 599,941 | 762,093 | 881,993 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 10 | 1,397 | 5.695,796 | 11.994,413 | 12.701,938 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM4MB | 50 | 1,310 | 40.434,508 | 46.100,126 | 50.537,573 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 1 | 1,643 | 595,960 | 723,016 | 803,753 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 10 | 1,403 | 5.777,762 | 11.999,343 | 12.607,788 | ok:3 |
| postgresql | PROFILE_B_MEDIUM | Q2_WM64MB | 50 | 1,323 | 40.302,250 | 45.993,830 | 49.419,157 | ok:3 |
| postgresql | PROFILE_C_SEVERE | Q1 | 1 | 0,050 | 18.227,791 | 31.915,776 | 31.915,776 | spill:3 |
| postgresql | PROFILE_C_SEVERE | Q1 | 10 | 0,010 | 288.726,574 | 289.680,492 | 289.680,492 | spill:2, error:1 |
| postgresql | PROFILE_C_SEVERE | Q1 | 50 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 1 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 10 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM4MB | 50 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 1 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 10 | — | — | — | — | oom:3 |
| postgresql | PROFILE_C_SEVERE | Q2_WM64MB | 50 | — | — | — | — | oom:3 |

### M2. Buffers, spill y OOM

El CSV contiene `{'false': 157, 'true': 5}` valores de `disk_spill`. `status=oom` se usa para el OOMKill del contenedor; no se infiere OOM a partir de una consulta lenta.
Hay 7 corridas `error` y 21 corridas `oom`; consulta `logs/execution.log` para los detalles y evita usarlas como muestras de latencia o QPS.
Prometheus/cAdvisor entregó telemetría observada en 134 de 162 filas auxiliares; las restantes se marcaron incompletas y coinciden con las 21 OOM. La serie CFS es el incremento del contador durante la ventana; no equivale a latencia ni a porcentaje de CPU.

### M3. Recursos por cada 1,000 documentos

Para que M3 no se reduzca al perfil base, la siguiente tabla resume Q1 en A/B/C. `CPU s/1k` proviene del CSV auxiliar y se normaliza por documentos procesados; `RSS pico` es la mediana del máximo RSS guardado en el CSV principal. La última columna conserva el denominador real del campo auxiliar.

| Perfil | Motor | Filas con telemetría | CPU s/1k procesados | RSS pico mediano (MiB) | RSS MiB/1k órdenes del corpus |
|---|---|---:|---:|---:|---:|
| PROFILE_A_BASELINE | mongodb | 9 | 0,0090 | 860,25 | 1,720 |
| PROFILE_A_BASELINE | postgresql | 6 | 0,0145 | 295,65 | 0,591 |
| PROFILE_B_MEDIUM | mongodb | 9 | 0,0090 | 864,97 | 1,730 |
| PROFILE_B_MEDIUM | postgresql | 6 | 0,0115 | 294,42 | 0,589 |
| PROFILE_C_SEVERE | mongodb | 9 | 0,0110 | 663,60 | 1,327 |
| PROFILE_C_SEVERE | postgresql | 5 | 0,0200 | 102,76 | 0,206 |

El campo RSS normalizado divide el pico entre el tamaño fijo del corpus (500,000 órdenes), no entre el trabajo completado en esa fila. Por eso se conserva también RSS pico y no se presenta la normalización como una medición distinta de la guardada. A y B tienen seis observaciones PostgreSQL válidas por los errores en C=50; C tiene cinco por el error en C=10 y los OOM en C=50.

## 7. Recomendaciones técnicas para despliegues documentales en la nube

1. Interpretar latencia y QPS solo junto al estado, cobertura de telemetría y evidencia de spill de cada repetición.
2. Considerar los resultados de este host como comparativos del entorno medido; repetir en hardware aislado antes de dimensionar producción.
3. Mantener imágenes, semilla, SHA-256 del dataset, límites efectivos y planes junto con el CSV para conservar reproducibilidad.

## Artefactos de trazabilidad

- CSV de matriz: `benchmark_results_run2_fixed.csv`.
- Métricas auxiliares M3: `benchmark_results_run2_fixed_extra_metrics.csv` (si está presente).
- Metadatos: `run_metadata.json`; ejecución: `logs/execution.log`.
- Planes: `plans/`; figuras SVG: `figures/`.
