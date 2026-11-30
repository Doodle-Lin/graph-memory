@echo off
rem Start the task center UI and open it in the default browser.
rem Close this window to stop the service.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-task-center.ps1" %*
