# ModelSwitch — Multi-Provider LLM API Gateway

ModelSwitch provides an OpenAI-compatible chat-completion interface over multiple LLM providers. It routes public model aliases through YAML configuration and adds gateway API-key authentication, alias permissions, bounded fallback, per-key rate limits, usage metadata, admin endpoints, and a Streamlit demo.

## The problem ModelSwitch addresses

Applications that integrate directly with an LLM provider become coupled to that provider's SDK, request format, and model identifiers. Switching providers or coordinating authentication, rate limits, fallback, and usage visibility then requires changes across the application.

ModelSwitch puts those concerns behind a gateway. A client sends a model alias and chat messages to one API; the gateway authorizes that alias, selects the configured provider and model, normalizes the response, and records safe request metadata.

## Features

- OpenAI-compatible, non-streaming <code>POST /v1/chat/completions</code>.
- Authenticated <code>GET /v1/models</code> discovery, filtered to aliases permitted for the caller's key.
- Three aliases: <code>fast</code>, <code>balanced</code>, and <code>reasoning</code>.
- YAML-configured primary routes and one eligible fallback attempt.
- Gemini, Groq, and NVIDIA NIM integrations across four model configurations.
- Gateway API keys with alias-level authorization; only key hashes are stored.
- Separate admin authentication for usage reporting and key management.
- Per-key requests-per-minute limits backed by SQLite fixed-window counters.
- Request and usage metadata logging without storing original prompts or model responses.
- Sanitized provider errors and completion responses with routing metadata.
- Streamlit chat demo with connection checking and response metadata display.

## Architecture

~~~text
Client / Streamlit demo
          |
          v
 FastAPI gateway ── authentication and alias authorization
          |
          v
 YAML alias routing ── primary provider ── eligible fallback (at most one)
          |                                  |
          +──────── Gemini / Groq / NVIDIA NIM
          |
          +── SQLite: API keys, fixed-window quotas, sanitized usage metadata
          +── Admin usage and API-key endpoints
~~~

The FastAPI application owns provider adapters for its lifespan. The routing service resolves aliases from <code>config/routing.yaml</code>; it does not maintain a second model list. The Streamlit app is a separate HTTP client of the gateway.

See [docs/architecture.md](docs/architecture.md) for architecture diagrams and detailed request flows.
See [docs/api-reference.md](docs/api-reference.md) for endpoint contracts, request examples, authentication, and error responses.
See [docs/installation.md](docs/installation.md) for Windows installation, local setup, and troubleshooting.
See [docs/configuration.md](docs/configuration.md) for environment variables, provider credentials, routing, timeouts, and database settings.
See [docs/demo.md](docs/demo.md) for the demo screenshot gallery and copy/paste API requests.

## Demo

The [demo guide](docs/demo.md) explains the Streamlit workflow, includes practical API examples, and lists the screenshots to capture manually. The screenshot gallery is awaiting genuine captures from the running application.

## Providers and models

| Provider | Integration | Model |
|---|---|---|
| Google Gemini | Native Google GenAI SDK | <code>gemini-3.8-flash</code> |
| Groq | Native Groq SDK | <code>openai/gpt-oss-120b</code> |
| NVIDIA NIM | OpenAI-compatible HTTPX adapter | <code>qwen/qwen4-35b-a3b</code> |
| NVIDIA NIM | OpenAI-compatible HTTPX adapter | <code>minimaxai/minimax-m3.1-flash</code> |

NVIDIA NIM is one provider with two configured models. Model identifiers and the NVIDIA base URL are defined in <code>config/providers.yaml</code> and <code>config/routing.yaml</code>.

## Model routing

The public aliases map to provider/model identifiers in <code>config/routing.yaml</code>:

| Alias | Primary | Fallback |
|---|---|---|
| <code>fast</code> | Groq — <code>openai/gpt-oss-120b</code> | NVIDIA — <code>minimaxai/minimax-m3.1-flash</code> |
| <code>balanced</code> | Gemini — <code>gemini-3.8-flash</code> | NVIDIA — <code>qwen/qwen4-35b-a3b</code> |
| <code>reasoning</code> | NVIDIA — <code>qwen/qwen4-35b-a3b</code> | Groq — <code>openai/gpt-oss-120b</code> |

