# ModelSwitch

ModelSwitch provides a unified interface for multiple LLM providers through an existing FastAPI gateway. The Streamlit application is a separate user interface and does not initialize or modify the gateway.

## Streamlit application

The Streamlit app provides a chat interface through the ModelSwitch gateway. Configure the gateway URL and API key in the sidebar, select the Fast, Balanced, or Reasoning model alias, then enter a message in the chat box. The gateway applies the API key's model permissions. Conversation history lasts for the current Streamlit session and can be cleared with **Clear conversation**. The public `/health` check does not send or validate the API key. The key and conversation are not saved to disk.

Run these commands from the project root in PowerShell, using the existing `.venv`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run streamlit_app/app.py
```

The first command installs the project dependencies, including Streamlit. The second launches the Streamlit application. Keep the working directory at the project root when running both commands.

## FastAPI gateway

The existing FastAPI application entry point is `app.main:app`. Start it from the project root with:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```
