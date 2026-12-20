@echo off
rem Manhunt 2 / PCSX2 crash-log checker. Drag a PCSX2 log onto this file,
rem or: Check-CrashLog.bat <log> [log2]   /   Check-CrashLog.bat --watch <log>
cd /d "%~dp0"
py mh2_crashlog.py %*
echo.
echo Exit code %ERRORLEVEL%  (0=clean, 2=crash found) - reports are in the reports folder.
pause
