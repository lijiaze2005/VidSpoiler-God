@echo off
setlocal
start "" "%~dp0tools\image-ocr\.venv\Scripts\pythonw.exe" "%~dp0tools\image-ocr\ocr_app.py" %*
endlocal
