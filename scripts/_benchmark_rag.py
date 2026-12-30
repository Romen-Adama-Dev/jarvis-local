"""Evaluación del RAG con documentos ficticios y preguntas etiquetadas
(docs/EVALUACION-RAG.md). Lo lanza scripts/benchmark-rag, que le deja un Qdrant temporal.

Indexa docs/benchmarks/casos/corpus/ con el mismo troceado, embeddings y búsqueda que la API,
responde las preguntas de un conjunto de casos/ (--conjunto) con HybridRagOrchestrator y mide la
recuperación, las respuestas, la abstención y la fidelidad. Guarda un JSON en
docs/benchmarks/ y actualiza la tabla de docs/EVALUACION-RAG.md.
"""

import argparse
import asyncio
import datetime
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

import httpx
from qdrant_client import AsyncQdrantClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packages.documents.parsers import parse_document  # noqa: E402
from packages.inference.base import ChatMessage, Role  # noqa: E402
from packages.inference.ollama import OllamaProvider  # noqa: E402
from packages.inference.router import InferenceMode, InferenceRouter  # noqa: E402
from packages.rag.chunking import chunk_blocks  # noqa: E402
from packages.rag.embeddings import DENSE_MODEL_NAME, FastEmbedProvider  # noqa: E402
from packages.rag.orchestrator import (  # noqa: E402
    HybridRagOrchestrator,
    RagAnswer,
    _build_context_block,
)
from packages.rag.reranker import RERANKER_MODEL_NAME, FastEmbedReranker  # noqa: E402
from packages.rag.store import (  # noqa: E402
    ChunkPoint,
    ensure_collection,
    new_point_id,
    upsert_chunks,
)
from scripts import _rag_metrics as metrics  # noqa: E402
from scripts._benchmark_jarvis import CASES, OLLAMA, primary_model, timing  # noqa: E402

COLLECTION = "evaluacion"
TOP_K = 8  # el de la API
CURRENT = "Híbrida + traducción + reranker (la actual)"
CUTS = (1, 3, 5, TOP_K)
DEFAULT_SET = "rag-ficticio"
DOC = ROOT / "docs" / "EVALUACION-RAG.md"
TABLE_START, TABLE_END = "<!-- benchmark-rag:inicio -->", "<!-- benchmark-rag:fin -->"
JUDGE_PROMPT = (
    "Revisas respuestas de un asistente. Recibes un contexto, una pregunta y una afirmación de "
    "la respuesta. Di si el contexto respalda la afirmación entera: cada dato que da tiene que "
    "estar en el contexto o deducirse directamente de él, con las mismas cifras, fechas y "
    "nombres. No cuenta que sea cierto fuera del contexto. El contexto puede estar en otro "
    "idioma. No juzgues si la afirmación contesta bien a la pregunta."
)
JUDGE_FORMAT = {
    "type": "object",
    "properties": {"respaldada": {"type": "boolean"}},
    "required": ["respaldada"],
}


async def index_corpus(client: AsyncQdrantClient, embeddings: FastEmbedProvider) -> int:
    """Mismos pasos que la ingesta del worker, sin PostgreSQL. Devuelve los fragmentos."""
    points = []
    for path in sorted((CASES / "corpus").glob("*.md")):
        parsed = parse_document(path.read_bytes(), "text/markdown", path.name)
        for chunk in chunk_blocks(parsed.blocks):
            point_id = new_point_id()
            points.append(
                ChunkPoint(
                    point_id=point_id,
                    document_id=path.stem,
                    chunk_id=point_id,
                    filename=path.name,
                    content_type="text/markdown",
                    page=chunk.page,
                    section=chunk.section,
                    text=chunk.text,
                    created_at="",
                    tags=[],
                )
            )
    texts = [point.text for point in points]
    await ensure_collection(client, COLLECTION, embeddings.dense_dimension)
    await upsert_chunks(
        client,
        COLLECTION,
        points,
        await embeddings.embed_dense(texts),
        await embeddings.embed_sparse(texts),
    )
    return len(points)


def summarize_retrieval(rows: list[dict]) -> dict:
    """Medias por pregunta; `rows` lleva las posiciones de sus evidencias en `posiciones`."""
    ranks = [row["posiciones"] for row in rows]
    return {
        **{
            f"recall@{k}": round(statistics.mean(metrics.recall_at(r, k) for r in ranks), 3)
            for k in CUTS
        },
        "mrr": round(statistics.mean(metrics.reciprocal_rank(r) for r in ranks), 3),
    }


