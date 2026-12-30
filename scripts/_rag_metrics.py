"""Métricas deterministas de la evaluación del RAG (docs/EVALUACION-RAG.md): funciones puras,
sin modelo ni servicios. Las usa scripts/_benchmark_rag.py y las prueba
tests/unit/test_rag_metrics.py."""

import re
from decimal import Decimal

from scripts._benchmark_jarvis import norm

# --- Etiquetas ---------------------------------------------------------------------------


def contains(text: str, term: str) -> bool:
    """`term` empieza en un límite de palabra; si acaba en cifra, también termina en uno. Así
    «30» no acierta con «300» ni «3.000» con «13.000», y «categor» sigue valiendo de raíz."""
    end = r"(?!\w)(?![.,]\d)" if term[-1].isdigit() else ""
    return re.search(rf"(?<!\w)(?<!\d[.,]){re.escape(norm(term))}{end}", norm(text)) is not None


def matches(text: str, groups: list[list[str]]) -> bool:
    """Al menos un término de cada grupo aparece en el texto (sin tildes ni mayúsculas)."""
    return all(any(contains(text, term) for term in group) for group in groups)


# --- Recuperación ------------------------------------------------------------------------


def evidence_ranks(chunks: list[tuple[str, str]], evidence: list[dict]) -> list[int | None]:
    """Posición (desde 1) del primer fragmento (documento, texto) que contiene cada evidencia,
    o None si ninguno la trae."""
    ranks: list[int | None] = []
    for item in evidence:
        wanted = norm(item["texto"])
        found = (
            i
            for i, (document, text) in enumerate(chunks, start=1)
            if document == item["documento"] and wanted in norm(text)
        )
        ranks.append(next(found, None))
    return ranks


def is_correct(text: str, groups: list[list[str]], ranks: list[int | None]) -> bool:
    """Contiene lo esperado y tenía delante todas las evidencias: con dos documentos, acertar
    el dato del que no se recuperó no cuenta."""
    return matches(text, groups) and None not in ranks


def recall_at(ranks: list[int | None], k: int) -> float:
    """Parte de las evidencias de una pregunta que está entre los k primeros fragmentos."""
    return sum(rank is not None and rank <= k for rank in ranks) / len(ranks)


def reciprocal_rank(ranks: list[int | None]) -> float:
    """1 / posición de la primera evidencia encontrada; 0 si no aparece ninguna."""
    found = [rank for rank in ranks if rank is not None]
    return 1 / min(found) if found else 0.0


# --- Texto de la respuesta ---------------------------------------------------------------

_REASONING = re.compile(r"^.*</think(?:ing)?>", re.DOTALL | re.IGNORECASE)
_FRAGMENTS = re.compile(
    r"\bfrag(?:ment[os]*)?\.?\s+(\d+(?:\s*(?:,|y|e|and)\s*\d+)*)", re.IGNORECASE
)
_FILES = re.compile(r"[\w.-]+\.(?:md|pdf|docx|txt)\b")
_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_SOURCE = re.compile(
    r"(?:fuentes?|sources?|referencias?)\b.{0,30}:|fragmento \d+ ·"
    r"|(?:esta|la) (?:información|respuesta) "
    r"(?:proviene|procede|viene|se (?:extrae|encuentra|detalla))"
    r"|this information (?:is|comes)",
    re.IGNORECASE,
)
_FIGURE = re.compile(r"\d+(?:[.,]\d+)*")


def strip_reasoning(text: str) -> tuple[str, bool]:
    """(respuesta sin el razonamiento que el modelo haya dejado escapar, si lo había)."""
    clean = _REASONING.sub("", text).strip()
    return clean, clean != text.strip()


def statements(answer: str) -> list[str]:
    """Las frases de la respuesta que afirman algo sobre el tema: sin marcas de Markdown, sin
    citas entre corchetes o paréntesis, sin títulos y sin las que solo dicen de dónde sale."""
    text = re.sub(r"\[[^\]]*\](?:\([^()]*\))?", "", answer)
    text = re.sub(r"\((?:[^()]*(?:\bfrag|\.md)[^()]*|\s*)\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[*`#]+", "", _LIST_MARK.sub("", text))
    found = []
    for line in text.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line.strip()):
            if len(sentence.split()) < 4 or sentence.endswith(":") or _SOURCE.match(sentence):
                continue
            found.append(re.sub(r"\s+(?=[.,;])", "", sentence))
    return found


# --- Fidelidad ---------------------------------------------------------------------------


def _figure(raw: str) -> str:
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):  # separador de miles: 84.000 = 84,000
        raw = re.sub(r"[.,]", "", raw)
    raw = raw.replace(",", ".")
    return format(Decimal(raw).normalize(), "f") if raw.count(".") <= 1 else raw


def figures(text: str) -> set[str]:
    """Cifras de un texto en forma canónica, sin numeración de listas ni números de cita."""
    text = _FRAGMENTS.sub("", _LIST_MARK.sub("", text))
    return {_figure(raw) for raw in _FIGURE.findall(text)}


def unsupported_figures(answer: str, context: str) -> set[str]:
    """Cifras de la respuesta que no están en el contexto que recibió el modelo."""
    return figures(answer) - figures(context)


def citations(answer: str, chunks: list[tuple[str, str]], evidence: list[dict]) -> tuple[int, int]:
    """(citas que apuntan a una evidencia, citas escritas en la respuesta). Una cita es un
    «Fragmento N» o un nombre de archivo; la que no existe en el contexto cuenta como errónea."""
    numbers = {int(n) for m in _FRAGMENTS.findall(answer) for n in re.findall(r"\d+", m)}
    valid = {n for n in numbers if 1 <= n <= len(chunks)}
    already = {chunks[n - 1][0] for n in valid}  # «[Fragmento 2 · archivo.md]» es una sola cita
    files = set(_FILES.findall(answer)) - already
    right = sum(any(rank for rank in evidence_ranks([chunks[n - 1]], evidence)) for n in valid)
    context_files = {document for document, _ in chunks}
    right += len(files & context_files & {item["documento"] for item in evidence})
    return right, len(numbers) + len(files)


def alter_figure(text: str) -> str | None:
    """La misma frase con su última cifra cambiada (control negativo del juez), o None si no
    tiene cifras."""
    found = list(re.finditer(r"\d+", text))
    if not found:
        return None
    last = found[-1]
    return f"{text[: last.start()]}{int(last.group()) + 3}{text[last.end() :]}"


# --- Tamaño de la muestra ----------------------------------------------------------------


def wilson(hits: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Intervalo de confianza del 95 % de una proporción (Wilson), para no leer de más una
    diferencia de un par de preguntas."""
    if not total:
        return 0.0, 0.0
    p, z2 = hits / total, z * z
    center = (p + z2 / (2 * total)) / (1 + z2 / total)
    margin = z * ((p * (1 - p) + z2 / (4 * total)) / total) ** 0.5 / (1 + z2 / total)
    return max(0.0, center - margin), min(1.0, center + margin)
