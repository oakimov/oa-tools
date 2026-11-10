# Command Code vs OpenCode — Research Summary

**Date:** 2026-09-29
**Sources:**
- npm: https://www.npmjs.com/package/command-code (v**1.70.0**, **456 versions**, published hours before review; `npm i -g command-code`, bins `cmd` / `cmdc` / `command-code`)
- Docs: https://commandcode.ai/docs (taste, harness-engineering, mods, hooks, memory, goal, loop, import, byok, resources/security, troubleshooting/telemetry, resources/pricing-limits)
- Product: https://commandcode.ai/ · Launch: https://commandcode.ai/launch
- Tarball inspected: `command-code-1.70.0.tgz` (`package.json`, `dist/cli.mjs` ~2.6 MB obfuscated bundle, `dist/bundled/*` skill refs, `vsix/commandcode-vscode.vsix`)
- Upstream OpenCode: https://github.com/anomalyco/opencode (comparison baseline shared with the MiMo/Kilo/ZCode/CoStrict/dsh/lockedcode reviews)
- **No public source repo.** `package.json` license is **`UNLICENSED`** (package.json:27); maintainers on npm: `ahmadawais`, `ahmadbilaldev`, `saqibameen`, `asharirfan`. Vendor: Command Code, founder/CEO Ahmad Awais; **$5M seed** led by PWV (Tom Preston-Werner) + Firststreak, ENEA, Mento, Banyan, Alumni, AltaIR, a16z scouts, angels incl. ex-Apple CFO, Cloudflare CTO, Supabase/Replit CEOs (launch page).
- **Scope note:** closed-source product, no repo to diff. Findings below rest on the published tarball manifest, the shipped bundle's readable surface, and first-party docs — weaker evidence than the source diffs behind the MiMo/Kilo reviews. Bundle-interior claims (telemetry endpoints, exact hook runtime) are marked UNVERIFIED where the obfuscated bundle was not traced.

**Command Code claim (npm):** "coding agent that continuously learns your coding taste. Best coding agent for open models."

---

## 1. Relationship at a Glance

| | OpenCode | Command Code |
|---|---|---|
| **Org** | anomalyco | Command Code (closed; founder Ahmad Awais) |
| **Repo** | github.com/anomalyco/opencode | **none public** — npm tarball only |
| **Stars** | ~187k | n/a (npm: **6 dependents**, 47 deps) |
| **Created** | 2025-04 | 2026 (v1 line; 456 npm versions by 1.70.0 — very fast cadence) |
| **License** | MIT | **UNLICENSED / closed** |
| **CLI binary** | `opencode` | `cmd` (`cmdc` on Windows; `command-code` long form) |
| **Config home** | `.opencode/` / `~/.config/opencode` | `.commandcode/` / `~/.commandcode/` (`config.json`, `auth.json`, `projects/`, `taste/`, `plans/`, `skills/`, `agents/`, `commands/`, `mcp.json`) |
| **Package scope** | `@opencode-ai/*` | `@commandcode/*` (private: `@commandcode/harness`, `providers`, `shared`, `tui` — devDeps only, not published) |
| **Primary UX** | TUI + desktop/web | **CLI (Ink TUI) + desktop app + VS Code extension** (vsix bundled in the npm tarball) |
| **Default model channel** | BYO / many providers | Command Code plan gateway (`/model`) + BYOK (150+ providers, ChatGPT/Copilot OAuth, Ollama/vLLM) |
| **Stated product goal** | Open-source AI coding agent | "Best coding agent for open models" + taste learning (`taste-1`) |

Command Code is **not a fork of anything reviewed**. Dependency signature is a different family: **Vercel AI SDK** (`ai` + `@ai-sdk/*`), **Ink 7 + React 19** TUI, `drizzle-orm`, `commander`, `jiti`, `javascript-obfuscator`/`terser` in the build. None of the OpenCode-family markers appear in the manifest: no `effect`, no `hono`, no Solid/OpenTUI, no `@lydell/node-pty` in runtime deps (devDeps only), no `@opencode-ai/*` imports. No Roo/Cline markers either, no Cordis. **Independent closed-source implementation.**

---

## 2. Lineage

```
Independent (2026)
  └─ Command Code (`cmd`)
       • Vercel AI SDK inference + Ink/React TUI
       • taste-1 preference-decision loop (server-side classifier)
       • harness-engineering bet (tool-call repairs, read/shell token efficiency, cache hits)
       • ModApi in-process TS extensions + Claude-style subprocess hooks
       • CLI + desktop app + VS Code extension, one account/gateway
```

