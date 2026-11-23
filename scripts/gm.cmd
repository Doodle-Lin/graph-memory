@echo off
rem Terminal entry point for Graph Memory.
rem   gm                 -> the board
rem   gm --limit 5       -> the board with options (any leading dash means board options)
rem   gm log --host ...  -> any other word is passed to graph-memory-cli
rem Requires this file to sit next to graph-memory-cli.exe (it ships with the desktop package).
setlocal
set "CLI=%~dp0graph-memory-cli.exe"
if not exist "%CLI%" (
  echo graph-memory-cli.exe not found next to %~f0 1>&2
  exit /b 3
)
if "%~1"=="" (
  "%CLI%" board
  exit /b %ERRORLEVEL%
)
set "FIRST=%~1"
if "%FIRST:~0,1%"=="-" (
  "%CLI%" board %*
  exit /b %ERRORLEVEL%
)
"%CLI%" %*
exit /b %ERRORLEVEL%