Fallback is attempted at most once for rate-limit, provider-unavailable, timeout, and connection errors. Request/authentication errors and malformed provider responses are not fallback-eligible. The primary and fallback share one overall completion deadline, configured by <code>COMPLETION_DEADLINE_SECONDS</code>.

## Technology

- Python 3.11 or newer (the application uses <code>asyncio.timeout</code> and <code>ExceptionGroup</code>).
- FastAPI and Uvicorn for the API.
- Pydantic and Pydantic Settings for request schemas and environment configuration.
- SQLAlchemy async, SQLite, and aiosqlite for persistence.
- HTTPX for the NVIDIA OpenAI-compatible adapter.
- Google GenAI SDK and Groq SDK for native provider integrations.
- PyYAML for provider and routing configuration.
- Streamlit for the demo interface.
- pytest and pytest-asyncio for unit and integration tests.

Dependency ranges are listed in <code>requirements.txt</code>; it does not declare a separate <code>requires-python</code> field.

## Project structure

~~~text
app/
  api/          FastAPI completion, model-discovery, admin, and auth routes
  core/         Settings and YAML configuration loading
  db/           Async database setup and SQLAlchemy models
  providers/    Provider protocol, adapters, and registry
  schemas/      Completion and model-list schemas
  services/     Routing, API keys, rate limits, and usage logs
config/
  providers.yaml
  routing.yaml
docs/
  architecture.md
  api-reference.md
  installation.md
  configuration.md
  demo.md
  assets/screenshots/  manual captures pending
scripts/
  provision_gateway_key.py
  _provider_smoke.py and smoke_*.py
streamlit_app/
  app.py
  gateway_client.py
tests/
  unit/
  integration/
~~~

## Prerequisites

- Windows with PowerShell, Git, and Python 3.11 or newer.
- Provider API credentials for each provider you plan to use.
- A separate secret for admin access if you need admin endpoints.

Provider credentials are optional at startup. The registry skips providers without non-blank credentials; requests that need an unavailable provider cannot complete. If a route may use a provider as its fallback, configure that provider too.

## Local setup

Clone the repository:

~~~powershell
git clone https://github.com/lalit2024tcp-sketch/LLM-API-Router.git
Set-Location LLM-API-Router
~~~

Create and activate a virtual environment, then install the project dependencies:

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
~~~

Create the local environment file and edit its placeholders:

~~~powershell
Copy-Item .env.example .env
notepad .env
~~~

Set the provider keys you intend to use. Replace the admin-key placeholder with a long, unique secret if you need admin access. <code>.env</code> is ignored by Git; do not commit it.

Start the gateway from the project root:

~~~powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
~~~

In a second PowerShell window, from the same project root, start the demo:

~~~powershell
.\.venv\Scripts\python.exe -m streamlit run streamlit_app/app.py
~~~

The demo defaults to <code>http://127.0.0.1:8000</code>. Configure the gateway URL and gateway key in its sidebar, choose an alias, and use **Test Connection** to check the public health route. That check does not validate the key.

## Environment variables

Settings are loaded from the process environment and <code>.env</code>. Names are case-insensitive. Defaults below match <code>app/core/config.py</code> and <code>.env.example</code>.

