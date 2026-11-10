# Kiro vs the review set — Research Summary

**Date:** 2026-10-31  
**Sources:**
- Local install: **Kiro.app 1.4.62** (`dev.kiro.desktop`, commit `8afe855172044f1d29d45a1ca6c7a1084c6ac123`, VS Code / Code OSS **1.131.0**, build date 2026-10-28) — Developer ID **AMZN Mobile LLC** (`94KV3E626L`); copyright Amazon.com
- Bundled agent: `Contents/Resources/app/extensions/kiro.kiro-agent` **v1.1.641** (`kiroAgent`, always-enabled); primary bundle `dist/extension.js` (~17 MB)
- Product / docs: https://kiro.dev/ · https://kiro.dev/docs/models/ · https://kiro.dev/faq/ · https://aws.amazon.com/documentation-overview/kiro/
- Public tracker (source **not** hosted): https://github.com/kirodotdev/Kiro — BYOK tracking e.g. [#695](https://github.com/kirodotdev/Kiro/issues/695) (open)
- REA: `analyze_javascript_application` on the extension tree / focused dist copy (parent Evidence `ev_f6423bac…` / `ev_6b8d61c1…`); conclusions that depend on endpoint wiring cite **direct reads** of `dist/extension.js` (minified-graph string traces were incomplete)
- Upstream peers: same review set as MiMo/Kilo/ZCode/CoStrict/Command Code/dsh/LockedCode/Harness²

**Kiro claim (product):** agentic engineering IDE that turns prompts into specs, then code/tests/docs; multi-surface harness (IDE, CLI, Web, Mobile, Crew).

---

## 1. Relationship at a Glance

| | OpenCode | Kiro |
|---|---|---|
| **Org** | anomalyco | **AWS / Amazon** (`kiro.dev`, AMZN Mobile LLC signed) |
| **Repo** | github.com/anomalyco/opencode | **none public** — `kirodotdev/Kiro` is issues/feedback only |
| **License** | MIT | closed commercial (bundled notices; product ToS) |
| **Primary UX** | TUI + desktop/web | **Code OSS Electron IDE** + CLI + Web + Mobile + Crew |
| **Config home** | `.opencode/` | **`.kiro/`** (`product.json` `dataFolderName`) |
| **Extension gallery** | n/a (own plugins) | **Open VSX** (`open-vsx.org`) |
| **Default model channel** | BYO / many providers | **Kiro credits → curated catalog on Amazon Bedrock** |
| **BYOK / own OpenAI-compat gateway** | Yes | **No** for the native agent (host redirect only — §5) |
| **Stated product goal** | Open-source AI coding agent | Spec-driven agentic engineering (IDE→production) |

Kiro is **not a fork of anything in this review set**. It is a **Code OSS fork** (VS Code 1.131.0 in `product.json`) with a bundled Amazon agent extension. Runtime lineage is **Amazon Q / CodeWhisperer** (service IDs and hosts in the agent bundle), not `@opencode-ai/*`, Roo/Cline, or Cordis.

---

## 2. Lineage

```
Amazon Q / CodeWhisperer stack
  └─ Kiro (public preview ~2025-07-14; productized multi-surface)
       • Code OSS Electron shell (Open VSX, `.kiro` data dir)
       • Always-on kiro.kiro-agent (cannot disable/uninstall)
       • Control plane: kirocontrolplanebearerservice / management.{region}.kiro.dev
       • Runtime: kiroruntimeservice / runtime.{region}.kiro.dev
       • Streaming / CW: amazoncodewhispererstreamingservice + q.{region}.amazonaws.com presets
       • Inference: Amazon Bedrock FMs behind Kiro credits (docs)
```

No OpenCode-class plugin host, no Roo skills marketplace as the primary agent ABI. Extension surface for third parties is **Open VSX** (VS Code-compatible) plus Kiro-native MCP / hooks / steering / powers / specs under `.kiro/`.

---

## 3. Bundle / Surface Structure

| Artifact | Role |
|---|---|
| `Kiro.app` / `dev.kiro.desktop` | Electron Code OSS host |
| `Resources/app/product.json` | Branding, Open VSX gallery, telemetry flags, `alwaysEnabledExtensions: ["kiro.kiroagent"]` |
| `extensions/kiro.kiro-agent/` | Specs, steering, hooks, MCP, chat, cloud sessions, powers |
| `dist/extension.js` | Single large agent bundle (Smithy clients, auth, routing, UI glue) |
| `packages/*` | Sub-UI (chat, powers, workflows, memory, …) |
| Kiro CLI / Web / Mobile / Crew | Same account/credits story; Crew is separate open workspace tooling (docs) |

