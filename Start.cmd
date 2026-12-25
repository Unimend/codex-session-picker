@echo off
setlocal
pushd "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -I -B -X utf8 app.py %*
) else (
  py -3.14 -I -B -X utf8 app.py %*
)
if errorlevel 1 (
  echo Please extract the full Windows package or install Python 3.14.
  pause
)
popd
