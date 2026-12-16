@echo off
rem chat
rem   chat                 ouvre la fenetre
rem   chat --demo          fenetre avec un faux compte
rem   chat <commande> ...  ligne de commande (chat aide pour la liste)
setlocal
set "CHAT_DIR=%~dp0"
set "PY=%CHAT_DIR%.venv\Scripts\python.exe"

if not exist "%CHAT_DIR%.venv\Scripts\pythonw.exe" (
    echo Premiere installation de chat, patiente une minute...
    where python >nul 2>nul || goto :nopython
    python -m venv "%CHAT_DIR%.venv" || goto :fail
    "%PY%" -m pip install --disable-pip-version-check -q -r "%CHAT_DIR%requirements.txt" || goto :fail
)

set "PYTHONPATH=%CHAT_DIR%"
if "%~1"=="" goto :gui
if /i "%~1"=="--demo" goto :gui
if /i "%~1"=="--debug" goto :gui
if /i "%~1"=="fenetre" goto :gui
if /i "%~1"=="aide" ( "%PY%" -P -m app.cli --help & exit /b 0 )

"%PY%" -P -m app.cli %*
exit /b %errorlevel%

:gui
start "" "%CHAT_DIR%.venv\Scripts\pythonw.exe" -P -m app %*
exit /b 0

:nopython
echo Python est introuvable. Installe-le depuis https://www.python.org/downloads/
echo (coche "Add python.exe to PATH" pendant l'installation), puis relance chat.bat.
pause
exit /b 1

:fail
echo L'installation a echoue. Verifie ta connexion internet puis relance chat.bat.
pause
exit /b 1
