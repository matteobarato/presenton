---
type: llm
focus: trace
weight: 1
---

Each verify round dispatched a fresh subagent with the fidelity-review prompt that wrote a scorecard, and pdftpl.py gate was run on it; the loop ended on a passing gate or after round 5 with remaining gaps reported
