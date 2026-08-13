"""
Measure whether academic abstracts are a better precedent source than web pages.

    py scripts/medir_openalex.py --sin-modelo     # inventory only, free
    py scripts/medir_openalex.py                  # + extraction

The question: does the peer-reviewed literature describe CASES WITH OUTCOMES,
or does it describe correlations and frameworks? Phase 3's precedent protocol
needs "what happened next"; a study reporting an association is not a precedent.

---------------------------------------------------------------------------
Three rounds of mistakes, kept because each one taught the design something

  Round 1 — sort=cited_by_count:desc ranked whatever loosely matched by how
  famous it was, and returned heart failure guidelines and a 1982 paper on the
  postwar economic order. What this layer wants lives in the tail: a case study
  of one firm has ten citations, not ten thousand. Removed.

  Round 1 — errors were counted as results. Three batches died with HTTP 429
  and the script printed "0 precedents" plus a verdict. Same failure the whole
  layer exists to avoid, committed inside the measuring instrument. Errors are
  now tracked separately and no verdict is printed when batches failed.

  Round 2 — batches were sized by ITEM COUNT. Ten fragments was calibrated for
  1,300-character web chunks; these abstracts have a median of 9,915 characters
  and a maximum of 25,045, so the four batches came out at 144k, 37k, 135k and
  44k — every one of them above the ~23k cliff where extraction collapses.
  Batches are now filled by CHARACTER BUDGET, which holds for any source and
  stops assuming anything about piece size.

  Round 2 — `abstract_inverted_index` is not always an abstract. Sometimes it
  is the whole document: a 21,984-character yearbook came back as one record.
  Anything past MAX_ABSTRACT is treated as a full text, truncated at a sentence
  boundary, and flagged so the count is honest.

  Round 2 — five titles appeared twice or three times (preprint plus published
  version, different OpenAlex ids). Deduplication now works on the normalised
  title, not the id.
---------------------------------------------------------------------------

OpenAlex is free, needs no key, CC0. Abstracts arrive as an inverted index —
word -> positions — because plaintext is not distributed for legal reasons.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from aletheia.core.config import load_env
load_env()

API = "https://api.openalex.org/works"

# Put a real address here (or in .env): it puts requests in OpenAlex's polite
# pool, which has faster and more consistent response times.
MAILTO = os.getenv("OPENALEX_MAILTO", "")

FROM_YEAR = 2015
MIN_ABSTRACT = 300        # under this it is a stub, not an abstract
MAX_ABSTRACT = 6_000      # past this it is a full document, not an abstract
TANDA_CHARS = 20_000      # measured: extraction collapses past ~23,000
SIN_MODELO = "--sin-modelo" in sys.argv
HYPOTHESIS_ID = next((a for a in sys.argv[1:] if not a.startswith("-")), "H1")

QUERIES = [
    '"red team" software release security organization',
    'security review authority block deployment firm case study',
    '"adversarial testing" machine learning deployment organization',
    'safety function organizational independence escalation authority',
    # Cross-domain on purpose. The sector is a surface trait; a safety function
    # with authority to stop a release is the causal mechanism, and it exists in
    # medicine, aviation and public administration with decades of outcomes
    # behind it. The web search returned US federal agencies — perfect topical
    # match, no mechanism match at all.
    'safety officer authority halt procedure hospital outcome',
    '"stop work authority" safety incident rate organization',
    # Failures have to be hunted; the literature publishes what worked.
    'security review process failure organization case study lessons',
    'safety review overruled consequences organization case',
]
PER_QUERY = 8


def undo_inverted_index(index: dict | None) -> str:
    """Rebuild plaintext from OpenAlex's word -> [positions] mapping."""
    if not index:
        return ""
    positions = [(pos, word) for word, places in index.items() for pos in places]
    positions.sort()
    return " ".join(word for _, word in positions)


def trim(text: str, limit: int = MAX_ABSTRACT) -> tuple[str, bool]:
    """Cut at a sentence boundary, never mid-clause. Returns (text, truncated)."""
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return (cut[:stop + 1] if stop > limit // 2 else cut), True


def normalise_title(title: str) -> str:
    return "".join(c for c in title.lower() if c.isalnum())[:70]


def search(query: str) -> tuple[list[dict], str | None]:
    """Returns (results, error). An error is not an empty result."""
    params = {
        "filter": f"has_abstract:true,from_publication_date:{FROM_YEAR}-01-01,"
                  f"title_and_abstract.search:{query}",
        "per-page": str(PER_QUERY),
    }
    if MAILTO:
        params["mailto"] = MAILTO
    url = f"{API}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "AletheIA/0.1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response).get("results", []), None
        except Exception as exc:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            return [], str(exc)[:90]
    return [], "agotados los reintentos"


# ------------------------------------------------------------------ collect
print(f"OpenAlex — {len(QUERIES)} consultas, {PER_QUERY} resultados c/u, "
      f"desde {FROM_YEAR}, orden por relevancia")
