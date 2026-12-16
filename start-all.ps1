param([switch]$CpuAsr, [switch]$SkipIndex)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$models = Join-Path $PSScriptRoot 'models'
$services = Join-Path $PSScriptRoot 'services'
$logs = Join-Path $PSScriptRoot 'data\logs'
[System.IO.Directory]::CreateDirectory($logs) | Out-Null
$configFile = Join-Path $PSScriptRoot 'settings.json'
if (Test-Path -LiteralPath $configFile) {
    $config = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($config.ffmpeg) { $env:PATH = (Split-Path -Parent $config.ffmpeg) + ';' + $env:PATH }
}
$env:INDEXTTS25_MODEL_DIR = Join-Path $models 'IndexTTS-2.5'
$env:INDEXTTS25_CFG_PATH = Join-Path $env:INDEXTTS25_MODEL_DIR 'config.yaml'
$env:SENSEVOICE_MODEL_DIR = Join-Path $models 'SenseVoiceSmall'
$env:SENSEVOICE_VAD_DIR = Join-Path $models 'fsmn-vad'
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
if ($CpuAsr) { $env:SENSEVOICE_DEVICE = 'cpu' }

function Test-LocalPort([int]$Port) {
    $client = [Net.Sockets.TcpClient]::new()
    try { $client.Connect('127.0.0.1', $Port); return $true }
    catch [Net.Sockets.SocketException] { return $false }
    finally { $client.Dispose() }
}

function Start-Model([string]$Name, [int]$Port) {
    if (Test-LocalPort $Port) {
        Write-Host "$Name already listening on port $Port"
        return
    }
    $directory = Join-Path $services $Name
    $python = Join-Path $directory '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        throw "Missing service environment: $python"
    }
    $serviceArgs = @{
        FilePath = $python
        ArgumentList = 'server.py'
        WorkingDirectory = $directory
        WindowStyle = 'Hidden'
        RedirectStandardOutput = (Join-Path $logs "$Name.out.log")
        RedirectStandardError = (Join-Path $logs "$Name.err.log")
    }
    Start-Process @serviceArgs
    Write-Host "$Name starting on port $Port"
}

$env:SENSEVOICE_PORT = '17861'
$env:INDEXTTS25_PORT = '18082'
Start-Model 'sensevoice_server' 17861
if (-not $SkipIndex) { Start-Model 'indextts25_server' 18082 }
$studioPort = 8765
if ($env:SCENESTUDIO_PORT) { $studioPort = [int]$env:SCENESTUDIO_PORT }
if (Test-LocalPort $studioPort) {
    Write-Host "小刘工坊 already listening at http://127.0.0.1:$studioPort"
} else {
    & (Join-Path $PSScriptRoot 'start.ps1')
}
