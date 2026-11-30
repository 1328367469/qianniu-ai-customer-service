@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ENVFILE="
for /d %%D in (*) do if exist "%%D\data\qn.env" set "ENVFILE=%%D\data\qn.env"
if not defined ENVFILE exit /b 2
for /f "usebackq tokens=1,* delims==" %%A in ("%ENVFILE%") do set "%%A=%%B"
start "" /b "D:\python\pythonw.exe" "app\main.py"
endlocal
