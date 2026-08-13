import sys, time
sys.path.insert(0, "src")
from aletheia.core.config import load_env; load_env()
from aletheia.core.llm import LLM
from aletheia.core.schemas import ExtractionBatch

user = ("Extrae dos items de esta lista:\n"
        "- Programacion en Python\n- Analisis estadistico\n"
        "Usa dimension_id='technical_skills_knowledge', "
        "evidence_ids=['ev_0000000000000001'], quotes=['Python'].")

for name in ["deepseek-ai/DeepSeek-V4-Flash-0731",
             "google/gemma-4-26B-A4B-it",
             "zai-org/GLM-4.7-Flash",
             "Qwen/Qwen3.6-35B-A3B",
             "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B"]:
    t = time.time()
    try:
        r = LLM(name, max_tokens=4000).structured("Eres un extractor. Devuelve JSON.",
                                                  user, ExtractionBatch, max_retries=1)
        print(f"{time.time()-t:6.1f}s  {len(r.items)} items  {name}")
    except Exception as e:
        print(f"{time.time()-t:6.1f}s  FALLO      {name}  ->  {str(e)[:70]}")
