# ModelSwitch

ModelSwitch provides a unified interface for multiple LLM providers through an existing FastAPI gateway. The Streamlit application is a separate user interface foundation; it does not initialize or modify the gateway.

## Streamlit application

The Streamlit app provides the initial ModelSwitch welcome page and a sidebar reserved for future configuration. It currently does not connect to the gateway.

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
