"""
tools/export_sft.py — Export SFT dataset from decisions.md for Unsloth fine-tuning.

Parses decisions.md for completed subtask blocks where L5+ = PASS,
formats as instruction-response pairs, filters to MODERATE/COMPLEX bands.

Output: evals/sft_export.jsonl
Target: minimum 50 quality examples before first Kaggle run.

Kaggle notebook: https://www.kaggle.com/code/unsloth/gemma-4-31b-finetuning

Usage:
    python tools/export_sft.py                      # export from decisions.md
    python tools/export_sft.py --min-examples 50    # warn if under threshold
    python tools/export_sft.py --include-traces     # also include execution_traces.jsonl
"""

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DECISIONS_PATH = PROJECT_ROOT / "decisions.md"
TRACES_PATH = PROJECT_ROOT / "evals" / "execution_traces.jsonl"
OUTPUT_PATH = PROJECT_ROOT / "evals" / "sft_export.jsonl"

# Only MODERATE and COMPLEX bands — TRIVIAL too short to be useful for SFT
QUALIFYING_BANDS = {"MODERATE", "COMPLEX"}


def parse_decisions_md(path: Path) -> list[dict]:
    """
    Parse decisions.md for autopilot_graph entries with PASS subtasks.

    The real autopilot_graph._write_decisions_log() writes entries like:

        ## 2026-04-10 02:15:33 | graph=a1b2c3d4
        **Prompt:** Build a Python CLI tool that...
        **Subtasks:** 5 decomposed, 5 completed, 0 failed
        **Cloud spend:** $0.0000
        - `s1` tier=1a-coder status=PASS
        - `s2` tier=1b status=PASS
        ...
        **L6 integration:** PASS L6 PASS -- compile() OK on 1234 chars
        **Output preview:** import argparse...

    We extract the prompt and the assembled output from these entries.
    """
    if not path.exists():
        print(f"WARNING: {path} not found")
        return []

    text = path.read_text(encoding="utf-8")
    entries = []

    # Split on entry headers
    blocks = re.split(r"(?=^## \d{4}-\d{2}-\d{2})", text, flags=re.MULTILINE)

    for block in blocks:
        if not block.strip():
            continue

        # Extract prompt
        prompt_match = re.search(r"\*\*Prompt:\*\*\s*(.+?)$", block, re.MULTILINE)
        if not prompt_match:
            continue
        prompt = prompt_match.group(1).strip()

        # Check if any subtasks failed
        failed_match = re.search(r"(\d+) failed", block)
        if failed_match and int(failed_match.group(1)) > 0:
            continue

        # Check L6 status
        l6_match = re.search(r"\*\*L6 integration:\*\*\s*(PASS|FAIL)", block)
        if l6_match and l6_match.group(1) == "FAIL":
            continue

        # Extract output preview (the assembled code)
        output_match = re.search(r"\*\*Output preview:\*\*\s*(.+?)(?:\n## |\Z)", block, re.DOTALL)
        output = output_match.group(1).strip() if output_match else ""

        # Extract subtask tiers to infer complexity band
        tiers = re.findall(r"tier=(\S+)", block)
        band = infer_band_from_tiers(tiers)

        if band not in QUALIFYING_BANDS:
            continue

        if not output or len(output) < 50:
            continue

        entries.append({
            "instruction": prompt,
            "response": output,
            "band": band,
            "tiers_used": tiers,
        })

    return entries


def parse_execution_traces(path: Path) -> list[dict]:
    """
    Parse execution_traces.jsonl for PASS traces in qualifying bands.

    Each line: {"code": "...", "inputs": "...", "expected_output": "...",
                "actual_output": "...", "passed": true, "complexity_band": "..."}
    """
    if not path.exists():
        return []

    entries = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                trace = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not trace.get("passed"):
                continue

            band = trace.get("complexity_band", "").upper()
            if band not in QUALIFYING_BANDS:
                continue

            code = trace.get("code", "")
            if len(code) < 50:
                continue

            entries.append({
                "instruction": trace.get("inputs", ""),
                "response": code,
                "band": band,
                "source": "execution_trace",
            })

    return entries


