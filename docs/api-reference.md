# ModelSwitch API Reference

Base URL examples use `http://127.0.0.1:8000`. Replace all placeholder secrets before sending requests. Gateway API keys and the admin API key are separate credentials.

## Authentication

Gateway endpoints use `Authorization: Bearer <gateway-api-key>`. The key must be active, not revoked, and permitted to use the requested alias. Provision one from the project root:

```powershell
.\.venv\Scripts\python.exe scripts/provision_gateway_key.py --name "local-demo" --models fast balanced reasoning
```

Pass only the alias or aliases that key should be able to use, for example `--models fast`. The CLI prints the plaintext key once; copy it to a secure password manager or secret store. The database keeps the key hash and a non-secret prefix, so the plaintext cannot be retrieved later. If lost, revoke the key and provision a replacement.

Admin endpoints use `X-Admin-API-Key: <admin-api-key>`, configured with `ADMIN_API_KEY`. The gateway key does not grant administrative access. Admin authentication fails closed if the setting is blank or unset. Do not place either secret in source control or share it in logs.

An absent, malformed, unknown, inactive, or revoked gateway key returns `401`. An authenticated key requesting an alias outside its permitted aliases returns `403`. Revocation deactivates a key and sets its UTC revocation timestamp; it is idempotent, blocks subsequent gateway authentication, and leaves historical usage records intact.

## `GET /health`

Public liveness endpoint; no authentication is required.

```powershell
curl.exe http://127.0.0.1:8000/health
```

Successful response (`200`):

```json
{"status":"healthy","service":"ModelSwitch"}
```

## `GET /v1/models`

Requires a valid gateway Bearer key. Returns an OpenAI-compatible list containing only aliases configured by the service and permitted for that key. The configured aliases are:

| Alias | Intended use |
|---|---|
| `fast` | The route intended for fast responses. |
| `balanced` | The general-purpose balanced route. |
| `reasoning` | The route intended for reasoning-oriented requests. |

The endpoint does not reveal upstream model identifiers or credentials and does not consume chat-completion rate-limit quota.

```powershell
curl.exe -H "Authorization: Bearer <gateway-api-key>" http://127.0.0.1:8000/v1/models
```

Example response for a key permitted to use all three aliases:

```json
{
  "object": "list",
  "data": [
    {"id": "fast", "object": "model", "created": 0, "owned_by": "ModelSwitch"},
    {"id": "balanced", "object": "model", "created": 0, "owned_by": "ModelSwitch"},
    {"id": "reasoning", "object": "model", "created": 0, "owned_by": "ModelSwitch"}
  ]
}
```

Keys restricted to a subset receive only that subset; a valid key with no matching configured aliases receives an empty `data` list.

## `POST /v1/chat/completions`

Requires a valid gateway Bearer key with permission for the requested alias.

### Request body

The request object rejects unknown fields. Required fields are `model` and a non-empty `messages` array. Each message has a `role` of `system`, `user`, or `assistant` and a string `content`. The supported aliases are `fast`, `balanced`, and `reasoning`.

| Field | Required | Validation / behavior |
|---|---:|---|
| `model` | Yes | Non-empty string; must name a configured alias or the handler returns `400`. |
| `messages` | Yes | Non-empty array of message objects. |
| `messages[].role` | Yes | `system`, `user`, or `assistant`; other roles fail validation. |
| `messages[].content` | Yes | String. |
| `temperature` | No | Number from 0 through 2; omitted by default. |
| `max_tokens` | No | Integer greater than 0; omitted by default. |
| `stream` | No | Defaults to `false`; `true` is unsupported and fails validation. |

Example body:

```json
{
  "model": "fast",
  "messages": [
    {"role": "system", "content": "Answer clearly and briefly."},
    {"role": "user", "content": "What does an API gateway do?"}
  ],
  "temperature": 0.2,
  "max_tokens": 120,
  "stream": false
}
```