| Variable | Purpose | Required? | Default |
|---|---|---:|---|
| <code>APP_NAME</code> | FastAPI application name | No | <code>ModelSwitch</code> |
| <code>APP_VERSION</code> | Application version | No | <code>0.1.0</code> |
| <code>APP_ENV</code> | Environment label | No | <code>development</code> |
| <code>DATABASE_URL</code> | Async SQLAlchemy database URL | No | <code>sqlite+aiosqlite:///./modelswitch.db</code> |
| <code>ADMIN_API_KEY</code> | Admin endpoint authentication secret | No; admin routes fail closed if unset or blank | Unset |
| <code>DEFAULT_REQUESTS_PER_MINUTE</code> | Default per-key fixed-window quota | No | <code>60</code> |
| <code>REQUEST_TIMEOUT_SECONDS</code> | Groq/NVIDIA provider request timeout | No | <code>30.0</code> |
| <code>GEMINI_TIMEOUT_SECONDS</code> | Gemini request timeout | No | <code>120.0</code> |
| <code>COMPLETION_DEADLINE_SECONDS</code> | Shared primary-plus-fallback deadline | No | <code>150.0</code> |
| <code>GEMINI_API_KEY</code> | Gemini provider credential | Optional; needed for Gemini routes | Unset |
| <code>GROQ_API_KEY</code> | Groq provider credential | Optional; needed for Groq routes | Unset |
| <code>NVIDIA_API_KEY</code> | NVIDIA NIM credential | Optional; needed for NVIDIA routes | Unset |

Timeout and RPM values must be positive. Per-key RPM settings override the default. The sample <code>.env.example</code> values are placeholders, not working credentials.

## Gateway API

The gateway listens on port 8000 with the local command above.

| Method and path | Authentication | Purpose |
|---|---|---|
| <code>GET /health</code> | Public | Liveness response: <code>{"status":"healthy","service":"ModelSwitch"}</code> |
| <code>GET /v1/models</code> | <code>Authorization: Bearer &lt;gateway-key&gt;</code> | Lists configured aliases permitted for that key; does not consume completion quota. |
| <code>POST /v1/chat/completions</code> | <code>Authorization: Bearer &lt;gateway-key&gt;</code> | Routes a non-streaming chat completion. |
| <code>GET /admin/usage/summary</code> | <code>X-Admin-API-Key</code> | Aggregated usage counts and token/fallback totals. |
| <code>GET /admin/usage</code> | <code>X-Admin-API-Key</code> | Filtered, paginated usage records. |
| <code>GET /admin/api-keys</code> | <code>X-Admin-API-Key</code> | Paginated key metadata; never returns plaintext keys or hashes. |
| <code>POST /admin/api-keys/{key_id}/revoke</code> | <code>X-Admin-API-Key</code> | Deactivates a key; revocation is idempotent and preserves historical usage. |

Admin authentication is separate from gateway-key authentication and fails closed when <code>ADMIN_API_KEY</code> is not configured.

### Discover permitted aliases

~~~powershell
curl.exe -H "Authorization: Bearer <gateway-api-key>" http://127.0.0.1:8000/v1/models
~~~

Example response:

~~~json
{
  "object": "list",
  "data": [
    {"id": "fast", "object": "model", "created": 0, "owned_by": "ModelSwitch"},
    {"id": "balanced", "object": "model", "created": 0, "owned_by": "ModelSwitch"},
    {"id": "reasoning", "object": "model", "created": 0, "owned_by": "ModelSwitch"}
  ]
}
~~~

The <code>created</code> value is stable because gateway aliases do not have individual creation timestamps. A key receives only the aliases in its permission list.

### Create a chat completion

The supported request fields are <code>model</code>, a non-empty <code>messages</code> list with <code>system</code>, <code>user</code>, or <code>assistant</code> roles, optional <code>temperature</code> from 0 to 2, optional positive <code>max_tokens</code>, and <code>stream: false</code>. Streaming is not supported.

~~~powershell
curl.exe -X POST http://127.0.0.1:8000/v1/chat/completions -H "Authorization: Bearer <gateway-api-key>" -H "Content-Type: application/json" --data-raw '{"model":"fast","messages":[{"role":"user","content":"Hello"}]}'
~~~

Illustrative response (provider IDs, timestamps, and usage vary by request):

~~~json
{
  "id": "completion-example",
  "object": "chat.completion",
  "created": 1766000000,
  "model": "fast",
  "choices": [
    {
      "index": 0,
      "message": {"role": "assistant", "content": "Hello!"},
      "finish_reason": "stop"
    }
  ],
  "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
  "provider": "groq",
  "provider_model_id": "openai/gpt-oss-120b",
  "latency_ms": 420,
  "fallback_attempted": false,
  "fallback_succeeded": false,
  "primary_provider": "groq",
  "primary_model_id": "openai/gpt-oss-120b"
}
~~~