async def bench_retrieval_rows(
    orchestrator: HybridRagOrchestrator, cases: list[dict], times: list[float] | None = None
) -> list[dict]:
    """Recupera los fragmentos de cada pregunta; si recibe `times`, anota lo que tarda."""
    rows = []
    for case in cases:
        start = time.perf_counter()
        chunks = await orchestrator.retrieve(case["pregunta"], top_k=TOP_K)
        if times is not None:
            times.append(time.perf_counter() - start)
        found = [(chunk.filename, chunk.text) for chunk in chunks]
        ranks = metrics.evidence_ranks(found, case.get("evidencia", []))
        rows.append({"caso": case, "fragmentos": chunks, "posiciones": ranks})
    return rows


async def bench_retrieval(orchestrator: HybridRagOrchestrator, cases: list[dict]) -> dict:
    times: list[float] = []
    rows = await bench_retrieval_rows(orchestrator, cases, times)
    inside = [row for row in rows if row["posiciones"]]
    kinds = dict.fromkeys(row["caso"]["tipo"] for row in inside)
    return {
        **summarize_retrieval(inside),
        **timing(times),
        "por_tipo": {
            kind: summarize_retrieval([r for r in inside if r["caso"]["tipo"] == kind])
            for kind in kinds
        },
        "filas": rows,
    }


async def answer_cases(orchestrator: HybridRagOrchestrator, rows: list[dict]) -> list[dict]:
    """Responde cada pregunta con los fragmentos ya recuperados y puntúa lo determinista."""
    results = []
    for row in rows:
        case, chunks = row["caso"], row["fragmentos"]
        start = time.perf_counter()
        error = ""
        try:
            result = await orchestrator.answer(case["pregunta"], chunks)
        except httpx.HTTPError as exc:  # p. ej. el modelo no para de generar y vence la espera
            error = type(exc).__name__
            result = RagAnswer("", [], confidence=0.0, insufficient_evidence=False)
        seconds = time.perf_counter() - start
        text, leaked = metrics.strip_reasoning(result.answer)
        out = {
            "id": case["id"],
            "tipo": case["tipo"],
            "segundos": round(seconds, 2),
            "abstencion": result.insufficient_evidence,
            "razonamiento_filtrado": leaked,
            "error": error,
            "respuesta": text,
            "fragmentos": [f"{c.filename} · {c.section or ''}" for c in chunks],
        }
        context = _build_context_block(chunks)
        if "evidencia" in case:
            out["posiciones"] = row["posiciones"]
            out["contiene_lo_esperado"] = metrics.matches(text, case["espera"])
            out["correcta"] = not result.insufficient_evidence and metrics.is_correct(
                text, case["espera"], row["posiciones"]
            )
        else:
            out["correcta"] = result.insufficient_evidence
        if not result.insufficient_evidence:
            found = [(chunk.filename, chunk.text) for chunk in chunks]
            right, total = metrics.citations(text, found, case.get("evidencia", []))
            out["citas"] = {"correctas": right, "total": total}
            out["cifras"] = len(metrics.figures(text))
            out["cifras_sin_respaldo"] = sorted(
                metrics.unsupported_figures(text, f"{context}\n{case['pregunta']}")
            )
        results.append(out)
        print(
            f"  {case['id']:34} {seconds:5.1f}s {'OK' if out['correcta'] else 'FALLO'}", flush=True
        )
    return results


async def judge(provider: OllamaProvider, context: str, question: str, statement: str) -> bool:
    """¿Respalda el contexto la afirmación? Va al final para reutilizar el contexto en caché."""
    content = f"{context}\n\nPregunta: {question}\n\nAfirmación: {statement}"
    result = await provider.chat(
        [
            ChatMessage(role=Role.SYSTEM, content=JUDGE_PROMPT),
            ChatMessage(role=Role.USER, content=content),
        ],
        temperature=0,
        format=JUDGE_FORMAT,
    )
    return bool(json.loads(result.text)["respaldada"])


