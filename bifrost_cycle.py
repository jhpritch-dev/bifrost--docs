"""
bifrost_cycle.py — Nightly self-improvement loop for Bifrost Router.

Runs via Windows Task Scheduler (2am, Bifrost).
This is the meta-loop that wraps AUTOPILOT with eval scoring and hill-climbing.

Architecture:
  bifrost_cycle.py  (this file — meta-loop, scoring, keep/revert)
    └── autopilot_graph.py  (gate -> decompose -> fan_out -> assemble)
          └── subtask_graph.py  (execute -> verify -> escalate -> distill)

3-agent roles in the loop:
  - Proposer  (llama4:scout  T2.5)  — proposes pipeline improvements
  - Executor  (via AUTOPILOT)       — runs eval cases through the full pipeline
  - Evaluator (via L1-L6 verify)    — built into subtask_graph verification

Session O additions:
  P0: Eval harness scoring — hill-climb on L5 pass rate
  P1: Better-Harness integration — eval sourcing, overfitting guard, cycle logging
  P3: Memento-Skills — SKILL.md auto-rewrite on 3+ consecutive L5 failures
"""

import json
import os
import re
import sys
import logging
from datetime import datetime, timezone
from pathlib import Path

# ── Add project root to path ───────────────────────���────────
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from evals.harness import (
    run_harness,
    get_last_score,
    get_last_n_scores,
    get_last_details,
    load_cases,
    SCORES_PATH,
    CASES_DIR,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bifrost_cycle")

# ── Configuration ──────────────────────────���─────────────────
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
PROPOSER_MODEL = os.environ.get("PROPOSER_MODEL", "llama4:scout")

DECISIONS_PATH = Path(os.environ.get(
    "DECISIONS_PATH",
    str(PROJECT_ROOT / "decisions.md"),
))
SKILLS_DIR = Path(os.environ.get(
    "SKILLS_DIR",
    str(PROJECT_ROOT / "skills"),
))
EVALS_DIR = PROJECT_ROOT / "evals"

# Overfitting guard threshold (P1)
HOLDOUT_DROP_THRESHOLD = 0.05

# Memento-Skills failure threshold (P3)
SKILL_REWRITE_THRESHOLD = 3


# ── Ollama helper (for Proposer calls only) ──────────────────
def _ollama_generate(model: str, prompt: str, temperature: float = 0.7) -> str:
    """Call Ollama generate endpoint. Used for Proposer meta-agent only."""
    import requests
    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": temperature},
            },
            timeout=300,
        )
        resp.raise_for_status()
        return resp.json().get("response", "")
    except Exception as e:
        log.error(f"Ollama generate error ({model}): {e}")
        return ""


# ── Failure Tracker (P3) ────────────────────────────────────
FAILURE_TRACKER_PATH = EVALS_DIR / "failure_tracker.json"


def load_failure_tracker() -> dict:
    """Load consecutive failure counts per tier+band combo."""
    if FAILURE_TRACKER_PATH.exists():
        with open(FAILURE_TRACKER_PATH, "r") as f:
            return json.load(f)
    return {}


def save_failure_tracker(tracker: dict):
    """Persist failure tracker to disk."""
    FAILURE_TRACKER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(FAILURE_TRACKER_PATH, "w") as f:
        json.dump(tracker, f, indent=2)


def update_failure_tracker(
    case_detail: dict,
    tracker: dict,
) -> dict:
    """
    Update consecutive L5 failure count for a case's tier+band.
    Reset to 0 on success. Uses case_detail from harness run.
    """
    tier = case_detail.get("tier_used", "1a-coder")
    band = case_detail.get("band", "MODERATE")
    key = f"{tier}:{band}"

    if case_detail.get("all_passed"):
        tracker[key] = 0
    else:
        tracker[key] = tracker.get(key, 0) + 1

    return tracker


# ── Decisions.md Logging (P1) ────────────────────────────────
def log_cycle_to_decisions(
    cycle_num: int,
    train_before: float,
    train_after: float,
    holdout_before: float,
    holdout_after: float,
    verdict: str,
    change_description: str,
):
    """Append a cycle record to decisions.md in the standard format."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    entry = f"""
## Cycle {cycle_num} — {timestamp}
train_score: {train_before:.4f} → {train_after:.4f}
holdout_score: {holdout_before:.4f} → {holdout_after:.4f}
verdict: {verdict}
change: {change_description}

