@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean AudioArchive.spec
if errorlevel 1 (pause & exit /b 1)
echo Built dist\AudioArchive-VERSION.exe (version comes from backupstudio\__init__.py)
pause
