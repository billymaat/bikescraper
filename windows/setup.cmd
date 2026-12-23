@echo off
rem Double-click to install or update the scrapers.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
if not defined CI pause
