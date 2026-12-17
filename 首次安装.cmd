@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
set "BATCH="
if /i "%~1"=="--from-launch" set "BATCH=1"
if /i "%~1"=="--no-browser" set "BATCH=1"
pushd "%~dp0" || exit /b 1
set "RUNTIME=.runtime\Scripts\python.exe"
rem Keep all text above the final GOTO target ASCII-only for Windows cmd.exe.
echo Preparing PaperStudy. First-time setup requires an internet connection.
if not exist "requirements.txt" goto incomplete
if not exist "static\vendor\katex\katex.min.js" goto incomplete
where uv.exe >nul 2>&1
if errorlevel 1 goto python
if exist "%RUNTIME%" goto uvinstall
uv.exe venv --python 3.12 ".runtime"
if errorlevel 1 goto python

:uvinstall
uv.exe pip install --python "%RUNTIME%" --only-binary :all: -r "requirements.txt"
if not errorlevel 1 goto check

:python
if exist "%RUNTIME%" goto pipinstall
where py.exe >nul 2>&1
if errorlevel 1 goto fallback
py.exe -3.12 -m venv ".runtime"
if not errorlevel 1 goto pipinstall

:fallback
where python.exe >nul 2>&1
if errorlevel 1 goto nopython
python.exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 goto nopython
python.exe -m venv ".runtime"
if errorlevel 1 goto failed

:pipinstall
"%RUNTIME%" -m pip --version >nul 2>&1
if not errorlevel 1 goto deps
"%RUNTIME%" -m ensurepip --upgrade
if errorlevel 1 goto failed

:deps
"%RUNTIME%" -m pip install --only-binary=:all: --disable-pip-version-check -r "requirements.txt"
if errorlevel 1 goto failed

:check
"%RUNTIME%" -E -s -B -X utf8 -c "import flask, PIL, pillow_heif, playwright.sync_api, pymupdf, waitress"
if errorlevel 1 goto failed
set "RESULT=ok"
goto display

:incomplete
set "RESULT=incomplete"
goto display
:nopython
set "RESULT=nopython"
goto display
:failed
set "RESULT=failed"
:display
if /i "%~1"=="--no-browser" (
    echo PaperStudy setup %RESULT%.
    popd
    if "%RESULT%"=="ok" exit /b 0
    exit /b 1
)
if "%RESULT%"=="ok" (
    echo 戴博士学情系统依赖已就绪。导出需要本机 Chrome 或 Edge，在线诊断需要通过 ChatGPT 登录 Codex。
    if not defined BATCH echo 请双击“打开戴博士学情系统.cmd”使用。
)
if "%RESULT%"=="incomplete" echo 文件不全。请先解压完整的戴博士学情系统文件夹。
if "%RESULT%"=="nopython" echo 请先安装 64 位 Python 3.12 或 uv。
if "%RESULT%"=="failed" echo 安装没有完成，请根据上方提示检查环境和网络后重试。
if not defined BATCH pause
popd
if "%RESULT%"=="ok" exit /b 0
exit /b 1
