"""
AletheIA command line.

One entry point, one sub-command per phase, so the interface does not have to be
redesigned when phases 2-4 land.

    python -m aletheia.cli ingest-onet data/onet_raw --version "O*NET 30.3"
    python -m aletheia.cli phase1 --plan-only --roles ai_ml_research_scientist
    python -m aletheia.cli phase1 --roles ai_ml_research_scientist -v
    python -m aletheia.cli phase1

Credentials are loaded from `.env` automatically — see core/config.py. A
variable already set in the shell overrides the file.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .core.config import load_env, require
from .core.taxonomy import DIMENSIONS


def _cmd_ingest_onet(args) -> int:
    from .sources.onet_db import ONetDatabase, ONetLocalConnector

    db = ONetDatabase(args.sqlite, version=args.version)
    print(f"Ingesting {args.folder} -> {args.sqlite}  ({args.version})\n")
    db.ingest(args.folder)

    connector = ONetLocalConnector(db)
    print("\nSmoke test:")
    results = []
    for term in ("data scientist", "software developer", "computer network architect"):
        results = connector.search_occupation(term, limit=2)
        print(f"  '{term}' -> {[(r['code'], r['title']) for r in results]}")
    if results:
        soc = results[0]["code"]
        for dimension in DIMENSIONS:
            n = len(connector.evidence_for(soc, dimension.id))
            print(f"  {soc} · {dimension.id:<32} {n} chunks")
    return 0


def _cmd_phase1(args) -> int:
    # Checked before importing the pipeline: the LLM client is built in the
    # Phase1Pipeline constructor, so a missing key would otherwise surface as a
    # KeyError from inside a library rather than as a setup message.
    require("GROQ_API_KEY")
    from .phase1_external.pipeline import Phase1Pipeline

    pipeline = Phase1Pipeline(db=args.db, use_subagents=not args.light)
    role_ids = args.roles or [r["id"] for r in pipeline.roles]

    if args.plan_only:
        for role_id in role_ids:
            plan = pipeline.build_plan(role_id)
            print(f"\n{'=' * 70}\n{plan.role_name}  ({role_id})\n{'=' * 70}")
            print(f"O*NET: {plan.onet_codes}   ESCO: {len(plan.esco_uris)} URIs")
            for dimension in DIMENSIONS:
                queries = plan.for_dimension(dimension.id)
                print(f"\n  {dimension.label}  ({len(queries)} queries)")
                for query in queries:
                    print(f"    [P{query.priority}] {query.source_id:<14} {query.query}")
        pipeline.close()
        return 0

    pipeline.run(role_ids, excel_path=args.excel)
    pipeline.close()
    return 0


def _cmd_phase2(args) -> int:
    from .phase2_internal.pipeline import Phase2Pipeline

    if args.synthetic:
        from .phase2_internal.synthetic import write_xlsx
        path = write_xlsx(args.form, people_per_role=args.people)
        print(f"Synthetic form written to {path}")
        if not args.run:
            return 0

    if args.enrich:
        require("GROQ_API_KEY")   # credential enrichment needs the model

    pipeline = Phase2Pipeline(db=args.db, salt=args.salt)
    summary = pipeline.run(args.form, enrich_credentials=args.enrich,
                           excel_path=args.excel)

    print(f"\nResponses: {summary['responses']}   People: {summary['people']}")
    print(f"Items: {summary['items']}   Derived from credentials: "
          f"{summary['derived_items']}")
    if summary["unmapped_role_labels"]:
        print("\nRole labels not matched to config/roles.yaml:")
        for label in summary["unmapped_role_labels"]:
            print(f"  - {label}")
        print("  Add them to the `alias` list of the right role and re-run.")

    if args.profile:
        profile = pipeline.role_profile(args.profile)
        print(f"\n=== Aggregated profile: {args.profile} ===")
        for dimension_id, entries in profile.items():
            if not entries:
                continue
            print(f"\n  {dimension_id}")
            for entry in entries[:8]:
                mark = " [derived]" if entry["derived"] else ""
                rating = (f" crit={entry['avg_criticality']}"
                          if entry["avg_criticality"] else "")
                print(f"    {entry['people']}x  {entry['canonical_text'][:64]}"
                      f"{rating}{mark}")
    pipeline.close()
    return 0


def _cmd_export(args) -> int:
    """Read-only: rebuilds the workbook from what is already stored."""
    from .phase2_internal.pipeline import Phase2Pipeline

    pipeline = Phase2Pipeline(db=args.db)
    path = pipeline.export_workbook(args.excel)
    external = len(pipeline.store.roles_with_items("external"))
    internal = len(pipeline.store.roles_with_items("internal"))
    print(f"Workbook -> {path}")
    print(f"  roles with external data: {external}")
    print(f"  roles with internal data: {internal}")
    pipeline.close()
    return 0


def _cmd_phase3(args) -> int:
    require("GROQ_API_KEY")
    from .export.reports import write_board_report, write_hr_report
    from .phase3_reasoning.pipeline import Phase3Pipeline

    context = ""
    if args.context and Path(args.context).exists():
        context = Path(args.context).read_text(encoding="utf-8-sig")
    elif args.context:
        context = args.context          # accept inline text too

    pipeline = Phase3Pipeline(db=args.db, organisation_context=context)

    if args.read_only:
        # Layer 1 only: no model, no cost. Useful to see what the data says
        # before spending anything on inference.
        inventory, observations, available = pipeline.read(
            _maybe_read(args.strategy), use_history=not args.no_history)
        print(f"\nConceptos: {len(inventory.entries)}   "
              f"Personas: {inventory.people}")
        print(f"Contrastes disponibles: {[c.value for c in available]}\n")
        for observation in observations[:40]:
            flag = "  [1 persona]" if observation.single_person else ""
            print(f"  ({observation.kind.value}) {observation.label}{flag}")
        if len(observations) > 40:
            print(f"  ... y {len(observations) - 40} mas")
        pipeline.close()
        return 0

    if args.no_precedents and args.precedent_limit is not None:
        print("Aviso: --no-precedents apaga la capa entera, asi que "
              "--precedent-limit no tiene efecto.")

    report = pipeline.run(strategy_path=args.strategy,
                          use_history=not args.no_history,
                          with_precedents=not args.no_precedents,
                          precedent_limit=args.precedent_limit)

    print(f"\nHipotesis que sobrevivieron: {len(report.survived)}")
    print(f"Descartadas: {len(report.discarded)}")
    for hypothesis, refutation in report.discarded:
        print(f"  - [{refutation.verdict.value}] {hypothesis.statement[:70]}")

    if not args.no_reports:
        board = write_board_report(report, args.board, pipeline.store,
                                   context, pipeline.role_names)
        hr = write_hr_report(report, pipeline.store, args.hr, pipeline.role_names)
        print(f"\nInforme junta : {board}")
        print(f"Informe GH    : {hr}")
        print("Trazabilidad  : el anexo de cada informe queda junto a el, "
              "con sufijo _trazabilidad.md")
    pipeline.close()
    return 0


def _maybe_read(path: str | None) -> str:
    if not path or not Path(path).exists():
        return ""
    from .phase3_reasoning.pipeline import _read_document
    return _read_document(path)


def _cmd_not_implemented(phase: str):
    def runner(_args) -> int:
        print(f"Phase {phase} is not implemented yet. "
              f"See src/aletheia/phase{phase}_*/__init__.py for the intended design.")
        return 1
    return runner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aletheia",
        description="AletheIA — occupational architecture with grounded agents")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest-onet",
                            help="load the downloadable O*NET database into SQLite (run once)")
    ingest.add_argument("folder", help="folder holding the unzipped O*NET .txt files")
    ingest.add_argument("--sqlite", default="out/onet.db")
    ingest.add_argument("--version", default="O*NET 30.3",
                        help="exact release; recorded on every evidence chunk")
    ingest.set_defaults(func=_cmd_ingest_onet)

    phase1 = sub.add_parser("phase1", help="external data control")
    phase1.add_argument("--roles", nargs="*", help="role ids; defaults to all")
    phase1.add_argument("--plan-only", action="store_true",
                        help="print the research plan without spending any searches")
    phase1.add_argument("--light", action="store_true",
                        help="skip the 6 sub-agent syntheses (~3 model calls per "
                             "role instead of ~9; for tight free-tier quotas)")
    phase1.add_argument("--excel", default="out/JobBank.xlsx")
    phase1.add_argument("--db", default="out/aletheia.db")
    phase1.set_defaults(func=_cmd_phase1)

    phase2 = sub.add_parser("phase2", help="internal data control")
    phase2.add_argument("--form",
                        default="data/internal_raw/formulario_sintetico.xlsx",
                        help="exported form spreadsheet (.xlsx or .csv)")
    phase2.add_argument("--synthetic", action="store_true",
                        help="generate a synthetic form first")
    phase2.add_argument("--run", action="store_true",
                        help="with --synthetic, also process it")
    phase2.add_argument("--people", type=int, default=3,
                        help="synthetic responses per role")
    phase2.add_argument("--enrich", action="store_true",
                        help="look up course/certificate syllabi to derive skills")
    phase2.add_argument("--profile", metavar="ROLE_ID",
                        help="print the aggregated profile for one role")
    phase2.add_argument("--salt", default="aletheia",
                        help="salt for the pseudonymous person_id")
    phase2.add_argument("--excel", default="out/JobBank.xlsx",
                        help="workbook to write; set empty to skip")
    phase2.add_argument("--db", default="out/aletheia.db")
    phase2.set_defaults(func=_cmd_phase2)

    export = sub.add_parser(
        "export", help="regenerate the workbook from storage (no research)")
    export.add_argument("--excel", default="out/JobBank.xlsx")
    export.add_argument("--db", default="out/aletheia.db")
    export.set_defaults(func=_cmd_export)

    phase3 = sub.add_parser("phase3", help="reasoning layer")
    phase3.add_argument("--strategy", metavar="PATH",
                        help="OKRs / strategic plan: pdf, docx, pptx, xlsx, txt "
                             "or md. Optional — without it the report compares "
                             "against the market instead of against the plan")
    phase3.add_argument("--context", metavar="PATH_OR_TEXT",
                        help="sector, size, maturity stage of the organisation")
    phase3.add_argument("--read-only", action="store_true",
                        help="layer 1 only: observations without any model call")
    phase3.add_argument("--no-precedents", action="store_true",
                        help="skip the precedent search (fewer calls)")
    phase3.add_argument("--precedent-limit", type=int, metavar="N",
                        help="run the precedent layer over the first N "
                             "hypotheses only. Every hypothesis still reaches "
                             "refutation, so a limited run stays comparable "
                             "with a full one. Use N=1 to exercise the layer "
                             "for a fraction of the cost")
    phase3.add_argument("--no-history", action="store_true",
                        help="ignore the previous run's snapshot")
    phase3.add_argument("--no-reports", action="store_true")
    phase3.add_argument("--board", default="out/informe_junta.md")
    phase3.add_argument("--hr", default="out/informe_gestion_humana.md")
    phase3.add_argument("--db", default="out/aletheia.db")
    phase3.set_defaults(func=_cmd_phase3)

    for number, name in ((4, "delivery and follow-up"),):
        stub = sub.add_parser(f"phase{number}", help=f"{name} (not implemented)")
        stub.set_defaults(func=_cmd_not_implemented(str(number)))

    args = parser.parse_args(argv)
    loaded = load_env()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    if loaded:
        logging.getLogger("aletheia").debug(
            "loaded from .env: %s", ", ".join(sorted(loaded)))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
