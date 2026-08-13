"""
Phase 3 orchestrator — the reasoning layer.

    raw internal inventory (unsummarised)
        + contrast A (standard)   always
        + contrast B (strategy)   optional, if OKRs uploaded
        + contrast C (history)    optional, second run onwards
              ↓
        hypotheses
              ↓
        precedent search  →  structural mapping
              ↓
        refutation (blind to the upstream argument)
              ↓
        two reports: board and HR committee

Optionality is a property of the architecture, not a flag. Each contrast is
independent and degrades on its own: without OKRs the board report drops from
"can we execute what we said" to "where we stand against the market" — still
useful, a different conversation.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

from ..core.llm import reasoner as reasoner_llm
from ..core.schemas import (
    ContrastKind, Hypothesis, Observation, Refutation, RefutationVerdict,
    StrategicReport,
)
from ..core.store import EvidenceStore
from .agents import (
    Hypothesiser, PrecedentResearcher, PrecedentSources, Refuter, StructuralMapper,
)
from .reading import (
    Inventory, contrast_history, contrast_standard, contrast_strategy, snapshot,
)

log = logging.getLogger("aletheia.phase3")

SNAPSHOT_FILE = "phase3_snapshot.json"


class Phase3Pipeline:
    def __init__(self, roles_yaml: str = "config/roles.yaml",
                 precedent_yaml: str = "config/precedent_sources.yaml",
                 db: str = "out/aletheia.db", out_dir: str = "out",
                 organisation_context: str = ""):
        self.roles = yaml.safe_load(open(roles_yaml, encoding="utf-8"))["roles"]
        self.role_names = {r["id"]: r["name"] for r in self.roles}
        self.store = EvidenceStore(db)
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.sources = PrecedentSources(precedent_yaml)
        self.context = organisation_context or (
            "Contexto de la organizacion no suministrado. Evita suposiciones "
            "sobre sector, tamano o etapa de madurez.")

        self.hypothesiser = Hypothesiser()
        self.researcher = PrecedentResearcher(self.store, self.sources)
        self.mapper = StructuralMapper()
        self.refuter = Refuter()

    # =====================================================================
    def read(self, strategy_text: str = "",
             use_history: bool = True) -> tuple[Inventory, list[Observation],
                                                list[ContrastKind]]:
        """Layer 1. No model runs here — counting and comparison only."""
        inventory = Inventory(self.store)
        observations = contrast_standard(inventory, self.store)
        available = [ContrastKind.STANDARD]

        if strategy_text.strip():
            observations += contrast_strategy(inventory, strategy_text)
            available.append(ContrastKind.STRATEGY)
        else:
            log.info("no strategy document: contrast B unavailable")

        previous = self._load_snapshot() if use_history else {}
        if previous:
            observations += contrast_history(inventory, previous)
            available.append(ContrastKind.HISTORY)
        else:
            log.info("no previous run: contrast C unavailable")

        log.info("inventory: %d concepts, %d people, %d observations",
                 len(inventory.entries), inventory.people, len(observations))
        return inventory, observations, available

    # ---------------------------------------------------------------------
    def run(self, strategy_path: str | None = None, use_history: bool = True,
            with_precedents: bool = True, precedent_limit: int | None = None,
            save_snapshot: bool = True) -> StrategicReport:
        """
        `precedent_limit` caps how many hypotheses go through the precedent
        layer. It exists to make the layer testable: a full run is one plan,
        one extraction and one mapper call per precedent, per hypothesis, plus
        the web fetches — an order of magnitude more than a --no-precedents run.
        Limiting to one hypothesis buys the same diagnostic for a fifth of that,
        and until this layer has run once there is nothing to diagnose.

        The cap is on the precedent search alone. Every hypothesis still reaches
        refutation, so the ones without precedents are refuted exactly as they
        were before — which keeps the limited run comparable to the last one.
        """
        strategy_text = ""
        if strategy_path and Path(strategy_path).exists():
            strategy_text = _read_document(strategy_path)
            log.info("strategy document loaded: %d chars", len(strategy_text))

        inventory, observations, available = self.read(strategy_text, use_history)
        if not observations:
            log.warning("no observations: is there phase 2 data in the database?")

        log.info("proposing hypotheses...")
        hypotheses = self.hypothesiser.propose(
            inventory.as_prompt_block(), observations, self.context, strategy_text)
        for hypothesis in hypotheses:
            hypothesis.contrasts_used = available
        log.info("%d hypotheses proposed", len(hypotheses))

        if with_precedents:
            targets = hypotheses if precedent_limit is None \
                else hypotheses[:max(0, precedent_limit)]
            if precedent_limit is not None:
                log.warning("precedent layer limited to %d of %d hypotheses: %s",
                            len(targets), len(hypotheses),
                            ", ".join(h.hypothesis_id for h in targets))
            for hypothesis in targets:
                self._add_precedents(hypothesis)
        else:
            log.warning("precedent layer skipped entirely (--no-precedents)")

        log.info("refuting...")
        refutations = self.refuter.challenge_all(hypotheses, observations, self.context)

        survived = [h for h in hypotheses
                    if refutations[h.hypothesis_id].verdict in
                    (RefutationVerdict.SURVIVES, RefutationVerdict.WEAKENED)]
        not_evaluated = [(h, refutations[h.hypothesis_id]) for h in hypotheses
                         if refutations[h.hypothesis_id].verdict
                         is RefutationVerdict.NOT_EVALUATED]
        judged = set(id(h) for h in survived) | {
            id(h) for h, _ in not_evaluated}
        discarded = [(h, refutations[h.hypothesis_id]) for h in hypotheses
                     if id(h) not in judged]
        log.info("survived %d, discarded %d, not evaluated %d (of %d)",
                 len(survived), len(discarded), len(not_evaluated), len(hypotheses))
        if not_evaluated:
            log.warning("no evaluadas por fallo tecnico: %s",
                        ", ".join(h.hypothesis_id for h, _ in not_evaluated))

        gaps = self._data_gaps(inventory, available, with_precedents,
                               precedent_limit, len(hypotheses))
        for hypothesis, refutation in not_evaluated:
            gaps.append(f"Hipotesis sin evaluar ({hypothesis.hypothesis_id}): "
                        f"{hypothesis.statement[:90]}. {refutation.reasoning[:160]}")

        report = StrategicReport(
            roles_covered=[self.role_names.get(r, r) for r in inventory.role_ids],
            people_count=inventory.people,
            contrasts_available=available,
            survived=survived, discarded=discarded, not_evaluated=not_evaluated,
            data_gaps=gaps)

        (self.out_dir / "phase3_findings.json").write_text(
            report.model_dump_json(indent=2), encoding="utf-8")
        if save_snapshot:
            self._save_snapshot(snapshot(inventory))
        return report

    # ---------------------------------------------------------------------
    def _add_precedents(self, hypothesis: Hypothesis) -> None:
        try:
            plan = self.researcher.plan(hypothesis, self.context)
        except Exception as exc:
            log.warning("[%s] precedent planning failed: %s",
                        hypothesis.hypothesis_id, exc)
            return
        hypothesis.similarity = plan.similarity

        if not plan.negative_case_queries:
            # The planner is required to hunt for failures. If it did not, the
            # set that comes back will be successes only, which reads as
            # confirmation and is survivorship bias.
            log.warning("[%s] planner produced no negative-case queries",
                        hypothesis.hypothesis_id)

        evidence = self.researcher.collect(hypothesis.hypothesis_id, plan)
        hypothesis.precedents = self.researcher.extract(hypothesis, evidence)
        log.info("[%s] %d precedents from %d chunks",
                 hypothesis.hypothesis_id, len(hypothesis.precedents), len(evidence))

        if hypothesis.precedents:
            hypothesis.precedents = self.mapper.judge_all(hypothesis)
            kept = sum(1 for p in hypothesis.precedents if p.structural_match)
            unevaluated = sum(1 for p in hypothesis.precedents
                              if p.structural_match is None)
            log.info("[%s] %d of %d survive structural mapping%s",
                     hypothesis.hypothesis_id, kept, len(hypothesis.precedents),
                     f" ({unevaluated} not evaluated)" if unevaluated else "")

    # ---------------------------------------------------------------------
    def _data_gaps(self, inventory: Inventory, available: list[ContrastKind],
                   with_precedents: bool = True,
                   precedent_limit: int | None = None,
                   hypothesis_count: int = 0) -> list[str]:
        """
        Stated plainly, because a board discounts a presentation that sounds
        certain of itself.

        A layer that did not run belongs here for the same reason a missing
        contrast does. Without it the report reads as complete: the reader has
        no way to tell "no comparable case exists" from "we did not look".
        """
        gaps: list[str] = []
        if not with_precedents:
            gaps.append("Capa de precedentes no ejecutada en esta corrida: la "
                        "ausencia de casos comparables no significa que no "
                        "existan, sino que no se buscaron.")
        elif precedent_limit is not None and precedent_limit < hypothesis_count:
            gaps.append(f"Capa de precedentes ejecutada solo sobre "
                        f"{precedent_limit} de {hypothesis_count} hipotesis. "
                        "Las restantes no tienen contraste analogico.")
        if ContrastKind.STRATEGY not in available:
            gaps.append("Sin documento de estrategia: no se puede afirmar si la "
                        "capacidad interna respalda lo que la direccion declaro. "
                        "El informe compara contra el mercado, no contra el plan.")
        if ContrastKind.HISTORY not in available:
            gaps.append("Primera corrida: no hay lectura de movimiento. El valor "
                        "de este instrumento aparece en la segunda comparacion.")
        for role_id in inventory.role_ids:
            people = len({i.person_id for e in inventory.all()
                          for i in e.items if i.role_id == role_id and i.person_id})
            if people < 2:
                gaps.append(f"{self.role_names.get(role_id, role_id)}: solo "
                            f"{people} respuesta(s). Sin contraste entre titulares.")
        external = set(self.store.roles_with_items("external"))
        missing = [r for r in inventory.role_ids if r not in external]
        if missing:
            gaps.append("Sin perfil externo (fase 1): "
                        + ", ".join(self.role_names.get(r, r) for r in missing))
        return gaps

    # ---------------------------------------------------------------------
    def _snapshot_path(self) -> Path:
        return self.out_dir / SNAPSHOT_FILE

    def _load_snapshot(self) -> dict:
        path = self._snapshot_path()
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_snapshot(self, state: dict) -> None:
        self._snapshot_path().write_text(
            json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    def close(self) -> None:
        self.store.close()


def _read_document(path: str | Path) -> str:
    """
    Accept whatever the company already has — minutes, a deck, a text file. The
    upload stays comfortable on purpose: requiring a structured form to capture
    priorities would mean this input never arrives.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8-sig", errors="replace")
    if suffix == ".pdf":
        try:
            import subprocess
            return subprocess.run(["pdftotext", "-layout", str(path), "-"],
                                  capture_output=True, text=True).stdout
        except Exception:
            return ""
    if suffix == ".docx":
        try:
            from docx import Document
            return "\n".join(p.text for p in Document(str(path)).paragraphs)
        except Exception:
            return ""
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            return "\n".join(
                " ".join(str(c) for c in row if c is not None)
                for ws in wb for row in ws.iter_rows(values_only=True))
        except Exception:
            return ""
    if suffix == ".pptx":
        try:
            from pptx import Presentation
            return "\n".join(
                shape.text for slide in Presentation(str(path)).slides
                for shape in slide.shapes if hasattr(shape, "text"))
        except Exception:
            return ""
    return path.read_text(encoding="utf-8-sig", errors="replace")
