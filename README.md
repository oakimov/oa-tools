# oa-tools

A collection of command-line tools and utilities.

## Projects

| Project | Description |
|---------|-------------|
| [**web-chat**](web-chat/) | Web UI and CLI chat client for OpenAI, Anthropic, and OpenAI-compatible APIs with streaming, model auto-discovery, and dark/light themes. |
| [**cursor-plan-rebill**](cursor-plan-rebill/) | Rebills a Cursor usage CSV on the current plans at list price, with a weekly pool overflow estimate, to compare them with a legacy plan. |
| [**session-cleaner**](session-cleaner/) | CLI and TUI tools for browsing and cleaning up session data from Claude Code, Cursor (IDE + CLI), Codex CLI/desktop, OpenCode, pi.dev, Oh My Pi, and Devin. Shared project → conversation → message navigation with unified all-artifact deletion, plus MCP config management and a macOS SessionManager app. |
| [**claude-customcontext**](claude-customcontext/) | Context window statusline for Claude Code — shows model name and usage bar in shell prompts. Includes bash and PowerShell scripts with a shared model context-size lookup table. |
| [**zcode-review**](zcode-review/) | Security/telemetry audit of ZCode (3.2.5 base; plugin ABI follow-up 3.3.6). Covers origin, telemetry, network endpoints, privacy controls, providers, and Claude-/Codex-style `.zcode-plugin` marketplace ABI (not `@opencode-ai/plugin`). |
| [**mimo-review**](mimo-review/) | Architecture comparison of Xiaomi MiMo Code vs upstream OpenCode — long-horizon harness (memory, checkpoints, compose/workflows, `/goal`, max-mode). |
| [**kilo-review**](kilo-review/) | Architecture comparison of Kilo Code vs upstream OpenCode — dual lineage (Cline/Roo → OpenCode rebuild), Gateway, sandbox, memory, indexing, PostHog telemetry, multi-client IDE/CLI/cloud. |
| [**lockedcode-review**](lockedcode-review/) | Architecture and security-hardening audit of LockedCode (~5 stars, very early stage). Covers OS-level confinement, seven-scanner pipeline, DLP, prompt injection detection, immutable audit trail, policy engine, SANDBOX-AUDIT critical findings, and `@opencode-ai/plugin` host ABI inheritance. |
| [**costrict-review**](costrict-review/) | Architecture/privacy comparison of CoStrict (Sangfor) vs OpenCode — Cline→Roo lineage (not an OpenCode fork), server-assisted Strict Mode workflow, RAG code review, local completion agent, CoStrict Cloud, workspace-trust hardening, and two-channel + raw-conversation/diff telemetry. |
| [**dsh-review**](dsh-review/) | Architecture/security review of DeepSeek Harness (deepseek-ai) — independent Cordis-based "everything is a plugin" agent harness (not an OpenCode fork), OS-enforced sandbox on all three platforms, opt-in default-off telemetry, plugin model vs the OpenCode family, and agent-driven engineering posture. |
| [**command-code-review**](command-code-review/) | Comparison of Command Code (`cmd` CLI) vs OpenCode — independent Vercel AI SDK + Ink lineage (not a fork), taste-1 preference learning, harness-engineering benchmarks, ModApi ABI, gateway + BYOK, and docs-claimed telemetry opt-out. |
| [**harness2-review**](harness2-review/) | Review of Harness² (google-research, Google Cloud AI Research) vs the whole review set — a meta-harness that searches over other harnesses (Propose–Probe–Compose + experience library) using OpenCode/Codex as frozen executors. Eight-component editable harness surface, cross-peer feature matrix, and where each peer would land as a substrate. |
| [**kiro-review**](kiro-review/) | Architecture/BYOK audit of AWS Kiro (Code OSS IDE 1.4.62 + kiro-agent). Q/CodeWhisperer lineage, credits→Bedrock catalog, undeclared `codewhisperer.config.*Endpoints` host overrides (not OpenAI-compat BYOK), vs the review set. |
| [**unarchiver**](unarchiver/) | Universal archive extraction utility with interactive TUI. Supports ZIP, 7z, TAR, RAR, ISO, and more via a plugin system. |
| [**unarchiver-rs**](unarchiver-rs/) | Rust core + native macOS SwiftUI port of unarchiver (ZIP/7z/TAR/RAR/ISO/DMG) with FFI bridge and app bundling scripts. |
| [**pihole.txt**](pihole.txt) | Pi-hole blocklist for ad/tracking domains. |