import re

import pytest

from packages.rag.orchestrator import _SYSTEM_PROMPT, _abstention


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
