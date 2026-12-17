# ModelSwitch Architecture

This document describes the request path, provider fallback, application lifecycle, and persistence boundaries implemented by ModelSwitch. The routing aliases and concrete provider/model targets come from `config/routing.yaml`; provider connection details come from `config/providers.yaml` and environment credentials.

## System architecture

```mermaid
flowchart LR
    Client[API client] --> API[FastAPI gateway]
    Demo[Streamlit demo] -->|HTTP requests| API
    API --> Auth[Gateway key authentication]
    Auth -->|hash and lookup| Keys[(SQLite: gateway_api_keys)]
    Auth -->|authorized| Models[GET /v1/models]
    Auth -->|authorized| Chat[POST /v1/chat/completions]
    Client -->|public; no gateway key| Health[GET /health]
    Demo -->|public health check| Health
    API --> Health
    Chat --> Alias[Alias resolution and permission check]
    Alias --> Quota[Per-key fixed-window rate limit]
    Quota --> Routing[Routing service]
    Routing --> Config[config/routing.yaml]
    Routing --> Registry[Application provider registry]
    Registry --> Gemini[Gemini adapter]
    Registry --> Groq[Groq adapter]
    Registry --> NVIDIA[NVIDIA OpenAI-compatible adapter]
    Gemini --> Providers[External LLM providers]
    Groq --> Providers
    NVIDIA --> Providers
    Chat --> Usage[Sanitized usage logging]
    Quota --> Counters[(SQLite: api_key_rate_limits)]
    Usage --> Logs[(SQLite: request_usage_logs)]
    Admin[Admin endpoints] -->|X-Admin-API-Key| AdminAuth[Separate admin authentication]
    AdminAuth --> AdminData[(SQLite key and usage data)]
```

The Streamlit application is an HTTP client, not part of the API server process. Gateway API-key authentication protects both `GET /v1/models` and `POST /v1/chat/completions`. `GET /health` is public and does not require a gateway key. Admin endpoints use the separate `X-Admin-API-Key` mechanism.

## Chat completion request flow

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant F as FastAPI
    participant A as Gateway auth
    participant DB as SQLite
    participant H as Completion handler
    participant R as Routing service
    participant L as Rate limiter
    participant S as Completion service
    participant P as Provider adapter

    C->>F: POST /v1/chat/completions
    Note over F,A: FastAPI validates the request and resolves dependencies before the handler runs.
    F->>A: Resolve Bearer gateway key
    A->>DB: Hash key and find active, unrevoked record
    DB-->>A: Gateway key and alias permissions
    A-->>F: Authenticated key
    F->>H: Invoke handler
    H->>R: Resolve requested alias
    R-->>H: Primary and optional fallback targets
    H->>H: Check key permission for alias
    H->>L: Consume one request quota
    L->>DB: Atomic fixed-window counter upsert
    DB-->>L: Limit, remaining count, reset time
    L-->>H: Quota decision
    H->>S: Execute completion with provider registry
    S->>P: Invoke primary provider
    P-->>S: Normalized completion result
    S-->>H: Completion and routing metadata
    H->>DB: Persist safe usage metadata (best effort)
    H-->>C: Completion response and request/rate-limit headers
```

Malformed request bodies are rejected during FastAPI/Pydantic validation. Authentication resolves a stored key hash and rejects missing, malformed, inactive, or revoked credentials. Invalid authentication requests do not enter the completion handler and are excluded from request/usage logging. Once an authenticated request enters the handler, it resolves the alias and checks alias permission before consuming quota. Authenticated requests that fail at these stages are logged: unknown aliases, alias authorization denials, rate-limit responses, and relevant rate-limit service or provider-registry failures all pass through the handler's logging path. Provider successes and handled provider errors are also logged with their status, outcome, route/attempt metadata when available, and error category. Usage-log persistence is best effort; failures do not replace the API response. Neither prompts, model responses, API keys, nor API-key hashes are stored in the request/usage log records.

## Provider fallback flow

```mermaid
flowchart TD
    Start[Start completion under one overall deadline] --> Primary[Invoke configured primary]
    Primary -->|Success| Return[Return normalized result]
    Primary -->|Eligible failure| HasFallback{Fallback configured?}
    Primary -->|Other failure| MapError[Map failure to sanitized gateway error]
    HasFallback -->|No| MapError
    HasFallback -->|Yes| Fallback[Invoke the single configured fallback]
    Fallback -->|Success| ReturnFallback[Return fallback result and routing metadata]
    Fallback -->|Failure or shared deadline expires| MapError
