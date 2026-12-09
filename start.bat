@echo off
chcp 65001 >nul
title Xomashyo nazorat tizimi
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY ( where python >nul 2>nul && set PY=python )
if not defined PY (
  echo Python topilmadi. https://www.python.org/downloads/ dan o'rnating
  echo va o'rnatishda "Add python.exe to PATH" belgisini qo'ying.
  pause & exit /b 1
)

if not exist "venv\Scripts\python.exe" (
  echo [1/3] Virtual muhit yaratilmoqda...
  %PY% -m venv venv || ( echo Virtual muhit yaratilmadi. & pause & exit /b 1 )
)
echo [2/3] Kutubxonalar tekshirilmoqda (birinchi marta bir necha daqiqa)...
"venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || ( echo Kutubxonalar o'rnatilmadi. Internetni tekshiring. & pause & exit /b 1 )
if not exist ".env" copy ".env.example" ".env" >nul

echo [3/3] Server ishga tushmoqda: http://localhost:8000
echo Super-admin paroli birinchi ishga tushishda shu oynada chiqadi. Oynani yopsangiz server to'xtaydi.
start "" cmd /c "timeout /t 4 >nul & start http://localhost:8000"
"venv\Scripts\python.exe" server.py
pause
