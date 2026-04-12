# Bifrost Evals — Self-Improvement Loop

Eval harness and scoring infrastructure for the Bifrost nightly self-improvement cycle.

## Architecture

```
bifrost_cycle.py          meta-loop: score, hill-climb, keep/revert
  |-> evals/harness.py    runs eval cases through AUTOPILOT, writes scores.jsonl
  |-> autopilot_graph.py  gate -> decompose -> fan_out -> assemble
  |     |-> subtask_graph.py  execute -> verify (L1-L6) -> escalate -> distill
  |-> decisions.md         cycle log: train/holdout scores, verdict, changes
  |-> skills/{tier}/SKILL.md  auto-rewritten on 3+ consecutive L5 failures
```

## Directory Layout

```
evals/
  harness.py              eval harness — runs cases through AUTOPILOT
  cases/                  10 hand-curated eval cases (JSON)
    trivial_001.json      3 TRIVIAL cases (short code, single function)
    moderate_001.json     4 MODERATE cases (multi-function, unit tests)
    complex_001.json      3 COMPLEX cases (multi-file, integration)
  train/                  8 cases (80%) — visible to meta-agent proposer
  holdout/                2 cases (20%) — overfitting guard, never seen by proposer
  scores.jsonl            harness output — one JSON record per run
  execution_traces.jsonl  P4 traces — L5-passing code for T1B fine-tuning
  failure_tracker.json    consecutive L5 failure counts per tier+band
  sft_export.jsonl        SFT dataset for Unsloth fine-tuning
  README.md               this file
```

## Usage

### Run the eval harness

```bash
# All 10 cases
python evals/harness.py

# Train set only (8 cases)
python evals/harness.py --split train

# Holdout set only (2 cases — overfitting guard)
python evals/harness.py --split holdout
```

### Run the nightly self-improvement cycle

```bash
python bifrost_cycle.py
```

This executes one full cycle:
1. Read baseline train/holdout scores from `scores.jsonl`
2. Mine `decisions.md` for new eval cases (Better-Harness)
3. Get Proposer suggestion (llama4:scout)
4. Run train eval through AUTOPILOT
5. If improved: run holdout eval (overfitting guard — reverts if holdout drops >5%)
6. Log cycle to `decisions.md`

### Export SFT dataset for Unsloth fine-tuning

```bash
# Basic export from decisions.md
python tools/export_sft.py

# Include execution traces + set minimum threshold
python tools/export_sft.py --include-traces --min-examples 50
```

## Train/Holdout Split

| Split | Cases | IDs | Purpose |
|-------|-------|-----|---------|
| Train | 8 (80%) | trivial_001-003, moderate_001-003, complex_001-002 | Scoring signal for hill-climbing |
| Holdout | 2 (20%) | moderate_004, complex_003 | Overfitting guard — never seen by Proposer |

## Eval Case Format

```json
{
  "id": "moderate_001",
  "band": "MODERATE",
  "assigned_tier": "T1A",
  "description": "Build a stack-based expression evaluator",
  "prompt": "Write a Python module with...",
  "expected_behavior": "Correctly evaluates infix arithmetic...",
  "validation_criteria": {
    "l3": "Code parses without syntax errors",
    "l4": "test_evaluate() passes with tolerance for float division",
    "l5": "Respects operator precedence, handles parentheses"
  }
}
```

## Unsloth Fine-Tuning (Kaggle)

Target model: **Gemma 4 31B** via Unsloth on Kaggle free tier.

Notebook: https://www.kaggle.com/code/unsloth/gemma-4-31b-finetuning

### Steps

1. Run enough AUTOPILOT cycles to accumulate 50+ quality examples in `decisions.md`
2. Export: `python tools/export_sft.py --include-traces --min-examples 50`
3. Upload `evals/sft_export.jsonl` to Kaggle dataset
4. Fork the Unsloth notebook, point it at your dataset
5. Train with these recommended settings:
   - LoRA rank: 16
   - Learning rate: 2e-4
   - Epochs: 3
   - Max seq length: 2048
6. Export to GGUF for Ollama deployment

### SFT Format

```jsonl
{"instruction": "Build a stack-based expression evaluator...", "response": "import re\n\ndef tokenize(expr)..."}
{"instruction": "Implement an LRU cache...", "response": "from collections import OrderedDict\n\nclass LRUCache..."}
```

Only MODERATE and COMPLEX band examples are included (TRIVIAL too short for useful SFT).
