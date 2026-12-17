@echo off
rem Double-click to open the dashboard. It needs Python 3.11 or newer, and no packages.
title HRI dashboard
cd /d "%~dp0\.."
set "PYTHON_CMD="
for %%v in (3.14 3.13 3.12 3.11) do (
    if not defined PYTHON_CMD py -%%v -c "" >nul 2>&1 && set "PYTHON_CMD=py -%%v"
)
if not defined PYTHON_CMD set "PYTHON_CMD=python"
%PYTHON_CMD% tools\dashboard.py %*
if errorlevel 1 pause
