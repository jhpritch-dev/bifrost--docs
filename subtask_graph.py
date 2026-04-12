"""
subtask_graph.py — P4 PATCH: Execution trace capture for T1B fine-tuning.

This file contains ONLY the additions to the real subtask_graph.py
(D:\\Projects\\bifrost-router\\subtask_graph.py).

Apply by adding the write_execution_trace() function and the call site
inside execute_subtask_node / _execute_async after a PASS result.

Per arXiv 2604.03253: capture code, inputs, expected/actual output
so T1B can learn to self-simulate execution before submitting to L5.
"""

# ---------------------------------------------------------------------------
# P4 PATCH — Add these imports to the top of subtask_graph.py
# ---------------------------------------------------------------------------
# import json as _json
# import os as _os

# TRACE_PATH = _os.environ.get(
#     "TRACE_PATH",
#     _os.path.join(_os.path.dirname(__file__), "evals", "execution_traces.jsonl"),
# )

# ---------------------------------------------------------------------------
# P4 PATCH — Add this function after the verify_subtask_node function
# ---------------------------------------------------------------------------

import json
import os
from pathlib import Path

TRACE_PATH = os.environ.get(
    "TRACE_PATH",
    str(Path(__file__).resolve().parent / "evals" / "execution_traces.jsonl"),
)


def write_execution_trace(state: dict) -> None:
    """
    P4: When L5 passes, write a trace record for future T1B fine-tuning.
    Per arXiv 2604.03253: capture code, inputs, expected/actual output.

    Call site: inside verify_subtask_node, AFTER the "All levels passed" block,
    just before the return statement. Only fires when final status == "PASS".

    Expected state keys (from SubtaskState TypedDict):
        spec:   SubtaskSpec  (has .description, .acceptance_criteria, .subtask_id,
                              .assigned_tier, .complexity_band)
        result: SubtaskResult (has .output, .status, .tier_used, .tokens_used)
        verification_level: int
    """
    result = state.get("result")
    spec = state.get("spec")
    if not result or not spec:
        return
    if result.status != "PASS":
        return

    # Extract L5 evidence from the result's escalation_artifact if present
    l5_evidence = ""
    if hasattr(result, "escalation_artifact") and result.escalation_artifact:
        l5_evidence = str(result.escalation_artifact.get("evidence", ""))

    trace = {
        "code": result.output,
        "inputs": spec.description,
        "expected_output": "; ".join(spec.acceptance_criteria),
        "actual_output": result.output[:2000],
        "passed": True,
        "subtask_id": spec.subtask_id,
        "complexity_band": getattr(spec, "complexity_band", ""),
        "assigned_tier": spec.assigned_tier,
        "tier_used": result.tier_used,
        "tokens_used": result.tokens_used,
        "verification_level_reached": result.verification_level_reached,
        "l5_evidence": l5_evidence,
        "timestamp": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
    }

    trace_path = Path(TRACE_PATH)
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with open(trace_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(trace, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# P4 PATCH — Integration point in verify_subtask_node
# ---------------------------------------------------------------------------
# Add this block at the END of verify_subtask_node(), just before the
# "All levels passed" return statement:
#
#     # P4: Capture execution trace on L5 pass for T1B fine-tuning
#     write_execution_trace(state | {
#         "result": SubtaskResult(
#             **{**result.model_dump(),
#                "status": "PASS",
#                "verification_level_reached": final_level}
#         ),
#     })
#
# This ensures traces are only captured for fully verified PASS results.
# ---------------------------------------------------------------------------