No fork evidence of any kind: no upstream remote, no rebrand residue (`@commandcode/*` is clean; `dmd` in a `link:local` script looks like an internal codename, not a fork marker), no sync discipline because there is no upstream. The `/import opencode` path (docs/import) migrates *assets* (skills, agents, commands, MCP, memory), the same class of move as ZCode's OpenCode importer — config migration, not code lineage.

---

## 3. Package / Bundle Structure

The tarball ships compiled output only (`files`: `dist`, `vsix`, `CHANGELOG.md`):

| Artifact | Role |
|---|---|
| `dist/cli.mjs` (~2.6 MB, obfuscated) | Whole CLI in one bundle |
| `dist/index.mjs` (~4 KB) | Bin shim: Node ≥22 gate, then imports `cli.mjs` |
| `dist/bundled/` | Shipped skill/reference markdown: `command-code-knowledge/` (byok, agents, commands, headless, hooks, mcp, memory, models, permissions, plan-mode, plans, sessions, skills, tools), `config/`, `design/` (~25 refs), `loop/`, `mod-builder/`, `skill-builder/`, `agent-browser/` |
| `vsix/commandcode-vscode.vsix` | VS Code extension bundled with the npm package |
| `CHANGELOG.md`, `README.md` | Release notes + install/usage |

No monorepo to map (contrast MiMo/Kilo's package tables, dsh's 219 packages). The private `@commandcode/*` workspace packages and the `@byokkit/cmd-provider-*` provider packages exist only as devDependencies — the published artifact is the bundle.

---

## 4. What Command Code Kept from OpenCode

Nothing at the code level — there is no shared runtime. The overlap is **product-vocabulary convergence** (the whole category now looks alike):

| Capability | Notes |
|---|---|
| Multi-provider routing + BYOK | Any OpenAI/Anthropic-compatible endpoint; 150+ prefilled; local (Ollama/vLLM) |
| TUI agent loop, plan mode | Five permission modes incl. plan; `shift+tab` switching |
| Skills / slash commands / agents | Markdown skills, custom agents/commands, `/loop`, `/goal` |
| MCP, hooks | MCP servers + subprocess hooks |
| Memory (`AGENTS.md`) | Three-tier markdown memory (project/global/…) |
| Sessions/checkpoints, worktrees, background tasks | Checkpoints before every file mod; `Esc Esc` rewind |
| Headless `-p` + `--yolo`/`--dangerously-skip-permissions` | Same flags as the OC family |
| `/import opencode` | Asset migration (skills/agents/commands/MCP/memory) — files only |

`/goal` (standing objective + independent completion check) and `/loop` (fixed/self-paced scheduler) mirror MiMo's `session/goal.ts` judge loop and `cron/`+`loop` skill functionally. UNVERIFIED whether this is convergent design or borrowed semantics — no code to compare.

---

## 5. What Command Code Added (the real delta)

### 5.1 Taste + `taste-1` (flagship)