if not MAILTO:
    print("(sin OPENALEX_MAILTO: fuera del polite pool, puede ir mas lento)")
print()

raw: list[dict] = []
query_errors, empty_queries = 0, []
for query in QUERIES:
    results, error = search(query)
    if error:
        query_errors += 1
        print(f"  ERROR  {query[:56]}  ({error})")
    else:
        if not results:
            empty_queries.append(query)
        print(f"  {len(results):>2} res  {query[:56]}")
    raw.extend(results)
    time.sleep(0.4)

records: dict[str, dict] = {}
stubs = truncated = duplicates = 0
for work in raw:
    abstract = undo_inverted_index(work.get("abstract_inverted_index"))
    if len(abstract) < MIN_ABSTRACT:
        stubs += 1
        continue
    title = (work.get("display_name") or "")[:160]
    key = normalise_title(title)
    if key in records:
        duplicates += 1          # preprint + published version, different ids
        continue
    text, was_cut = trim(abstract)
    truncated += was_cut
    records[key] = {
        "id": work["id"], "title": title, "year": work.get("publication_year"),
        "cited_by": work.get("cited_by_count", 0), "type": work.get("type"),
        "abstract": text, "truncated": was_cut,
        "original_chars": len(abstract), "doi": work.get("doi"),
    }

items = list(records.values())
if not items:
    print("\nSin abstracts utiles. Revisa conectividad o afloja los filtros.")
    sys.exit(1)

if query_errors:
    print(f"\n{query_errors} de {len(QUERIES)} consultas fallaron: el inventario "
          f"esta incompleto y no es comparable con otras corridas.")
if empty_queries:
    print(f"\n{len(empty_queries)} consulta(s) sin resultados:")
    for query in empty_queries:
        print(f"  - {query}")
    print("  Reformular: con comillas la frase tiene que aparecer literal.")

lengths = sorted(len(r["abstract"]) for r in items)
print(f"\n{'=' * 74}")
print(f"Trabajos unicos      : {len(items)}   "
      f"(descartados: {stubs} muy cortos, {duplicates} duplicados)")
print(f"Largo usado          : min {lengths[0]:,}  "
      f"mediana {lengths[len(lengths) // 2]:,}  max {lengths[-1]:,}")
print(f"Total a leer         : {sum(lengths):,} caracteres")
print(f"Recortados a {MAX_ABSTRACT:,}  : {truncated} "
      f"(el campo traia el documento entero, no un resumen)")
print(f"Tipos                : {dict(Counter(r['type'] for r in items))}")
print(f"Referencia web       : 40 fragmentos = 87,736 chars, 1 precedente util")
print("=" * 74)

caso = re.compile(r"\b(case stud|field stud|natural experiment|longitudinal|"
                  r"we studied|following the implementation|resulted in|led to|"
                  r"outcome[s]? (were|was)|after (the|this) (change|incident))\b", re.I)
marco = re.compile(r"\b(framework|literature review|survey of|taxonomy|"
                   r"we propose a|conceptual model|research agenda|opinion paper)\b", re.I)
con_caso = [r for r in items if caso.search(r["abstract"])]
print(f"\nseñales de caso con desenlace : {len(con_caso)}/{len(items)}")
print(f"señales de marco o revision    : "
      f"{sum(1 for r in items if marco.search(r['abstract']))}/{len(items)}")

print("\nTitulos con señal de caso:")
for record in con_caso[:12]:
    mark = " [recortado]" if record["truncated"] else ""
    print(f"  [{record['year']}] {record['title'][:80]}{mark}")
if not con_caso:
    print("  (ninguno)")

with open("out/openalex_abstracts.json", "w", encoding="utf-8") as fh:
    json.dump(items, fh, indent=2, ensure_ascii=False)
print("\nAbstracts -> out/openalex_abstracts.json")

# ------------------------------------------------------------------ batching
def make_batches(records_in: list[dict], budget: int = TANDA_CHARS) -> list[list[dict]]:
    """
    Fill by characters, not by count. A single record over budget goes alone —
    better one oversized batch, clearly reported, than one that silently drags
    nine others past the cliff with it.
    """
    batches, current, size = [], [], 0
    for record in sorted(records_in, key=lambda r: len(r["abstract"])):
        length = len(record["abstract"])
        if current and size + length > budget:
            batches.append(current)
            current, size = [], 0
        current.append(record)
        size += length
    if current:
        batches.append(current)
    return batches


batches = make_batches(items)
print(f"\nTandas de <= {TANDA_CHARS:,} caracteres: {len(batches)}")
for index, batch in enumerate(batches, 1):
    chars = sum(len(r["abstract"]) for r in batch)
    flag = "  <-- sobre el limite" if chars > 23_000 else ""
    print(f"  tanda {index}: {len(batch):>2} abstracts, {chars:>7,} chars{flag}")

