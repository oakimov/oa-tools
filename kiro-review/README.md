# Kiro Review

Comparison of [Kiro](https://kiro.dev/) (AWS / Amazon agentic IDE + CLI + Web + Mobile + Crew) against the review set (OpenCode, MiMo, Kilo, ZCode, CoStrict, Command Code, dsh, LockedCode, Harness²).

See **[KIRO_RESEARCH.md](KIRO_RESEARCH.md)** — Code OSS Electron origin, Amazon Q / CodeWhisperer runtime lineage, credits→Bedrock model channel, undeclared `codewhisperer.config.*Endpoints` host overrides (not BYOK), and how that differs from gateway+BYO peers.

**Bottom line:** Kiro is a **closed commercial Code OSS IDE** from AWS, not an OpenCode/Roo/Cline fork. Inference is a **Kiro-credit catalog on Amazon Bedrock** via CodeWhisperer/Kiro Smithy APIs. You can redirect **Kiro/Q service hosts** to a protocol-compatible proxy; you **cannot** point the native agent at a generic OpenAI-compatible AI gateway.

**Telemetry:** product telemetry appenders ship on (`product.json` `enableTelemetry` / `kiroTelemetryAppender`); destinations include `*.telemetry*.kiro.dev` / `kiro.aws.dev` — see [KIRO_RESEARCH.md §7](KIRO_RESEARCH.md#7-network--telemetry--privacy).
