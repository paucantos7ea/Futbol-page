@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"

if exist "%~dp0.tools\node" (
  set "PATH=%~dp0.tools\node;%PATH%"
)

if not exist "%~dp0.venv\Scripts\python.exe" (
  echo [ERROR] Python .venv not found. Run: python -m venv .venv ^&^& .venv\Scripts\pip install -r backend\requirements.txt
  exit /b 1
)

if not exist "%~dp0.env" (
  if exist "%~dp0.env.example" (
    copy "%~dp0.env.example" "%~dp0.env" >nul
    echo [INFO] Created .env from .env.example ^(DATA_MODE=mock^).
  )
)

if not exist "%~dp0frontend\node_modules" (
  echo [INFO] Installing frontend dependencies...
  pushd "%~dp0frontend"
  call npm install
  popd
)

echo [INFO] Starting FastAPI backend on http://127.0.0.1:8000 ...
start "FootballQuant Backend" cmd /k ""%~dp0.venv\Scripts\uvicorn.exe" backend.main:app --host 127.0.0.1 --port 8000"

echo [INFO] Starting Vite frontend on http://127.0.0.1:5173 ...
start "FootballQuant Frontend" cmd /k "cd /d "%~dp0frontend" && npm run dev -- --host 127.0.0.1 --port 5173"

echo ============================================================
echo  FootballQuant Local Platform started!
echo  Frontend Terminal: http://localhost:5173
echo  Backend OpenAPI:   http://localhost:8000/docs
echo ============================================================
endlocal