Declared VS Code settings in the agent `package.json` are mostly UX (trust, workflows, artifacts). **Model/endpoint routing settings are largely undeclared** but still read via `workspace.getConfiguration` (§5).

---

## 4. What Kiro Is Not (vs peers)

| Capability common in the set | Kiro native agent |
|---|---|
| OpenCode / `@opencode-ai/plugin` host | No |
| Roo/Cline mode/skill fork | No |
| First-party BYOK to OpenAI/Anthropic/Ollama | No (open feature requests) |
| OpenAI-compatible base URL for chat | No (`chat/completions` absent in agent bundle) |
| Neutral BYO-first brand | No — credits + catalog |

Overlap is **category vocabulary**: MCP, steering/AGENTS-like project config, hooks, cloud sessions, ACP compatibility claims on the marketing site — product convergence, not shared runtime.

---

## 5. Inference Channel and Endpoint Overrides

### 5.1 Default path

1. User signs in (GitHub / Google / Builder ID / IAM Identity Center — AWS account not required per FAQ).
2. Agent lists models via control plane (`ListAvailableModels`) and chats via runtime (`GenerateAssistantResponse` / Q Developer converse).
3. Hosts resolve as (commercial default):

```text
management.{region}.kiro.dev   # CPS — models, profile, usage, enterprise
runtime.{region}.kiro.dev      # KRS — agent converse / assistant response
```

ISO partitions use `https://kiro-{runtime|management}.{region}.{partitionDnsSuffix}` (`kiroServiceEndpoint` in `extension.js`).

Preset Q hosts also ship: `https://q.us-east-1.amazonaws.com`, `https://q.eu-central-1.amazonaws.com`, plus GovCloud / ISO Q endpoints.

Docs: catalog is Auto + frontier (GPT‑5.6 tiers, Claudes) + open-weight (DeepSeek, MiniMax, GLM, Qwen, …) billed in **Kiro credits** with multipliers; “Built on Amazon Bedrock” (AWS documentation overview).

### 5.2 Host overrides that *do* exist

`readEndpointOverride` reads **`codewhisperer.config`**:

| Setting key | Used as |
|---|---|
| `codewhisperer.config.endpoints` | Generic / Q-style endpoint list |
| `codewhisperer.config.krsEndpoints` | Runtime (agent) overrides |
| `codewhisperer.config.cpsEndpoints` | Control-plane overrides |

Expected element shape: `{ region, endpoint }`. Wired through `customOverrideForRegion` → `getAgentServiceOverrides` → agent host `endpoint` / `controlPlaneEndpoint` / `region`.

**Not** in the agent `package.json` configuration schema (so not a first-class Settings UI surface) — still effective via VS Code configuration APIs. Untrusted workspaces only apply **global/default** values (`selectTrustedEndpoints`).

Auxiliary (not model inference):

| Knob | Default | Role |
|---|---|---|
| `CLOUD_CONFIG_ENDPOINT` / `kiroAgent.cloudConfig.endpoint` | `https://app.kiro.dev` | Cloud config |
| `KIRO_REMOTE_SESSIONS_ENDPOINT` / `kiroAgent.remoteSessions.endpoint` | `https://app.kiro.dev` | Remote sessions / settings links |
| `AWS_ENDPOINT_URL` (+ SDK service selectors) | — | Generic Smithy endpoint URL machinery |

### 5.3 What overrides are *not*

- No BYOK key fields, no OpenAI-compatible provider adapter, no `baseURL` for arbitrary gateways in agent settings.
- Overriding `krsEndpoints` / `cpsEndpoints` still expects a **Kiro/CodeWhisperer-shaped API** + **Kiro bearer auth**. Useful for a like-for-like proxy; useless as a drop-in for LiteLLM/Ollama/OpenRouter without a protocol adapter.
- FAQ: use of the subscription through third-party harnesses that route **outside** Kiro’s native interfaces is not permitted.

Example of the only supported “own endpoint” class (protocol-compatible stand-in):

```json
{
  "codewhisperer.config.krsEndpoints": [
    { "region": "us-east-1", "endpoint": "https://your-kiro-compatible-proxy.example" }
  ],
  "codewhisperer.config.cpsEndpoints": [
    { "region": "us-east-1", "endpoint": "https://your-kiro-compatible-proxy.example" }
  ]
}
```