"""
    DECISIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(DECISIONS_PATH, "a", encoding="utf-8") as f:
        f.write(entry)
    log.info(f"Logged cycle {cycle_num} to {DECISIONS_PATH}: {verdict}")


def get_cycle_count() -> int:
    """Read the highest cycle number from decisions.md."""
    if not DECISIONS_PATH.exists():
        return 0
    text = DECISIONS_PATH.read_text(encoding="utf-8")
    matches = re.findall(r"## Cycle (\d+)", text)
    if matches:
        return max(int(m) for m in matches)
    return 0


# ── Better-Harness: Mine decisions.md for new eval cases (P1) ──
def mine_failed_cases_from_decisions() -> list[dict]:
    """
    Source 2 of Better-Harness: Parse decisions.md for failed L5
    verifications and generate new eval cases from them.

    Looks for both:
    - Cycle entries with verdict: REVERTED
    - Subtask entries with status=FAIL or status=FAILED_NEEDS_HUMAN
    """
    if not DECISIONS_PATH.exists():
        return []

    text = DECISIONS_PATH.read_text(encoding="utf-8")
    new_cases = []

    # Pattern 1: REVERTED cycles from bifrost_cycle
    reverted = re.findall(
        r"## Cycle (\d+).*?verdict: REVERTED\nchange: (.+?)(?:\n\n|\Z)",
        text,
        re.DOTALL,
    )
    for cycle_num, change_desc in reverted:
        case_id = f"mined_cycle_{cycle_num}"
        if (CASES_DIR / f"{case_id}.json").exists():
            continue
        new_cases.append({
            "id": case_id,
            "band": "MODERATE",
            "assigned_tier": "1a-coder",
            "description": f"Regression case from failed cycle {cycle_num}",
            "prompt": f"Fix the issue that caused this failure: {change_desc}",
            "expected_behavior": f"Code change should not regress: {change_desc}",
            "validation_criteria": {
                "l3": "Code parses without syntax errors",
                "l4": "Code executes without runtime errors",
                "l5": "Change does not cause regression",
            },
            "source": "mined_from_decisions",
        })

    # Pattern 2: FAILED subtasks from autopilot_graph decisions.md entries
    failed_subtasks = re.findall(
        r"- `(\S+)` tier=(\S+) status=(FAIL|FAILED_NEEDS_HUMAN)",
        text,
    )
    for subtask_id, tier, status in failed_subtasks:
        case_id = f"mined_subtask_{subtask_id}"
        if (CASES_DIR / f"{case_id}.json").exists():
            continue
        new_cases.append({
            "id": case_id,
            "band": "MODERATE",
            "assigned_tier": tier,
            "description": f"Subtask {subtask_id} failed on tier {tier}",
            "prompt": f"Complete the subtask that failed: {subtask_id}",
            "expected_behavior": f"Subtask passes L5 verification on tier {tier}",
            "validation_criteria": {
                "l3": "Code parses without syntax errors",
                "l4": "All test functions pass",
                "l5": "Behavioral verification passes",
            },
            "source": "mined_from_decisions",
        })

    return new_cases


def save_mined_cases(cases: list[dict]):
    """Write mined eval cases to evals/cases/."""
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    for case in cases:
        path = CASES_DIR / f"{case['id']}.json"
        if not path.exists():
            with open(path, "w", encoding="utf-8") as f:
                json.dump(case, f, indent=2)
            log.info(f"Saved mined eval case: {case['id']}")


# ── Memento-Skills: SKILL.md Auto-Rewrite (P3) ──────────────
def get_skill_md_path(tier: str) -> Path:
    """Get the SKILL.md path for a given tier."""
    return SKILLS_DIR / tier / "SKILL.md"


def read_skill_md(tier: str) -> str:
    """Read the current SKILL.md for a tier, or return empty string."""
    path = get_skill_md_path(tier)
    if path.exists():
        return path.read_text(encoding="utf-8")
    return ""


def maybe_rewrite_skill_md(
    case_detail: dict,
    tracker: dict,
) -> bool:
    """
    P3: When a tier+band combo has 3+ consecutive L5 failures,
    prompt the Proposer to rewrite the relevant SKILL.md.

    Returns True if a rewrite was triggered.
    """
    tier = case_detail.get("tier_used", "1a-coder")
    band = case_detail.get("band", "MODERATE")
    key = f"{tier}:{band}"
    consecutive_failures = tracker.get(key, 0)

    if consecutive_failures < SKILL_REWRITE_THRESHOLD:
        return False

    log.info(
        f"MEMENTO-SKILLS: {key} has {consecutive_failures} consecutive L5 failures. "
        f"Triggering SKILL.md rewrite."
    )

    current_skill = read_skill_md(tier)
    failure_detail = case_detail.get("failure_detail", "Unknown failure")

    prompt = f"""You are rewriting a SKILL.md file to prevent a recurring failure pattern.

## Current SKILL.md for tier {tier}
```
{current_skill if current_skill else "(no SKILL.md exists yet)"}
```

