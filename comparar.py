import sys, time
sys.path.insert(0, "src")
from aletheia.core.config import load_env; load_env()
from aletheia.core.llm import LLM
from aletheia.core.schemas import ExtractionBatch
from aletheia.phase1_external import prompts

system = prompts.EXTRACTOR_SYSTEM.format(dimension_ids=prompts.dimension_ids_literal())
bullets = "\n".join(f"- Funcion numero {i} del cargo [ev_{i:016x}]" for i in range(1, 13))
full = "\n".join(f"[ev_{i:016x}] fuente onet\n---\n" + "texto de evidencia " * 40
                 for i in range(1, 13))

modelos = [
    "deepseek-ai/DeepSeek-V4-Flash-0731",
    "google/gemma-4-26B-A4B-it",
    "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B",
    "google/gemma-4-31B-it",
    "Qwen/Qwen3.6-35B-A3B",
]

print(f"{'modelo':<45} {'3k':>8} {'8k':>8} {'13k':>8}  items")
for m in modelos:
    fila, ok = [], 0
    for tam in (0, 5000, 20000):
        dossier = full[:tam] if tam else "(sin dossier)"
        user = f"## SECCION\n{bullets}\n\n## DOSSIER\n{dossier}\n\nExtrae los items."
        t = time.time()
        try:
            r = LLM(m, max_tokens=8000).structured(system, user, ExtractionBatch,
                                                   max_retries=1)
            fila.append(f"{time.time()-t:7.1f}s"); ok = len(r.items)
        except Exception:
            fila.append("   FALLO")
    print(f"{m:<45} {' '.join(fila)}  {ok}")
