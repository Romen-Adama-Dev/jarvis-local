import re

import pytest

from packages.inference.base import InferenceResult
from packages.rag.orchestrator import (
    _SYSTEM_PROMPT,
    HybridRagOrchestrator,
    _abstention,
    _clean_answer,
)
from packages.rag.store import RetrievedChunk


def test_mark_is_detected_and_removed():
    assert _abstention("SIN_EVIDENCIA: Los documentos no hablan del gofio escaldado.") == (
        True,
        "Los documentos no hablan del gofio escaldado.",
    )


@pytest.mark.parametrize(
    "text",
    [
        "No cuento con información suficiente en los documentos para responder.",
        "Lo siento, no tengo datos sobre el gofio escaldado en el contexto.",
        "El contexto proporcionado no contiene información sobre recetas.",
        "No he encontrado nada en los documentos sobre eso.",
    ],
)
def test_obvious_abstention_without_mark(text):
    assert _abstention(text) == (True, text)


@pytest.mark.parametrize(
    "text",
    [
        "El acta de constitución autoriza el proyecto [libro.pdf p. 3]. No hay información "
        "sobre plazos.",
        "Según el PMBOK, el riesgo se gestiona en todo el ciclo de vida.",
        "No hay que confundir riesgo con incidencia: un riesgo es incierto.",
    ],
)
def test_answers_that_only_mention_gaps_are_not_abstentions(text):
    assert _abstention(text) == (False, text)


@pytest.mark.parametrize(
    "answer",
    [
        "No hay información sobre bocadillos, pero la comida se toma en el patio [Fragmento 2].",
        "No, no se puede imprimir en color: solo hay impresora en blanco y negro.",
    ],
)
@pytest.mark.parametrize(
    "line",
    [
        "EVIDENCIA: SUFICIENTE",
        "**EVIDENCIA: SUFICIENTE**",
        "Evidencia: **suficiente**.",
        "<EVIDENCIA: SUFICIENTE>",
    ],
)
def test_an_answer_that_starts_hesitating_is_kept(answer, line):
    assert _abstention(f"{answer}\n\n{line}") == (False, answer)


@pytest.mark.parametrize(
    "text",
    [
        "El carné es gratuito [Fragmento 1], pero no se indica cuánto cuesta reponerlo.",
        "Tomás Rey autoriza los actos si la directora está de viaje. Su teléfono no aparece.",
    ],
)
@pytest.mark.parametrize("line", ["EVIDENCIA: INSUFICIENTE", "<EVIDENCIA: INSUFICIENTE>"])
def test_an_abstention_that_quotes_the_topic_is_still_an_abstention(text, line):
    assert _abstention(f"{text}\n\n{line}") == (True, text)


def test_the_verdict_is_removed_even_if_sources_follow():
    text = "No consta el aforo.\nEVIDENCIA: INSUFICIENTE\n\nFuentes: normas.md"
    assert _abstention(text) == (True, "No consta el aforo.\n\n\nFuentes: normas.md")


def test_the_prompt_asks_for_the_lines_the_parser_understands():
    lines = re.findall(r"«(EVIDENCIA: \w+)»", _SYSTEM_PROMPT)
    assert [_abstention(f"Texto.\n{line}")[0] for line in lines] == [False, True]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (
            "Se llama al 4100.\n\n<Fragmento 1 · guia.md · Avisos>\nTexto.\n</Fragmento 1>",
            "Se llama al 4100.\n\n[Fragmento 1 · guia.md · Avisos]\nTexto.",
        ),
        ("<fragmento-1> Se llama al 4100. </fragmento-1>", "[Fragmento 1] Se llama al 4100."),
        ("Dura tres meses <Fragmento_2>.", "Dura tres meses [Fragmento 2]."),
        ("<contexto>\nTexto.\n</contexto>\n\nSon cinco minutos.", "Texto.\n\nSon cinco minutos."),
        ("Cada seis horas (<contexto>: Fragmento 1).", "Cada seis horas (Fragmento 1)."),
        ("Un día libre (<contexto>, Fragmento 3).", "Un día libre (Fragmento 3)."),
        ("<fragmento>\nTexto.\n</fragmento>", "Texto."),
    ],
)
def test_context_tags_are_removed_and_numbered_ones_stay_as_citations(raw, clean):
    assert _clean_answer(raw) == clean


@pytest.mark.parametrize(
    "text",
    [
        "La condición es SPI < 1 y CPI > 0,9 [Fragmento 2].",
        "Responde en español: es lo que pide el anuncio.",
        "El campo <fragmentos> del formulario es obligatorio.",
    ],
)
def test_ordinary_answers_are_not_touched(text):
    assert _clean_answer(text) == text


@pytest.mark.parametrize(
    "echo",
    [line for line in _SYSTEM_PROMPT.split(". ") if len(line) >= 40],
)
def test_instructions_copied_from_the_prompt_are_removed(echo):
    assert _clean_answer(f"A las diez.\n\n{echo}:") == "A las diez."


class _Router:
    def __init__(self, text: str) -> None:
        self._text = text

    async def chat(self, *args, **kwargs) -> InferenceResult:
        return InferenceResult(self._text, "falso", "falso", 0, 0, 0.0)


@pytest.mark.parametrize(
    "raw", ["EVIDENCIA: INSUFICIENTE", "<contexto>\n</contexto>\nEVIDENCIA: INSUFICIENTE"]
)
async def test_an_abstention_is_never_empty(raw):
    orchestrator = HybridRagOrchestrator(None, "c", None, _Router(raw))  # type: ignore[arg-type]
    chunk = RetrievedChunk("1", "d", "c", "acme.md", None, None, "Acme Corp.", 0.5)
    result = await orchestrator.answer("¿Cuánto cuesta?", [chunk])
    assert result.insufficient_evidence
    assert result.answer
