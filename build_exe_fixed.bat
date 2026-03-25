@echo off
cd /d "%~dp0"
chcp 65001 >nul

echo Installing dependencies...
py -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo Building exe...
py -m PyInstaller ^
  --noconfirm ^
  --onefile ^
  --windowed ^
  --name FormFiller ^
  --collect-submodules selenium ^
  --hidden-import selenium.webdriver.edge.webdriver ^
  --hidden-import selenium.webdriver.edge.service ^
  --hidden-import selenium.webdriver.edge.options ^
  app.py
echo.
echo Build finished.
echo EXE path: dist\FormFiller.exe
pause
exit /b 0

:fail
echo.
echo Build failed. Please check whether Python is installed and py command is available.
pause
exit /b 1