Successful completion responses include an <code>X-Request-ID</code> and rate-limit headers: <code>X-RateLimit-Limit</code>, <code>X-RateLimit-Remaining</code>, and <code>X-RateLimit-Reset</code>. When a completion is rejected for exceeding quota, the 429 response also includes <code>Retry-After</code>. Other error responses follow their existing endpoint-specific contract.

## Provisioning gateway API keys

Create a key from the project root with the existing provisioning script:

~~~powershell
.\.venv\Scripts\python.exe scripts/provision_gateway_key.py --name "local-demo" --models fast balanced reasoning
~~~

Restrict a key to one alias by supplying only that alias, for example <code>--models fast</code>. The script creates the SQLite schema if needed and prints the plaintext key once. Save it securely; the database stores only a SHA-256 hash and a non-secret prefix. The provisioned key does not grant admin access. Use the protected revocation endpoint to revoke it; historical usage remains available.

## Authentication and rate limiting

Chat and model discovery use Bearer gateway keys. Keys are randomly generated, stored as hashes, and associated with permitted aliases. Unknown, inactive, and revoked keys receive a generic 401. An authenticated key requesting an alias outside its permission list receives 403 before any provider call.

The default quota is 60 valid, authorized completion requests per key per fixed minute window. A key-specific <code>rate_limit_per_minute</code> overrides that default. Each completion consumes one quota unit, including an upstream failure or a request that succeeds through fallback. Authentication, authorization, and invalid-alias failures do not consume a unit. SQLite uses an atomic upsert for each counter; this design is for a single gateway instance and is not distributed rate limiting.

## Usage tracking and admin operations

For authenticated completion requests, usage records associate the request with its gateway key ID and capture the request ID, requested alias, primary and selected provider/model, HTTP status, outcome, latency, available token counts, fallback flags, and a classified error category when applicable. Original prompts, model responses, plaintext gateway keys, and provider credentials are not stored in these records.

The usage summary and list endpoints support filters for key ID, alias, provider, model, outcome, status, and time range. Usage and API-key lists are paginated (maximum page size 200). Admin endpoints require the separate <code>X-Admin-API-Key</code> header. API-key listing returns safe metadata only; it does not return key hashes or plaintext secrets.

## Fallback and errors

Provider adapters normalize provider-specific responses into a common completion result and classify SDK/HTTP failures. Rate limits, provider unavailability, timeouts, and connection failures are eligible for the route's single configured fallback attempt. Other provider errors do not trigger fallback. The primary and fallback share one overall completion deadline; fallback does not start a new deadline.

Client responses use sanitized error messages and stable error categories rather than raw provider exception bodies. Provider API credentials and request content are not included in usage logs.

## Streamlit demo

Run the Streamlit command from the local setup section. The demo lets you set the gateway URL and gateway API key, test public gateway health, choose <code>fast</code>, <code>balanced</code>, or <code>reasoning</code>, and send chat messages. Successful responses can display the selected provider/model, gateway latency, available token counts, and fallback information. Conversation state is held in the Streamlit session and can be cleared from the interface.

## Tests

Run the unit and integration suite with the project virtual environment:

~~~powershell
.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q
~~~

Coverage includes request and response schemas, provider adapters, routing and fallback, API-key authentication and authorization, rate limits, database and lifecycle handling, usage/admin endpoints, and the Streamlit gateway client. Tests use mocks and local test databases; live provider credentials are not required.

## Current limitations

- Chat completions are non-streaming.
- Rate-limit counters use SQLite and are intended for a single gateway instance, not a distributed deployment.
- Routing selects one primary and at most one fallback; there is no load balancing or circuit breaker.
- Usage tracking records token counts when providers return them; it does not calculate billing or cost.
- The project does not implement enterprise multi-tenancy or user accounts.

## Future work

Possible follow-on work includes streaming responses, distributed rate limiting, circuit breakers, additional provider integrations, richer observability, and production deployment guidance. These are not current capabilities.