async def judge_answers(provider: OllamaProvider, rows: list[dict], answers: list[dict]) -> dict:
    """Juzga cada afirmación de las respuestas y, como control, las frases de evidencia con
    cifras tal cual (debe aceptarlas) y con la cifra cambiada (debe rechazarlas)."""
    accepted, rejected, positives, negatives = 0, 0, 0, 0
    for row, answer in zip(rows, answers, strict=True):
        case, context = row["caso"], _build_context_block(row["fragmentos"])
        question = case["pregunta"]
        if not answer["abstencion"]:
            answer["afirmaciones"] = [
                {"texto": s, "respaldada": await judge(provider, context, question, s)}
                for s in metrics.statements(answer["respuesta"])
            ]
        for item, rank in zip(case.get("evidencia", []), row["posiciones"], strict=True):
            altered = metrics.alter_figure(item["texto"])
            if rank is None or altered is None:
                continue
            positives += 1
            accepted += await judge(provider, context, question, item["texto"])
            negatives += 1
            rejected += not await judge(provider, context, question, altered)
    return {
        "frases_ciertas_aceptadas": ratio(accepted, positives),
        "frases_alteradas_rechazadas": ratio(rejected, negatives),
    }


def ratio(hits: int, total: int) -> dict:
    low, high = metrics.wilson(hits, total)
    return {
        "aciertos": hits,
        "total": total,
        "valor": round(hits / total, 3) if total else None,
        "ic95": [round(low, 3), round(high, 3)],
    }


def summarize_answers(answers: list[dict]) -> dict:
    inside = [a for a in answers if "posiciones" in a]
    outside = [a for a in answers if "posiciones" not in a]
    answered = [a for a in answers if not a["abstencion"]]
    judged = [s for a in answered for s in a.get("afirmaciones", [])]
    with_all = [a for a in inside if None not in a["posiciones"]]

    def correct(rows: list[dict]) -> dict:
        return ratio(sum(a["correcta"] for a in rows), len(rows))

    summary = {
        "correctas": correct(inside),
        "correctas_con_toda_la_evidencia": correct(with_all),
        "correctas_por_tipo": {
            kind: correct([a for a in inside if a["tipo"] == kind])
            for kind in dict.fromkeys(a["tipo"] for a in inside)
        },
        "abstencion_correcta": correct(outside),
        "abstencion_correcta_por_tipo": {
            kind: correct([a for a in outside if a["tipo"] == kind])
            for kind in dict.fromkeys(a["tipo"] for a in outside)
        },
        "abstencion_indebida": ratio(sum(a["abstencion"] for a in inside), len(inside)),
        "abstencion_indebida_con_lo_esperado": sum(
            a["abstencion"] and a["contiene_lo_esperado"] for a in inside
        ),
        "respuestas_con_cita": ratio(sum(a["citas"]["total"] > 0 for a in answered), len(answered)),
        "citas_correctas": ratio(
            sum(a["citas"]["correctas"] for a in answered),
            sum(a["citas"]["total"] for a in answered),
        ),
        "cifras_respaldadas": ratio(
            sum(a["cifras"] - len(a["cifras_sin_respaldo"]) for a in answered),
            sum(a["cifras"] for a in answered),
        ),
        "errores": sum(bool(a["error"]) for a in answers),
        "razonamiento_filtrado": sum(a["razonamiento_filtrado"] for a in answers),
        **timing([a["segundos"] for a in answers]),
    }
    if judged:
        summary["fidelidad_juez"] = ratio(sum(s["respaldada"] for s in judged), len(judged))
    return summary


async def ollama_info(models: list[str]) -> dict:
    async with httpx.AsyncClient(base_url=OLLAMA, timeout=30) as client:
        tags = (await client.get("/api/tags")).json()["models"]
        loaded = (await client.get("/api/ps")).json()["models"]
        version = (await client.get("/api/version")).json()["version"]
    details = {m["name"]: m for m in tags}
    return {
        "version": version,
        "modelos": {
            name: {
                "cuantizacion": details[name]["details"].get("quantization_level", ""),
                "digest": details[name]["digest"][:12],
            }
            for name in models
            if name in details
        },
        "contexto_tokens": {m["name"]: m.get("context_length") for m in loaded},
    }


def show(value: dict) -> str:
    if not value["total"]:
        return "sin casos"
    low, high = (round(100 * x) for x in value["ic95"])
    percent = round(100 * value["aciertos"] / value["total"])
    return f"{value['aciertos']}/{value['total']} ({percent} %; IC 95 %: {low} a {high} %)"


