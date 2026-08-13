import sys, time
sys.path.insert(0, "src")
from aletheia.core.config import load_env; load_env()
from aletheia.core.llm import LLM
from aletheia.core.schemas import ExtractionBatch
from aletheia.phase1_external import prompts

system = prompts.EXTRACTOR_SYSTEM.format(dimension_ids=prompts.dimension_ids_literal())
bullets = "\n".join(f"- Funcion numero {i} del cargo [ev_{i:016x}]" for i in range(1, 13))

for tam in (0, 5000, 20000, 40000):
    dossier = "\n".join(f"[ev_{i:016x}] fuente onet\n---\n" + "texto de evidencia " * 40
                        for i in range(1, 13))[:tam] if tam else "(sin dossier)"
    user = f"## SECCION\n{bullets}\n\n## DOSSIER\n{dossier}\n\nExtrae los items."
    t = time.time()
    try:
        r = LLM("google/gemma-4-26B-A4B-it", max_tokens=8000).structured(
            system, user, ExtractionBatch, max_retries=1)
        print(f"prompt {len(system)+len(user):>7,} chars -> {time.time()-t:6.1f}s  {len(r.items)} items")
    except Exception as e:
        print(f"prompt {len(system)+len(user):>7,} chars -> {time.time()-t:6.1f}s  FALLO: {str(e)[:60]}")
