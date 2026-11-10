# Harness² vs the reviewed harness set — Research Summary

**Date:** 2026-10-18
**Subject:** [google-research/harness2](https://github.com/google-research/harness2) — *Harness²: Recursive Agent Harnessing for an Open World*
**Evidence base (fetched this session):**
- Source checkout: `google-research/harness2` `main` @ `1cfe254e8d25b15f37048c3730134686abe60335` (2026-10-13), Apache-2.0, Python ≥3.12/<3.14, ~12.7k LOC in `harness2/`, 5 unit tests
- Repo API: 5,164 stars / 464 forks / created 2026-10-06 / pushed 2026-10-14
- Paper: [arXiv:2610.14224](https://arxiv.org/abs/2610.14224) (submitted 2026-10-09), project site https://harness2.github.io/
- Peer facts: this repo's own review docs (`kilo-review/`, `mimo-review/`, `costrict-review/`, `dsh-review/`, `zcode-review/`, `lockedcode-review/`, `command-code-review/`), cited by file:line
- Live peer repo stats re-fetched 2026-10-18 via `gh api`

**One-line framing:** Harness² is **not a harness and not a competitor to any peer in this review set**. It is a *meta-harness*: a research framework that treats an existing agent harness as an editable artifact and **searches over it per task**, using OpenCode and Codex as frozen executors. The peers are the artifacts it edits.

---

## 1. Relationship to the reviewed products

| Dimension | OpenCode-class (OC / MiMo / Kilo / LockedCode) | ZCode | CoStrict | dsh | Command Code | **Harness²** |
|---|---|---|---|---|---|---|
| **What it is** | An agent CLI/IDE you run tasks in | Closed desktop agent | Enterprise IDE agent | Plugin-host harness framework | Commercial CLI/desktop agent | **A research framework that optimizes other harnesses** |
| **Lineage** | anomalyco/opencode + forks | OpenCode backend fork | Cline → Roo fork | Independent (Cordis) | Independent (Vercel AI SDK) | **Independent (Google Cloud AI Research)** |
| **Ships an agent loop** | Yes | Yes | Yes | Yes | Yes | **No** — it drives OpenCode/Codex CLIs |
| **Primary artifact** | Product | Product | Product | Product/framework | Product | **Method + benchmark adapters** |
| **Executor it runs** | Itself | Itself | Itself | Itself | Itself | **OpenCode (pinned) or Codex (pinned)** |
| **License** | MIT | Closed | Apache-2.0 | MIT | Closed | **Apache-2.0** |
| **Language** | TS (Bun) | TS (Electron) | TS (VS Code ext) | TS (Node, pnpm) | TS (Ink/React) | **Python** |

Harness² is *not* a fork of anything in the set and shares no runtime code with any of them. It **consumes** two of them: `harness2/config.py:104-110` pins `anomalyco/opencode` at `23fb5e05…` and Codex at `0.144.6`, and `harness2/substrate/opencode.py:16-24` documents OpenCode as "the OpenCode agent framework as a solver substrate". Its entire Python package is method code (`harness2/core/__init__.py:15-18`: "Substrate- and benchmark-independent method code").

**What it does not have** (all verified by grep over the package, not assumed):
- No agent loop, no tool implementations, no TUI/Web UI, no LSP, no MCP client, no session store, no provider gateway — 0 hits for `mcp`/`lsp`/`compaction` in `harness2/` outside a prompt string and two hook-event *names*.
- No telemetry of its own: **4 hits repo-wide** for `telemetry|posthog|sentry|analytics`, all four being `OPENCODE_TELEMETRY_DISABLED: "1"` in bundled OpenCode container configs (`third_party/wb_runner/configs/harnesses/opencode/versions/1.14.18.yaml:15-18`).
- No product surface at all — it is invoked as seven CLI entry points (`harness2`, `-judge`, `-report`, `-setup`, `-check`, `-demo`, `-bridge`; `pyproject.toml:26-34`).

So the correct comparison axis is **not** "which harness is better" but **"what does Harness² assume a harness is, and which peers fit that assumption"**. That is §4 onward.

---

## 2. What Harness² actually is

Two nested recursions over a **frozen model** (`README.md`; paper §2.1, arXiv:2610.14224):

- **Task-level recursion** — refine the *execution harness* for the task at hand via **Propose–Probe–Compose**: run the current harness (reference execution) → propose k invariant + k domain-specific candidate edits → execute each candidate on the same task → compose a successor harness from the behavioural contrasts. No ground truth, no rubric, no score is used (`harness2/core/prompts.py:38-54`, `ANSWER_FREE`).
- **Harnessing-level recursion** — after the task, reflect and write the adopted harness plus an `EXPERIENCE.md` lesson into a **per-domain experience library** that guides later tasks (`harness2/core/library.py:15-24`).

Budget identity is enforced, not descriptive: `R = 4k` rollouts and `P = 3k` improvement sessions per task (`harness2/core/ledger.py:26-33`).

**Reported results** (paper Table 1/2, three runs each): one step (k=1) improves GLM-5 and Gemini 3.5 Flash over their base harnesses on all three benchmarks and both substrates — up to **+11.5** on WorkBuddy-Bench, **+4.5** on JobBench, **+11.8** points partial pass rate on LAB. Parallel recursion at k=5 adds 2.6–6.7 further points. Ablations: −3.1 (library), −2.9 (scoped editors), −1.6 (composition) on WorkBuddy-Bench.

**Cost is real and stated as a limitation** (paper Appendix F): "Harness² requires additional executions and editor sessions"; 4k rollouts + 3k improver sessions per task. This is the single biggest practical caveat — the framework is an eval-grade tool, not a daily driver.

---

## 3. The eight-component model — the actual comparison vocabulary

Harness² asserts a harness is exactly eight editable components, each mounted as a file, adopted from AHE and extended by one (paper §2.1 "we adopt the file-level decomposition of AHE and extend it by one component, exposing K=8"):

| # | Component | File (OpenCode) | Activation | Definition |
|---|---|---|---|---|
| C1 | System prompt | `systemprompt.md` | every call | persona + top-level procedure |
| C2 | Guardrails | `guardrails.md` | every call | hard constraints independent of task/tool |
| C3 | Memory | `LongTermMEMORY.md` | every call | durable domain facts across tasks |
| C4 | Tool guidance | `tool_descriptions/tool_guidance.md` | every call | when/how to use each existing tool |
| C5 | Subagents | `sub_agents/<n>/AGENT.md` | `task` tool | delegated worker in its own context |
| C6 | Skills | `skills/<n>/SKILL.md` (+ `scripts/`) | `skill` tool | specialist procedure, loaded on demand |
| C7 | Scripts | `scripts/<n>.py` | bash | deterministic capability instead of reasoning |
| C8 | Plugins | `plugin/<n>.ts` | inside tool loop | hook that *enforces* rather than instructs |

Source: `harness2/core/prompts.py:424-431`; paper Appendix D.3 Table 5. Note the code's own labels put guardrails and skills both at **c6** (`prompts.py:425`, `:428`) — the paper's C2/C6 numbering and the in-tree label set are not perfectly aligned (UNVERIFIED which the authors consider canonical; observed in both sources this session).

**C2 is the load-bearing absence:** `third_party/jb_runner/harness_baseline_oc/harness.yaml:18` — `# c2 context_policy: NOT injectable — OpenCode owns context assembly/compaction.` Harness² explicitly cannot edit context policy/compaction. Under Codex the eight collapse to **six** files because one `AGENTS.md` carries c1/c3/c4/c6 and `.codex/hooks.json` replaces plugins (`prompts.py:475-480`; `harness2/substrate/codex.py:39-74`).

Caps are enforced with a reason: always-on text ≤24,000 chars (OpenCode) / ≤8,000 (Codex), because "AGENTS.md is injected whole into EVERY turn, and codex additionally truncates it silently at 32,768 bytes" (`opencode.py:50-51`, `codex.py:42-46`). Validators reject: over-cap always-on, a skill with no trigger line, a non-compiling script, a script a skill invokes but does not ship, an empty always-on file under Codex (`harness2/core/tree.py:295-370`).

---

## 4. Feature matrix — Harness²'s editable surface vs each peer

Legend: **✓** first-class · **~** partial/inherited/opt-in · **✗** absent · **n/a** not applicable (nothing to edit).

| Harness² component | **Harness² (as editor)** | OpenCode | Kilo | MiMo | CoStrict | ZCode | dsh | LockedCode | Command Code |
|---|---|---|---|---|---|---|---|---|---|
| **C1 system prompt** | ✓ `systemprompt.md` | ✓ `AGENTS.md` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ `AGENTS.md` |
| **C2 guardrails** | ✓ `guardrails.md` | ~ permission rules | ~ + OS sandbox | ~ | ~ Workspace Trust | ~ | ✓ sandbox policy | ✓ policy engine | ~ permission prompts |
| **C3 memory** | ✓ `LongTermMEMORY.md` (always-on file) | ~ session compaction/epochs | ✓ `kilo-memory` package | ✓ SQLite FTS5 + checkpoints | ~ Roo checkpoints | ~ | ✓ memory plugin | ~ inherited | ✓ 3-tier markdown + taste-1 |
| **C4 tool guidance** | ✓ `tool_guidance.md` | ~ stock prompts | ~ | ~ | ~ | ~ | ✓ | ~ | ✓ harness-engineering writeups |
| **C5 subagents** | ✓ `sub_agents/<n>/AGENT.md` (`mode: subagent`) | ✓ primary+subagent model | ✓ + `orchestrator` | ✓ + `compose`/`max` | ✓ modes | ✓ 17+ agents | ✓ `subagent*` packages | ✓ inherited | ✓ agents |
| **C6 skills** | ✓ `skills/<n>/SKILL.md` + trigger-line requirement | ✓ `.opencode/skills/` | ✓ + builtin + migrators | ✓ large builtin catalog | ✓ Claude-style | ✓ in plugin | ✓ `skill` package | ✓ inherited | ✓ |
| **C7 scripts** | ✓ `scripts/<n>.py` (py_compile gate) | ~ bash tool | ~ | ~ | ~ | ~ | ✓ subprocess | ~ | ~ shell tool |
| **C8 plugin/middleware** | ✓ `plugin/<n>.ts` (`@opencode-ai/plugin`) / `.codex/hooks.json` | ✓ `@opencode-ai/plugin` in-process TS | ✓ `@kilocode/plugin` (OC-shaped) | ✓ OC-class under `@mimo-ai/*` | ✗ no OC ABI | ✗ `.zcode-plugin` (7 Claude-style events) | ✗ Cordis ABI | ✓ inherited, **off by default** | ✗ own `ModApi` |
| **Context policy / compaction** | **✗ not injectable** | ✓ owned by runtime | ✓ | ✓ checkpoint rebuild | ✓ | ✓ | ✓ compaction package | ✓ | ✓ |

Peer cell sources: OpenCode `AGENTS.md`/skills/permissions/subagent model (opencode.ai/docs rules, skills, permissions, agents, plugins — fetched this session); Kilo `kilo-review/KILO_RESEARCH.md:139,154,133,186`; MiMo `mimo-review/MIMO_RESEARCH.md:95,130,132,136,142,177`; CoStrict `costrict-review/COSTRICT_RESEARCH.md:80,114,126`; ZCode `zcode-review/ZCODE_RESEARCH.md:341,381-401`; dsh `dsh-review/DSH_RESEARCH.md:102,125`; LockedCode `lockedcode-review/LOCKEDCODE_RESEARCH.md:381,385`; Command Code `command-code-review/COMMANDCODE_RESEARCH.md:79,92,100,156`.

**Reading of the matrix:** every peer *has* these eight surfaces; none of them **exposes all eight as a uniform, machine-editable surface with validation and a diff contract**. That is Harness²'s actual contribution. The one component it cannot reach (context policy) is the one it admits it cannot reach.

---

## 5. The other axis: harness-optimization machinery

This is where Harness² is compared against *methods* rather than products. The paper's own six criteria (Appendix A.1) are the honest comparison frame:

| Method | Object | Stage | Label | Streaming | Scaling | Improver update |
|---|---|---|---|---|---|---|
| DSPy / GEPA | Prompts | Offline | ✓ | ✗ | ✗ | ✗ |
| Meta-Harness / AHE / AI4AI / DarwinX | Harness | Offline | ✓ | ✗ | ✗ | ✓ |
| ReasoningBank | Memory | Online | ✗ | ✓ | ✓ | ✗ |
| Evo-Harness / HyperSkill | Skills | Online | ✓ | ✓ | ✗ | ✗ |
| Adaptive AH | Harness | Online | ✓ | ✓ | ✗ | ✓ |
| **Harness²** | **Harness** | **Online** | **✗** | **✓** | **✓** | **✓** |

Source: paper Table 4 (`arXiv:2610.14224`). Harness² is the only row that is label-free **and** streaming **and** scaled **and** updates the improver. Against the *products* in this repo the comparison is empty — none of MiMo, Kilo, CoStrict, ZCode, dsh, LockedCode or Command Code optimizes its own harness at runtime; their harness changes ship as releases (MiMo's `/dream` and `/distill` are the nearest analogue, and they mine *skills and memory*, not harness files — `mimo-review/MIMO_RESEARCH.md:162-171`).

---

## 6. Where each peer would land as a Harness² substrate

Harness²'s `Substrate` protocol needs only three things (`harness2/substrate/base.py:52-80`): a `surface()` (editable path schema + validators), `materialise()` (tree → native files), `read_trajectory()` (capture format → shared `[ACTION]/[OBSERVATION]/[ERROR]` grammar).

| Peer | 8-component surface? | Plugin ABI match | Verdict as a substrate |
|---|---|---|---|
| **OpenCode** | ✓ exact fit | ✓ `@opencode-ai/plugin` | **Shipped.** The reference substrate; three install modes |
| **Codex** | ~ 6 files (merged into `AGENTS.md`) | n/a (hooks.json instead) | **Shipped.** Second substrate |
| **MiMo / Kilo / LockedCode** | ✓ near-identical layout | ✓ OC ABI (`@kilocode/plugin` is OC-shaped) | **Plausible.** Would need a fork of `OPENCODE_SURFACE` paths + `@mimo-ai`/`@kilocode` plugin imports |
| **CoStrict** | ~ Roo modes/skills, no `plugin/*.ts` | ✗ no OC ABI | **Poor fit** — no C8 lever; harness is `.roo/` + webview state, not files |
| **ZCode** | ~ `.zcode-plugin` has skills/hooks/commands/agents | ✗ different ABI | **Partial** — C8 becomes `.zcode-plugin/hooks.json` (7 events), not TS hooks |
| **dsh** | ~ everything *is* a plugin | ✗ Cordis ABI | **Conceptually ideal, ABI-mismatched** — C8 exists but as Cordis services/effects |
| **Command Code** | ~ `.commandcode/{skills,agents,commands,mcp.json}` | ✗ own `ModApi` | **Partial** — closed bundle; only on-disk assets are editable |
| **Harness² itself** | n/a | n/a | Not applicable — it *is* the editor |

---

## 7. Security & privacy posture compared

Harness² adds its own, and it is method-specific rather than product-specific:

- **Answer-free guarantee, enforced at three layers.** Prompts carry `ANSWER_FREE` and `EVIDENCE_BOUNDARY` blocks (`prompts.py:38-56`); `BenchPrompts.__post_init__` *raises* if any benchmark text contains "benchmark", "evaluation", "grader", "rubric" or "score" (`spec.py:105-125`); per-benchmark `leak_globs` are checked before any evidence directory is handed over — `task.json` (LAB), `RUBRICS.json`, `eval_result/**`, `expected/**`, `reference/**` (JobBench), `tests/**`, `solution/**`, `environment/**` (WorkBuddy) — plus `assert_no_grader_verdicts` (`core/context.py:155-203`; `benchmarks/lab.py:490`, `jobbench.py:518`, `workbuddy.py:91,99,108`).
- **Judge failure is `None`, never zero**, and `None` is excluded from the denominator — `core/judge.py:17`; `core/report.py:17`.
- **Benchmark data is public and reachable by the executor.** The release says so plainly and instructs deployers to block hosts at the network layer (`docs/EXPERIMENTS.md`, Web access): `huggingface.co`, `hf.co`, `github.com`, `raw.githubusercontent.com`. It records that "a Codex rollout on JobBench downloaded its task's rubric without being instructed to." **Codex runs with its sandbox disabled** (`harness2/substrate/codex.py:166` — `--dangerously-bypass-approvals-and-sandbox`; `docs/SETUP.md`).
- **No self-telemetry.** See §1.
- **Third-party licence constraint:** WorkBuddy-Bench ships under a custom Tencent licence "includes a territorial limitation concerning use within the European Union" (`dependencies/README.md`).

Side-by-side with the peers' own postures (as documented in this repo):

| Harness | Default telemetry | OS sandbox | Isolation model |
|---|---|---|---|
| **Harness²** | **None** (no telemetry code) | n/a (no executor) | n/a — but disables OpenCode telemetry in the container presets |
| OpenCode | ~ opt-in/OTEL | ✗ permission-only | Permission prompts |
| Kilo | **On** — PostHog US (`KILO_RESEARCH.md:282`) | ✓ `kilo-sandbox` package | Seatbelt/Bubblewrap |
| MiMo | **On** — `tracking.miui.com` (`MIMO_RESEARCH.md:264`) | ✗ | Permission prompts |
| CoStrict | **On** — PostHog + server channel + raw diff upload on Cloud (`COSTRICT_RESEARCH.md:201`) | ~ Workspace Trust (opt-in) | Trust gate for MCP/custom tools |
| ZCode | **On, no opt-out** — Alibaba ARMS + Z.AI (`ZCODE_RESEARCH.md:64,251`) | not assessed | — |
| dsh | **Off** — opt-in env (`DSH_RESEARCH.md:138`) | ✓ Landlock/bwrap/Seatbelt/Windows ACL (`DSH_RESEARCH.md:121-125`) | OS-enforced, fail-closed |
| LockedCode | None deliberate (`LOCKEDCODE_RESEARCH.md:381`) | ✓ design: Landlock/sandbox-exec (`:187`) | Kernel-level + DLP + audit |
| Command Code | Docs claim anonymous + opt-out, **unverifiable** (closed bundle) (`COMMANDCODE_RESEARCH.md:143`) | ✗ (`:119`) | Permission prompts + trust gate |

---

## 8. Assessment: changed vs improved

### What Harness² is genuinely first at

1. **A uniform, validated, executable harness surface.** Eight components as files with validators, caps, and an omitted-is-inherited diff contract (`core/tree.py:15-19`) — no peer exposes its own harness this way.
2. **Label-free per-task harness search.** Propose–Probe–Compose on behavioural contrasts, with `BenchPrompts` mechanically forbidding measurement vocabulary in improver-facing text.
3. **Two-level recursion with a persistent experience library** that carries *executable harnesses*, not prose summaries (`core/library.py:15-24`; paper §2.3 "Executable components are retained rather than summarised as prose").
4. **Substrate/benchmark/method as three orthogonal axes** (`core/spec.py:15-19`, `substrate/base.py:15`), so the executor is a swappable value rather than a code path.
5. **Reproducibility discipline:** pinned upstream commits with a refusal to overwrite a diverged checkout (`install.py:69-100`), content-hashed asset manifest (`dependencies/ASSETS.json`, verified by `scripts/check_provenance.py`), run namespacing by `(bench, substrate, mode, k, seed, tag)` (`core/schedule.py:18`), completion markers that fingerprint the producing harness (`core/runmark.py:15-22`, `:30`, `:41`).

### What it deliberately does not do (do not mistake for gaps)

- No product, no UI, no model routing, no tool implementations — it is a consumer of both.
- No self-improvement of the *editor model's weights*; model and stage instructions stay fixed.
- No context-policy editing (C2 hole, stated).
- No MCP/LSP/session-store surface — those belong to the substrate.

### Honest caveats

- **Maturity:** 4 commits total, 5 unit tests, ~12 days old at review time. This is a paper release, not a maintained product.
- **Cost:** 4k rollouts + 3k improver sessions per task; the paper lists it as a limitation, not a footnote.
- **Benchmark-integrity risk is acknowledged, not solved:** public rubrics + unrestricted executor network access; mitigation is delegated to the deployer.
- **Attribution ambiguity:** the package docstring is the only place it names AHE as the source of the component decomposition (paper §2.1); the in-code c1..c8 labels and the paper's C1..C8 numbers diverge at c2/c6.
- **The peer comparison is asymmetric by construction:** Harness²'s own related-work table (Appendix A) compares against *methods* (DSPy, GEPA, Meta-Harness, ReasoningBank), not against the products in this repo — because the products are not optimizing harnesses, they *are* harnesses. Any "Harness² vs Kilo" table framed as feature parity would be a category error.

---

## 9. Bottom line

Harness² is the **only entry in this set that treats a harness as a search space instead of a product**. It is not a peer of OpenCode, Kilo, MiMo, CoStrict, ZCode, dsh, LockedCode or Command Code — it is a *consumer* of OpenCode and Codex, and it evaluates the others only as initial harnesses in the paper's Figure 13 comparison (where no fixed harness leads on every domain: Claude Code best on Code and Office, Codex on Web).

The useful framing for this repo: **the peers are the artifacts; Harness² is the thing that edits artifacts.** Its eight-component vocabulary is a better cross-peer comparison axis than any feature grid, because it is the one axis on which every peer can actually be placed. MiMo, Kilo and LockedCode sit closest to the OpenCode surface (same layout, same plugin ABI); ZCode, Command Code, CoStrict and dsh each break it in a different place, and that break point — not a feature checklist — is the substantive difference between them.
