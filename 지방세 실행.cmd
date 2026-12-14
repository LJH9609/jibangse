@echo off
chcp 65001 >nul
rem 지방세 프로그램 실행. 어떤 Python 이 있든 프로그램이 3.12 로 다시 뜬다.
rem 3.12 가 없으면 uv 로 이 폴더의 .venv(3.12)를 처음 한 번 만들고 의존성을 설치한다.
setlocal
cd /d "%~dp0"
set "APP="
for %%F in ("지방세_v*.py") do set "APP=%%~fF"
if not defined APP (
  echo 지방세_v*.py 파일을 찾지 못했습니다.
  pause
  exit /b 1
)
set "PYCMD="
where py >nul 2>nul && set "PYCMD=py"
if not defined PYCMD where python >nul 2>nul && set "PYCMD=python"
if not defined PYCMD (
  echo Python 을 찾지 못했습니다. Python 3.14 를 설치한 뒤 다시 실행하세요: winget install Python.Python.3.14
  pause
  exit /b 1
)
%PYCMD% "%APP%" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" pause
exit /b %RC%
