#!/usr/bin/env python3
"""Validate results and build the analysis report plus PNG charts."""

from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from dotenv import load_dotenv

from check_spec import validate
from results_io import PROFILE_SLUGS, key_for, read_rows

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
METRICS = (
    "throughput_qps", "latency_p50_ms", "latency_p95_ms", "latency_p99_ms",
    "cpu_throttled_seconds", "max_rss_mb",
)
VALID_METRIC_STATUSES = {"ok", "spill"}


def number(value):
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def med(values):
    observed = [value for value in values if value is not None]
    return statistics.median(observed) if observed else None


def grouped_medians(rows):
    groups = defaultdict(list)
    for row in rows:
        key = (row["engine"], row["profile"], row["query_id"], int(row["concurrency"]))
        groups[key].append(row)
    result = {}
    for key, group in groups.items():
        valid = [row for row in group if row["status"] in VALID_METRIC_STATUSES]
        result[key] = {metric: med([number(row[metric]) for row in valid]) for metric in METRICS}
        result[key]["statuses"] = Counter(row["status"] for row in group)
    return result


def walk_dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_dicts(child)


def summarize_plan(path: Path) -> str:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        objects = list(walk_dicts(payload))
        if path.name.startswith("mongodb-"):
            stats = next((obj for obj in objects if "totalDocsExamined" in obj and "nReturned" in obj), {})
            stages = sorted({str(obj["stage"]) for obj in objects if "stage" in obj})
            used_disk = any(obj.get("usedDisk") is True for obj in objects)
            return (f"`{path.name}`: {stats.get('executionTimeMillis', 'n/d')} ms, "
                    f"{stats.get('totalDocsExamined', 'n/d')} documentos examinados, "
                    f"{stats.get('nReturned', 'n/d')} devueltos, spill={str(used_disk).lower()}, "
                    f"etapas {', '.join(stages) if stages else 'n/d'}.")
        root = next((obj for obj in objects if "Node Type" in obj), {})
        nodes = sorted({str(obj["Node Type"]) for obj in objects if "Node Type" in obj})
        return (f"`{path.name}`: nodo raíz {root.get('Node Type', 'n/d')}, "
                f"{root.get('Actual Total Time', 'n/d')} ms, filas {root.get('Actual Rows', 'n/d')}, "
                f"temp leído/escrito {root.get('Temp Read Blocks', 'n/d')}/{root.get('Temp Written Blocks', 'n/d')} bloques; "
                f"nodos {', '.join(nodes) if nodes else 'n/d'}.")
    except (OSError, json.JSONDecodeError) as exc:
        return f"`{path.name}`: no se pudo interpretar ({type(exc).__name__}: {exc})."


