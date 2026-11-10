# Codex (ChatGPT Desktop) Configuration Guide

## How to Add Custom Model Providers

Codex lets you use OpenAI-compatible API backends via the `[model_providers]` config section. Once configured, requests route through your provider — though the model selector dropdown will still show only OpenAI models (see notes below).

```toml
[model_providers.provider_name]
name = "your_provider_name"
base_url = "https://your_openai_compatible_api.example.com/v1"
env_key = "YOUR_API_KEY"
wire_api = "responses"
requires_openai_auth = false
```

Then select the provider and model at the top level:

```toml
model_provider = "opencode"
model = "deepseek-v4-flash-free"
```

### `wire_api` options

| Value | Description |
|-------|-------------|
| `"responses"` | OpenAI Responses API (modern) |
| `"chat"` | Chat Completions API (legacy) |

### Model provider auth/connection fields

| Field | Purpose |
|-------|---------|
| `env_key` | Env var name for API key |
| `env_key_instructions` | User-facing guidance for what the env key should be |
| `experimental_bearer_token` | Hardcoded bearer token (rare) |
| `aws` | AWS auth configuration (for Bedrock etc.) |
| `requires_openai_auth` | If `true`, uses OpenAI auth flow instead of API key |
| `supports_websockets` | Whether the provider supports WebSocket transport |
| `supports_standalone_web_search` | Web search capability flag |
| `query_params` | Extra query params appended to every request |
| `request_max_retries` | Max HTTP request retries |
| `stream_max_retries` | Max streaming retries |
| `stream_idle_timeout_ms` | Stream idle timeout in ms |
| `websocket_connect_timeout_ms` | WebSocket connection timeout |

> **Restart ChatGPT.app** after editing `config.toml` for changes to take effect.

---

## Full Config.toml Reference

### Model & Provider

```toml
model = "gpt-5.5"                          # Default model for new conversations
model_provider = "openai"                  # Provider key (matches [model_providers.<name>])
model_reasoning_effort = "high"            # low | medium | high | xhigh | max | ultra
model_context_window = 128000              # Context window token limit
model_auto_compact_token_limit = 96000     # Auto-compact when token count exceeds this
model_auto_compact_token_limit_scope = "thread"  # "thread" | "session"
model_reasoning_summary = false            # Emit a summary of the model's reasoning
model_verbosity = 0                        # Model output verbosity (0=normal, >0=verbose)
model_catalog_json = "/path/to/catalog.json"  # Path to JSON model catalog override
service_tier = "default"                   # "default" | "auto"
max_output_tokens = 8192                   # Max output tokens per response
tool_output_token_limit = 128000           # Max tokens for tool call outputs
```

### Persona & Behavior

```toml
personality = "pragmatic"                  # "default" | "friendly" | "pragmatic" or custom
developer_instructions = "Always prefer ..."  # Custom instructions appended to system prompt
approval_policy = "on_request"             # never | on_failure | on_request | untrusted
approvals_reviewer = "user"                # Who reviews approval requests
compact_prompt = true                      # Enable prompt compaction
allow_login_shell = false                  # Allow login shell for commands
notify = ["/path/to/app", "turn-ended"]    # Command + event to notify on
```

### Review / Subagent models

```toml
review_model = "gpt-5.5"                   # Model to use for code review
review_model_model_context_window = 128000
review_model_model_auto_compact_token_limit = 96000
review_model_model_auto_compact_token_limit_scope = "thread"

default_subagent_model = "gpt-5.5"         # Default model for spawned subagents
default_subagent_reasoning_effort = "high" # Reasoning effort for subagents
```

### Notifications

```toml
notify = ["/path/to/binary", "turn-ended"]
```

Values for the event type (second element):
- `"turn-ended"` — fires after each turn completes

### Shell Environment

```toml
[shell_environment_policy.set]
KEY = "value"                              # Env vars to set in subprocesses
```

### `[model_providers]` — Custom API Providers

```toml
[model_providers.<provider-id>]
name = "Display Name"                      # Shown in some UI contexts
base_url = "https://api.example.com/v1"    # API endpoint
env_key = "ENV_VAR_NAME"                   # Env var for API key
env_key_instructions = "Get a key from ..." # User guidance
wire_api = "responses"                     # "responses" | "chat"
requires_openai_auth = false               # Use OpenAI auth flow instead
supports_websockets = false                # WebSocket support
supports_standalone_web_search = false     # Web search capability
experimental_bearer_token = "sk-..."       # Direct token (not recommended)
aws = { region = "us-east-1" }             # AWS auth config
query_params = { key = "value" }           # Extra query params for every request
request_max_retries = 3                    # HTTP request retry count
stream_max_retries = 3                     # Stream retry count
stream_idle_timeout_ms = 300000            # 5 min stream idle timeout
websocket_connect_timeout_ms = 15000       # 15s WebSocket connect timeout
```

### `[mcp_servers]` — MCP Server Definitions

```toml
[mcp_servers."server-name"]
enabled = true                             # true | false
command = "npx"                            # Binary to run
args = ["-y", "@scope/package"]            # CLI arguments
url = "https://..."                        # URL-based MCP (instead of command)
env = { KEY = "value" }                    # Environment variables
headers = { Authorization = "Bearer ..." }  # HTTP headers
cwd = "."                                  # Working directory
type = "..."                               # MCP server type
```

