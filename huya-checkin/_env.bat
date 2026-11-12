@echo off
rem Pick a Python 3 that actually has tkinter (some embedded runtimes do not).
rem No Chinese characters in this file on purpose: cmd.exe parses .bat as ANSI.
set "PYEXE="
call :check "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
call :check "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
call :check "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
call :check "D:\Program Files\Python39\python.exe"
call :check "C:\Python313\python.exe"
call :check "C:\Python312\python.exe"
call :check "%USERPROFILE%\AppData\Roaming\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe"
if defined PYEXE goto :eof
for /f "delims=" %%i in ('where python 2^>nul') do call :check "%%i"
if defined PYEXE goto :eof
rem Last resort: any python on PATH (GUI may fail, CLI still works)
for /f "delims=" %%i in ('where python 2^>nul') do if not defined PYEXE set "PYEXE=%%i"
goto :eof

:check
if defined PYEXE goto :eof
if not exist %1 goto :eof
%1 -c "import tkinter" >nul 2>&1
if errorlevel 1 goto :eof
set "PYEXE=%~1"
goto :eof