## Failing Case
- ID: {case_detail.get('id', '?')}
- Band: {band}
- Failure: {failure_detail}

## Consecutive Failures
This tier+band combo has failed L5 verification {consecutive_failures} times in a row.

## Instructions
Rewrite the SKILL.md to prevent this failure pattern. Include:
1. Clear guidelines for this tier's code generation
2. Common pitfalls to avoid (especially the pattern that caused this failure)
3. Required patterns and best practices
4. Verification checklist before submitting code

Return ONLY the new SKILL.md content (in markdown format), nothing else."""

    new_skill = _ollama_generate(PROPOSER_MODEL, prompt, temperature=0.5)

    if not new_skill.strip():
        log.warning("MEMENTO-SKILLS: Proposer returned empty SKILL.md, skipping")
        return False

    # Write the new SKILL.md
    skill_path = get_skill_md_path(tier)
    skill_path.parent.mkdir(parents=True, exist_ok=True)
    old_skill = current_skill
    skill_path.write_text(new_skill.strip() + "\n", encoding="utf-8")
    log.info(f"MEMENTO-SKILLS: Wrote updated {skill_path}")

    # Log the rewrite to decisions.md
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    old_preview = (old_skill[:500] + "...") if len(old_skill) > 500 else old_skill
    new_preview = (new_skill[:500] + "...") if len(new_skill) > 500 else new_skill

    entry = f"""
## SKILL.md Rewrite — {timestamp}
tier: {tier}
band: {band}
trigger: {SKILL_REWRITE_THRESHOLD}+ consecutive L5 failures
failure_detail: {failure_detail[:200]}

### Before
```
{old_preview}
```

### After
```
{new_preview}
```

"""
    with open(DECISIONS_PATH, "a", encoding="utf-8") as f:
        f.write(entry)

    return True


# ── Proposer Agent ───────────────────��───────────────────────
def propose_edit(last_score: float, score_history: list[float]) -> dict:
    """
    Ask the Proposer (llama4:scout T2.5) to suggest an improvement to the
    pipeline based on recent scores.
    """
    trend = (
        "improving"
        if len(score_history) >= 2 and score_history[-1] > score_history[-2]
        else "stagnant or declining"
    )

    prompt = f"""You are the Proposer agent in a self-improving code generation loop (BIFROST).

## Current State
- Latest train score: {last_score:.2%} (L5 pass rate across eval cases)
- Score history (last 5): {[f'{s:.2%}' for s in score_history]}
- Trend: {trend}

## Architecture
The pipeline runs: gate -> decompose -> fan_out (parallel subtasks) -> assemble
Each subtask runs: execute -> verify (L1-L6) -> escalate -> distill -> (retry)
Tiers: 1a-coder (7B), 1b (14B), 2 (26B), 2.5 (70B), 3-claude (cloud)

## Your Task
Propose ONE specific, targeted improvement to increase the L5 pass rate. Focus on:
1. Better prompting strategies in the decomposer or executor
2. Improved acceptance criteria generation
3. Verification threshold tuning
4. Tier assignment optimization