Every accept/reject/edit is a learning signal. Pipeline (docs/taste): **(1)** an LLM turns diffs/prompts into structured signals → **(2)** `taste-1` classifies signal→preference (real/noise, category, confidence 0→1), generates no text → **(3)** an LLM writes learnings as markdown → **(4)** CLI stores `.commandcode/taste/**/taste.md`, read back every turn. Steps 1/3 run on a user-pickable model (`featureModels.tasteLearning`/`tasteOnboarding`, BYOK-able); step 2 is server-side, not swappable, currently absorbed into plan cost (introductory pricing). Taste is plain markdown: `npx taste push/pull/list/lint/open`, project/global/remote (Studio) packages with merge semantics. Closest peer is MiMo's `/dream`+`/distill` memory hygiene, but taste-1's calibrated-decision-model framing (explicitly contrasted with "ask an LLM to write preferences", citing TypeSafe's Jev as the same model class) is unique in the reviewed set.

### 5.2 Harness engineering as the product thesis

Public writeups with numbers: **tool-call repairs** (four repeating open-model failure shapes, repaired + reported back; "1M free per 1T tokens"), **read tool** (bounded windows, recovery notes, read-before-write ledger; "benchmarked across ten harnesses"), **shell tool** ("23 capabilities priced by tokens saved; wake-ups not polling; honest exit codes; kill by port"), **99%+ prompt-cache hit rate** claim, 130T+ tokens served. This is the "there are no bad models, only bad harnesses" bet: make Kimi/DeepSeek/GLM/Qwen/MiniMax behave like frontier models by hardening the loop around them. No peer publishes this kind of harness benchmark narrative (MiMo publishes harness *docs*, not benchmarks).

### 5.3 Mods — own in-process extension ABI

Docs/mods: mods are **TypeScript files against `ModApi`**, discovered on disk, loaded at startup, compiled onto the agent loop via `jiti` (no build step; installs use `npm --ignore-scripts`). One file can add tools, slash commands, mutating lifecycle hooks, event observers, typed-input interception, custom feed rendering, flags, model providers; built-ins (providers, session titling, update notice) are mods themselves. Trust-gated like project skills (project mods load after the workspace trust prompt); **"there is no sandbox — a mod is arbitrary code"**; headless loads user-scope/`--mod` mods only. This is the OC-*class* of extensibility (in-process TS, same shape as `@opencode-ai/plugin`) with a **different, incompatible ABI** — UNVERIFIED whether any OC plugin API surface is mirrored, since the host is closed.

### 5.4 Commercial gateway + plans

Go ($1/mo entry in marketing; plan table lists Provider $15 PAYG, Pro $20/$80 credits, Max 10×/20×) + GOAT ($10/mo, $70 credits, ~50 models) positioning: cheap open-model inference with harness optimization as the margin story. Provider API exposes models (incl. taste-shaped "decision model" serving) programmatically. Zero-data-retention option documented (resources/zdr). ChatGPT/Copilot subscription login (`cmd login openai/copilot`, on-demand `@byokkit/*` provider install) is a distinctive acquisition path none of the peers have.

### 5.5 Multi-surface from day one

CLI + desktop app (agent runtime included, no CLI required) + VS Code extension shipped in the same npm tarball — Kilo-shaped "one backend, many clients" ambition without Kilo's open `serve` backend.

---

## 6. What OpenCode / Peers Have That Command Code Does Not

| Area | Peers | Command Code |
|---|---|---|
| **Open source / auditability** | OC/MiMo/Kilo/dsh/lockedcode all open | Closed, obfuscated bundle; security/telemetry claims unverifiable in code |
| **Neutral BYO-first** | OpenCode upstream | Gateway-first funnel; BYOK supported but second-class in positioning |
| **Long-horizon depth** | MiMo (`/goal` judge, max-mode N, compose workflows, checkpoints-rebuild) | `/goal`+`/loop` exist but no fan-out/max-mode/workflow-runtime equivalent documented |
| **OS sandbox** | dsh (default), Kilo (package), lockedcode (design) | Permission prompts + trust gate only; mods explicitly unsandboxed |
| **Security-hardening story** | lockedcode (confinement/scanning/DLP/audit), CoStrict (Workspace Trust) | Five permission modes + checkpoints-as-undo; no scanning/DLP/audit surface documented |
| **Plugin ecosystem scale** | OC npm ecosystem shared by MiMo/Kilo | Own ModApi, ecosystem starting from zero |

---

## 7. Branding, Config, and Runtime Renames

| Concern | OpenCode | Command Code |
|---|---|---|
| Env prefix | `OPENCODE_*` | `DO_NOT_TRACK` for telemetry (docs); `CMD_TEST_INJECT_STREAM*` in test scripts |
| Config schema | opencode.ai | commandcode.ai docs; `~/.commandcode/config.json` (`telemetry: false`, `featureModels.*`) |
| Data dirs | XDG `opencode` | `~/.commandcode/` + `.commandcode/` (taste, plans, projects, skills, agents, commands, `mcp.json`) |
| npm/CLI | `opencode-ai` / `opencode` | `command-code` / `cmd` (+`cmdc` win, `commandcode`) |
| Install | `opencode.ai/install` | `npm i -g command-code`, Node ≥22 gate in bin shim |
| Memory file | varies | `AGENTS.md` (import renames `CLAUDE.md`→`AGENTS.md` and rewrites references) |
| Default agent/mode | `build` | default + accept-edits + plan + yolo + dont-ask |

---

## 8. Network / Telemetry / Privacy

Docs-claimed posture (code unverifiable — closed bundle):

- **Telemetry:** "anonymous … to improve the product"; collects session metrics (start/end/duration/status), command names (**not** arguments), sanitized error categories, perf timings; claims *not* collected: file contents/paths, args/input, keys, snippets, PII; 30-day retention. Opt-out: `telemetry: false` in `~/.commandcode/config.json`, `DO_NOT_TRACK=1`, or per-session. Default state (on unless disabled) inferred from opt-out framing — UNVERIFIED in the bundle.
- **Inference path:** plan models route through Command Code servers; BYOK "requests go straight from your machine to that provider's endpoint … never through Command Code's servers" (docs/byok). Taste learnings sync via Studio push/pull; taste-1 classification step is server-side by construction.
- **OTel in deps** (`@opentelemetry/*` exporter-trace-otlp-http) suggests trace export capability; destination UNVERIFIED.
- **Locality claims:** auth at `~/.commandcode/auth.json`, history at `~/.commandcode/projects/`, no training on code, checkpoints local.

### Comparison snapshot

| | OpenCode | Command Code | MiMo | Kilo | ZCode | CoStrict | dsh | LockedCode |
|---|---|---|---|---|---|---|---|---|
| Lineage | own runtime | **independent closed** | OC fork | OC fork | OC-backend fork | Cline→Roo fork | Cordis, independent | OC fork |
| License | MIT | **UNLICENSED** | MIT + use-restr. | MIT | closed | Apache-2.0 (Sangfor) | MIT | MIT |
| Telemetry | community/OTEL | **docs: anonymous, opt-out** (unverifiable) | Xiaomi metrics, on-by-default | PostHog US, on-by-default | ARMS+Z.AI, no opt-out | PostHog + server channel + raw diff upload | **off by default** | none deliberate |
| Default inference | BYO | **plan gateway + BYOK** | MiMo Auto | Kilo Gateway + BYO | Chinese catalog | CoStrict Cloud + BYO | BYO key | BYO |
| Plugin host | `@opencode-ai/plugin` | **own `ModApi` (in-process TS) + Claude-style subprocess hooks** | OC-class | `@kilocode/plugin` (OC-class) | `.zcode-plugin` | Roo skills | Cordis in-process | OC-class inherited |
| Standout | neutral hub, TUI | **taste-1 preference learning + open-model harness benchmarks** | long-horizon harness | multi-client + gateway | closed China fork | strict workflow, RAG review | sandbox-on/telemetry-off, framework | trust-no-model security |

---

## 9. Summary: Changed vs Improved

Nothing is "changed from upstream" — there is no upstream. Net-new relative to the reviewed family:

1. **taste-1** — server-side preference classifier (neural/symbolic/meta) producing versioned markdown taste packages with push/pull/merge, team-shareable via Studio
2. **Harness-benchmark narrative** — tool-call repairs, read/shell token-efficiency writeups with claimed cross-harness measurements
3. **ModApi** — own in-process TS extension ABI (tools/commands/hooks/renderers/providers), trust-gated, explicitly unsandboxed
4. **Open-model commercial packaging** — GOAT/Pro/Max credit plans, 99%+ cache-hit claim, subscription-login BYOK (ChatGPT/Copilot)
5. **Import coverage** — one `/import` across Claude/Codex/Cursor/Pi/OpenCode/Gemini, additive + idempotent + fault-isolated
6. **Bundled multi-surface** — CLI + desktop + VS Code extension in one npm package, 456-version cadence

Not improved vs peers: auditability (closed), sandboxing (none), long-horizon machinery (MiMo deeper), gateway-independence (BYOK exists but funnel is first-party), ecosystem maturity (new ABI, zero network effects yet).

---

## 10. Bottom Line

Command Code is the **independent closed-source entry** in this review set: not an OpenCode fork (Vercel AI SDK + Ink stack, zero OC markers), not a Roo/Cline derivative, not Cordis. Its product bet is orthogonal to every peer — **personalization (taste-1) and open-model harness quality** instead of MiMo's long-horizon autonomy, Kilo's multi-client gateway platform, ZCode's China ecosystem, CoStrict's enterprise strictness, dsh's sandbox-first framework, or lockedcode's adversarial-model security.

If OpenCode is the neutral open platform and the forks each opinionate it somewhere, Command Code is **a separate commercial agent that happens to speak the same product language** (`AGENTS.md`, MCP, `/goal`, headless `-p`, `--yolo`) — with the two structural costs of its position: **unverifiable privacy/security claims** (obfuscated closed bundle) and **a from-zero extension ecosystem** on its own ModApi. The taste story is the most differentiated idea in the set; it is also the one most dependent on trusting Command Code's servers, since the decision step only runs there.