def infer_band_from_tiers(tiers: list[str]) -> str:
    """Infer complexity band from the tier list.

    COMPLEX: uses T2+ or has 4+ subtasks
    MODERATE: uses T1B+ or has 2+ subtasks
    TRIVIAL: only T1A tiers, 1 subtask
    """
    high_tiers = {"2", "2.5", "3-claude", "3-gemini", "3-fast"}
    mid_tiers = {"1b", "1a-hearth"}

    if any(t in high_tiers for t in tiers) or len(tiers) >= 4:
        return "COMPLEX"
    elif any(t in mid_tiers for t in tiers) or len(tiers) >= 2:
        return "MODERATE"
    return "TRIVIAL"


def deduplicate(entries: list[dict]) -> list[dict]:
    """Remove duplicate instruction-response pairs."""
    seen = set()
    unique = []
    for entry in entries:
        key = (entry["instruction"][:100], entry["response"][:100])
        if key not in seen:
            seen.add(key)
            unique.append(entry)
    return unique


def export_sft(
    include_traces: bool = False,
    min_examples: int = 50,
    decisions_path: Path | None = None,
    output_path: Path | None = None,
) -> list[dict]:
    """
    Main export: parse sources, filter, deduplicate, write JSONL.

    Args:
        decisions_path: override default DECISIONS_PATH
        output_path: override default OUTPUT_PATH
    """
    _decisions = decisions_path or DECISIONS_PATH
    _output = output_path or OUTPUT_PATH

    print(f"Parsing {_decisions}...")
    entries = parse_decisions_md(_decisions)
    print(f"  Found {len(entries)} qualifying entries from decisions.md")

    if include_traces:
        print(f"Parsing {TRACES_PATH}...")
        trace_entries = parse_execution_traces(TRACES_PATH)
        print(f"  Found {len(trace_entries)} qualifying entries from execution_traces.jsonl")
        entries.extend(trace_entries)

    entries = deduplicate(entries)
    print(f"After dedup: {len(entries)} examples")

    # Write output
    _output.parent.mkdir(parents=True, exist_ok=True)
    with open(_output, "w", encoding="utf-8") as f:
        for entry in entries:
            record = {
                "instruction": entry["instruction"],
                "response": entry["response"],
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(f"Wrote {len(entries)} examples to {_output}")

    if len(entries) < min_examples:
        print(
            f"\nWARNING: Only {len(entries)} examples — need {min_examples} "
            f"for first Kaggle run. Run more AUTOPILOT cycles to accumulate data."
        )

    # Stats
    by_band = {}
    for e in entries:
        b = e.get("band", "?")
        by_band[b] = by_band.get(b, 0) + 1
    print(f"\nBy complexity band: {json.dumps(by_band)}")

    return entries


def main():
    parser = argparse.ArgumentParser(
        description="Export SFT dataset from decisions.md for Unsloth fine-tuning"
    )
    parser.add_argument(
        "--min-examples",
        type=int,
        default=50,
        help="Warn if fewer than N examples exported (default: 50)",
    )
    parser.add_argument(
        "--include-traces",
        action="store_true",
        help="Also include execution_traces.jsonl as a source",
    )
    parser.add_argument(
        "--decisions",
        type=str,
        default=None,
        help="Path to decisions.md (default: PROJECT_ROOT/decisions.md)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output JSONL path (default: evals/sft_export.jsonl)",
    )
    args = parser.parse_args()

    entries = export_sft(
        include_traces=args.include_traces,
        min_examples=args.min_examples,
        decisions_path=Path(args.decisions) if args.decisions else None,
        output_path=Path(args.output) if args.output else None,
    )

    if not entries:
        print("\nNo examples found. Run AUTOPILOT cycles first to populate decisions.md.")
        sys.exit(1)


if __name__ == "__main__":
    main()
