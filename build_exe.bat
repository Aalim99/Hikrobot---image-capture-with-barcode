@echo off
REM Builds the Windows app: dist\ProjectSandwich\ProjectSandwich.exe
REM Needs Python 3.10 or newer on PATH (python.org installer, "Add to PATH").
REM A separate .build-venv keeps the build clean of whatever else is installed.
cd /d "%~dp0"

if not exist .build-venv\Scripts\python.exe (
    echo Creating the build environment...
    python -m venv .build-venv || goto :error
)
call .build-venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip || goto :error
pip install -r requirements.txt pyinstaller==6.22.2 || goto :error

echo.
echo Building...
pyinstaller --noconfirm --clean project_sandwich.spec || goto :error

echo.
echo Checking the build (self-test, about 10 seconds)...
start "" /wait dist\ProjectSandwich\ProjectSandwich.exe --self-test --report "%CD%\dist\self-test.txt"
set RESULT=%ERRORLEVEL%
if exist dist\ProjectSandwich\logs rmdir /s /q dist\ProjectSandwich\logs
type dist\self-test.txt
if not "%RESULT%"=="0" (
    echo SELF-TEST FAILED - see above.
    goto :error
)

echo.
echo Done. Copy the whole folder  dist\ProjectSandwich  to the production PC,
echo for example to C:\ProjectSandwich, install Hikrobot MVS there, and run ProjectSandwich.exe.
pause
exit /b 0

:error
echo.
echo Build failed.
pause
exit /b 1
