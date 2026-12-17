@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
set "MODE="
set "SETUP=--from-launch"
if /i "%~1"=="--no-browser" set "MODE=--no-browser"
if defined MODE set "SETUP=--no-browser"
pushd "%~dp0" || exit /b 1
if not exist ".runtime\Scripts\python.exe" (
    call "首次安装.cmd" %SETUP%
    if errorlevel 1 (
        if not defined MODE pause
        popd
        exit /b 1
    )
)

".runtime\Scripts\python.exe" -E -s -B -X utf8 "launch.py" %MODE%
if errorlevel 1 (
    echo 戴博士学情系统没有成功打开。若缺少依赖，请先运行“首次安装.cmd”。
    if not defined MODE pause
    popd
    exit /b 1
)
popd
exit /b 0
