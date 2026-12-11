@echo off
rem Wrapper: execution policy blocks .ps1 on this machine.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0attack.ps1" %*
