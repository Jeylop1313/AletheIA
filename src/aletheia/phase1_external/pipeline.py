"""
Phase 1 orchestrator.

A role flows through: plan -> collect -> parallel synthesis -> reflection loop
-> report -> extraction -> quality gates -> persistence.

State lives in SQLite, not in memory. If the process dies on role 7 of 10, the
next run resumes from there without re-spending searches. Same reason Gemini
Deep Research uses an async task manager with shared state: a failure 40 minutes
in must not cost those 40 minutes.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import yaml

from ..core.llm import extractor as extractor_llm
from ..core.quality import QualityControl, QualityReport
from ..core.schemas import Origin, PlannedQuery, ResearchPlan, RoleDossier
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS, get as get_dimension
from ..export.jobbank_excel import write_jobbank
from ..sources.web import SourceRegistry
from .agents import Collector, Extractor, Planner, Reporter, Researcher, Supervisor

log = logging.getLogger("aletheia.phase1")


class Phase1Pipeline:
    def __init__(self, roles_yaml: str = "config/roles.yaml",
                 sources_yaml: str = "config/sources.yaml",
                 db: str = "out/aletheia.db", out_dir: str = "out",
                 use_subagents: bool = True):
        self.roles = yaml.safe_load(open(roles_yaml, encoding="utf-8"))["roles"]
        self.registry = SourceRegistry(sources_yaml)
        self.store = EvidenceStore(db)
        self.out_dir = Path(out_dir)
        (self.out_dir / "reports").mkdir(parents=True, exist_ok=True)
        (self.out_dir / "plans").mkdir(parents=True, exist_ok=True)

        # Sub-agents cost 6 of the ~9 reasoner calls per role. On a quota as
        # tight as Gemini's free tier (20 requests/day/model) that is the whole
        # budget. Disabling them drops a role to ~3 calls; the writer then works
        # straight off the per-dimension dossier, which since the budget fix
        # carries ~27 chunks per dimension on its own.
        self.use_subagents = use_subagents
        self.planner = Planner(self.registry)
        self.collector = Collector(self.registry, self.store)
        self.researcher = Researcher(self.store)
        self.supervisor = Supervisor(self.store, self.registry.thresholds)
        self.reporter = Reporter(self.store)
        self.extractor = Extractor(self.store)
        self.quality = QualityControl(self.store, self.registry.thresholds,
                                      judge=extractor_llm())

    # =====================================================================
    def role(self, role_id: str) -> dict[str, Any]:
        for entry in self.roles:
            if entry["id"] == role_id:
                return entry
        raise KeyError(f"Role not found: {role_id}")

    # -------------------------------------------------------------- step A
    def build_plan(self, role_id: str, persist: bool = True) -> ResearchPlan:
        log.info("[%s] planning...", role_id)
        plan = self.planner.plan(self.role(role_id))
        if persist:
            (self.out_dir / "plans" / f"{role_id}.json").write_text(
                plan.model_dump_json(indent=2), encoding="utf-8")
        self.store.log(role_id, "plan",
                       f"{len(plan.queries)} queries, O*NET={plan.onet_codes}, "
                       f"ESCO={len(plan.esco_uris)}")
        return plan

    def load_plan(self, role_id: str) -> ResearchPlan | None:
        path = self.out_dir / "plans" / f"{role_id}.json"
        if path.exists():
            return ResearchPlan.model_validate_json(path.read_text(encoding="utf-8"))
        return None

    # -------------------------------------------------------------- step B
    def research(self, plan: ResearchPlan) -> tuple[dict[str, str], int]:
        """Collection + synthesis + reflection loop. Returns (syntheses, iterations)."""
        executed = [q.query for q in plan.queries]

        for dimension in DIMENSIONS:
            n = self.collector.collect(plan, dimension.id)
            log.info("[%s] %s -> %d chunks", plan.role_id, dimension.id, n)

        iteration = 0
        if self.use_subagents:
            syntheses = self.researcher.synthesize_all(plan.role_id, plan.role_name)
        else:
            syntheses = {d.id: "(sintesis omitida: modo --light)" for d in DIMENSIONS}
            log.info("[%s] light mode: skipping sub-agent syntheses", plan.role_id)

        while True:
            iteration += 1
            decision = self.supervisor.assess(plan.role_id, plan.role_name,
                                              syntheses, executed, iteration)
            self.store.log(plan.role_id, f"supervisor:iter{iteration}", decision.reasoning)
            log.info("[%s] iter %d: %s", plan.role_id, iteration,
                     decision.reasoning[:150])
            if not decision.keep_going:
                break

            progressed = False
            for assessment in decision.assessments:
                if assessment.sufficient or not assessment.suggested_queries:
                    continue
                extra = [
                    PlannedQuery(dimension_id=assessment.dimension_id,
                                 source_id=source.id, query=query, priority=1,
                                 rationale=f"gap iter {iteration}")
                    for query in assessment.suggested_queries[:4]
                    for source in self.registry.for_dimension(assessment.dimension_id)[:2]
                ]
                if not extra:
                    continue
                progressed = True
                executed.extend(q.query for q in extra)
                collected = self.collector.collect(
                    plan, assessment.dimension_id, queries=extra)
                if collected and self.use_subagents:
                    syntheses[assessment.dimension_id] = self.researcher.synthesize(
                        plan.role_id, plan.role_name,
                        get_dimension(assessment.dimension_id))
            if not progressed:
                break
        return syntheses, iteration

    # -------------------------------------------------------------- step C
    def process_role(self, role_id: str,
                     reuse_plan: bool = True) -> tuple[RoleDossier, QualityReport]:
        started = time.time()
        plan = (self.load_plan(role_id) if reuse_plan else None) or self.build_plan(role_id)

        syntheses, iterations = self.research(plan)

        log.info("[%s] writing report...", role_id)
        report = self.reporter.write(role_id, plan.role_name, syntheses)
        # utf-8-sig: without a BOM, PowerShell and Notepad render the accents
        # as mojibake ("ocupaciÃ³n"). The file itself was always fine.
        (self.out_dir / "reports" / f"{role_id}.md").write_text(
            report, encoding="utf-8-sig")
        self.store.save_report(role_id, report, iterations)

        log.info("[%s] extracting items...", role_id)
        batch = self.extractor.extract(role_id, plan.role_name, report)

        log.info("[%s] quality control (%d raw items)...", role_id, len(batch.items))
        items, quality_report = self.quality.run(role_id, batch, origin=Origin.EXTERNAL)
        self.store.save_items(items)

        evidence = self.store.evidence_for(role_id)
        dossier = RoleDossier(
            role_id=role_id, role_name=plan.role_name, report_markdown=report,
            items=items,
            dimensions_without_data=quality_report.dimensions_without_data,
            evidence_count=len(evidence), url_count=len({e.url for e in evidence}),
            iterations=iterations)
        log.info("[%s] done in %.1fs | %d verified items | rejection %.1f%%",
                 role_id, time.time() - started, len(items),
                 quality_report.rejection_rate * 100)
        return dossier, quality_report

    # -------------------------------------------------------------- step D
    def run(self, role_ids: list[str] | None = None,
            excel_path: str = "out/JobBank.xlsx") -> list[RoleDossier]:
        ids = role_ids or [r["id"] for r in self.roles]
        dossiers: list[RoleDossier] = []
        reports: list[tuple[str, QualityReport]] = []

        for role_id in ids:
            try:
                dossier, quality_report = self.process_role(role_id)
                dossiers.append(dossier)
                reports.append((role_id, quality_report))
            except Exception as exc:
                log.exception("[%s] FAILED: %s", role_id, exc)
                self.store.log(role_id, "error", str(exc))

        # Passing the store lets the workbook carry phase 2 alongside phase 1
        # whenever the internal form has been processed.
        names = {r["id"]: r["name"] for r in self.roles}
        path = write_jobbank(dossiers, excel_path, store=self.store,
                             role_names=names)
        log.info("JobBank written to %s", path)

        summary = {
            "roles_processed": len(dossiers),
            "total_items": sum(len(d.items) for d in dossiers),
            "by_role": {
                role_id: {
                    "accepted": r.accepted_count,
                    "raw": r.raw_count,
                    "rejection_rate": round(r.rejection_rate, 4),
                    "rejections": r.rejections,
                    "dimensions_without_data": r.dimensions_without_data,
                }
                for role_id, r in reports
            },
        }
        (self.out_dir / "quality_report.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        return dossiers

    def close(self) -> None:
        self.store.close()
