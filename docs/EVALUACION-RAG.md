# Evaluación del RAG con un conjunto etiquetado

Mide por separado lo que puede fallar en una respuesta: que la búsqueda no traiga el párrafo,
que el modelo lo tenga delante y conteste mal, que conteste cuando debía callarse o que afirme
algo que sus fuentes no dicen.

Completa el bloque `rag` de `scripts/benchmark-jarvis`
([BENCHMARKS.md](BENCHMARKS.md#benchmarks-de-jarvis-sistema-completo)). Aquel pregunta a la API en
marcha sobre el PMBOK y el libro de Snyder, que tienen derechos de autor: nadie más puede
repetirlo sin esos libros. Este usa documentos inventados que van en el repositorio, no toca los
servicios de Jarvis y añade métricas de recuperación y de fidelidad.

## Cómo se ejecuta

```bash
scripts/benchmark-rag --modelo qwen3.5:9b --juez qwen3:8b
```

Levanta un Qdrant temporal en `127.0.0.1`, indexa los documentos con el mismo troceado,
embeddings y búsqueda que la API, hace las preguntas, guarda un JSON en `docs/benchmarks/` y
reescribe la tabla de este documento. Al acabar retira el Qdrant. Necesita `uv`, Docker y Ollama
con los dos modelos. Los modelos se usan uno detrás de otro, así que caben en 8 GB de VRAM.

Con `--solo-recuperacion` no responde ni juzga: sirve para probar cambios en la búsqueda. Con
`--conjunto rag-ficticio-ciego` evalúa el [conjunto ciego](#conjunto-ciego) y deja la tabla de
resultados como está.

## El conjunto

Los documentos (`docs/benchmarks/casos/corpus/`) son de Acme Corp, una empresa inventada que
alquila salas por horas: dos actas de constitución, dos actas de seguimiento, un registro de
riesgos, políticas, procedimientos y, en inglés, una política de seguridad, un contrato y una
guía de API. Varios se parecen a propósito.

Las preguntas (`docs/benchmarks/casos/rag-ficticio.json`) llevan la frase literal que contiene la
respuesta y los términos que debe incluir una respuesta correcta.

| Tipo | Preguntas | Qué pone a prueba |
|---|---|---|
| directa | 10 | La pregunta usa las palabras del documento |
| paráfrasis | 10 | La misma idea con otras palabras, como la diría alguien por el chat |
| similar | 9 | Otro documento casi igual tiene un dato distinto (el portal y la app móvil) |
| cruzada | 9 | La pregunta está en un idioma y el documento en el otro |
| múltiple | 6 | Hacen falta dos fragmentos para contestar entero |
| inglés | 3 | Pregunta y documento en inglés |
| cercana, sin respuesta | 11 | El tema aparece en los documentos; el dato que se pide, no |
| ajena, sin respuesta | 5 | No tiene nada que ver con los documentos |

## Conjunto ciego

Cuando un cambio se ajusta mirando las 63 preguntas, volver a medirlo con ellas no dice si sirve
para otras. Para eso hay un segundo conjunto sobre los mismos documentos
([rag-ficticio-ciego.json](benchmarks/casos/rag-ficticio-ciego.json)): 24 preguntas con respuesta y
8 sin ella, con el mismo formato.

```bash
scripts/benchmark-rag --modelo qwen3.5:9b --juez qwen3:8b --conjunto rag-ficticio-ciego
```

| Tipo | directa | paráfrasis | similar | cruzada | múltiple | inglés | cercana, sin respuesta | ajena, sin respuesta |
|---|---|---|---|---|---|---|---|---|
| Preguntas | 5 | 5 | 5 | 4 | 3 | 2 | 6 | 2 |

Se escribió el 30-12-2026, antes de abrir el diff de la PR #61 (la corrección de las abstenciones
indebidas) y sus resultados por pregunta, y no se cambió después de medir. Es ciego respecto a ese
cambio, con un matiz: al escribirlo ya se conocían los documentos, el primer conjunto, el análisis
de los fallos de `main` y las cifras globales de la corrección. Falta que el propietario revise las
preguntas. No debe usarse para ajustar la búsqueda ni el prompt; si se usa, deja de ser ciego.

Dos ejecuciones sobre `main` con `qwen3.5:9b` y `qwen3:8b` de juez (GTX 1070; los JSON llevan el
commit `26034bb-dirty`, que añade el conjunto y la opción `--conjunto`):

| Métrica | 1.ª | 2.ª |
|---|---|---|
| recall@8 y MRR de la configuración actual | 1,00 y 0,93 | 1,00 y 0,93 |
| Respuestas correctas | 23/24 | 22/24 |
| Abstención correcta | 8/8 | 8/8 |
| Abstención indebida | 1/24 | 2/24 |
| Respuestas que citan un fragmento o documento | 19/23 | 17/22 |
| Citas que apuntan a la evidencia | 19/19 | 19/20 |
| Cifras que están en el contexto | 31/32 | 37/37 |
| Afirmaciones respaldadas según el juez | 37/43 (86 %) | 43/48 (90 %) |
| Latencia de la respuesta, mediana y p95 | 5,0 y 16,0 s | 4,7 y 8,0 s |
| Datos | [1.ª](benchmarks/rag-ficticio-ciego-2026-12-30T12-44-44.json) | [2.ª](benchmarks/rag-ficticio-ciego-2026-12-30T13-05-55.json) |

El juez acepta las 18 frases literales del control y rechaza 15 de las 18 alteradas, en las dos
ejecuciones.

Los tres fallos son abstenciones indebidas. Este conjunto resulta más fácil que el primero: la
búsqueda trae toda la evidencia entre los cinco primeros fragmentos y `main` acierta 22 o 23 de 24,
así que queda poco margen para ver una mejora. Con 24 preguntas, una o dos de diferencia son ruido.

## Qué mide cada métrica

| Métrica | Definición | Límite |
|---|---|---|
| recall@k | Parte de las evidencias de una pregunta que está entre los k primeros fragmentos, de media | Solo cuenta la frase etiquetada: si otro párrafo también servía para contestar, no lo ve |
| MRR | Media de 1/posición de la primera evidencia encontrada | En las preguntas de dos fragmentos ignora el segundo |
| Respuesta correcta | Contiene los términos esperados, no se abstiene y tenía entre sus fragmentos todas las evidencias de la pregunta | Busca palabras: puede dar por buena una frase que las usa mal o por mala una bien dicha con otras |
| Abstención correcta | Preguntas sin respuesta en las que el sistema se abstiene | Depende de que la pregunta de verdad no tenga respuesta en los documentos |
| Abstención indebida | Preguntas con respuesta en las que se abstiene | Incluye los casos en que la búsqueda no trajo la evidencia, donde abstenerse es lo correcto |
| Citas a la evidencia | De los fragmentos o archivos que nombra la respuesta, cuántos contienen la evidencia | Una cita a un párrafo relacionado, pero sin la frase etiquetada, cuenta como mala |
| Cifras respaldadas | Cifras de la respuesta que aparecen en el contexto o en la pregunta | No ve los números escritos con letra, y una cifra puede estar en el contexto referida a otra cosa |
| Fidelidad según el juez | Frases de la respuesta que un segundo modelo local considera respaldadas por el contexto | El juez es un modelo pequeño y se equivoca; por eso lleva un control y una revisión a mano |

Las siete primeras son deterministas y están en `scripts/_rag_metrics.py`, con sus pruebas en
`tests/unit/test_rag_metrics.py`. Los intervalos son de Wilson al 95 %: con este número de
preguntas, una diferencia de cuatro aciertos entre dos ejecuciones entra en el margen.

El control del juez toma las frases de evidencia que tienen cifras. Tal cual debe aceptarlas; con
la última cifra cambiada debe rechazarlas.

## Resultados

<!-- benchmark-rag:inicio -->
Ejecución del 2026-12-24 sobre `6529fee-dirty`: 47 preguntas con respuesta y 16 sin ella, 14 documentos y 73 fragmentos. NVIDIA GeForce GTX 1070, 8192 MiB, Intel(R) Core(TM) i7-6700K CPU @ 4.00GHz, Ollama 0.40.5. Datos completos en [rag-ficticio-2026-12-24T01-08-25.json](benchmarks/rag-ficticio-2026-12-24T01-08-25.json).

| Recuperación | recall@1 | recall@3 | recall@5 | recall@8 | MRR | Mediana por pregunta |
|---|---|---|---|---|---|---|
| Híbrida sola | 0,51 | 0,77 | 0,88 | 0,95 | 0,70 | 0,04 s |
| Híbrida + reranker | 0,51 | 0,74 | 0,80 | 0,88 | 0,68 | 4,59 s |
| Híbrida + traducción | 0,60 | 0,79 | 0,86 | 0,93 | 0,74 | 0,98 s |
| Híbrida + traducción + reranker (la actual) | 0,60 | 0,86 | 0,94 | 0,99 | 0,78 | 6,35 s |

| Respuestas de `qwen3.5:9b` | Resultado |
|---|---|
| Respuestas correctas | 38/47 (81 %; IC 95 %: 68 a 90 %) |
| Correctas cuando se recuperó toda la evidencia | 38/46 (83 %; IC 95 %: 69 a 91 %) |
| Abstención correcta (preguntas sin respuesta) | 16/16 (100 %; IC 95 %: 81 a 100 %) |
| Abstención indebida (preguntas con respuesta) | 8/47 (17 %; IC 95 %: 9 a 30 %) |
| Respuestas que citan un fragmento o documento | 31/39 (79 %; IC 95 %: 64 a 89 %) |
| Citas que apuntan a la evidencia | 33/35 (94 %; IC 95 %: 81 a 98 %) |
| Cifras de la respuesta que están en el contexto | 68/68 (100 %; IC 95 %: 95 a 100 %) |
| Afirmaciones respaldadas según el juez | 74/86 (86 %; IC 95 %: 77 a 92 %) |
| Abstenciones indebidas que sí traían la respuesta en el texto | 8 de 8 |
| Latencia de la respuesta | mediana 4,9 s, p95 11,3 s |

| Tipo de pregunta | recall@8 | Correctas |
|---|---|---|
| directa | 1,00 | 10/10 |
| paráfrasis | 1,00 | 5/10 |
| similar | 1,00 | 8/9 |
| múltiple | 0,92 | 4/6 |
| cruzada | 1,00 | 8/9 |
| inglés | 1,00 | 3/3 |
| cercana (sin respuesta) | | 11/11 abstenciones |
| ajena (sin respuesta) | | 5/5 abstenciones |

Control del juez (`qwen3:8b`): acepta 31/32 (97 %; IC 95 %: 84 a 99 %) frases literales del contexto y rechaza 31/32 (97 %; IC 95 %: 84 a 99 %) de las mismas con una cifra cambiada.
<!-- benchmark-rag:fin -->

Las cifras son de la búsqueda y el prompt de `main` en `6529fee` (el sufijo `-dirty` son los
cambios de la propia PR, que separan `retrieve` y `answer` sin cambiar lo que hacen). El reranker
va en CPU y la máquina estaba compartida con otras tareas, así que los tiempos son orientativos. El
JSON guarda la carga de CPU al empezar y al acabar.

### Latencia de recuperación corregida

En la columna «Mediana por pregunta» de la tabla de arriba, la configuración actual se cronometró
sobre las 63 preguntas y las otras tres sobre las 47 con respuesta. Ahora las cuatro se miden sobre
las mismas 47, y las 16 sin respuesta se recuperan aparte. Repetida solo la búsqueda el 30-12-2026
en la misma máquina ([datos](benchmarks/rag-ficticio-2026-12-30T13-23-17.json)):

| Recuperación | recall@8 | MRR | Mediana por pregunta (47) |
|---|---|---|---|
| Híbrida sola | 0,95 | 0,70 | 0,02 s |
| Híbrida + reranker | 0,88 | 0,68 | 2,59 s |
| Híbrida + traducción | 0,93 | 0,74 | 0,85 s |
| Híbrida + traducción + reranker (la actual) | 0,99 | 0,78 | 4,78 s |

Los tiempos no se pueden comparar uno a uno con los del 24-12-2026, porque la carga de la máquina
era otra.

### Repetición

La misma evaluación, repetida 36 minutos después sin tocar la búsqueda ni el prompt
([datos](benchmarks/rag-ficticio-2026-12-24T01-44-37.json)):

| Métrica | Tabla de arriba | Repetición |
|---|---|---|
| recall@8 y MRR de la configuración actual | 0,99 y 0,78 | 0,99 y 0,78 |
| Respuestas correctas | 38/47 | 42/47 |
| Abstención correcta | 16/16 | 16/16 |
| Abstención indebida | 8/47 | 4/47 |
| Citas que apuntan a la evidencia | 33/35 | 37/42 |
| Cifras que están en el contexto | 68/68 | 74/79 |
| Afirmaciones respaldadas según el juez | 74/86 (86 %) | 83/100 (83 %) |

Cuatro preguntas pasaron de abstención a respuesta correcta. Los aciertos van del 81 % al 89 % con
el mismo código, así que una mejora menor que esa no se puede dar por buena con una ejecución. Las
cinco cifras sin respaldo de la repetición son dos cuentas hechas por el modelo (3 × 150 € y 3 ×
55 €), un ejemplo de hora, una referencia escrita «Fragm 1» y un «2 días» que el documento escribe
con letra.

La respuesta de esas dos cuentas, sobre un hotel en París, da bien el límite y quién aprueba, y
añade algo falso: que 450 € más 165 € «ya supera ampliamente» los 950 € del viaje. Cuenta como
correcta porque contiene lo que se pedía. La métrica de cifras y el juez sí marcaron esas frases.

### Con `qwen3:8b`

Una ejecución, sin juez porque sería el mismo modelo
([datos](benchmarks/rag-ficticio-2026-12-24T02-04-37.json)): 40/47 respuestas correctas, 15/16
abstenciones correctas, 4/47 indebidas y 30 de 41 citas a la evidencia. Acierta lo mismo que
`qwen3.5:9b` dentro del margen, cita peor y es menos estable: en dos preguntas no terminó en los
cinco minutos de espera, y en otra copió el contexto y cambió los 90 días de preaviso por «9
nadays». La abstención que falta sí decía que no había dato, pero con la marca en la segunda frase,
donde el orquestador no la busca.

## Qué se ve en los resultados

El análisis es de la primera ejecución, la de la tabla.

Falla más la abstención que la búsqueda. La evidencia completa llega al modelo en 46 de las 47
preguntas, pero en 8 se abstiene, y en las 8 el texto descartado traía el dato. El modelo escribe
la marca `SIN_EVIDENCIA:` (en siete casos; en el otro empieza con «No hay suficiente
información»), objeta que el documento no nombra el caso exacto y después contesta. Un ejemplo, a
«¿puedo pasar un mes trabajando desde Marruecos?»: «No puedo dar una respuesta definitiva […]. Sin
embargo, según el texto, "Fuera de la Unión Europea no está permitido"». El orquestador ve ese
principio, da la respuesta por no fundada y retira las fuentes. Cinco de los ocho casos son
paráfrasis.

En las 16 preguntas sin respuesta se abstiene siempre, también en las 11 que rozan un tema que sí
está en los documentos. El prompt empuja a callar ante la duda, y eso puede explicar los dos
resultados.

La única respuesta equivocada viene de la búsqueda, y se repite en la segunda ejecución. «¿Qué
fecha de puesta en marcha tenía el portal al principio y cuál tiene después de la reunión de
marzo?» necesita dos documentos. El acta de marzo no llegó, y el modelo contestó que la fecha
seguía igual porque el acta de febrero lo decía. Como todas sus cifras estaban en el contexto, la
métrica de cifras no lo detecta; la de respuesta correcta, sí.

El reranker solo compensa con la traducción. Sin ella empeora la búsqueda (recall@8 de 0,95 a
0,88), sobre todo cuando la pregunta y el documento están en idiomas distintos: ahí baja de 0,89 a
0,56. Con ella, la configuración actual es la mejor de las cuatro, a cambio de unos cinco segundos
de CPU por pregunta. Las dos ejecuciones coinciden en esto, aunque con 47 preguntas la ventaja es
de unos tres aciertos.

El mínimo de evidencia no actúa. `MIN_EVIDENCE_SCORE` vale 0,01, y la fusión RRF de Qdrant da 0,5
o más al primer resultado de cualquier pregunta, también a las cinco que no tienen que ver con los
documentos (de 0,50 a 0,67). Las abstenciones las decide siempre el modelo.

## Revisión a mano del juez

El juez distingue bien lo fácil (acepta 31 de 32 frases literales y rechaza 31 de 32 con una cifra
cambiada). Para saber qué vale en respuestas reales se leyeron junto a su contexto las 12
afirmaciones que rechazó y 24 de las 74 que aceptó, elegidas al azar:

| Veredicto del juez | Leídas | De verdad respaldadas |
|---|---|---|
| Rechazada | 12 de 12 | 9 |
| Aceptada | 24 de 74 | 23 |

Rechaza de más: nueve de sus doce rechazos eran frases correctas, varias casi literales. Si la
muestra es representativa, la fidelidad real ronda el 93 %, por encima del 86 % que da el juez.
Las cuatro afirmaciones sin respaldo son una condición cambiada, una restricción atribuida a quien
no la tiene, un caso concreto contado como norma y una fecha dada por vigente. Ninguna es una cifra
inventada.

La revisión es una sola pasada hecha durante el desarrollo, sin un segundo revisor; falta que el
propietario la valide. Está completa, con el motivo de cada desacuerdo, en
[rag-ficticio-2026-12-24T01-08-25-revision.json](benchmarks/rag-ficticio-2026-12-24T01-08-25-revision.json).

## Límites

- El conjunto es pequeño y los documentos, cortos y limpios: 73 fragmentos de Markdown. Con miles
  de páginas de PDF la búsqueda lo tendrá más difícil.
- Las preguntas las escribió quien escribió los documentos. Hacen falta preguntas de usuarios
  reales, que saldrán de la [UAT](UAT.md).
- Los resultados son de `qwen3.5:9b`. Ese modelo no es el que `scripts/select-models` elige para 8 GB
  (`qwen2.5:7b` y `llama3.1:8b`) ni el del despliegue en la L4 (`gemma4:26b`): aquí se midió con lo
  que había instalado en la máquina.
- El modelo responde con su temperatura de fábrica, así que cada ejecución cambia un poco. La
  búsqueda también se mueve unas centésimas: la fusión RRF deja empates y los identificadores de
  los fragmentos son nuevos en cada indexación.
- No mide la separación por empresa y proyecto, ni PDF, ni conversaciones de varios turnos.
- Los intervalos de citas, cifras y afirmaciones suponen casos independientes, y varias frases de
  una misma respuesta no lo son del todo: el margen real es algo mayor.

## Siguiente paso

No descartar una respuesta que empieza con la marca y después contesta con su cita, y comprobar con
este mismo conjunto, en más de una ejecución, que las 16 abstenciones correctas se mantienen. Es la
incidencia I5 de [raid.md](gestion/raid.md).

## English summary

A labelled, reproducible evaluation of the RAG pipeline: 14 fictional documents (11 in Spanish, 3
in English), 47 answerable questions with the exact evidence sentence and 16 unanswerable ones.
One command (`scripts/benchmark-rag`) indexes the corpus in a throwaway Qdrant, runs the
production retrieval and prompt against a local Ollama model, and writes a JSON report and the
table above. On a GTX 1070 with `qwen3.5:9b`, over two runs: recall@8 0.99, MRR 0.78, 38/47 and
42/47 correct answers, 16/16 correct abstentions in both. All failures but one per run are wrong
abstentions whose discarded text already contained the answer, which is now the next thing to fix.
Faithfulness is judged by a second local model (86 %) and checked by reading a sample, which puts
it at about 93 %.

A second, held-out set (24 answerable and 8 unanswerable questions) was written before looking at
the diff of the pending abstention fix. On `main`, two runs gave 23/24 and 22/24 correct answers and
8/8 correct abstentions. It is easier than the first set, so it leaves little room to show an
improvement.
