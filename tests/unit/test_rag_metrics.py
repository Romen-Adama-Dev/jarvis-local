import json
from pathlib import Path

import pytest

from packages.documents.parsers import parse_document
from packages.rag.chunking import chunk_blocks
from scripts import _rag_metrics as metrics

CASES = Path(__file__).resolve().parents[2] / "docs" / "benchmarks" / "casos"
CHUNKS = [
    ("viajes.md", "El límite por noche es de 110 euros en España."),
    ("compras.md", "A partir de 3.000 euros se piden\ntres ofertas."),
    ("viajes.md", "Los gastos se presentan en quince días."),
]


def _evidence(document: str, text: str) -> dict:
    return {"documento": document, "texto": text}


@pytest.mark.parametrize(
    ("text", "term", "expected"),
    [
        ("El límite es de 30 euros.", "30", True),
        ("El límite es de 300 euros.", "30", False),
        ("Cuesta 13.000 euros.", "3.000", False),
        ("Cuesta 3.000 euros.", "3", False),
        ("Hay dos categorías.", "categor", True),
        ("Se incluye la subcategoría.", "categor", False),
        ("Lo decide DIRECCIÓN financiera", "direccion", True),
    ],
)
def test_contains_respects_word_and_figure_limits(text, term, expected):
    assert metrics.contains(text, term) is expected


def test_matches_needs_one_term_of_every_group():
    assert metrics.matches("Del 3 al 24 de mayo", [["3 de mayo", "3"], ["24 de mayo"]])
    assert not metrics.matches("El 24 de mayo", [["3 de mayo"], ["24 de mayo"]])


def test_an_answer_without_all_its_evidence_is_not_correct():
    groups = [["150"], ["direccion financiera"]]
    text = "150 euros por noche, y lo aprueba dirección financiera"
    assert metrics.is_correct(text, groups, [1, 4])
    assert not metrics.is_correct(text, groups, [1, None])
    assert not metrics.is_correct("150 euros por noche", groups, [1, 4])


def test_ranks_need_the_text_and_its_document():
    evidence = [
        _evidence("compras.md", "3.000 euros se piden tres ofertas"),  # salto de línea en medio
        _evidence("viajes.md", "en quince días"),
        _evidence("compras.md", "110 euros en España"),  # el texto está, pero en otro documento
    ]
    assert metrics.evidence_ranks(CHUNKS, evidence) == [2, 3, None]


def test_recall_counts_every_evidence_and_mrr_the_first():
    ranks = [2, 5, None]
    assert metrics.recall_at(ranks, 1) == 0
    assert metrics.recall_at(ranks, 3) == pytest.approx(1 / 3)
    assert metrics.recall_at(ranks, 8) == pytest.approx(2 / 3)
    assert metrics.reciprocal_rank(ranks) == 0.5
    assert metrics.reciprocal_rank([None]) == 0


def test_reasoning_is_removed_and_reported():
    leaked = "<think>\nBusco 110.\n</think>\n\nSon 110 euros."
    assert metrics.strip_reasoning(leaked) == ("Son 110 euros.", True)
    assert metrics.strip_reasoning("Son 110 euros. ") == ("Son 110 euros.", False)


def test_statements_leave_out_citations_titles_and_sources():
    answer = (
        "**Respuesta:**\n"
        "1. El límite es de **110 euros** (Fragmento 1). Sube a 150 en el resto de Europa "
        "[viajes.md](#). El desayuno va incluido (Frag. 1).\n"
        "Esta información proviene del documento `viajes.md`.\n\n"
        "Fuentes: viajes.md y nada más\n- [Fragmento 1 · viajes.md · Alojamiento]"
    )
    assert metrics.statements(answer) == [
        "El límite es de 110 euros.",
        "Sube a 150 en el resto de Europa.",
        "El desayuno va incluido.",
    ]


def test_figures_are_compared_in_canonical_form():
    context = "Son 84,000 euros, el 99.9 % desde las 07:00 del 2027-02-10."
    assert (
        metrics.unsupported_figures("84.000 euros y 99,9 % a las 7:00 del 10/2", context) == set()
    )
    assert metrics.unsupported_figures("Son 85.000 euros", context) == {"85000"}


def test_figures_ignore_list_and_citation_numbers():
    assert metrics.figures("1. Son 110 euros (fragmentos 3 y 4)\n2) Nada más") == {"110"}


def test_citations_count_right_wrong_and_invented_ones():
    evidence = [_evidence("viajes.md", "110 euros en España")]
    cite = metrics.citations
    assert cite("Son 110 [Fragmento 1 · viajes.md · Hotel]", CHUNKS, evidence) == (1, 1)
    assert cite("Según viajes.md, son 110.", CHUNKS, evidence) == (1, 1)
    assert cite("Ver fragmentos 1 y 2", CHUNKS, evidence) == (1, 2)
    assert cite("As Fragment 1 says (Frag. 3)", CHUNKS, evidence) == (1, 2)
    assert cite("Ver Fragmento 9 y otro.md", CHUNKS, evidence) == (0, 2)
    assert cite("Son 110 euros.", CHUNKS, evidence) == (0, 0)


def test_alter_figure_changes_only_the_last_one():
    assert metrics.alter_figure("De 24 a 48 horas") == "De 24 a 51 horas"
    assert metrics.alter_figure("Los miércoles") is None


def test_wilson_is_wide_with_few_cases():
    low, high = metrics.wilson(4, 4)
    assert (round(low, 2), high) == (0.51, 1.0)
    low, high = metrics.wilson(40, 50)
    assert (round(low, 2), round(high, 2)) == (0.67, 0.89)


# --- El conjunto etiquetado ----------------------------------------------------------------


@pytest.mark.parametrize("name", ["rag-ficticio", "rag-ficticio-ciego"])
def test_every_evidence_fits_in_one_chunk_of_a_single_document(name):
    """Si alguien edita el corpus o cambia el troceado, las etiquetas tienen que seguir
    apuntando a algo: una evidencia partida entre dos fragmentos no se podría recuperar."""
    chunks = [
        (path.name, chunk.text)
        for path in sorted((CASES / "corpus").glob("*.md"))
        for chunk in chunk_blocks(
            parse_document(path.read_bytes(), "text/markdown", path.name).blocks
        )
    ]
    documents = {name for name, _ in chunks}
    cases = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))
    ids = [case["id"] for case in cases["dentro"] + cases["fuera"]]
    assert len(ids) == len(set(ids))
    for case in cases["dentro"]:
        assert case["espera"] and case["evidencia"], case["id"]
        assert None not in metrics.evidence_ranks(chunks, case["evidencia"]), case["id"]
        for item in case["evidencia"]:
            elsewhere = [
                name
                for name in documents
                if metrics.evidence_ranks(chunks, [{**item, "documento": name}]) != [None]
            ]
            assert elsewhere == [item["documento"]], case["id"]
