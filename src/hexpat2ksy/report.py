"""Markdown conversion report."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from hexpat2ksy.ksy import TODO_MARKER, Conversion, Status
from hexpat2ksy.model import Finding, Severity

_SEVERITY_ORDER = {Severity.UNSUPPORTED: 0, Severity.REVIEW: 1, Severity.IGNORED: 2}


def render_report(
    conversion: Conversion | None,
    source: Path,
    draft: Path | None,
    generated_at: datetime,
    bit_order: str,
    compile_check: str,
    syntax_error: str | None = None,
    install_step: str | None = None,
) -> str:
    """The conversion report; ``install_step`` replaces the default last step (activating)."""
    lines = [
        f"# Conversion report: {source.name}",
        "",
        f"- Source: `{source}`",
        f"- Draft: `{draft}`" if draft else "- Draft: none",
        f"- Generated: {generated_at:%Y-%m-%d %H:%M:%S %Z}".rstrip(),
    ]
    if syntax_error is not None:
        lines += [
            "- Status: **failed** (syntax error)",
            "",
            "## Syntax error",
            "",
            syntax_error,
            "",
            "No draft was written. Fix the pattern or remove the construct and convert again.",
        ]
        return "\n".join(lines) + "\n"

    assert conversion is not None
    order = "MSB-first" if bit_order == "msb" else "LSB-first"
    counts = {severity: 0 for severity in Severity}
    for finding in conversion.findings:
        counts[finding.severity] += 1
    lines += [
        f"- Status: **{conversion.status}**",
        f"- Bit order: {order} (`--bit-order {bit_order}`)",
        f"- Kaitai compiler check: {compile_check}",
        f"- Findings: {counts[Severity.UNSUPPORTED]} unsupported, {counts[Severity.REVIEW]} to"
        f" review, {counts[Severity.IGNORED]} ignored",
        "",
        "Severities: *unsupported* — not converted, marked with "
        f"`{TODO_MARKER}` in the draft; *review* — converted, but check the assumption; "
        "*ignored* — no effect on the binary layout.",
        "",
        "## Findings",
        "",
    ]
    if conversion.findings:
        lines += [
            "| Line | Column | Severity | Construct | Details |",
            "| --- | --- | --- | --- | --- |",
        ]
        for finding in sorted(conversion.findings, key=_order):
            lines.append(
                f"| {finding.line or '-'} | {finding.column or '-'} | {finding.severity.value}"
                f" | {_cell(finding.construct)} | {_cell(finding.message)} |"
            )
    else:
        lines.append("None.")
    if conversion.renames:
        lines += ["", "## Renamed identifiers", "", "Kaitai identifiers are lower snake case.", "",
                  "| ImHex | Kaitai |", "| --- | --- |"]
        lines += [f"| `{old}` | `{new}` |" for old, new in conversion.renames.items()]
    lines += ["", "## Next steps", ""]
    steps = []
    if conversion.status == Status.INCOMPLETE:
        steps.append(
            f"Complete the draft manually at every `{TODO_MARKER}` marker and remove the markers."
        )
    steps += [
        "Review the findings above and the draft, ideally against a known sample payload.",
        install_step or f"Activate the draft: `hexpat2ksy activate {draft}` (add `--replace` to "
        "replace an existing active schema; it is backed up first).",
    ]
    lines += [f"{index}. {step}" for index, step in enumerate(steps, start=1)]
    return "\n".join(lines) + "\n"


def _order(finding: Finding) -> tuple[int, int, int]:
    return _SEVERITY_ORDER[finding.severity], finding.line, finding.column


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")