Complete PowerShell request using `curl.exe`:

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/chat/completions -H "Authorization: Bearer <gateway-api-key>" -H "Content-Type: application/json" --data-raw '{"model":"fast","messages":[{"role":"system","content":"Answer clearly and briefly."},{"role":"user","content":"What does an API gateway do?"}],"temperature":0.2,"max_tokens":120,"stream":false}'
```

### Successful response

The response uses a chat-completion structure with one assistant choice. The following values are illustrative: the selected provider/model, completion ID, timestamps, latency, content, and token counts depend on the actual request and provider response. Token usage can be `null` when the provider does not return it, and individual usage counts can also be null.

```json
{
  "id": "illustrative-completion-id",
  "object": "chat.completion",
  "created": 1766000000,
  "model": "fast",
  "choices": [
    {
      "index": 0,
      "message": {"role": "assistant", "content": "An API gateway provides a managed entry point for API requests."},
      "finish_reason": "stop"
    }
  ],
  "usage": {"prompt_tokens": 24, "completion_tokens": 14, "total_tokens": 38},
  "provider": "illustrative-provider",
  "provider_model_id": "illustrative-upstream-model",
  "latency_ms": 420,
  "fallback_attempted": false,
  "fallback_succeeded": false,
  "primary_provider": "illustrative-provider",
  "primary_model_id": "illustrative-upstream-model"
}
```

`provider` and `provider_model_id` describe the adapter/model that returned the result. `primary_provider` and `primary_model_id` describe the configured primary. `latency_ms` is the gateway-measured elapsed time. When available, `usage` contains `prompt_tokens`, `completion_tokens`, and `total_tokens`.

Successful responses include `X-Request-ID` and `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset` headers. The request ID is also used to correlate a persisted usage record when logging succeeds. A gateway quota `429` includes those rate-limit headers and `Retry-After`.

### Fallback behavior

The routing configuration provides a primary and, where configured, one fallback for each alias. A fallback is attempted at most once, only after an eligible primary rate-limit, provider-unavailable, timeout, or connection failure. Other provider errors, including malformed provider responses and provider request/authentication errors, do not trigger fallback. Primary and fallback share one overall completion deadline configured by `COMPLETION_DEADLINE_SECONDS`.

Successful responses report `fallback_attempted` and `fallback_succeeded`; `provider` and `provider_model_id` identify the selected result while `primary_provider` and `primary_model_id` retain the primary route. Failure responses may include a `metadata` object with fallback status, primary route, and a failure category. Error messages are sanitized and do not include raw provider diagnostics.

## Admin endpoints

Every admin endpoint requires `X-Admin-API-Key: <admin-api-key>`. None accepts a gateway Bearer key as a substitute. Admin responses never include plaintext gateway keys or key hashes.

### `GET /admin/usage/summary`

Returns aggregate usage counts. Optional filters are `gateway_api_key_id` (integer ≥ 1), `requested_alias`, `provider`, `model`, `outcome`, `status_code` (100–599), `start_time`, and `end_time`. Provider and model match either the primary or selected route. Timestamps are ISO date-times; timezone-aware values are normalized to UTC, and naive values are treated as UTC. `start_time` later than `end_time` returns `422`. Every supplied filter applies to the summary.

```powershell
curl.exe -H "X-Admin-API-Key: <admin-api-key>" "http://127.0.0.1:8000/admin/usage/summary?requested_alias=fast&outcome=success"
```

Successful response fields include total, successful, failed, and rate-limited request counts; known prompt, completion, and total token sums; requests with unavailable token usage; and fallback attempt/success counts. Token sums include known values only. Example (illustrative counts):

```json
{
  "total_requests": 1,
  "successful_requests": 1,
  "failed_requests": 0,
  "rate_limited_requests": 0,
  "prompt_tokens": 24,
  "completion_tokens": 14,
  "total_tokens": 38,
  "usage_unavailable_requests": 0,
  "fallback_attempts": 0,
  "fallback_successes": 0
}
```

### `GET /admin/usage`

Returns usage records, newest first, and the total number matching all supplied filters. It accepts the same filters as the summary plus `limit` (default 50, range 1–200) and `offset` (default 0, integer ≥ 0).

```powershell
curl.exe -H "X-Admin-API-Key: <admin-api-key>" "http://127.0.0.1:8000/admin/usage?requested_alias=fast&limit=20&offset=0"
```

Successful response shape:

```json
{
  "items": [
    {
      "request_id": "illustrative-request-id",
      "gateway_api_key_id": 1,
      "requested_alias": "fast",
      "primary_provider": "groq",
      "primary_model": "configured-model-id",
      "selected_provider": "groq",
      "selected_model": "configured-model-id",
      "status_code": 200,
      "outcome": "success",
      "latency_ms": 420,
      "prompt_tokens": 24,
      "completion_tokens": 14,
      "total_tokens": 38,
      "fallback_attempted": false,
      "fallback_used": false,
      "error_category": null,
      "created_at": "2026-12-18T12:00:00+00:00"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

Values above are illustrative. Usage records contain route/outcome metadata and token counts when returned; they do not contain prompts, generated responses, gateway keys, or key hashes.

### `GET /admin/api-keys`

Returns safe gateway-key metadata, paginated with `limit` (default 50, range 1–200) and `offset` (default 0, integer ≥ 0).

```powershell
curl.exe -H "X-Admin-API-Key: <admin-api-key>" "http://127.0.0.1:8000/admin/api-keys?limit=50&offset=0"
```

Successful response contains `items`, `total`, `limit`, and `offset`. Each item contains `id`, `name`, `prefix`, `is_active`, `permitted_model_aliases`, `rate_limit_per_minute`, `created_at`, and `revoked_at`. It does not contain a plaintext key or key hash.

```json
{
  "items": [
    {
      "id": 1,
      "name": "local-demo",
      "prefix": "msw_example1",
      "is_active": true,
      "permitted_model_aliases": ["fast"],
      "rate_limit_per_minute": null,
      "created_at": "2026-12-18T12:00:00+00:00",
      "revoked_at": null
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```

### `POST /admin/api-keys/{key_id}/revoke`

Revokes the key identified by integer path parameter `key_id`. Repeating the operation is safe and returns the existing revocation timestamp. Historical usage is retained.

```powershell
curl.exe -X POST -H "X-Admin-API-Key: <admin-api-key>" http://127.0.0.1:8000/admin/api-keys/1/revoke
```

Successful response (`200`):

```json
{"id":1,"is_active":false,"revoked_at":"2026-12-18T12:00:00+00:00","revoked":true}
```

An unknown key ID returns `404` with `{"detail":"API key not found"}`. A non-integer path value fails FastAPI validation with `422`.

## Error response reference

| Status | When it applies | Response shape / headers |
|---:|---|---|
| `400` | Unknown completion model alias. | `{"error":{"message":"Unknown model alias","type":"invalid_request_error","code":"model_not_found"}}`; completion handler adds `X-Request-ID`. |
| `401` | Missing, malformed, unknown, inactive, or revoked gateway key; missing/incorrect admin key. | FastAPI `{"detail":"Invalid or missing API credentials"}` for gateway auth (with `WWW-Authenticate: Bearer`), or `{"detail":"Invalid or missing administrative credentials"}` for admin auth. Authentication failures occur before completion handling and have no completion request ID. |
| `403` | Valid gateway key is not permitted to use the requested alias. | Structured `error` object with code `model_forbidden`; completion handler adds `X-Request-ID`. |
| `404` | Admin revoke target does not exist. | `{"detail":"API key not found"}`. |
| `422` | Invalid/malformed completion body, unsupported fields/roles, `stream: true`, invalid admin query/path values, or reversed time range. | FastAPI validation response with a `detail` field (validation details are an array; reversed range uses a detail string). No completion request ID because the handler does not run. |
| `429` | Gateway fixed-window quota exhausted, or provider rate limit remains after eligible fallback handling. | Structured `error` object. Gateway quota response includes `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `Retry-After`; handler-generated responses include `X-Request-ID`. |
| `500` | Provider configuration unavailable, registry not initialized, or unexpected completion failure. | Sanitized structured `error` object; completion handler adds `X-Request-ID`. |
| `502` | Upstream/provider failure after fallback handling. | Sanitized structured `error` object with classification metadata; completion handler adds `X-Request-ID`. |
| `503` | Rate-limit capacity service/database operation fails. | Sanitized structured `error` object; completion handler adds `X-Request-ID`. |
| `504` | Provider completion deadline/timeout. | Sanitized structured `error` object with failure metadata; completion handler adds `X-Request-ID`. |

Completion-handler errors use an `error` object containing `message`, `type`, and `code`; provider failure responses may also include `metadata`. The implementation does not return raw provider exceptions. A failure while persisting usage metadata is contained and does not change the API response.