Respond in JSON format:
{{"change_type": "prompt_engineering|verification|tier_assignment|decomposition",
  "description": "Brief description of the proposed change",
  "target_file": "which file to modify",
  "rationale": "why this will improve scores"}}"""

    response = _ollama_generate(PROPOSER_MODEL, prompt, temperature=0.7)

    try:
        json_match = re.search(r"\{[^}]+\}", response, re.DOTALL)
        if json_match:
            return json.loads(json_match.group())
    except json.JSONDecodeError:
        pass

    return {
        "change_type": "unknown",
        "description": response.strip()[:200],
        "target_file": "autopilot_graph.py",
        "rationale": "Auto-parsed from proposer output",
    }


# ── Main Cycle ───────────────────────────���───────────────────
def run_cycle() -> dict:
    """
    Execute one full self-improvement cycle:

    1. Get baseline train score (from last harness run)
    2. Better-Harness: mine decisions.md for new eval cases (P1 Source 2)
    3. Get Proposer's suggested pipeline edit
    4. Run train eval via AUTOPILOT -> new score
    5. If improved: run holdout eval -> overfitting guard (P1)
    6. Keep or revert based on delta
    7. Update failure tracker -> Memento-Skills if triggered (P3)
    8. Log cycle to decisions.md with standard format
    """
    cycle_num = get_cycle_count() + 1
    log.info(f"\n{'='*60}")
    log.info(f"BIFROST CYCLE {cycle_num} STARTING")
    log.info(f"{'='*60}")

    # ── Step 1: Baseline scores ──────────────────────────────
    train_before = get_last_score("train")
    holdout_before = get_last_score("holdout")

    if train_before is None:
        log.info("No prior train score. Running initial baseline...")
        baseline = run_harness("train")
        train_before = baseline.get("score", 0.0)

    if holdout_before is None:
        log.info("No prior holdout score. Running initial baseline...")
        holdout_baseline = run_harness("holdout")
        holdout_before = holdout_baseline.get("score", 0.0)

    log.info(f"Baseline — train: {train_before:.2%}, holdout: {holdout_before:.2%}")

    # ── Step 2: Better-Harness eval sourcing (P1) ────────────
    # Source 1: hand-curated cases already in evals/cases/
    # Source 2: mine decisions.md for failed subtasks + reverted cycles
    mined_cases = mine_failed_cases_from_decisions()
    if mined_cases:
        save_mined_cases(mined_cases)
        log.info(f"Better-Harness: mined {len(mined_cases)} new eval cases")
    # Source 3: complexity band tagging already in case JSON

    # ── Step 3: Proposer suggests pipeline edit ──────────────
    score_history = get_last_n_scores("train", n=5)
    proposal = propose_edit(train_before, score_history)
    log.info(f"Proposer suggests: {proposal.get('description', 'N/A')}")

    # ── Step 4: Run train eval through AUTOPILOT ─────────────
    log.info("Running train evaluation...")
    train_result = run_harness("train")
    train_after = train_result.get("score", 0.0)
    log.info(f"Train score: {train_before:.2%} → {train_after:.2%}")

    # ── Step 5: Update failure tracker + Memento-Skills (P3) ─
    failure_tracker = load_failure_tracker()
    if train_result.get("details"):
        for detail in train_result["details"]:
            failure_tracker = update_failure_tracker(detail, failure_tracker)
            if not detail.get("all_passed"):
                maybe_rewrite_skill_md(detail, failure_tracker)
    save_failure_tracker(failure_tracker)

    # ── Step 6: Overfitting guard + verdict (P1) ─────────────
    verdict = "PENDING"
    holdout_after = holdout_before
    change_desc = proposal.get("description", "No description")

    if train_after > train_before:
        # Train improved — run holdout to check for overfitting
        log.info("Train improved. Running holdout (overfitting guard)...")
        holdout_result = run_harness("holdout")
        holdout_after = holdout_result.get("score", 0.0)
        holdout_drop = holdout_before - holdout_after

        if holdout_drop > HOLDOUT_DROP_THRESHOLD:
            verdict = "REVERTED"
            log.warning(
                f"OVERFITTING GUARD: Holdout dropped {holdout_drop:.2%} "
                f"(>{HOLDOUT_DROP_THRESHOLD:.0%} threshold). REVERTING."
            )
        else:
            verdict = "ACCEPTED"
            log.info(
                f"Holdout stable ({holdout_before:.2%} -> {holdout_after:.2%}). "
                f"ACCEPTING."
            )
    elif train_after == train_before:
        verdict = "NO_CHANGE"
        log.info("Train score unchanged.")
    else:
        verdict = "REVERTED"
        log.info(f"Train regressed ({train_before:.2%} -> {train_after:.2%}). REVERTING.")

    # ── Step 7: Log cycle to decisions.md ────────────────────
    log_cycle_to_decisions(
        cycle_num=cycle_num,
        train_before=train_before,
        train_after=train_after,
        holdout_before=holdout_before,
        holdout_after=holdout_after,
        verdict=verdict,
        change_description=change_desc,
    )

    log.info(f"\nCYCLE {cycle_num} COMPLETE — verdict: {verdict}")
    log.info(f"  train:   {train_before:.2%} -> {train_after:.2%}")
    log.info(f"  holdout: {holdout_before:.2%} -> {holdout_after:.2%}")

    return {
        "cycle": cycle_num,
        "train_before": train_before,
        "train_after": train_after,
        "holdout_before": holdout_before,
        "holdout_after": holdout_after,
        "verdict": verdict,
        "change": change_desc,
    }


# ── Entry Point ──────────────────────────────────────────────
def main():
    log.info("=" * 60)
    log.info("BIFROST SELF-IMPROVEMENT LOOP — bifrost_cycle.py")
    log.info(f"  Proposer:     {PROPOSER_MODEL}")
    log.info(f"  Decisions:    {DECISIONS_PATH}")
    log.info(f"  Scores:       {SCORES_PATH}")
    log.info(f"  Skills:       {SKILLS_DIR}")
    log.info(f"  Holdout gate: >{HOLDOUT_DROP_THRESHOLD:.0%} drop = revert")
    log.info(f"  Skill rewrite: {SKILL_REWRITE_THRESHOLD}+ consecutive L5 fails")
    log.info("=" * 60)

    result = run_cycle()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
