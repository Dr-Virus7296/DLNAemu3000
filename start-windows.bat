@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONHOME="
set "PYTHONPATH="
set "CFG=%~f1"
pushd "%~dp0" || (pause & exit /b 1)
if not exist "dlna_emu\__main__.py" (
 echo Place this CMD next to the dlna_emu folder.
 goto failed
)
if not defined CFG set "CFG=config.yaml"
if not exist "%CFG%" (
 echo Drag your YAML config onto this CMD file.
 goto failed
)
set "ENVROOT=%LOCALAPPDATA%\DLNA-emu\venv-31213"
set "PY=%ENVROOT%\Scripts\python.exe"
call :check
if not errorlevel 1 goto ready
set "PY=G:\zvuk-test\Scripts\python.exe"
call :check
if not errorlevel 1 goto ready
set "PY=%APPDATA%\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe"
call :check
if not errorlevel 1 goto makeenv
set "PY=%LOCALAPPDATA%\uv\python\cpython-3.12.13-windows-x86_64-none\python.exe"
call :check
if not errorlevel 1 goto makeenv
echo Checking Python Launcher and uv...
py -V:Astral/CPython3.12.13 -I -m venv "%ENVROOT%" 2>nul
if not errorlevel 1 goto created
where uv.exe >nul 2>nul
if errorlevel 1 goto missing
uv venv --seed --python 3.12.13 "%ENVROOT%"
if errorlevel 1 goto failed
goto created
:makeenv
echo Creating a separate DLNA-emu environment...
"%PY%" -I -m venv "%ENVROOT%"
if errorlevel 1 goto failed
:created
set "PY=%ENVROOT%\Scripts\python.exe"
call :check
if errorlevel 1 goto missing
:ready
"%PY%" -I -c "import sys,ssl; print(sys.executable,sys.version.split()[0],ssl.OPENSSL_VERSION)"
if errorlevel 1 goto failed
"%PY%" -I -c "import requests,urllib3,yaml,Crypto.Cipher.AES,PIL.Image" 2>nul
if not errorlevel 1 goto launch
echo Installing server dependencies into the virtual environment...
"%PY%" -I -m pip install requests==2.32.5 urllib3==2.6.3 PyYAML pycryptodome Pillow
if errorlevel 1 goto failed
:launch
"%PY%" -m dlna_emu -c "%CFG%"
if errorlevel 1 goto failed
popd
exit /b 0
:check
if not exist "%PY%" exit /b 1
"%PY%" -I -c "import sys,ssl; sys.exit(sys.version_info[:3] != (3,12,13))" >nul 2>nul
exit /b %errorlevel%
:missing
echo Python 3.12.13 not found. Run this CMD as the user who installed Python.
py -0p
:failed
popd
pause
exit /b 1