def table(report: dict) -> str:
    def decimal(value: float, digits: int = 2) -> str:
        return f"{value:.{digits}f}".replace(".", ",")

    heads = [f"recall@{k}" for k in CUTS]
    lines = [
        f"Ejecución del {report['fecha'][:10]} sobre `{report['commit']}`: "
        f"{report['conjunto']['con_respuesta']} preguntas con respuesta y "
        f"{report['conjunto']['sin_respuesta']} sin ella, {report['conjunto']['documentos']} "
        f"documentos y {report['conjunto']['fragmentos']} fragmentos. {report['hardware']['gpu']}, "
        f"{report['hardware']['cpu']}, Ollama {report['ollama']['version']}. Datos completos en "
        f"[{report['archivo']}](benchmarks/{report['archivo']}).",
        "",
        "| Recuperación | " + " | ".join(heads) + " | MRR | Mediana por pregunta |",
        "|---|" + "---|" * (len(heads) + 2),
    ]
    for name, result in report["recuperacion"].items():
        cells = [decimal(result[h]) for h in [*heads, "mrr"]]
        lines.append(f"| {name} | {' | '.join(cells)} | {decimal(result['mediana_s'])} s |")
    if answers := report.get("respuestas"):
        rows = [
            ("Respuestas correctas", "correctas"),
            ("Correctas cuando se recuperó toda la evidencia", "correctas_con_toda_la_evidencia"),
            ("Abstención correcta (preguntas sin respuesta)", "abstencion_correcta"),
            ("Abstención indebida (preguntas con respuesta)", "abstencion_indebida"),
            ("Respuestas que citan un fragmento o documento", "respuestas_con_cita"),
            ("Citas que apuntan a la evidencia", "citas_correctas"),
            ("Cifras de la respuesta que están en el contexto", "cifras_respaldadas"),
            ("Afirmaciones respaldadas según el juez", "fidelidad_juez"),
        ]
        lines += ["", f"| Respuestas de `{report['modelo']}` | Resultado |", "|---|---|"]
        lines += [f"| {label} | {show(answers[key])} |" for label, key in rows if key in answers]
        lines.append(
            "| Abstenciones indebidas que sí traían la respuesta en el texto | "
            f"{answers['abstencion_indebida_con_lo_esperado']} de "
            f"{answers['abstencion_indebida']['aciertos']} |"
        )
        if answers["errores"]:
            lines.append(f"| Preguntas sin contestar por error o tiempo | {answers['errores']} |")
        lines.append(
            f"| Latencia de la respuesta | mediana {decimal(answers['mediana_s'], 1)} s, "
            f"p95 {decimal(answers['p95_s'], 1)} s |"
        )
        last = report["recuperacion"][CURRENT]
        lines += ["", "| Tipo de pregunta | recall@8 | Correctas |", "|---|---|---|"]
        for kind, value in answers["correctas_por_tipo"].items():
            recall = decimal(last["por_tipo"][kind][f"recall@{TOP_K}"])
            lines.append(f"| {kind} | {recall} | {value['aciertos']}/{value['total']} |")
        for kind, value in answers["abstencion_correcta_por_tipo"].items():
            lines.append(
                f"| {kind} (sin respuesta) | | {value['aciertos']}/{value['total']} abstenciones |"
            )
    if control := report.get("control_del_juez"):
        lines += [
            "",
            f"Control del juez (`{report['juez']}`): acepta "
            f"{show(control['frases_ciertas_aceptadas'])} frases literales del contexto y rechaza "
            f"{show(control['frases_alteradas_rechazadas'])} de las mismas con una cifra cambiada.",
        ]
    return "\n".join(lines)


def write_table(markdown: str) -> None:
    text = DOC.read_text(encoding="utf-8")
    before, rest = text.split(TABLE_START, 1)
    after = rest.split(TABLE_END, 1)[1]
    DOC.write_text(f"{before}{TABLE_START}\n{markdown}\n{TABLE_END}{after}", encoding="utf-8")