```

Only rate-limit, provider-unavailable, timeout, and connection errors are eligible to trigger fallback. The primary and fallback share `COMPLETION_DEADLINE_SECONDS`; at most one fallback attempt is made. Other provider failures are mapped to gateway errors without trying the fallback. Responses identify the selected provider/model and whether fallback was attempted or succeeded. Provider-facing error details are not returned to clients.

## Application lifecycle

```mermaid
flowchart TD
    Start[Application startup] --> Settings[Load and validate settings]
    Settings --> DBOpen[Initialize async database]
    DBOpen --> Registry[Create provider registry]
    Registry --> Config[Load provider and route configuration]
    Config --> Credentials{Credential configured?}
    Credentials -->|Yes| Adapter[Construct configured adapter]
    Credentials -->|No| Skip[Skip unavailable provider/model adapter]
    Adapter --> Ready[Store registry on app state]
    Skip --> Ready
    Ready --> Serve[Serve requests]
    Serve --> Stop[Application shutdown]
    Stop --> CloseAdapters[Close provider adapters and shared NVIDIA HTTPX client]
    CloseAdapters --> CloseDB[Close database resources]
```

The registry is owned by the FastAPI lifespan and attached to application state after initialization. Missing or blank provider credentials are skipped at startup, so a request needing such an adapter fails as unavailable. Shutdown attempts to close adapters and the shared NVIDIA client, then closes the database; cleanup errors are collected and reported together.

## Admin and data flow

```mermaid
flowchart LR
    AdminClient[Administrator] -->|X-Admin-API-Key| Gate[Admin authentication]
    Gate -->|authorized| Routes[Usage summary/list and key list/revoke]
    Routes --> KeyTable[(gateway_api_keys)]
    Routes --> UsageTable[(request_usage_logs)]
    Gateway[Authenticated gateway request] -->|quota update| LimitTable[(api_key_rate_limits)]
    Gateway -->|safe outcome metadata| UsageTable
```

`gateway_api_keys` stores a SHA-256 key hash, a display prefix, active/revoked state, permitted aliases, and an optional per-key limit. `api_key_rate_limits` holds each key's current one-minute window and request count. `request_usage_logs` holds request ID, gateway key record ID, requested alias, selected route, outcome/status, latency, token counts when supplied, fallback flags, and an error category. It can include authenticated requests that terminate before provider execution, such as unknown-alias, unauthorized-alias, and gateway rate-limit responses. Invalid authentication requests are not logged by the completion handler. The records contain no prompts, model responses, API keys, or API-key hashes. Usage persistence is best effort: a logging database failure is contained and does not replace the API response.

## Component responsibilities

| Component | Responsibility |
|---|---|
| `app/main.py` | Builds the FastAPI app, registers routes, and owns database/provider startup and cleanup. |
| `app/api/auth.py` | Validates gateway Bearer keys and the separate admin header. |
| `app/api/completions.py` | Coordinates alias permission, quota, provider execution, response mapping, headers, and usage metadata. |
| `app/api/models.py` | Lists configured public aliases permitted for the authenticated key. |
| `app/api/admin.py` | Provides admin-protected usage reporting and gateway-key management. |
| `app/services/completions.py` | Resolves route configuration and performs primary plus eligible single-fallback execution. |
| `app/providers/factory.py` | Constructs the application-lifetime provider registry and closes its adapters. |
| `app/providers/` | Adapts Gemini, Groq, and NVIDIA provider calls to the shared completion interface. |
| `app/services/rate_limits.py` | Atomically consumes a per-key quota in a SQLite fixed window. |
| `app/services/usage_logs.py` | Persists allowlisted usage metadata on a best-effort basis. |
| `app/db/` | Configures async database access and defines key, quota, and usage tables. |
| `app/schemas/` | Validates completion and model-list input/output structures. |
| `app/core/` and `config/` | Load environment-backed settings and YAML provider/routing configuration. |
| `streamlit_app/` | Provides a separate interactive HTTP client for the gateway. |

## Current constraints

- Chat completions are non-streaming; request schema rejects streaming requests.
- A route has one primary and at most one fallback attempt.
- The primary and fallback share one overall completion deadline.
- Rate limits use a SQLite-backed fixed one-minute window and are intended for this single-instance application design.
- Gateway aliases and provider/model choices are configuration-driven; the model-list endpoint exposes aliases, not provider credentials or raw provider configuration.
- Provider credentials are read from the environment and may be omitted at startup, leaving those adapters unavailable.
- Usage records contain routing and outcome metadata, not prompt or generated text.
