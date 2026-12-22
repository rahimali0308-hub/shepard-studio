@echo off
REM Builds dist\ShepardAutomation\ShepardAutomation.exe and tests it.
REM Optional: put ffmpeg.exe and ffprobe.exe into a "bin" folder (git-ignored) to bundle them into the build.
cd /d "%~dp0"

python -m pip install -r requirements.txt pyinstaller
python shepard_automation.py --selftest
type selftest.txt
if exist selftest.txt del selftest.txt

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist ShepardAutomation.spec del ShepardAutomation.spec
if exist bin ( set ADDBIN=--add-binary "bin\ffmpeg.exe;." --add-binary "bin\ffprobe.exe;." ) else ( set ADDBIN= )
REM keep these flags in sync with .github\workflows\release.yml
pyinstaller --noconfirm --clean --windowed --name ShepardAutomation --icon assets\shepard.ico --paths . --add-data "assets;assets" %ADDBIN% --hidden-import studio.core --hidden-import studio.shell --hidden-import studio.ui_kit --hidden-import shepard_engine --hidden-import broll_engine --hidden-import modules --hidden-import modules.clip_remix --hidden-import modules.broll_editor --hidden-import modules.batch_queue --collect-submodules modules --collect-all rapidocr_onnxruntime shepard_automation.py

if not exist dist\ShepardAutomation\ShepardAutomation.exe (
  echo BUILD FAILED - scroll up for the last error lines.
  pause
  exit /b 1
)
start "" /wait dist\ShepardAutomation\ShepardAutomation.exe --selftest
echo ---- EXE SELF-TEST RESULT ----
type dist\ShepardAutomation\selftest.txt
echo.
echo If it says SELFTEST OK, open dist\ShepardAutomation\ShepardAutomation.exe
pause
