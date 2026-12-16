@echo off
rem Compile chat.exe depuis PowerShell ou cmd (sans make).
rem Utilise gcc du PATH, sinon celui de MSYS2 UCRT64 (C:\msys64\ucrt64\bin).
setlocal
cd /d "%~dp0"

where gcc >nul 2>nul
if errorlevel 1 (
    if exist "C:\msys64\ucrt64\bin\gcc.exe" (
        set "PATH=C:\msys64\ucrt64\bin;%PATH%"
    ) else (
        echo gcc introuvable. Installe MSYS2 puis, dans "MSYS2 UCRT64" :
        echo     pacman -S mingw-w64-ucrt-x86_64-gcc
        exit /b 1
    )
)

gcc -std=gnu11 -Wall -Wextra -O2 -static -o chat.exe src\main.c src\ig.c src\http.c src\json.c -lwinhttp
if errorlevel 1 (
    echo Echec de la compilation.
    exit /b 1
)
echo chat.exe genere.
endlocal
