"""
Local connector for the downloadable O*NET database (release 30.3 schema).

Preferred over the Web Services API, for four reasons:

  1. Licensing: the API forbids personal use; the database allows it. CC-BY,
     commercial use permitted with attribution.
  2. Reproducibility: the database is a versioned snapshot. "O*NET 30.3" is
     auditable; "the API at some point in August" is not.
  3. Speed: 60 cells against local tables take seconds, not ~180 HTTP calls
     with 429s in between.
  4. Coverage: it ships tables the API does not expose, and keeps the rating
     scales per descriptor — exactly what is needed to weight criticality.

Download: https://www.onetcenter.org/database.html -> "tabular data files" (CSV).

## Schema drift in 30.3 — read before editing

The release renamed and split several tables. Anything assuming the pre-30.x
layout is wrong:

  Skills                          -> essential_skills + transferable_skills
  Technology Skills               -> software_skills  (Workplace Example, Element Name)
  Alternate Titles                -> job_titles       (Job Title)
  Education, Training, Experience -> education + training_and_experience
  DWA Reference                   -> gone; tasks_to_dwas now carries DWA Element Name

And the trap that costs the most time: **work_styles no longer uses the IM/LV
scales.** It uses DR (Distinctiveness Rank) and WI (Work Styles Impact). A query
filtering on scale_id='IM' returns zero rows silently, which reads downstream as
"no data for behavioural competencies" rather than as a bug.

Because scale ids vary per table, `_descriptors` takes them as parameters and
reads the value range from `scales_reference` at runtime rather than hard-coding
a "/5". Column presence is probed too (`work_styles` has no Recommend Suppress
column), so a missing column degrades instead of raising.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Iterable, Optional

from ..core.schemas import Evidence, Tier
from .web import chunk_text

# Tables we need, keyed by SQLite table name; value is the normalised file stem.
TABLES: dict[str, str] = {
    # occupational identity
    "occupation_data":        "occupationdata",
    "job_titles":             "jobtitles",
    "sample_of_reported_titles": "sampleofreportedtitles",
    "related_occupations":    "relatedoccupations",
    # descriptors
    "essential_skills":       "essentialskills",
    "transferable_skills":    "transferableskills",
    "knowledge":              "knowledge",
    "abilities":              "abilities",
    "work_styles":            "workstyles",
    "work_activities":        "workactivities",
    "work_context":           "workcontext",
    "work_context_categories": "workcontextcategories",
    "software_skills":        "softwareskills",
    # tasks and activities
    "task_statements":        "taskstatements",
    "task_ratings":           "taskratings",
    "tasks_to_dwas":          "taskstodwas",
    "gwas_to_iwas_to_dwas":   "gwastoiwastodwas",
    # education and experience
    "education":              "education",
    "education_categories":   "educationcategories",
    "training_and_experience": "trainingandexperience",
    "training_and_experience_categories": "trainingandexperiencecategories",
    "job_zones":              "jobzones",
    "job_zone_reference":     "jobzonereference",
    # metadata
    "content_model_reference": "contentmodelreference",
    "scales_reference":       "scalesreference",
}

# How many descriptors to take per dimension (most important first).
TOP_N = 15
# Importance floor on the O*NET 1-5 IM scale. Below this is noise.
MIN_IMPORTANCE = 3.0


def _norm_filename(name: str) -> str:
    """'Task Statements.csv' -> 'taskstatements'. Release-tolerant."""
    stem = unicodedata.normalize("NFKD", Path(name).stem.lower())
    return re.sub(r"[^a-z0-9]", "", stem)


def _norm_column(name: str) -> str:
    """'O*NET-SOC Code' -> 'onet_soc_code'"""
    name = name.strip().lower().replace("*", "").replace("-", "_")
    return re.sub(r"[^a-z0-9]+", "_", name).strip("_")


class ONetDatabase:
    """Ingestion and querying of the local database."""

    def __init__(self, sqlite_path: str | Path = "out/onet.db",
                 version: str = "O*NET 30.3"):
        self.path = Path(sqlite_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.version = version
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

    # ---------------------------------------------------------- ingestion
    def ingest(self, folder: str | Path, verbose: bool = True) -> dict[str, int]:
        """
        Load the O*NET data files into SQLite. Idempotent: each table is
        recreated. Run ONCE after downloading; afterwards the pipeline only reads.
        """
        import pandas as pd

        folder = Path(folder)
        if not folder.exists():
            raise FileNotFoundError(f"Folder does not exist: {folder}")

        on_disk: dict[str, Path] = {}
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in (".csv", ".txt", ".tsv"):
                on_disk[_norm_filename(path.name)] = path

        loaded: dict[str, int] = {}
        missing: list[str] = []

        for table, key in TABLES.items():
            path = on_disk.get(key)
            if path is None:
                missing.append(f"{table} (expected a file like '{key}')")
                continue
            sep = "," if path.suffix.lower() == ".csv" else "\t"
            df = pd.read_csv(path, sep=sep, dtype=str, encoding="utf-8",
                             on_bad_lines="skip", low_memory=False)
            df.columns = [_norm_column(c) for c in df.columns]
            for numeric in ("data_value", "minimum", "maximum", "index"):
                if numeric in df.columns:
                    df[numeric] = pd.to_numeric(df[numeric], errors="coerce")
            df.to_sql(table, self.conn, if_exists="replace", index=False)
            loaded[table] = len(df)
            if verbose:
                print(f"  {table:<40} {len(df):>9,} rows")

        self._create_indexes()
        self.conn.commit()

        if missing and verbose:
            print("\n  Not found (check the download if a dimension looks empty):")
            for entry in missing:
                print(f"    - {entry}")
        return loaded

    def _create_indexes(self) -> None:
        for table in TABLES:
            if not self.has_table(table):
                continue
            for column in ("onet_soc_code", "element_id"):
                if self.has_column(table, column):
                    try:
                        self.conn.execute(
                            f"CREATE INDEX IF NOT EXISTS ix_{table}_{column} "
                            f"ON {table}({column})")
                    except sqlite3.OperationalError:
                        pass

    # ------------------------------------------------------------ querying
    def has_table(self, table: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone() is not None

    def has_column(self, table: str, column: str) -> bool:
        if not self.has_table(table):
            return False
        cols = {r["name"] for r in
                self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
        return column in cols

    def is_ready(self) -> bool:
        return self.has_table("occupation_data") and self.has_table("knowledge")

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        try:
            return self.conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []

    def scale_range(self, scale_id: str) -> tuple[float, float] | None:
        rows = self.query(
            "SELECT minimum, maximum FROM scales_reference WHERE scale_id=?",
            (scale_id,))
        if not rows or rows[0]["maximum"] is None:
            return None
        return float(rows[0]["minimum"] or 0), float(rows[0]["maximum"])


class ONetLocalConnector:
    """
    Same interface as `ONetApiConnector`: `search_occupation` and `evidence_for`.
    The rest of the pipeline cannot tell which one it is using.
    """

    URL_BASE = "https://www.onetonline.org/link/details/"

    def __init__(self, db: ONetDatabase | None = None,
                 sqlite_path: str | Path = "out/onet.db"):
        self.db = db or ONetDatabase(sqlite_path)
        self.active = self.db.is_ready()
        self.mode = "local"
        self._scales: dict[str, tuple[float, float] | None] = {}

    # --------------------------------------------------------------- search
    def search_occupation(self, term: str, limit: int = 5) -> list[dict]:
        """
        Replaces the API keyword search. Looks in official titles, in
        `job_titles` (lay/alternate titles) and in `sample_of_reported_titles`,
        where market synonyms live. That is where an emerging role such as
        "MLOps Engineer" finds its anchor — the official title never mentions it.
        """
        if not self.active:
            return []
        pattern = f"%{term.strip().lower()}%"
        # One occupation may match in all three tables. Collapse to one row per
        # SOC code, keeping the best rank: an official-title hit outranks a lay
        # title, which outranks an incumbent-reported one.
        rows = self.db.query(
            """
            SELECT code, title, MIN(rank) AS best_rank FROM (
                SELECT o.onet_soc_code AS code, o.title AS title, 1 AS rank
                  FROM occupation_data o
                 WHERE LOWER(o.title) LIKE ?
                UNION ALL
                SELECT j.onet_soc_code, j.title, 2
                  FROM job_titles j
                 WHERE LOWER(j.job_title) LIKE ?
                UNION ALL
                SELECT s.onet_soc_code, s.title, 3
                  FROM sample_of_reported_titles s
                 WHERE LOWER(s.reported_job_title) LIKE ?
            )
            GROUP BY code, title
            ORDER BY best_rank, title
            LIMIT ?
            """,
            (pattern, pattern, pattern, limit))
        return [{"code": r["code"], "title": r["title"]} for r in rows]

    def title(self, soc: str) -> str:
        rows = self.db.query(
            "SELECT title FROM occupation_data WHERE onet_soc_code = ?", (soc,))
        return rows[0]["title"] if rows else soc

    # ------------------------------------------------------------ evidence
    def evidence_for(self, soc: str, dimension_id: str) -> list[Evidence]:
        if not self.active:
            return []
        builders = {
            "academic_credentials": self._credentials,
            "behavioral_competencies": self._behavioral,
            "technical_skills_knowledge": self._skills_knowledge,
            "job_functions": self._functions,
            "responsibilities": self._responsibilities,
            "work_experience": self._experience,
        }
        builder = builders.get(dimension_id)
        if builder is None:
            return []
        return self._to_evidence(soc, builder(soc))

    def _to_evidence(self, soc: str,
                     blocks: list[tuple[str, str]]) -> list[Evidence]:
        """blocks = [(source_filename, text)]"""
        url = f"{self.URL_BASE}{soc}"
        occupation_title = self.title(soc)
        out: list[Evidence] = []
        index = 0
        for filename, text in blocks:
            if not text or len(text) < 120:
                continue
            # Provenance is embedded in the text itself: that is what makes the
            # citation auditable when G3 verifies the literal quote.
            header = (f"Source: {self.db.version}, file '{filename}'.\n"
                      f"Occupation: {occupation_title} ({soc}).\n")
            for chunk in chunk_text(header + text):
                out.append(Evidence(
                    url=url, source_id="onet", tier=Tier.A,
                    title=f"O*NET {soc} - {filename} [{self.db.version}]",
                    text=chunk, language="en", chunk_index=index))
                index += 1
        return out

    # ----------------------------------------------------- per dimension
    def _descriptors(self, table: str, soc: str, top: int = TOP_N,
                     primary: str = "IM", secondary: str | None = "LV",
                     min_primary: float | None = MIN_IMPORTANCE) -> list[sqlite3.Row]:
        """
        Content Model descriptors with their two rating scales, ordered by the
        primary scale.

        Scale ids differ per table — knowledge/skills/abilities/work_activities
        use IM and LV; work_styles uses WI and DR. Passing them in avoids the
        silent-empty-result bug that a hard-coded 'IM' produces.

        `Recommend Suppress` is filtered only when the table has that column;
        work_styles does not.
        """
        if not self.db.has_table(table):
            return []
        suppress = ""
        if self.db.has_column(table, "recommend_suppress"):
            suppress = ("AND (t.recommend_suppress IS NULL "
                        "OR t.recommend_suppress <> 'Y')")
        having = ""
        params: list = [soc]
        if min_primary is not None:
            having = "HAVING primary_value >= ?"
            params.append(min_primary)
        params.append(top)

        secondary_expr = (
            f"MAX(CASE WHEN t.scale_id = '{secondary}' THEN t.data_value END)"
            if secondary else "NULL")

        return self.db.query(
            f"""
            SELECT t.element_id,
                   t.element_name,
                   cmr.description AS description,
                   MAX(CASE WHEN t.scale_id = '{primary}' THEN t.data_value END)
                       AS primary_value,
                   {secondary_expr} AS secondary_value
              FROM {table} t
              LEFT JOIN content_model_reference cmr
                     ON cmr.element_id = t.element_id
             WHERE t.onet_soc_code = ? {suppress}
             GROUP BY t.element_id, t.element_name, cmr.description
             {having}
             ORDER BY primary_value DESC
             LIMIT ?
            """,
            tuple(params))

    def _scale_label(self, scale_id: str) -> str:
        if scale_id not in self._scales:
            self._scales[scale_id] = self.db.scale_range(scale_id)
        span = self._scales[scale_id]
        return f"/{span[1]:g}" if span else ""

    def _render(self, rows: Iterable[sqlite3.Row], primary: str = "IM",
                secondary: str | None = "LV",
                primary_name: str = "Importance",
                secondary_name: str = "Level") -> str:
        lines = []
        for row in rows:
            scales = []
            if row["primary_value"] is not None:
                scales.append(
                    f"{primary_name} {row['primary_value']:.2f}"
                    f"{self._scale_label(primary)}")
            if secondary and row["secondary_value"] is not None:
                scales.append(
                    f"{secondary_name} {row['secondary_value']:.2f}"
                    f"{self._scale_label(secondary)}")
            tag = f" [{'; '.join(scales)}]" if scales else ""
            description = (row["description"] or "").strip()
            lines.append(f"- {row['element_name']}{tag}: {description}")
        return "\n".join(lines)

    def _percent_table(self, table: str, categories_table: str, soc: str,
                       scale_ids: tuple[str, ...]) -> dict[str, list[str]]:
        """
        Percent-frequency tables (education, training_and_experience) store one
        row per category with `data_value` as the percentage of respondents.
        The human-readable label lives in the companion categories table.
        """
        if not self.db.has_table(table):
            return {}
        placeholders = ",".join("?" for _ in scale_ids)
        rows = self.db.query(
            f"""
            SELECT e.scale_id, e.scale_name, c.category_description AS label,
                   e.data_value AS percentage
              FROM {table} e
              JOIN {categories_table} c
                ON c.element_id = e.element_id
               AND c.scale_id   = e.scale_id
               AND c.category   = e.category
             WHERE e.onet_soc_code = ? AND e.scale_id IN ({placeholders})
             ORDER BY e.scale_id, e.data_value DESC
            """,
            (soc, *scale_ids))
        grouped: dict[str, list[str]] = {}
        for row in rows:
            if row["percentage"] is None or float(row["percentage"]) < 0.5:
                continue   # 0.0% rows are noise, not data
            grouped.setdefault(row["scale_name"] or row["scale_id"], []).append(
                f"- {row['label']}: {float(row['percentage']):.1f}% of respondents")
        return grouped

    def _job_zone(self, soc: str) -> Optional[sqlite3.Row]:
        rows = self.db.query(
            """
            SELECT r.name, r.experience, r.education, r.job_training, r.svp_range
              FROM job_zones z JOIN job_zone_reference r ON r.job_zone = z.job_zone
             WHERE z.onet_soc_code = ?
            """, (soc,))
        return rows[0] if rows else None

    # ------------------------------------------------------------ builders
    def _credentials(self, soc: str) -> list[tuple[str, str]]:
        """Education level by respondent percentage plus Job Zone requirements."""
        grouped = self._percent_table("education", "education_categories",
                                      soc, ("RL",))
        education = "\n\n".join(f"{name}:\n" + "\n".join(entries)
                                for name, entries in grouped.items())
        zone = self._job_zone(soc)
        zone_text = ""
        if zone:
            zone_text = (f"Job Zone: {zone['name']}.\n"
                         f"Required education: {zone['education']}\n"
                         f"On-the-job training: {zone['job_training']}\n"
                         f"SVP range: {zone['svp_range']}")
        return [("education.csv", education),
                ("job_zone_reference.csv", zone_text)]

    def _behavioral(self, soc: str) -> list[tuple[str, str]]:
        """
        Work Styles are O*NET's behavioural traits. In 30.3 they are rated on
        WI (Work Styles Impact) and DR (Distinctiveness Rank), NOT IM/LV — no
        importance floor applies, so the top N by impact is the right cut.
        Abilities complements them and does use IM/LV.
        """
        styles = self._descriptors("work_styles", soc, top=TOP_N,
                                   primary="WI", secondary="DR", min_primary=None)
        abilities = self._descriptors("abilities", soc, top=10)
        return [
            ("work_styles.csv",
             self._render(styles, primary="WI", secondary="DR",
                          primary_name="Work Styles Impact",
                          secondary_name="Distinctiveness Rank")),
            ("abilities.csv", self._render(abilities)),
        ]

    def _skills_knowledge(self, soc: str) -> list[tuple[str, str]]:
        """
        30.3 split the old Skills table in two. Both feed this dimension:
        essential skills are the foundational ones, transferable skills the
        cross-occupational ones. Knowledge is the 'know-that' side, and
        software_skills grounds the concrete tooling.
        """
        software = self.db.query(
            """
            SELECT element_name AS category, workplace_example AS example,
                   hot_technology, in_demand
              FROM software_skills WHERE onet_soc_code = ?
             ORDER BY element_name
            """, (soc,))
        grouped: dict[str, list[str]] = {}
        for row in software:
            labels = []
            if (row["hot_technology"] or "").upper() == "Y":
                labels.append("hot technology")
            if (row["in_demand"] or "").upper() == "Y":
                labels.append("in demand")
            tag = f" ({', '.join(labels)})" if labels else ""
            grouped.setdefault(row["category"], []).append(f"{row['example']}{tag}")
        software_text = "\n".join(
            f"- {category}: " + ", ".join(sorted(set(examples))[:12])
            for category, examples in sorted(grouped.items()))

        return [
            ("essential_skills.csv",
             self._render(self._descriptors("essential_skills", soc))),
            ("transferable_skills.csv",
             self._render(self._descriptors("transferable_skills", soc))),
            ("knowledge.csv", self._render(self._descriptors("knowledge", soc))),
            ("software_skills.csv", software_text),
        ]

    def _functions(self, soc: str) -> list[tuple[str, str]]:
        """
        Tasks are occupation-specific. DWAs are work activities shared across
        occupations, and are the natural bridge for comparing different roles —
        useful in phase 3 when measuring the gap between incumbent and successor.

        In 30.3 `tasks_to_dwas` already carries the DWA name, so the old
        DWA Reference lookup is gone.
        """
        tasks = self.db.query(
            """
            SELECT s.task, s.task_type,
                   MAX(CASE WHEN r.scale_id = 'IM' THEN r.data_value END) AS importance
              FROM task_statements s
              LEFT JOIN task_ratings r
                     ON r.task_id = s.task_id
                    AND r.onet_soc_code = s.onet_soc_code
             WHERE s.onet_soc_code = ?
             GROUP BY s.task, s.task_type
             ORDER BY importance DESC
            """, (soc,))
        task_text = "\n".join(
            f"- {row['task']}"
            + (f" [Importance {row['importance']:.2f}"
               f"{self._scale_label('IM')}]" if row["importance"] else "")
            + (f" ({row['task_type']})" if row["task_type"] else "")
            for row in tasks)

        dwas = self.db.query(
            """
            SELECT DISTINCT dwa_element_name AS dwa
              FROM tasks_to_dwas WHERE onet_soc_code = ? ORDER BY dwa
            """, (soc,))
        dwa_text = "\n".join(f"- {row['dwa']}" for row in dwas)
        return [("task_statements.csv", task_text),
                ("tasks_to_dwas.csv", dwa_text)]

    def _responsibilities(self, soc: str) -> list[tuple[str, str]]:
        """
        O*NET has no 'responsibilities' table. The closest proxies are
        high-level Work Activities (coordinating, deciding, supervising) and the
        accountability side of Work Context — freedom to make decisions, impact
        of errors, responsibility for others' outcomes.
        """
        activities = self._descriptors("work_activities", soc, top=12)
        context = self.db.query(
            """
            SELECT w.element_name, cmr.description AS description,
                   MAX(CASE WHEN w.scale_id = 'CX' THEN w.data_value END) AS value
              FROM work_context w
              LEFT JOIN content_model_reference cmr ON cmr.element_id = w.element_id
             WHERE w.onet_soc_code = ?
               AND (LOWER(w.element_name) LIKE '%responsib%'
                 OR LOWER(w.element_name) LIKE '%consequence%'
                 OR LOWER(w.element_name) LIKE '%freedom%'
                 OR LOWER(w.element_name) LIKE '%impact%'
                 OR LOWER(w.element_name) LIKE '%coordinat%'
                 OR LOWER(w.element_name) LIKE '%supervis%'
                 OR LOWER(w.element_name) LIKE '%decision%')
             GROUP BY w.element_name, cmr.description
             ORDER BY value DESC
            """, (soc,))
        context_text = "\n".join(
            f"- {row['element_name']}"
            + (f" [Context {row['value']:.2f}{self._scale_label('CX')}]"
               if row["value"] is not None else "")
            + f": {(row['description'] or '').strip()}"
            for row in context)
        return [("work_activities.csv", self._render(activities)),
                ("work_context.csv", context_text)]

    def _experience(self, soc: str) -> list[tuple[str, str]]:
        """
        Related Work Experience (RW), On-Site or In-Plant Training (PT) and
        On-the-Job Training (OJ), each as a percent-frequency distribution.
        """
        grouped = self._percent_table(
            "training_and_experience", "training_and_experience_categories",
            soc, ("RW", "PT", "OJ"))
        text = "\n\n".join(f"{name}:\n" + "\n".join(entries)
                           for name, entries in grouped.items())
        zone = self._job_zone(soc)
        zone_text = ""
        if zone:
            zone_text = (f"Job Zone: {zone['name']}.\n"
                         f"Required experience: {zone['experience']}\n"
                         f"SVP range: {zone['svp_range']}")
        return [("training_and_experience.csv", text),
                ("job_zone_reference.csv", zone_text)]