### `[projects]` — Project Trust

```toml
[projects."/absolute/path/to/project"]
trust_level = "trusted"                    # "trusted" | "untrusted"
```

### `[plugins]` — Plugin Toggles

```toml
[plugins."<plugin-id>"]
enabled = true                             # true | false
```

### `[features]` — Feature Flags

```toml
[features]
js_repl = false                            # Enable JavaScript REPL
code_mode_host = true                      # Enable code mode host
suppress_unstable_features_warning = false # Suppress unstable feature warnings
```

### `[desktop]` — Desktop App Settings

```toml
[desktop]
ambient-suggestions-enabled = false        # Ambient conversation suggestions
mac-menu-bar-enabled = false               # Menu bar icon/integration
dock-icon-preference = "app-default"       # Dock icon preference
show-context-window-usage = true           # Show token usage in UI
conversationDetailMode = "STEPS_COMMANDS"  # "STEPS_COMMANDS" | "full"
followUpQueueMode = "queue"                # Follow-up queue behavior

[desktop.open-in-target-preferences]
global = "zed"                             # Default editor
```

### `[tui]` — Terminal UI (CLI)

```toml
[tui]
hide_agent_reasoning = false               # Hide reasoning in TUI
show_raw_agent_reasoning = false           # Show raw reasoning traces
plan_mode_reasoning_effort = "high"        # Reasoning effort in plan mode
model_reasoning_summary = false            # Summarize reasoning output
model_verbosity = 0                        # Output verbosity
theme = "dark"                             # TUI theme
model_availability_nux."model-name" = 4    # NUX seen counter
terminal_resize_reflow_max_rows = 1000     # Max rows for reflow
```

### `[notice]` — Notices & Migrations

```toml
[notice.model_migrations]
"old-model-name" = "new-model-name"        # Auto-migrate threads from old to new model
```

### `[marketplaces]` — Plugin Marketplaces

```toml
[marketplaces.<name>]
last_updated = "2026-07-25T22:57:42Z"
source_type = "local"
source = "/path/to/plugins"
```

### `[experimental]` — Experimental Features

```toml
[experimental]
realtime_ws_model = "gpt-5.5"              # Realtime WebSocket model
realtime_ws_base_url = "wss://..."         # Realtime WebSocket URL
realtime_webrtc_call_base_url = "..."      # WebRTC call base URL
realtime_ws_backend_prompt = "..."         # Custom backend prompt for realtime
realtime_ws_startup_context = "..."        # Startup context for realtime
realtime_start_instructions = "..."        # Instructions on realtime start
thread_config_endpoint = "..."             # Thread config API endpoint
thread_store_endpoint = "..."              # Thread store API endpoint
compact_prompt_file = "/path/to/file"      # Compact prompt file
use_unified_exec_tool = false              # Use unified exec tool
```

### `[audio]` — Audio Settings

```toml
[audio]
microphone = "default"                     # Microphone device
speaker = "default"                        # Speaker device
```

### `[memories]` — Memory System

```toml
[memories]
use = true                                 # Enable memories
dedicated_tools = true                     # Use dedicated memory tools
max_raw_memories_for_consolidation = 50    # Max raw memories before consolidation
max_unused_days = 90                       # Prune unused memories after N days
max_rollout_age_days = 365                 # Max rollout age
min_rollout_idle_hours = 72                # Min idle before consolidation
extract_model = "gpt-5.5"                 # Model used for extraction
consolidation_model = "gpt-5.5"            # Model used for consolidation
```

### `[ghost_snapshot]` — Ghost Snapshot

```toml
[ghost_snapshot]
ignore_large_untracked_files = true        # Skip large untracked files
ignore_large_untracked_dirs = true         # Skip large untracked dirs
```

### `[hooks]` — Hook Events

```toml
[hooks."event-name"]
command = "..."                            # Command to run on hook event
```


## Config loading behavior

- **Location:** `~/.codex/config.toml`
- **Requires restart** of ChatGPT.app to apply changes
- **Desktop schema:** `z.record(z.string(), z.unknown())` — loose key-value store, no strict validation on the desktop side
- **CLI/`codex` binary:** Has a strict `ConfigToml` Rust struct with 96+ fields — validation happens there
- Unknown keys are **silently ignored**, not errors


## Model selector notes

The desktop app's model dropdown queries `list-models-for-host` against your **authenticated OpenAI account host**. Custom `[model_providers]` entries don't create a separate host in the UI. To use a custom model:

1. Set `model_provider` and `model` in config.toml to route requests
2. The dropdown will still show OpenAI models, but new conversations use your configured model
3. Use the CLI (`codex`) for full custom-provider model discovery


## Troubleshooting

Run `codex doctor` to check config health:

```bash
codex doctor
```

Key indicators:
```
config.toml parse  ok        # Good
default model provider   openai     # Active provider
rollout DB model providers openai=25, litellm=10  # Custom providers tracked
```

If models don't appear via a custom provider, verify:
1. `model_provider` key matches a `[model_providers.<key>]` section name
2. API key env var is set and exported
3. `model` is a valid model name your provider returns from `GET /v1/models`
