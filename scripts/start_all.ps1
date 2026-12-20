# 启动本地 Laya（8100）与主应用（8000），日志写到 logs/
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force -Path logs | Out-Null

Start-Process -FilePath ".\.venv\Scripts\python.exe" `
    -ArgumentList "-m","core.local_laya" `
    -RedirectStandardOutput "logs\laya.log" `
    -RedirectStandardError "logs\laya.err" `
    -WindowStyle Hidden

Start-Sleep -Seconds 2
Start-Process -FilePath ".\.venv\Scripts\python.exe" `
    -ArgumentList "scripts\serve.py" `
    -RedirectStandardOutput "logs\serve.log" `
    -RedirectStandardError "logs\serve.err" `
    -WindowStyle Hidden

Write-Host "Laya: http://127.0.0.1:8100  |  主应用: http://127.0.0.1:8000"
Write-Host "日志见 logs\ 目录"