---

## 6. Product Differentiation

| Theme | Notes |
|---|---|
| Spec-driven flow | Requirements / design / tasks before code (vs pure vibe chat) |
| Multi-surface | IDE + CLI + Web sandboxes + Mobile + Crew |
| MCP / hooks / steering / powers | Project and user config under `.kiro/` |
| Model Auto | Server-side routing across catalog for quality/latency/cost |
| Enterprise | IAM Identity Center, model governance, GovCloud catalog |
| Open VSX | Import VS Code settings/themes/extensions |

---

## 7. Network / Telemetry / Privacy

Observed / shipped surfaces (not a full privacy audit):

- `product.json`: `enableTelemetry: true`; `kiroTelemetryAppender` with allowed IDE event names
- Agent bundle hosts include `prod.*.telemetry.desktop.kiro.dev`, `telemetry.*.kiro.dev`, `*.telemetry*.kiro.aws.dev`, auth `prod.us-east-1.auth.desktop.kiro.dev`, downloads `prod.download.desktop.kiro.dev`
- Trusted link domains include `*.kiro.dev`, AWS SSO/OIDC, Stripe
- Content-collection header path: `x-amzn-codewhisperer-optout` middleware when collection disabled

Enterprise FAQ covers org-level telemetry controls and training claims — treat docs as vendor statements; this review did not verify every opt-out path end-to-end.

---

## 8. Comparison Snapshot

| | OpenCode | Kiro | Kilo / Command Code | MiMo | ZCode | CoStrict | dsh | LockedCode |
|---|---|---|---|---|---|---|---|---|
| Lineage | own | **AWS Code OSS + Q/CW** | OC fork / independent closed | OC fork | closed China Electron | Cline→Roo | Cordis | OC fork |
| License | MIT | **closed** | MIT / UNLICENSED | MIT+ | closed | Apache-2.0 | MIT | MIT |
| Default inference | BYO | **credits → Bedrock catalog** | Gateway **+ BYO** | MiMo Auto | vendor catalog | Cloud + BYO | BYO | BYO |
| Point OpenAI-compat gateway at native agent | Yes | **No** | Yes | Yes | No/limited | Yes | Yes | Yes |
| Redirect vendor service host | n/a | **Yes (`codewhisperer.config.*Endpoints`)** | product-specific | — | — | — | — | — |
| Plugin / ext class | `@opencode-ai/plugin` | **Open VSX + Kiro MCP/hooks** | OC / ModApi | OC | `.zcode-plugin` | Roo skills | Cordis | OC |
| Standout | neutral hub | **spec-driven AWS IDE multi-surface** | commercial gateway | long-horizon | China ecosystem | enterprise strict | sandbox-first | trust-no-model |

---

## 9. Summary: Strengths vs Gaps

**Strengths / net-new vs vibe-only IDEs**

1. Spec → design → task pipeline as first-class product
2. Multi-surface account with shared steering/config story
3. Broad curated model catalog including open-weight tiers on credits
4. Enterprise/GovCloud and model governance path
5. Code OSS compatibility (settings, Open VSX)

**Gaps vs BYO-first peers (OpenCode, Kilo, Command Code, CoStrict, dsh, LockedCode)**

1. No native BYOK / OpenAI-compatible provider for the Kiro agent
2. Closed source — weaker auditability than OC-class forks
3. Endpoint overrides are **host redirects for AWS-shaped APIs**, not model BYO
4. Credit metering and ToS constrain “bring your own gateway” workflows
5. Extension model is VS Code/Open VSX, not the OpenCode plugin ABI used by MiMo/Kilo/LockedCode

---

## 10. Bottom Line

Kiro is the **AWS commercial Code OSS agentic IDE** in this comparison set: Q/CodeWhisperer-derived clients, Bedrock-backed credit catalog, spec-driven multi-surface product. It sits closer to **Cursor/Windsurf/ZCode-class closed IDEs** than to OpenCode forks.

If the goal is **your models / AI gateway**, Kiro’s native agent is the wrong tool today — use OpenCode, Kilo, Command Code, CoStrict, or dsh. Use Kiro when you want AWS’s spec-driven IDE/CLI/Web stack and accept credits + their catalog; use `codewhisperer.config.krsEndpoints` / `cpsEndpoints` only if you are standing up a **Kiro-protocol-compatible** proxy, not a generic OpenAI gateway.
