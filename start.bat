@echo off
setlocal EnableExtensions DisableDelayedExpansion
if not "%~3"=="" goto usage
if "%~1"=="--preview" goto usage
if "%~1"=="" if not "%~2"=="" goto usage
if not "%~2"=="" if not "%~2"=="--preview" goto usage
pushd "%~dp0."
if errorlevel 1 exit /b 1
docker compose version >nul 2>&1
if errorlevel 1 goto docker_error
docker info >nul 2>&1
if errorlevel 1 goto docker_error

set "WEB_PUBLIC_HOST=%~1"
set "COMPOSE_FILE=docker-compose.yml"
if defined WEB_PUBLIC_HOST (
    if "%~2"=="--preview" (
        echo HTTPS preview uses separate test data. Live payments are disabled.
        set "COMPOSE_FILE=docker-compose.yml;docker-compose.public.yml;docker-compose.preview.yml"
    ) else (
        set "COMPOSE_FILE=docker-compose.yml;docker-compose.public.yml;docker-compose.live.yml"
    )
)

docker run --rm --network none -e WEB_PUBLIC_HOST -v "%CD%:/project" -w /project python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 python docker/prepare_env.py
if errorlevel 1 goto failed
docker compose up -d --build --wait
if errorlevel 1 goto failed
docker compose exec -T web python manage.py bootstrap_books --status
if errorlevel 1 goto failed
popd
exit /b 0

:usage
echo Usage: start.bat [public-hostname [--preview]]
exit /b 2

:docker_error
echo Start Docker Desktop with Linux containers and Docker Compose installed.
:failed
popd
exit /b 1