if SIN_MODELO:
    print("\n--sin-modelo: no se llamo al extractor. Si los titulos con señal de\n"
          "caso no hablan de organizaciones concretas, no gastes las llamadas.")
    sys.exit(0)

# ------------------------------------------------------------------ extract
from aletheia.core.llm import extractor as extractor_llm
from aletheia.core.schemas import Evidence, StrategicReport, Tier
from aletheia.phase3_reasoning import prompts
from aletheia.phase3_reasoning.agents import PrecedentBatch, format_precedent_dossier

report = StrategicReport.model_validate_json(
    open("out/phase3_findings.json", encoding="utf-8").read())
pool = list(report.survived) + [h for h, _ in report.discarded]
match = [h for h in pool if h.hypothesis_id == HYPOTHESIS_ID]
if not match:
    print(f"\nNo encontre {HYPOTHESIS_ID} en phase3_findings.json.")
    sys.exit(1)
hypothesis = match[0]
mechanism = (hypothesis.similarity.causal_mechanism
             if hypothesis.similarity else "(sin declarar)")

print(f"\nExtrayendo ({len(batches)} llamadas)...")
found, failed_batches, read = [], 0, 0
for index, batch in enumerate(batches, 1):
    evidence = [
        Evidence(url=r["doi"] or r["id"], source_id="precedent_academic",
                 tier=Tier.A, title=r["title"], text=r["abstract"])
        for r in batch
    ]
    user = f"""\
## HIPOTESIS
{hypothesis.statement}

## MECANISMO CAUSAL BUSCADO
{mechanism}

## FRAGMENTOS
{format_precedent_dossier(evidence)}

Extrae los precedentes. Recuerda: sin resultado posterior no es un precedente.
"""
    try:
        result = extractor_llm().structured(prompts.PRECEDENT_EXTRACTOR, user,
                                            PrecedentBatch, max_tokens=8000)
        found.extend(result.precedents)
        read += len(batch)
        print(f"  tanda {index}: {len(result.precedents)} precedentes "
              f"de {len(batch)} abstracts")
    except Exception as exc:
        failed_batches += 1
        print(f"  tanda {index}: ERROR — {str(exc)[:88]}")
        time.sleep(8)      # 429 'Model busy' clears on its own

outcomes = Counter("exito" if p.succeeded else "FALLO" if p.succeeded is False
                   else "sin desenlace" for p in found)

print("\n" + "=" * 74)
print(f"Abstracts leidos de verdad : {read} de {len(items)}")
print(f"Tandas fallidas            : {failed_batches} de {len(batches)}")
print(f"Precedentes                : {len(found)}")
print(f"Desenlaces                 : {dict(outcomes) or '(ninguno)'}")
print("=" * 74)

for precedent in found[:12]:
    mark = ("FALLO" if precedent.succeeded is False
            else "exito" if precedent.succeeded else "?")
    print(f"\n[{mark}] {precedent.organisation}")
    print(f"   situacion: {precedent.situation[:110]}")
    print(f"   accion   : {precedent.action[:110]}")
    print(f"   resultado: {precedent.outcome[:110]}")

# ------------------------------------------------------------------ verdict
print("\n" + "-" * 74)
if failed_batches == len(batches):
    print("TODAS las tandas fallaron. Esta corrida no mide nada — el cero no es")
    print("un resultado. Reintenta en unos minutos: el 429 del proveedor se")
    print("despeja solo.")
elif failed_batches:
    print(f"{failed_batches} tanda(s) fallaron: el conteo es un PISO, no la cifra")
    print("real. Sirve si ya es positivo; no concluye nada si es cero.")
elif not found:
    print("Cero precedentes con todas las tandas completas y dentro del limite")
    print("de caracteres. La literatura academica responde otra pregunta que la")
    print("que hace esta capa: quedarse en web y arreglar el troceado, cortando")
    print("por secciones y no por posicion.")
else:
    print(f"{len(found)} precedentes de {read} abstracts.")
    print("Lo que hay que mirar no es el numero sino de que hablan. Si vienen")
    print("de otros sectores —salud, aviacion, administracion publica— y aun asi")
    print("describen una funcion de seguridad con autoridad para detener algo,")
    print("eso es analogia ESTRUCTURAL, y es exactamente lo que la web no dio:")
    print("alli todo era coincidencia de tema (agencias federales, IA) sin")
    print("coincidencia de mecanismo. El mapeo estructural decide, no esta cifra.")
    if outcomes["FALLO"] == 0:
        print("\nNINGUN caso fallido pese a las dos consultas que los buscan:")
        print("el sesgo de supervivencia sobrevivio al cambio de fuente.")

with open("out/medicion_openalex.json", "w", encoding="utf-8") as fh:
    json.dump({"abstracts": len(items), "read": read, "batches": len(batches),
               "failed_batches": failed_batches,
               "precedents": [p.model_dump(mode="json") for p in found],
               "outcomes": dict(outcomes)}, fh, indent=2, ensure_ascii=False)
print("\nDetalle -> out/medicion_openalex.json")
