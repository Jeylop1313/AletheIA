"""
Phase 2 orchestrator — internal data control.

    form export -> parse -> quality gates -> [optional] credential enrichment
                -> items(origin=INTERNAL, person_id=...) -> store

Per person, always. A profile belongs to someone; the role is an attribute of
that person, not the other way round. Aggregating by role is a view computed on
top (`role_profile`), never the stored unit — collapsing four Development
Managers into one average would destroy exactly the individual differences that
a development plan exists to address.

Role matching deserves a note. The form asks for a free-text job title, and
people write "MACHINE LEARNING ENGINEER" or "Ing. de ML". Matching that to a
`config/roles.yaml` id is done by alias lookup and is reported honestly:
unmatched responses are kept with `role_id = "unmapped:<label>"` rather than
guessed at, so nobody silently ends up compared against the wrong reference.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from ..core.llm import extractor as extractor_llm
from ..core.quality import QualityControl, QualityReport
from ..core.schemas import DERIVED_SUBTYPE, ExtractionBatch, Item, Origin, RawItem
from ..core.store import EvidenceStore
from ..core.taxonomy import DIMENSIONS
from ..export.jobbank_excel import build_from_store, write_jobbank
from ..sources.web import SourceRegistry
from .enrichment import DERIVED_CONFIDENCE_CEILING, CredentialEnricher, EnrichmentReport
from .form_reader import FormReader, FormSpec, Response, fold

log = logging.getLogger("aletheia.phase2")


class Phase2Pipeline:
    def __init__(self, roles_yaml: str = "config/roles.yaml",
                 sources_yaml: str = "config/sources.yaml",
                 form_yaml: str = "config/internal_form.yaml",
                 db: str = "out/aletheia.db", out_dir: str = "out",
                 salt: str = "aletheia"):
        self.roles = yaml.safe_load(open(roles_yaml, encoding="utf-8"))["roles"]
        self.registry = SourceRegistry(sources_yaml)
        self.store = EvidenceStore(db)
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.reader = FormReader(FormSpec.load(form_yaml), salt=salt)
        # G7 exists to catch "we could not find enough about this occupation".
        # Applied per person it would mean "this individual listed only two
        # responsibilities, so discard all of them" — which is wrong: a person
        # legitimately reports one education level. Phase 2 lowers the floor to
        # 1 and leaves every other gate untouched.
        thresholds = dict(self.registry.thresholds)
        thresholds["min_items_per_dimension"] = 1
        thresholds["min_confidence_tier_b_only"] = 0.0
        self.quality = QualityControl(self.store, thresholds,
                                      judge=None, use_nli=False)
        self._alias_index = self._build_alias_index()

    def _build_alias_index(self) -> dict[str, str]:
        index: dict[str, str] = {}
        for role in self.roles:
            for name in [role["name"], role["id"], *role.get("aliases", [])]:
                index[fold(name)] = role["id"]
        return index

    def match_role(self, label: str) -> str:
        """Alias lookup, then containment. Never a guess — see module docstring."""
        key = fold(label)
        if key in self._alias_index:
            return self._alias_index[key]
        for alias, role_id in self._alias_index.items():
            if len(alias) > 6 and (alias in key or key in alias):
                return role_id
        return f"unmapped:{key[:40]}"

    # =====================================================================
    def run(self, form_path: str | Path, enrich_credentials: bool = True,
            excel_path: str | None = None) -> dict[str, Any]:
        responses = self.reader.read(form_path)
        log.info("read %d responses from %s", len(responses), form_path)

        enricher = (CredentialEnricher(self.store, extractor_llm())
                    if enrich_credentials else None)
        enrichment_report = EnrichmentReport()

        all_items: list[Item] = []
        quality_reports: list[tuple[str, QualityReport]] = []
        unmapped: set[str] = set()

        for response in responses:
            role_id = self.match_role(response.role_label)
            if role_id.startswith("unmapped:"):
                unmapped.add(response.role_label)

            raw_items, evidence = self.reader.to_raw_items(response)
            # Evidence is stored per dimension so the gates can find it later.
            by_dimension: dict[str, list] = defaultdict(list)
            evidence_dimension = {}
            for item in raw_items:
                for evidence_id in item.evidence_ids:
                    evidence_dimension[evidence_id] = item.dimension_id
            for ev in evidence:
                by_dimension[evidence_dimension.get(ev.evidence_id, "unknown")].append(ev)
            for dimension_id, group in by_dimension.items():
                self.store.save_evidence_batch(group, role_id, dimension_id,
                                               origin=Origin.INTERNAL.value)

            if enricher:
                credentials = [i for i in raw_items
                               if i.subtype in ("certification", "course")]
                if credentials:
                    derived, syllabus_evidence, enrichment_report = enricher.enrich(
                        role_id, credentials, enrichment_report)
                    raw_items.extend(derived)

            items, report = self._verify(role_id, raw_items, response)
            all_items.extend(items)
            quality_reports.append((response.person_id, report))
            self.store.save_items(items)
            log.info("[%s] role=%s -> %d items (%d raw)",
                     response.person_id, role_id, len(items), report.raw_count)

        summary = {
            "responses": len(responses),
            "people": len({r.person_id for r in responses}),
            "items": len(all_items),
            "derived_items": sum(1 for i in all_items if i.subtype == DERIVED_SUBTYPE),
            "unmapped_role_labels": sorted(unmapped),
            "enrichment": {
                "credentials_seen": enrichment_report.credentials_seen,
                "credentials_resolved": enrichment_report.credentials_resolved,
                "cache_hits": enrichment_report.cache_hits,
                "not_found": enrichment_report.not_found,
            },
            "by_person": {
                person_id: {"accepted": r.accepted_count, "raw": r.raw_count,
                            "rejections": r.rejections}
                for person_id, r in quality_reports
            },
        }
        (self.out_dir / "phase2_report.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

        if excel_path:
            summary["excel"] = str(self.export_workbook(excel_path))

        if unmapped:
            log.warning("role labels not matched to config/roles.yaml: %s",
                        ", ".join(sorted(unmapped)))
        return summary

    def export_workbook(self, excel_path: str = "out/JobBank.xlsx") -> Path:
        """
        Regenerate the workbook from storage: phase 1 in Externo, phase 2 in
        Interno. Reads only — nothing is researched or re-extracted, so it is
        safe to run whenever either side has been updated.
        """
        names = {r["id"]: r["name"] for r in self.roles}
        dossiers = build_from_store(self.store, names)
        return write_jobbank(dossiers, excel_path, store=self.store,
                             role_names=names)

    # ---------------------------------------------------------------------
    def _verify(self, role_id: str, raw_items: list[RawItem],
                response: Response) -> tuple[list[Item], QualityReport]:
        batch = ExtractionBatch(items=raw_items)
        items, report = self.quality.run(role_id, batch, origin=Origin.INTERNAL)
        # person_id and criticality now travel through the gates on the Item
        # itself (see core/quality.py) — nothing to restore here.
        for item in items:
            if item.subtype == DERIVED_SUBTYPE:
                item.confidence = min(item.confidence, DERIVED_CONFIDENCE_CEILING)
        return items, report

    # ---------------------------------------------------------------------
    def role_profile(self, role_id: str) -> dict[str, list[dict]]:
        """
        A view, not stored data: what the people in this role collectively say
        the role requires. Criticality is averaged and the number of people who
        mentioned each item is kept — an item three of four incumbents raise is a
        different signal from one only a single person mentions.
        """
        rows = self.store.items_for(role_id, origin=Origin.INTERNAL.value)
        buckets: dict[tuple[str, str], list] = defaultdict(list)
        for row in rows:
            buckets[(row["dimension_id"], fold(row["canonical_text"]))].append(row)

        profile: dict[str, list[dict]] = {d.id: [] for d in DIMENSIONS}
        for (dimension_id, _), group in buckets.items():
            ratings = [r["criticality"] for r in group if r["criticality"] is not None]
            profile.setdefault(dimension_id, []).append({
                "canonical_text": group[0]["canonical_text"],
                "subtype": group[0]["subtype"],
                "people": len({r["person_id"] for r in group}),
                "avg_criticality": round(sum(ratings) / len(ratings), 2) if ratings else None,
                "derived": group[0]["subtype"] == DERIVED_SUBTYPE,
            })
        for dimension_id in profile:
            profile[dimension_id].sort(
                key=lambda e: (-e["people"], -(e["avg_criticality"] or 0)))
        return profile

    def close(self) -> None:
        self.store.close()
