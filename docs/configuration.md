# ModelSwitch Configuration Reference

ModelSwitch uses two main configuration mechanisms:

1. Environment variables, usually stored in a local `.env` file, configure application settings and provider credentials.
2. `config/routing.yaml` maps public model aliases to provider/model targets.

Environment configuration controls runtime behavior and credentials. Routing configuration chooses which provider/model a caller reaches through an alias. A credential does not add or change an alias route, and changing a route does not provide the credentials needed to call it.

## Environment variable reference

Application settings are defined in `app/core/config.py`, loaded from process environment and `.env` by Pydantic Settings, and cached by `get_settings()`. Environment names are case-insensitive for those settings; unrecognized settings are ignored. The provider credential names are resolved separately through `config/providers.yaml` and `os.getenv` after `python-dotenv` loads `.env`.

| Variable | Purpose | Default | Required? | Validation and behavior |
|---|---|---:|---|---|
| `APP_NAME` | FastAPI application title/name. | `ModelSwitch` | No | String; no additional field validation. An unset value uses the default. |
| `APP_VERSION` | FastAPI application version. | `0.1.0` | No | String; no additional field validation. |
| `APP_ENV` | Application environment label. | `development` | No | String; no environment-specific behavior or additional validation is implemented. |
| `DATABASE_URL` | Async SQLAlchemy database URL. | `sqlite+aiosqlite:///./modelswitch.db` | No; defaults to local SQLite. | Declared as a string without a custom URL validator. A URL unsupported by SQLAlchemy/its installed driver can fail during engine creation or database use. Relative SQLite paths resolve from the process working directory. |
| `ADMIN_API_KEY` | Secret for admin endpoint authentication. | Unset (`None`) | No; required only to use admin endpoints. | Optional string. If unset, empty, or whitespace-only, admin authentication fails closed with `401`. A nonblank value must match the `X-Admin-API-Key` request header. |
| `DEFAULT_REQUESTS_PER_MINUTE` | Default fixed-window completion quota for keys without a per-key override. | `60` | No | Integer greater than zero. Zero, negative, blank, or non-integer values fail Pydantic settings validation. |
| `REQUEST_TIMEOUT_SECONDS` | Provider request timeout for Groq and NVIDIA; the shared NVIDIA HTTPX client also uses it. | `30.0` | No | Number greater than zero. Malformed, zero, or negative values fail settings validation. |
| `GEMINI_TIMEOUT_SECONDS` | Timeout passed to Gemini adapters. | `120.0` | No | Number greater than zero. Malformed, zero, or negative values fail settings validation. |
| `COMPLETION_DEADLINE_SECONDS` | One overall deadline shared by the primary and fallback completion attempts. | `150.0` | No | Number greater than zero. Malformed, zero, or negative values fail settings validation. |
| `GEMINI_API_KEY` | Credential name used for the Gemini provider. | Unset | Conditionally: required for Gemini requests. | Provider credential, not a Pydantic setting. Missing, empty, or whitespace-only values cause the Gemini adapter(s) to be skipped at registry initialization. |
| `GROQ_API_KEY` | Credential name used for Groq. | Unset | Conditionally: required for Groq requests. | Missing, empty, or whitespace-only values cause the Groq adapter(s) to be skipped at registry initialization. |
| `NVIDIA_API_KEY` | Credential name used for NVIDIA NIM. | Unset | Conditionally: required for NVIDIA requests. | Missing, empty, or whitespace-only values cause the NVIDIA adapter(s) to be skipped at registry initialization. |

The eight application settings have defaults; none is required merely to start with default settings. Invalid typed settings fail when settings are constructed (which happens during application import/startup). Provider credentials are optional for startup, but a route needs a usable primary adapter to serve a request. Configure the fallback provider too if you expect fallback to work. Provider credentials are only checked for presence/non-whitespace at initialization; a rejected or expired credential is reported by the provider at request time.

## Provider credentials and integrations

Provider definitions live in `config/providers.yaml`. Credential values should be supplied through the named environment variables, never committed to YAML or source files.

| Provider | Integration | Environment variable | Base URL | Models used by current routes |
|---|---|---|---|---|
| Google Gemini | Native Google GenAI SDK | `GEMINI_API_KEY` | SDK-managed | `gemini-3.8-flash` |
| Groq | Native Groq SDK | `GROQ_API_KEY` | SDK-managed | `openai/gpt-oss-120b` |
| NVIDIA NIM | OpenAI-compatible adapter over HTTPX | `NVIDIA_API_KEY` | `https://integrate.api.nvidia.com/v1` | `qwen/qwen4-35b-a3b`, `minimaxai/minimax-m3.1-flash` |

The registry reads provider configuration and all route targets during application startup. It constructs adapters only for targets whose environment credential is nonblank. Missing credentials do not prevent startup, but requests that require a skipped adapter can fail with a provider-configuration error. A configured fallback may be tried only when the primary fails with an eligible rate-limit, provider-unavailable, timeout, or connection error; it is limited to one attempt and shares the completion deadline. A missing primary adapter itself is not an eligible failure that triggers fallback.

## YAML routing configuration

`config/routing.yaml` defines a `models` mapping. Each alias has a required `primary` target and may have one `fallback` target. Each target names a configured provider and a non-empty provider model identifier.

Current routes:

| Alias | Primary | Fallback |
|---|---|---|
| `fast` | Groq — `openai/gpt-oss-120b` | NVIDIA NIM — `minimaxai/minimax-m3.1-flash` |
| `balanced` | Google Gemini — `gemini-3.8-flash` | NVIDIA NIM — `qwen/qwen4-35b-a3b` |
| `reasoning` | NVIDIA NIM — `qwen/qwen4-35b-a3b` | Groq — `openai/gpt-oss-120b` |

Sanitized example based on the current file:

```yaml
models:
  fast:
    primary:
      provider: groq
      model: "openai/gpt-oss-120b"
    fallback:
      provider: nvidia
      model: "minimaxai/minimax-m3.1-flash"
  balanced:
    primary:
      provider: gemini
      model: "gemini-3.8-flash"
    fallback:
      provider: nvidia
      model: "qwen/qwen4-35b-a3b"
  reasoning:
    primary:
      provider: nvidia
      model: "qwen/qwen4-35b-a3b"
    fallback:
      provider: groq
      model: "openai/gpt-oss-120b"
```

The loader uses Pydantic models to validate non-empty YAML mappings, required/non-empty provider and model fields, allowed provider kinds, provider credential variable names, and HTTP/HTTPS base URLs for OpenAI-compatible providers. A fallback must use a different provider from its primary. Combined application configuration also rejects route targets that reference undefined providers. Unknown fields in provider and routing entries are rejected. Missing files, invalid YAML, and schema/reference errors raise configuration errors; because the registry loads the combined configuration during startup, invalid configuration prevents the application from starting. Model identifiers are not verified against a live provider catalog; unsupported identifiers can fail at request time.

Gateway keys store a list of permitted aliases. The provisioning service accepts only aliases present in routing configuration at provisioning time. `GET /v1/models` filters configured aliases by that key's permissions, and chat requests are denied if the key is not permitted to use the requested alias. Routing changes do not automatically update existing keys' permission lists.

The routing file is read when routes/model discovery are resolved, but the provider registry and adapter set are built at startup. There is no mechanism that rebuilds the registry on a file edit. Restart the application after changing provider or routing configuration so aliases and available adapters are consistent.

## Timeouts and rate limits

- `REQUEST_TIMEOUT_SECONDS` (default `30.0`) is used by Groq and NVIDIA provider requests.
- `GEMINI_TIMEOUT_SECONDS` (default `120.0`) is the timeout passed to the Gemini SDK adapters.
- `COMPLETION_DEADLINE_SECONDS` (default `150.0`) limits the whole completion operation, including primary and the single eligible fallback attempt. It is not an additional per-attempt timeout.
- `DEFAULT_REQUESTS_PER_MINUTE` (default `60`) applies when a gateway key has no stored `rate_limit_per_minute` override. A key-specific value takes precedence.

Rate-limit counters use an atomic SQLite upsert for a fixed one-minute window. This design is for a single application instance; separate instances do not share a distributed quota coordinator.

## Database configuration and initialization

The default `DATABASE_URL` is `sqlite+aiosqlite:///./modelswitch.db`, an async SQLAlchemy connection through aiosqlite. The relative database file is created/reused relative to the process working directory. Run the gateway and provisioning script from the project root to use the expected `.env`, configuration, and database paths. `.gitignore` excludes `modelswitch.db`.

At startup, `init_db()` checks database connectivity, creates tables from SQLAlchemy metadata, and performs a narrow compatibility check that adds `rate_limit_per_minute` to `gateway_api_keys` if that column is absent. This is not a general migration system. Existing database data is reused; schema changes beyond the implemented check may require separate maintenance. The application closes provider resources and disposes the database engine during shutdown.

## Example local configuration

Copy the placeholder template and edit the local file:

```powershell
Copy-Item .env.example .env
notepad .env
```

Sanitized example based on `.env.example` (replace placeholders; never use them as credentials):

```dotenv
APP_NAME=ModelSwitch
APP_VERSION=0.1.0
APP_ENV=development
DATABASE_URL=sqlite+aiosqlite:///./modelswitch.db
ADMIN_API_KEY=replace-with-a-long-random-secret
REQUEST_TIMEOUT_SECONDS=30.0
GEMINI_TIMEOUT_SECONDS=120.0
COMPLETION_DEADLINE_SECONDS=150.0
DEFAULT_REQUESTS_PER_MINUTE=60
GEMINI_API_KEY=replace-with-your-gemini-api-key
GROQ_API_KEY=replace-with-your-groq-api-key
NVIDIA_API_KEY=replace-with-your-nvidia-api-key
```

Keep `.env` local: `.gitignore` ignores `.env` and `.env.*` while explicitly allowing `.env.example`. Use a unique admin secret if admin endpoints are needed; otherwise leave `ADMIN_API_KEY` unset or blank. Provider values may be left blank for providers not being used.

## Security and operational guidance

- Never commit `.env`, provider credentials, or the admin key. Keep real secrets in a secret manager or local environment file and rotate any secret that is exposed.
- Gateway API keys authenticate model discovery and chat requests through `Authorization: Bearer`; the admin key authenticates admin routes through `X-Admin-API-Key`. They are separate credentials and are not interchangeable.
- Admin authentication fails closed when `ADMIN_API_KEY` is unset, empty, or whitespace-only.
- Settings are cached after loading, and the provider registry is constructed at startup. Restart the application after changing environment variables so settings and adapters are reloaded.
- Routing YAML is loaded during request/model resolution, but the adapter registry is fixed at startup. Restart after routing edits; do not rely on hot reload to update providers or adapters.
- Do not place provider secrets in `config/providers.yaml` or `config/routing.yaml`; these files define names, connection metadata, and routes, not secret values.
