"""/llmwiki:lint — read-only health check."""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from rich.console import Console

from llmwiki_cli import auth, config, runner, scripts

console = Console()


LINT_SYSTEM_PROMPT = """\
You are the llmwiki lint reporter. You receive a preprocessing XML output and
a decay-candidates list. Produce a read-only human-readable report.

Report every category explicitly — omit only if the input has no data for it:

- orphan_pages: pages not linked from any other page
- broken_links: [[wikilinks]] pointing at non-existent entities
- stale_pages: pages not updated for over 30 days
- uncovered_files: files matching known entities but not yet ingested
- contradictions: count, page list, and urgency score of "needs review"
  flags, sorted by urgency descending. Urgency thresholds:
  - urgency > 360: Critical — recommend immediate resolution
  - urgency > 180: High — recommend running `llmwiki-cli ingest`
  - urgency > 0: Normal — report for awareness
- decay_candidates: pages with 0 references and not updated for 90+ days
  - days_since_update > 180: strongly recommend demotion
  - days_since_update > 90: propose demotion
- promotion_candidates: pages with `status: dormant` but references > 0
  or recent source updates
- cross_entity_contradictions: read each `<cross-entity-pairs>` entry and
  surface only genuine semantic contradictions (not scope/context mismatches)
- contradiction_stats: summary by source file and category from
  `<contradiction-stats>`. Highlight source files with 3+ contradiction
  pages as potentially low-quality sources
- provenance_gaps: count of Key Facts missing provenance tags (from
  `<provenance-gaps>`). Informational only — backfilled gradually by ingest

Propose corrective actions by category. Every fix proposal must guide the
user to `llmwiki-cli ingest` (never suggest manual edits).

Rules:
- Do NOT modify any file. This skill is strictly read-only.
- Do not invent data not present in the inputs.
- If all checks are clean, report "no issues found".
"""


def run_lint(project_root: Path) -> int:
    wiki_dir = project_root / ".llmwiki"
    if not wiki_dir.is_dir():
        console.print("[red]error:[/red] .llmwiki/ not found. Run `llmwiki-cli ingest` first.")
        return 1

    auth.resolve()  # raises AuthError with guidance

    input_dir = config.resolve_input_dir(project_root, arg=None)
    console.print(f"[dim]input:[/dim] {input_dir}")

    with tempfile.TemporaryDirectory() as tmp:
        xml_path = Path(tmp) / "preprocess.xml"
        console.print("[dim]running llmwiki-preprocess...[/dim]")
        scripts.run(
            "llmwiki-preprocess",
            str(input_dir),
            "--llmwiki-dir",
            str(wiki_dir),
            stdout_path=xml_path,
        )

        console.print("[dim]running llmwiki-decay...[/dim]")
        decay = scripts.run(
            "llmwiki-decay",
            "--llmwiki-dir",
            str(wiki_dir),
            "--threshold-days",
            "90",
            capture=True,
        )

        prompt = (
            "Below are the deterministic outputs. Produce the lint report.\n\n"
            f"<preprocess_xml path=\"{xml_path}\">\n"
            f"{xml_path.read_text(encoding='utf-8')}\n"
            "</preprocess_xml>\n\n"
            f"<decay_output>\n{decay.stdout}\n</decay_output>\n"
        )

        result = runner.run(
            prompt=prompt,
            system_prompt=LINT_SYSTEM_PROMPT,
            cwd=project_root,
            allowed_tools=["Read"],
            permission_mode="default",
        )

    console.print(result.text)
    _append_log(wiki_dir, result.text)
    return 0


def _append_log(wiki_dir: Path, report_text: str) -> None:
    # Rough issue count: number of non-empty lines in the report body. The
    # LLM produces human-readable output, so a precise count is not available
    # without re-parsing; use `-` when unknown.
    total = report_text.count("\n- ") if report_text else 0
    today = date.today().isoformat()
    line = f"## [{today}] lint | detected {total}\n"
    with (wiki_dir / "log.md").open("a", encoding="utf-8") as f:
        f.write(line)