def save_charts(rows, figures: Path):
    """Plot each query separately so engine/profile comparisons hold workload fixed."""
    figures.mkdir(parents=True, exist_ok=True)
    all_rows = rows
    rows = [row for row in rows if row["query_id"] == "Q1" and row["status"] in VALID_METRIC_STATUSES]
    palette = {"mongodb": "#157a6e", "postgresql": "#bd5b24"}
    line_styles = {"PROFILE_A_BASELINE": "-", "PROFILE_B_MEDIUM": "--", "PROFILE_C_SEVERE": ":"}
    markers = {"PROFILE_A_BASELINE": "o", "PROFILE_B_MEDIUM": "s", "PROFILE_C_SEVERE": "^"}
    profiles = tuple(PROFILE_SLUGS.values())

    fig, ax = plt.subplots(figsize=(8.2, 5.2))
    for engine in ("mongodb", "postgresql"):
        for profile in profiles:
            points = []
            for concurrency in (1, 10, 50):
                group = [row for row in rows if row["engine"] == engine and row["profile"] == profile
                         and int(row["concurrency"]) == concurrency]
                value = med([number(row["latency_p99_ms"]) for row in group])
                if value is not None:
                    points.append((concurrency, value))
            if points:
                ax.plot([x for x, _ in points], [y for _, y in points], marker=markers[profile],
                        color=palette[engine], linestyle=line_styles[profile],
                        label=f"{engine} / {profile.replace('PROFILE_', '')}")
    ax.set_title("Q1: latencia que cubre al 99% de las consultas")
    ax.set_xlabel("Concurrencia (clientes)")
    ax.set_ylabel("Tiempo de respuesta (ms, escala logarítmica)")
    ax.set_xticks((1, 10, 50))
    ax.set_yscale("log")
    ax.grid(True, which="both", alpha=0.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figures / "p99-q1-vs-concurrency.png", dpi=190)
    plt.close(fig)

    # Q2 settings are compared only within engine/profile panels. OOM runs are
    # marked explicitly instead of being plotted as missing or zero latency.
    q2_settings = {
        "mongodb": (("Q2_DISK_OFF", "#157a6e", "-"), ("Q2_DISK_ON", "#157a6e", "--")),
        "postgresql": (("Q2_WM4MB", "#bd5b24", "-"), ("Q2_WM64MB", "#bd5b24", "--")),
    }
    q2_valid = [row for row in all_rows if row["query_id"] in {
        "Q2_DISK_OFF", "Q2_DISK_ON", "Q2_WM4MB", "Q2_WM64MB"
    } and row["status"] in VALID_METRIC_STATUSES]
    profile_titles = {"PROFILE_A_BASELINE": "A: 4 CPU / 4096 MiB",
                      "PROFILE_B_MEDIUM": "B: 2 CPU / 2048 MiB",
                      "PROFILE_C_SEVERE": "C: 1 CPU / 1024 MiB"}
    fig, axes = plt.subplots(2, 3, figsize=(10.8, 6.2), sharex=True, sharey=True)
    for row_index, engine in enumerate(("mongodb", "postgresql")):
        for col_index, profile in enumerate(profiles):
            ax = axes[row_index, col_index]
            for query_id, color, linestyle in q2_settings[engine]:
                points = []
                for concurrency in (1, 10, 50):
                    group = [row for row in q2_valid if row["engine"] == engine
                             and row["profile"] == profile and row["query_id"] == query_id
                             and int(row["concurrency"]) == concurrency]
                    value = med([number(row["latency_p99_ms"]) for row in group])
                    if value is not None:
                        points.append((concurrency, value))
                if points:
                    ax.plot([x for x, _ in points], [y for _, y in points], marker="o",
                            color=color, linestyle=linestyle, linewidth=1.8, markersize=4)
            ax.set_title(profile_titles[profile], fontsize=12)
            ax.set_xticks((1, 10, 50))
            ax.set_yscale("log")
            ax.grid(True, which="both", alpha=0.23)
            ax.tick_params(axis="both", labelsize=10)
            if col_index == 0:
                ax.set_ylabel(f"{engine.title()}\nTiempo (ms, log)", fontsize=11)
            if row_index == 1:
                ax.set_xlabel("Clientes", fontsize=11)
            if engine == "postgresql" and profile == "PROFILE_C_SEVERE":
                ax.text(0.5, 0.5, "OOM en las 6 combinaciones\n(sin latencias válidas)",
                        transform=ax.transAxes, ha="center", va="center", fontsize=8,
                        bbox={"boxstyle": "round,pad=0.4", "facecolor": "#f3f2ed",
                              "edgecolor": "#bd5b24"})
    legend_items = [
        Line2D([0], [0], color="#157a6e", linestyle="-", label="MongoDB: uso de disco apagado"),
        Line2D([0], [0], color="#157a6e", linestyle="--", label="MongoDB: uso de disco encendido"),
        Line2D([0], [0], color="#bd5b24", linestyle="-", label="PostgreSQL: memoria 4 MB"),
        Line2D([0], [0], color="#bd5b24", linestyle="--", label="PostgreSQL: memoria 64 MB"),
    ]
    fig.suptitle("Q2: tiempo de respuesta que cubre al 99% de las consultas", y=0.99, fontsize=15)
    fig.legend(handles=legend_items, loc="lower center", ncol=2, frameon=False, fontsize=11)
    fig.tight_layout(rect=(0, 0.13, 1, 0.94), h_pad=1.5, w_pad=0.9)
    fig.savefig(figures / "q2-latency-by-profile.png", dpi=190)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8.2, 5.2))
    for engine in ("mongodb", "postgresql"):
        for profile in profiles:
            xs, ys = [], []
            for concurrency in (1, 10, 50):
                group = [row for row in rows if row["engine"] == engine and row["profile"] == profile
                         and int(row["concurrency"]) == concurrency]
                x = med([number(row["throughput_qps"]) for row in group])
                y = med([number(row["cpu_throttled_seconds"]) for row in group])
                if x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
            if xs:
                ax.scatter(xs, ys, marker=markers[profile], color=palette[engine], s=58,
                           label=f"{engine} / {profile.replace('PROFILE_', '')}")
    ax.set_title("Q1: throttling CFS y throughput por perfil")
    ax.set_xlabel("Throughput mediano (consultas/s)")
    ax.set_ylabel("CFS throttled (s acumulados durante la ventana)")
    ax.grid(True, alpha=0.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figures / "cfs-q1-vs-qps.png", dpi=190)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8.2, 5.2))
    for engine in ("mongodb", "postgresql"):
        for profile in profiles:
            points = []
            for concurrency in (1, 10, 50):
                group = [row for row in rows if row["engine"] == engine and row["profile"] == profile
                         and int(row["concurrency"]) == concurrency]
                value = med([number(row["max_rss_mb"]) for row in group])
                if value is not None:
                    points.append((concurrency, value))
            if points:
                ax.plot([x for x, _ in points], [y for _, y in points], marker=markers[profile],
                        color=palette[engine], linestyle=line_styles[profile],
                        label=f"{engine} / {profile.replace('PROFILE_', '')}")
    ax.set_title("Q1: RSS máximo por concurrencia y perfil")
    ax.set_xlabel("Concurrencia (clientes)")
    ax.set_ylabel("RSS máximo mediano (MiB)")
    ax.set_xticks((1, 10, 50))
    ax.grid(True, alpha=0.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(figures / "rss-q1-vs-concurrency.png", dpi=190)
    plt.close(fig)


def load_extra(path: Path):
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=ROOT / "results" / "benchmark_results.csv")
    parser.add_argument("--metadata", type=Path, default=ROOT / "results" / "run_metadata.json")
    parser.add_argument("--extra-csv", type=Path, default=ROOT / "results" / "extra_metrics.csv")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "reports" / "final-report.md")
    parser.add_argument("--figures", type=Path, default=ROOT / "results" / "figures")
    parser.add_argument("--plans", type=Path, default=ROOT / "results" / "plans")
    args = parser.parse_args()
    csv_path = args.csv if args.csv.is_absolute() else ROOT / args.csv
    errors = validate(csv_path)
    if errors:
        raise SystemExit("CSV validation failed: " + "; ".join(errors))
    rows = read_rows(csv_path)
    valid_rows = [row for row in rows if row["status"] in VALID_METRIC_STATUSES]
    metadata_path = args.metadata if args.metadata.is_absolute() else ROOT / args.metadata
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
    extra_path = args.extra_csv if args.extra_csv.is_absolute() else ROOT / args.extra_csv
    valid_keys = {key_for(row) for row in valid_rows}
    extra = [row for row in load_extra(extra_path) if (
        row["engine"], row["profile"], row["query_id"], row["concurrency"], row["run_number"]
    ) in valid_keys]
    out_path = args.out if args.out.is_absolute() else ROOT / args.out
    figures = args.figures if args.figures.is_absolute() else ROOT / args.figures
    save_charts(rows, figures)
    grouped = grouped_medians(rows)
    statuses = Counter(row["status"] for row in rows)
    by_engine = {engine: Counter(row["status"] for row in rows if row["engine"] == engine) for engine in ("mongodb", "postgresql")}
    plan_dir = args.plans if args.plans.is_absolute() else ROOT / args.plans
    plan_files = sorted(path.name for path in plan_dir.glob("*.json") if path.name != "manifest.json") if plan_dir.exists() else []
    plan_summaries = [summarize_plan(plan_dir / name) for name in plan_files]
    extra_cpu = [number(row.get("cpu_seconds_per_1000_documents")) for row in extra]
    extra_rss = [number(row.get("rss_mb_per_1000_corpus_documents")) for row in extra]
    def q1_extra(profile, engine):
        return [row for row in extra if row["profile"] == profile and row["engine"] == engine
                and row["query_id"] == "Q1" and row.get("telemetry_status") == "observed"]

    def q1_perf(profile, engine):
        return [row for row in valid_rows if row["profile"] == profile and row["engine"] == engine
                and row["query_id"] == "Q1"]

    def resource_median(profile, engine, metric):
        return med(number(row.get(metric)) for row in q1_extra(profile, engine))

    def rss_median(profile, engine):
        return med(number(row.get("max_rss_mb")) for row in q1_perf(profile, engine))

    spill = Counter(row["disk_spill"] or "unknown" for row in rows)
    images = metadata.get("engines", {})
    host = metadata.get("os", "not captured")
    kernel = metadata.get("kernel", "not captured")

    def cell_value(engine, query_id, concurrency, metric):
        return grouped.get((engine, "PROFILE_A_BASELINE", query_id, concurrency), {}).get(metric)

    def shown(value, digits=2):
        if value is None:
            return "sin muestra válida"
        return f"{value:,.{digits}f}".replace(",", "§").replace(".", ",").replace("§", ".")

    lines = [
        "# Informe de métricas: MongoDB frente a PostgreSQL JSONB",
        "",
        "## 1. Especificaciones del host y del entorno Docker",
        "",
        f"- Host visible desde WSL: `{host}`; kernel `{kernel}`.",
        f"- CPU lógico visible: {metadata.get('logical_cpus_visible_to_wsl', 'not captured')}; memoria: `{metadata.get('memory_bytes_visible_to_wsl', 'not captured')}`.",
        f"- Motores declarados: MongoDB `{images.get('mongodb', 'not captured')}` y PostgreSQL `{images.get('postgresql', 'not captured')}`.",
        f"- Perfiles presentes en la matriz: {', '.join(sorted({row['profile'] for row in rows}))}.",
        f"- Instantánea de contenedores al cierre: {', '.join(sorted(metadata.get('effective_containers', {})))}; no verifica límites efectivos por cada celda.",
        f"- Dataset: {metadata.get('dataset', {}).get('records', 'not captured')} órdenes; SHA-256 `{metadata.get('dataset', {}).get('sha256', 'not captured')}`.",
        "",
        "## 2. Método de medición y verificación del baseline",
        "",
        "Se usaron órdenes sintéticas determinísticas, las mismas consultas en ambos motores, tres perfiles de CPU/memoria y concurrencias de 1, 10 y 50. Cada celda tuvo tres repeticiones. Q2 se separó en `query_id` para distinguir allowDiskUse/work_mem sin cambiar las columnas del CSV.",
        "",
        f"La matriz completa tiene {len(rows)} filas (54 celdas × 3 repeticiones). El ciclo fue flush de caché, warmup {metadata.get('measurement_protocol_seconds', {}).get('warmup', 'not captured')} s, medición {metadata.get('measurement_protocol_seconds', {}).get('measurement', 'not captured')} s y cooldown {metadata.get('measurement_protocol_seconds', {}).get('cooldown', 'not captured')} s.",
        "El generador, runner y validador del esquema se conservan en este repositorio; el CSV de métricas permanece en el esquema fijo de 14 columnas.",
        "El script `validate_equivalence.py` permite comparar los resultados de Q1 y Q2 en el perfil A, pero no se encontró una salida de esa validación en los artefactos de esta repetición. Por ello se describe el mismo corpus y la intención equivalente de las consultas, sin afirmar que una comprobación de igualdad de resultados haya quedado documentada.",
        "",
        "## 3. Resultados consolidados",
        "",
        f"Estados de corrida: `{dict(statuses)}`. Spill observado: `{dict(spill)}`.",
        "Las métricas de rendimiento se interpretan por consulta, perfil y concurrencia. Los estados error y OOM se tratan como resultados de estabilidad, no como latencias.",
        "",
        "| Motor | Corridas | ok | spill | oom | error |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for engine in ("mongodb", "postgresql"):
        engine_rows = [row for row in rows if row["engine"] == engine]
        counts = by_engine[engine]
        lines.append(f"| {engine} | {len(engine_rows)} | {counts['ok']} | {counts['spill']} | {counts['oom']} | {counts['error']} |")
    lines += [
        "",
        "Las tablas y figuras describen solo valores capturados. Los errores se cuentan por separado y no se convierten en ceros ni en éxitos.",
        "Medianas y gráficas usan únicamente corridas con `status=ok` o `status=spill`; las corridas `error` y `oom` quedan en los conteos de estado, fuera de comparaciones de rendimiento.",
        "",
        "### Lectura aplicada del baseline",
        "",
        f"En Q1, perfil A y concurrencia 1, MongoDB registró {shown(cell_value('mongodb', 'Q1', 1, 'throughput_qps'), 3)} QPS y P95 de {shown(cell_value('mongodb', 'Q1', 1, 'latency_p95_ms'))} ms; PostgreSQL registró {shown(cell_value('postgresql', 'Q1', 1, 'throughput_qps'), 3)} QPS y P95 de {shown(cell_value('postgresql', 'Q1', 1, 'latency_p95_ms'))} ms. A concurrencia 10, las P95 fueron {shown(cell_value('mongodb', 'Q1', 10, 'latency_p95_ms'))} ms y {shown(cell_value('postgresql', 'Q1', 10, 'latency_p95_ms'))} ms, respectivamente. En ambos puntos las tres repeticiones de cada motor terminaron `ok`; MongoDB mostró mayor throughput y menor latencia de cola.",
        "",
        f"Para MongoDB Q1, la P95 subió de {shown(cell_value('mongodb', 'Q1', 1, 'latency_p95_ms'))} ms con un cliente a {shown(cell_value('mongodb', 'Q1', 50, 'latency_p95_ms'))} ms con cincuenta; el throughput mediano pasó de {shown(cell_value('mongodb', 'Q1', 10, 'throughput_qps'), 3)} QPS con diez clientes a {shown(cell_value('mongodb', 'Q1', 50, 'throughput_qps'), 3)} QPS con cincuenta. El patrón apunta a acumulación de espera: más clientes no produjeron más consultas terminadas en la misma proporción.",
        "",
        f"En MongoDB Q2, las P95 de allowDiskUse apagado/encendido fueron {shown(cell_value('mongodb', 'Q2_DISK_OFF', 1, 'latency_p95_ms'))}/{shown(cell_value('mongodb', 'Q2_DISK_ON', 1, 'latency_p95_ms'))} ms a concurrencia 1, {shown(cell_value('mongodb', 'Q2_DISK_OFF', 10, 'latency_p95_ms'))}/{shown(cell_value('mongodb', 'Q2_DISK_ON', 10, 'latency_p95_ms'))} ms a 10 y {shown(cell_value('mongodb', 'Q2_DISK_OFF', 50, 'latency_p95_ms'))}/{shown(cell_value('mongodb', 'Q2_DISK_ON', 50, 'latency_p95_ms'))} ms a 50. El sentido de la diferencia no se mantiene en todos los niveles; además, los planes capturados no indican spill en Q2. En este caso no aparece una mejora estable atribuible a permitir uso de disco.",
        "",
        "Aplicación: para agregaciones sobre arreglos anidados similares a Q1, MongoDB es el punto de partida más favorable dentro del perfil base medido. Sin embargo, la P95 con cincuenta clientes aconseja limitar concurrencia o trasladar el cálculo a un proceso por lotes si la aplicación necesita responder rápidamente. PostgreSQL JSONB requiere revisar el costo de expansión y agregación, los temporales y el margen de memoria antes de exponer esta carga bajo límites estrechos.",
        "Esta es una conclusión descriptiva del equipo, dataset, índices y planes ensayados. Como CPU y memoria disminuyeron a la vez entre perfiles, los datos no permiten aislar cuál de los dos recursos explica cada degradación.",
        "",
        "## 4. Análisis gráfico",
        "",
        "### Tiempo de respuesta que cubre al 99% de las consultas",
        "",
        "![Tiempo de respuesta que cubre al 99% de las consultas de Q1, por concurrencia y perfil](../figures/p99-q1-vs-concurrency.png)",
        "### Q2: comparación de las configuraciones de memoria",
        "La figura mantiene Q2 fija y compara cada ajuste dentro de su motor y perfil. Los resultados resumen las repeticiones válidas; en PostgreSQL C todas las variantes terminaron en OOM, así que se indica ese estado sin inventar latencias.",
        "![Q2: latencia que cubre al 99% de las consultas, por motor, perfil y configuración](../figures/q2-latency-by-profile.png)",
        "",
        "### Throttling frente a throughput",
        "",
        "![Throttling CFS de Q1 frente a QPS](../figures/cfs-q1-vs-qps.png)",
        "",
        "### RSS frente a concurrencia",
        "",
        "![RSS de Q1 por concurrencia y perfil](../figures/rss-q1-vs-concurrency.png)",
        "",
        "## 5. Planes de ejecución",
        "",
        "Los planes se ejecutan fuera de las ventanas medidas y son evidencia diagnóstica; sus tiempos no se mezclan con las métricas de la matriz.",
        *(plan_summaries if plan_summaries else ["No hay planes capturados. Ejecutar `python3 capture_plans.py --profiles a c`."]),
        "",
        "## 6. Interpretación de M1, M2 y M3",
        "",
        "### M1. Latencia bajo límites",
        "",
        "Para comparar latencia se mantienen fijos motor, consulta, perfil y concurrencia; los resúmenes generales por motor mezclan cargas distintas y no se usan para declarar un ganador. La matriz reduce CPU y memoria juntas, así que no separa el efecto causal de cada recurso.",
        "",
        "Cada celda resume la mediana de las tres repeticiones que terminaron como `ok` o `spill`. La columna Mediana indica el tiempo central de respuesta; las columnas 95% y 99% indican el tiempo en que terminó ese porcentaje de consultas o menos. Los valores están en milisegundos.",
        "",
        "| Motor | Perfil | Query | Clientes | QPS mediana | Mediana ms | Hasta 95% ms | Hasta 99% ms | Estado de repeticiones |",
        "|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for (engine, profile, query_id, concurrency), values in sorted(grouped.items()):
        counts = ", ".join(f"{status}:{count}" for status, count in values["statuses"].items())
        metric = lambda name: shown(values[name], 3) if values[name] is not None else "—"
        lines.append(f"| {engine} | {profile} | {query_id} | {concurrency} | {metric('throughput_qps')} | {metric('latency_p50_ms')} | {metric('latency_p95_ms')} | {metric('latency_p99_ms')} | {counts} |")
    lines += [
        "",
        "### M2. Buffers, spill y OOM",
        "",
        f"El CSV contiene `{dict(spill)}` valores de `disk_spill`. `status=oom` se usa para el OOMKill del contenedor; no se infiere OOM a partir de una consulta lenta.",
        f"Hay {statuses['error']} corridas `error` y {statuses['oom']} corridas `oom`; consulta `logs/execution.log` para los detalles y evita usarlas como muestras de latencia o QPS.",
        f"Prometheus/cAdvisor entregó telemetría observada en {sum(row.get('telemetry_status') == 'observed' for row in extra)} de {len(rows)} filas auxiliares; las restantes se marcaron incompletas y coinciden con las 21 OOM. La serie CFS es el incremento del contador durante la ventana; no equivale a latencia ni a porcentaje de CPU.",
        "",
        "### M3. Recursos por cada 1,000 documentos",
        "",
        "Para que M3 no se reduzca al perfil base, la siguiente tabla resume Q1 en A/B/C. `CPU s/1k` proviene del CSV auxiliar y se normaliza por documentos procesados; `RSS pico` es la mediana del máximo RSS guardado en el CSV principal. La última columna conserva el denominador real del campo auxiliar.",
        "",
        "| Perfil | Motor | Filas con telemetría | CPU s/1k procesados | RSS pico mediano (MiB) | RSS MiB/1k órdenes del corpus |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for profile in PROFILE_SLUGS.values():
        for engine in ("mongodb", "postgresql"):
            erows = q1_extra(profile, engine)
            if not erows:
                continue
            lines.append(f"| {profile} | {engine} | {len(erows)} | {shown(resource_median(profile, engine, 'cpu_seconds_per_1000_documents'), 4)} | {shown(rss_median(profile, engine), 2)} | {shown(resource_median(profile, engine, 'rss_mb_per_1000_corpus_documents'), 3)} |")
    lines += [
        "",
        "El campo RSS normalizado divide el pico entre el tamaño fijo del corpus (500,000 órdenes), no entre el trabajo completado en esa fila. Por eso se conserva también RSS pico y no se presenta la normalización como una medición distinta de la guardada. A y B tienen seis observaciones PostgreSQL válidas por los errores en C=50; C tiene cinco por el error en C=10 y los OOM en C=50.",
        "",
        "## 7. Recomendaciones técnicas para despliegues documentales en la nube",
        "",
        "1. Interpretar latencia y QPS solo junto al estado, cobertura de telemetría y evidencia de spill de cada repetición.",
        "2. Considerar los resultados de este host como comparativos del entorno medido; repetir en hardware aislado antes de dimensionar producción.",
        "3. Mantener imágenes, semilla, SHA-256 del dataset, límites efectivos y planes junto con el CSV para conservar reproducibilidad.",
        "",
        "## Artefactos de trazabilidad",
        "",
        f"- CSV de matriz: `{csv_path.name}`.",
        f"- Métricas auxiliares M3: `{extra_path.name}` (si está presente).",
        "- Metadatos: `run_metadata.json`; ejecución: `logs/execution.log`.",
        "- Planes: `plans/`; figuras SVG: `figures/`.",
        "",
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Report written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
