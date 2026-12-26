# Windows 侧的一键入口：把命令交给 WSL 里的 Docker 执行。
#
# 参数直接透传给 deploy_up.sh：
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_up.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_up.ps1 --skip-build
param(
    [string]$Distro = "UbuntuZ",
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not (Get-Command wsl -ErrorAction SilentlyContinue)) {
    throw "未找到 wsl。请先安装 WSL 与 Docker Engine，或改在 Linux 主机上执行 bash scripts/deploy_up.sh。"
}

# D 盘路径 → WSL 路径（/mnt/d/...）；仓库在当前工作区时同样适用
$wslRoot = $root -replace '^([A-Za-z]):', '/mnt/$1'
$wslRoot = $wslRoot -replace '\\', '/' -replace '/mnt/([A-Za-z])', { "/mnt/" + $_.Groups[1].Value.ToLower() }
$extra = ($Rest | ForEach-Object { " '" + ($_ -replace "'", "'\''") + "'" }) -join ""

$command = "cd '$wslRoot' && bash scripts/deploy_up.sh$extra"
Write-Host "在 WSL($Distro) 中执行：$command"
wsl -d $Distro -- bash -lc $command
exit $LASTEXITCODE
