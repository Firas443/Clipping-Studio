@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Project environment not found. Run the installation steps in README.md first.
  pause
  exit /b 1
)
call ".venv\Scripts\activate.bat"
python main.py web
if errorlevel 1 pause
