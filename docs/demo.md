# ModelSwitch Demo Guide

This guide shows how to explore the ModelSwitch Streamlit client and call the gateway API. The screenshot files listed below have not yet been captured; capture them from the actual running application using the checklist at the end.

## Demo overview

The Streamlit demo lets you check whether the gateway is reachable, enter a gateway API key, select a public model alias, and send a chat message. Successful responses can show the selected provider and provider model, gateway latency, and token counts when the provider returns them. The interface also displays fallback status when it is present in the gateway response and renders sanitized gateway errors without exposing provider diagnostics.

## Screenshot gallery

All screenshots are to be captured manually from the running application and saved under `docs/assets/screenshots/`. These image references are pending; no screenshot has been supplied or captured yet.

### Welcome and configuration

**Pending manual capture:** `welcome.png`

![ModelSwitch Streamlit welcome and gateway configuration screen](assets/screenshots/welcome.png)

### Fast alias chat

**Pending manual capture:** `chat-fast.png`

![Successful Streamlit chat using the Fast alias](assets/screenshots/chat-fast.png)

### Balanced alias chat

**Pending manual capture:** `chat-balanced.png`

![Successful Streamlit chat using the Balanced alias](assets/screenshots/chat-balanced.png)

### Reasoning alias chat

**Pending manual capture:** `chat-reasoning.png`

![Successful Streamlit chat using the Reasoning alias](assets/screenshots/chat-reasoning.png)

### Fallback (conditional)

**Not captured.** Save `fallback.png` only if fallback succeeds during ordinary, safe use and the actual UI visibly reports it. Do not induce a real provider failure solely to create this image.

![Streamlit chat showing a successfully used fallback](assets/screenshots/fallback.png)

### Sanitized error state (optional)

**Not captured.** If an error screenshot is useful, capture a generic sanitized gateway state and save it as `error-handling.png`. Keep any credentials hidden and do not expose raw provider diagnostics.

![Streamlit displaying a sanitized gateway error](assets/screenshots/error-handling.png)

## Example API requests

Examples use Windows PowerShell's `curl.exe`. Replace `YOUR_GATEWAY_API_KEY` and `YOUR_ADMIN_API_KEY` with the appropriate credentials. Never paste real credentials into documentation or screenshots. The gateway key and admin key are different secrets.

### Health check

`GET /health` is public and does not validate a gateway key:

```powershell
curl.exe http://127.0.0.1:8000/health
```

Expected response:

```json
{"status":"healthy","service":"ModelSwitch"}
```

### Model discovery

`GET /v1/models` uses the gateway Bearer key and returns only aliases that key is permitted to use:

```powershell
curl.exe -H "Authorization: Bearer YOUR_GATEWAY_API_KEY" http://127.0.0.1:8000/v1/models
```

### Fast completion

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/chat/completions -H "Authorization: Bearer YOUR_GATEWAY_API_KEY" -H "Content-Type: application/json" --data-raw '{"model":"fast","messages":[{"role":"user","content":"Explain what an HTTP 429 response means in one sentence."}]}'
```

### Balanced completion

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/chat/completions -H "Authorization: Bearer YOUR_GATEWAY_API_KEY" -H "Content-Type: application/json" --data-raw '{"model":"balanced","messages":[{"role":"user","content":"Summarize the difference between input validation and output validation."}]}'
```

### Reasoning completion

```powershell
curl.exe -X POST http://127.0.0.1:8000/v1/chat/completions -H "Authorization: Bearer YOUR_GATEWAY_API_KEY" -H "Content-Type: application/json" --data-raw '{"model":"reasoning","messages":[{"role":"user","content":"Give a short step-by-step approach to investigate a slow API endpoint."}]}'
```

### Admin usage summary

Admin routes use `X-Admin-API-Key`, not the gateway Bearer key:

```powershell
curl.exe -H "X-Admin-API-Key: YOUR_ADMIN_API_KEY" http://127.0.0.1:8000/admin/usage/summary
```

## Understanding completion responses

Example only: values and provider selection vary with configuration and the actual provider response. Token counts may be absent or `null`.

```json
{
  "id": "illustrative-completion-id",
  "object": "chat.completion",
  "created": 1766000000,
  "model": "fast",
  "choices": [
    {
      "index": 0,
      "message": {"role": "assistant", "content": "A 429 indicates that the request rate limit was exceeded."},
      "finish_reason": "stop"
    }
  ],
  "usage": {"prompt_tokens": 14, "completion_tokens": 12, "total_tokens": 26},
  "provider": "groq",
  "provider_model_id": "openai/gpt-oss-120b",
  "latency_ms": 410,
  "fallback_attempted": false,
  "fallback_succeeded": false,
  "primary_provider": "groq",
  "primary_model_id": "openai/gpt-oss-120b"
}
```

- `id` is the completion identifier returned by the selected provider adapter.
- `object` identifies the response as `chat.completion`.
- `created` is the response creation time as a Unix timestamp.
- `model` is the requested ModelSwitch alias.
- `choices` contains the assistant message and its finish reason.
- `usage` contains prompt, completion, and total token counts when available; otherwise it can be `null` or contain null counts.
- `provider` and `provider_model_id` identify the provider/model that produced this result.
- `latency_ms` is measured by the gateway and can vary by request.
- `fallback_attempted` and `fallback_succeeded` report the fallback outcome. `primary_provider` and `primary_model_id` identify the original route even when a fallback serves the response.

## Fallback visibility

If an eligible primary-provider failure is followed by a successful fallback, the successful completion still uses the normal response shape. `fallback_attempted` and `fallback_succeeded` are true; `primary_provider`/`primary_model_id` identify the primary, while `provider`/`provider_model_id` identify the selected fallback that returned the result. In Streamlit, the selected provider metadata is shown and a success notice says that fallback was used after the primary failed.

This describes how the implementation represents fallback; it does not claim that fallback has occurred in a captured live demonstration. Add `fallback.png` only after observing a genuine successful fallback under safe conditions.

## Manual screenshot capture checklist

1. From the project root, start the gateway in PowerShell:

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
   ```

2. In a second PowerShell window, start Streamlit:

   ```powershell
   .\.venv\Scripts\python.exe -m streamlit run streamlit_app/app.py
   ```

3. Open Streamlit, set **Gateway URL** to `http://127.0.0.1:8000`, enter a valid gateway key in the password-type field, and use **Test Connection**. The health check is public and does not validate the key.
4. Capture `welcome.png` with the configuration screen visible and no readable credentials. The key field is a password field, but verify it is masked and do not expose terminals, `.env`, or other secrets in the frame.
5. Select **Fast**, send a safe, non-sensitive prompt, and capture a successful response with `chat-fast.png`.
6. Repeat with **Balanced** and save `chat-balanced.png`; then choose **Reasoning** and save `chat-reasoning.png`.
7. Capture `fallback.png` only if a fallback succeeds during safe, ordinary operation; never trigger an upstream failure solely for the screenshot. Capture `error-handling.png` only if a sanitized error view adds value.
8. Save each genuine application screenshot at the exact path `docs/assets/screenshots/<filename>` listed below. Review each image for visible credentials or private conversation content before keeping it.

### Capture status

- [ ] `welcome.png` — outstanding; manual capture required.
- [ ] `chat-fast.png` — outstanding; manual capture required.
- [ ] `chat-balanced.png` — outstanding; manual capture required.
- [ ] `chat-reasoning.png` — outstanding; manual capture required.
- [ ] `fallback.png` — not captured; optional and conditional on an observed safe fallback.
- [ ] `error-handling.png` — not captured; optional if a useful sanitized state is available.
