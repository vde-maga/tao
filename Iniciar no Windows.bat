@echo off
title tao
cd /d "%~dp0"
if not exist "pyproject.toml" (
  echo.
  echo  Primeiro extraia a pasta: clique no ficheiro ZIP com o botao direito
  echo  do rato e escolha "Extrair tudo". Depois abra este ficheiro na pasta nova.
  echo.
  pause
  exit /b 1
)
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
  echo.
  echo  A preparar o programa. Isto so acontece na primeira vez.
  echo.
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
)
uv run --frozen --no-dev tao
if errorlevel 1 (
  echo.
  echo  O programa nao arrancou. Veja se tem internet e tente outra vez.
  echo.
  pause
)
