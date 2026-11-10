# Harness² Review

Comparison of [Harness²](https://github.com/google-research/harness2) (Google Cloud AI Research / Northwestern, `google-research/harness2`, Apache-2.0, arXiv:2610.14224) against the rest of this review set — OpenCode, Kilo, MiMo, CoStrict, ZCode, dsh, LockedCode, Command Code.

See **[HARNESS2_RESEARCH.md](HARNESS2_RESEARCH.md)** — what Harness² is, its eight-component harness model, the cross-peer feature matrix, the harness-optimization comparison, where each peer would land as a substrate, security/privacy posture side-by-side, and an assessment of what it is genuinely first at.

**Bottom line:** Harness² is **not a harness and not a peer of anything in this set**. It is a *meta-harness* — a research framework that treats an existing agent harness as an editable artifact and searches over it per task (Propose–Probe–Compose, with a persistent per-domain experience library), using a pinned OpenCode or Codex as a **frozen executor**. The peers are the artifacts it edits.

**Notable:** the only entry in the set that exposes a harness as a uniform, validated, machine-editable surface (8 components, each a file, with caps and validators); the only one comparing itself against *harness-optimization methods* (DSPy, GEPA, Meta-Harness, ReasoningBank) rather than against products. Cost is eval-grade: 4k rollouts + 3k improver sessions per task, and the paper lists it as a limitation. **No telemetry of its own** — the only `telemetry` strings in the whole repo are `OPENCODE_TELEMETRY_DISABLED: "1"` in the bundled executor configs.