async def run(args: argparse.Namespace) -> None:
    cases = json.loads((CASES / f"{args.conjunto}.json").read_text(encoding="utf-8"))
    inside, outside = cases["dentro"], cases["fuera"]
    cache = str(Path(os.environ.get("JARVIS_MODELS_DIR", ROOT / ".cache")) / "fastembed")
    client = AsyncQdrantClient(url=os.environ["QDRANT_URL"])
    embeddings = await asyncio.to_thread(FastEmbedProvider, cache)
    reranker = await asyncio.to_thread(FastEmbedReranker, cache)
    provider = OllamaProvider(OLLAMA, args.modelo, timeout_seconds=300)
    router = InferenceRouter({InferenceMode.NORMAL: provider})

    def orchestrator(**options) -> HybridRagOrchestrator:
        return HybridRagOrchestrator(client, COLLECTION, embeddings, router, **options)

    chunks = await index_corpus(client, embeddings)
    report: dict = {
        "fecha": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "commit": os.environ.get("BENCH_COMMIT", ""),
        "modelo": args.modelo,
        "juez": args.juez,
        "embeddings": DENSE_MODEL_NAME,
        "reranker": RERANKER_MODEL_NAME,
        "qdrant": os.environ.get("BENCH_QDRANT", ""),
        "hardware": {
            "gpu": os.environ.get("BENCH_GPU", ""),
            "cpu": os.environ.get("BENCH_CPU", "") or platform.processor(),
            # Con otros procesos en marcha, los tiempos (el reranker va en CPU) salen inflados.
            "carga_cpu": [round(os.getloadavg()[0], 1)],
        },
        "conjunto": {
            "nombre": args.conjunto,
            "documentos": len(list((CASES / "corpus").glob("*.md"))),
            "fragmentos": chunks,
            "con_respuesta": len(inside),
            "sin_respuesta": len(outside),
        },
        "top_k": TOP_K,
    }
    print("Recuperación", flush=True)
    current = orchestrator(reranker=reranker, translate_queries=True)
    retrieval = {
        "Híbrida sola": await bench_retrieval(orchestrator(), inside),
        "Híbrida + reranker": await bench_retrieval(orchestrator(reranker=reranker), inside),
    }
    await provider.generate("hola")  # carga del modelo, fuera de la medida
    translated = orchestrator(translate_queries=True)
    retrieval["Híbrida + traducción"] = await bench_retrieval(translated, inside)
    retrieval[CURRENT] = await bench_retrieval(current, inside)
    # Las preguntas sin respuesta se recuperan aparte: hacen falta para responderlas, pero no
    # entran en la latencia, que así compara las cuatro configuraciones con la misma carga.
    unanswerable = await bench_retrieval_rows(current, outside)
    rows = retrieval[CURRENT]["filas"] + unanswerable
    report["recuperacion"] = {
        name: {k: v for k, v in result.items() if k != "filas"}
        for name, result in retrieval.items()
    }
    models = [args.modelo]
    if not args.solo_recuperacion:
        print("Respuestas", flush=True)
        answers = await answer_cases(current, rows)
        report["ollama"] = await ollama_info(models)
        if args.juez:
            print("Juez", flush=True)
            judge_provider = OllamaProvider(OLLAMA, args.juez, timeout_seconds=300)
            report["control_del_juez"] = await judge_answers(judge_provider, rows, answers)
            await judge_provider.aclose()
            info = await ollama_info([args.juez])
            report["ollama"]["modelos"].update(info["modelos"])
            report["ollama"]["contexto_tokens"].update(info["contexto_tokens"])
        report["respuestas"] = summarize_answers(answers)
        report["casos"] = answers
    else:
        report["ollama"] = await ollama_info(models)
    report["hardware"]["carga_cpu"].append(round(os.getloadavg()[0], 1))
    await provider.aclose()
    await client.close()

    stamp = report["fecha"].replace(":", "-").removesuffix("+00-00")
    report["archivo"] = f"{args.conjunto}-{stamp}.json"
    args.salida.mkdir(parents=True, exist_ok=True)
    out = args.salida / report["archivo"]
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    markdown = table(report)
    print(f"\n{markdown}\n\nGuardado en {out}")
    # La tabla de la documentación es la del conjunto por defecto; las demás se copian a mano.
    official = args.salida == ROOT / "docs" / "benchmarks" and args.conjunto == DEFAULT_SET
    if official and not args.solo_recuperacion:
        write_table(markdown)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--modelo", default=primary_model(), help="modelo que responde")
    parser.add_argument(
        "--juez", default="", help="modelo que juzga la fidelidad (vacío: sin juez)"
    )
    parser.add_argument(
        "--conjunto",
        default=DEFAULT_SET,
        choices=[DEFAULT_SET, f"{DEFAULT_SET}-ciego"],
        help="preguntas de docs/benchmarks/casos/ que se evalúan",
    )
    parser.add_argument("--solo-recuperacion", action="store_true")
    parser.add_argument("--salida", type=Path, default=ROOT / "docs" / "benchmarks")
    args = parser.parse_args()
    if not args.modelo:
        parser.error("falta --modelo (o OLLAMA_PRIMARY_MODEL)")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
