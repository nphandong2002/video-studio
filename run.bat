@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [Cai dat lan dau] Tao moi truong Python 3.12...
  py -3.12 -m venv .venv 2>nul || python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
  ".venv\Scripts\python.exe" -m pip install --no-deps vietocr==0.3.13 || goto :fail
  ".venv\Scripts\python.exe" -m playwright install chromium || goto :fail
)
rem pythonw: no console window; output goes to data\studio.log.
rem For a console with live logs run:  .venv\Scripts\python.exe -m studio
start "" ".venv\Scripts\pythonw.exe" -m studio %*
exit /b 0

:fail
echo.
echo Cai dat that bai. Kiem tra ket noi mang va Python 3.12, roi chay lai run.bat.
pause
exit /b 1
