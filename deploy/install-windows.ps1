# 智枢一键部署（Windows）。幂等：重复运行不覆盖令牌/数据。
# 用任务计划程序在当前用户登录时启动（DPAPI 凭据需要登录会话），不走 start.ps1。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$DataDir = if ($env:LATTICE_DATA_DIR) { $env:LATTICE_DATA_DIR } else { Join-Path $env:LOCALAPPDATA "Lattice" }
$EnvFile = Join-Path $DataDir "lattice.env.ps1"
New-Item -ItemType Directory -Force $DataDir | Out-Null
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) { python -m venv "$Root\.venv" }
& "$Root\.venv\Scripts\python.exe" -m pip install -q -r "$Root\Lattice\requirements.txt"
if (-not (Test-Path $EnvFile)) {
  $Token = -join ((1..64) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
  @"
`$env:LATTICE_HOST = "127.0.0.1"
`$env:LATTICE_PORT = "37331"
`$env:LATTICE_ADMIN_TOKEN = "$Token"
"@ | Set-Content -Encoding UTF8 $EnvFile
  Write-Host "管理员令牌（只显示这一次，请保存）：$Token"
} else {
  Write-Host "环境文件已存在，保留原令牌与配置：$EnvFile"
}
$Wrapper = Join-Path $DataDir "run-lattice.ps1"
@"
. "$EnvFile"
& "$Root\.venv\Scripts\python.exe" -u "$Root\Lattice\app.py" --data "$DataDir"
"@ | Set-Content -Encoding UTF8 $Wrapper
$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$Wrapper`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "Lattice" -Action $Action -Trigger $Trigger -Settings $Settings -Force | Out-Null
Start-ScheduledTask -TaskName "Lattice"
Write-Host "已注册计划任务 Lattice 并启动。访问 http://127.0.0.1:37331/ ，用管理员令牌进入。"
