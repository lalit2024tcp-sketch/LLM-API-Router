# ModelSwitch Installation and Local Setup

This guide sets up ModelSwitch on Windows with PowerShell. Run project commands from the repository root unless stated otherwise.

## Prerequisites

### Required

- Windows with PowerShell.
- Python 3.11 or newer. The project uses Python 3.11 language/runtime features.
- Git, to clone the repository.
- Internet access to clone the project, install packages, and reach any configured provider APIs.

### Recommended or conditional

- Visual Studio Code is recommended for editing, but is not required.
- Provider API credentials are needed to make real completion requests. Obtain credentials from the provider's developer console (Google AI Studio for Gemini, the Groq Console, and NVIDIA's developer/NIM console). Only the providers you intend to call need credentials. If you want a route's fallback to be usable, configure credentials for its primary and fallback providers.
- SQLite is used through Python packages and the standard application setup; no separate database server is required for the default local configuration.

## Clone the repository

Open PowerShell in the folder where you keep projects:

```powershell
git clone https://github.com/lalit2024tcp-sketch/LLM-API-Router.git
Set-Location LLM-API-Router
```

## Create and activate a virtual environment

First check the Python interpreter selected by the launcher. Verify the displayed version is Python 3.11 or newer, then create a project-local `.venv` and activate it:

```powershell
py -3 --version
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

The selected Python interpreter must be version 3.11 or newer. The virtual environment keeps this project's Python packages separate from other projects and the system Python installation. When active, PowerShell usually shows `(.venv)` in the prompt. If script activation is blocked by the current PowerShell policy, either use the temporary, current-process-only setting in [Troubleshooting](#troubleshooting), or run the environment's Python executable directly as shown below.

## Install dependencies

The project uses `requirements.txt` with pip; it does not require a separate dependency manager:

```powershell
python -m pip install -r requirements.txt
```

If the environment is not activated, use `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` from the repository root.

## Configure environment variables

Create a local `.env` file from the checked-in template:

```powershell
Copy-Item .env.example .env
notepad .env
```

Replace the provider placeholders for providers you plan to use. The corresponding variables are `GEMINI_API_KEY`, `GROQ_API_KEY`, and `NVIDIA_API_KEY`; obtain each value from that provider's developer console. Provider credentials are optional at application startup: the registry skips providers whose credentials are missing or blank. A skipped provider cannot serve requests. For each alias, its primary provider must be configured to serve the route; configure the fallback provider too if you want fallback attempts to work.

The template also includes an admin-key placeholder. Replace it with a long, unique secret if you plan to call admin endpoints; otherwise remove the placeholder or leave the admin setting unset so admin authentication fails closed. Never use the literal template placeholder as a credential.

`.env` is ignored by Git, while `.env.example` is intentionally kept as a placeholder template. Do not commit `.env`, paste secrets into source files, or include them in issue reports. Settings are read from the process environment and `.env`. The current environment-variable table is in the [README](../README.md#environment-variables); a separate environment configuration guide is forthcoming.

## Configure model routing

`config/routing.yaml` maps the public aliases used by clients to a primary provider/model and one optional fallback. The current routes are:

| Alias | Primary | Fallback |
|---|---|---|
| `fast` | Groq — `openai/gpt-oss-120b` | NVIDIA NIM — `minimaxai/minimax-m3.1-flash` |
| `balanced` | Google Gemini — `gemini-3.8-flash` | NVIDIA NIM — `qwen/qwen4-35b-a3b` |
| `reasoning` | NVIDIA NIM — `qwen/qwen4-35b-a3b` | Groq — `openai/gpt-oss-120b` |

Provider credentials and routing are separate configuration: credentials let an adapter authenticate to a provider, while `config/routing.yaml` determines which configured provider/model an alias selects. Changing a credential does not change an alias route; changing the route does not supply credentials. The routing file is already configured for these aliases and does not need editing for a standard local setup.

## Start the ModelSwitch gateway

From the repository root, start Uvicorn:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Uvicorn uses `http://127.0.0.1:8000` by default. Successful startup displays a message that it is running at that address. The application initializes its SQLite database and provider registry during startup. Confirm the health route from another PowerShell window:

```powershell
curl.exe http://127.0.0.1:8000/health
```

The expected response is `{"status":"healthy","service":"ModelSwitch"}`. Press `Ctrl+C` in the Uvicorn window to stop the gateway.

## Provision a gateway API key

With the virtual environment installed and the working directory at the repository root, run the existing CLI:

```powershell
.\.venv\Scripts\python.exe scripts/provision_gateway_key.py --name "local-demo" --models fast balanced reasoning
```

The CLI initializes the database if needed, provisions a key for the listed aliases, and prints the plaintext key once. Store it securely; the database retains its hash, not the plaintext. You can restrict a key to fewer aliases by listing only those aliases after `--models`.

## Start the Streamlit demo

Open a second PowerShell window in the repository root and run:

```powershell
.\.venv\Scripts\python.exe -m streamlit run streamlit_app/app.py
```

Streamlit's default local address is `http://localhost:8501` (unless that port is occupied or Streamlit has been configured differently). In the sidebar, set:

- **Gateway URL:** `http://127.0.0.1:8000`
- **Gateway API key:** the key printed by the provisioning CLI
- **Model:** `fast`, `balanced`, or `reasoning`

Use **Test Connection** to check the public gateway health endpoint. It does not validate the gateway key; sending a chat message checks the key and alias permission.

## Run tests

From the repository root, run the unit and integration tests with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration -q
```

The integration fixture replaces providers with deterministic fake adapters and uses an in-memory SQLite database. Unit tests also use local fixtures/mocks for provider SDK and HTTP behavior, so the suite does not require live provider API calls or provider credentials.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `py` or Python is not found | Install Python 3.11 or newer and enable the Python Launcher during installation. Close and reopen PowerShell, then check with `py -3 --version`; the selected version must be 3.11 or newer. |
| Virtual environment activation is blocked | In the current PowerShell window only, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, then activate with `.\.venv\Scripts\Activate.ps1`. Alternatively, avoid activation and call `.\.venv\Scripts\python.exe` explicitly. |
| Dependency installation fails | Confirm internet access and that the virtual environment was created with Python 3.11+. Run `python -m pip install -r requirements.txt` from the repository root while the environment is active. |
| A provider or model is unavailable | Check the matching provider key in `.env`, verify that the alias's primary provider has a non-blank credential, and restart Uvicorn after changing credentials. To allow fallback after an eligible primary failure, also configure the fallback provider. Missing credentials cause the registry to skip the adapter. |
| Gateway startup or database initialization fails | Run from the repository root so `.env`, YAML configuration, and the default relative SQLite file resolve as expected. Check that the directory is writable and that `DATABASE_URL` is valid. The default database file is `modelswitch.db`; the app creates its tables during startup. |
| Gateway returns `401` or `403` | `401` means the gateway credential is missing, invalid, inactive, or revoked. `403` means the valid key lacks permission for the requested alias. Provision a key with the needed alias and send it as `Authorization: Bearer <gateway-api-key>`. Admin routes use the separate `X-Admin-API-Key`. |
| Gateway returns `429` | The key has exhausted its per-minute completion quota or the provider returned a rate-limit error. For gateway quota limits, inspect `X-RateLimit-Remaining` and `Retry-After`; wait for the window to reset before retrying. |
| Provider times out or is unavailable | The gateway may use the configured single fallback for eligible timeout, connection, unavailable, or rate-limit errors. A timeout is returned as `504`; an upstream/provider failure can return `502` or `429`. Check provider service status, network access, credentials, and the configured overall completion deadline. |
| Streamlit cannot connect to the gateway | Start Uvicorn first and confirm `http://127.0.0.1:8000/health` responds. In the sidebar, use the gateway base URL without an endpoint path, typically `http://127.0.0.1:8000`. The health check is public; verify the gateway key separately by sending a chat request. |

For endpoint request/response contracts, see the [API reference](api-reference.md). For component and request-flow diagrams, see the [architecture guide](architecture.md).
