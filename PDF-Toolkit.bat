@echo off
setlocal
pushd "%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" -m pdftoolkit.main %*
popd
