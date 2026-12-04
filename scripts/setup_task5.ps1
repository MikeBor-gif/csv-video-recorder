[CmdletBinding()]
param(
    [switch]$SkipDocker,
    [switch]$SkipTests,
    [switch]$SkipVideoTools
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonPath = Join-Path $ProjectRoot '.venv-task5/Scripts/python.exe'
$ExtensionRoot = Join-Path $ProjectRoot 'extensions/qwfv-integration-chrome-extension-1.0.0'
$ExtensionHash = 'bda453cca098bb5d283ba100308b4526c04b565311e981613b683ce5c65449d3'

function Write-Step([string]$Message) {
    Write-Host "[FIX:setup] $Message"
}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    Write-Step "Run $Program $($Arguments -join ' ')"
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE : $Program"
    }
}

function Require-Command([string]$Name, [string]$Remedy) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "$Name is missing. $Remedy"
    }
}

function Ensure-VideoTools {
    if ((Get-Command ffmpeg -ErrorAction SilentlyContinue) -and
        (Get-Command ffprobe -ErrorAction SilentlyContinue)) { return }
    Require-Command 'winget' 'Install FFmpeg (including ffprobe), add its bin directory to PATH, and retry.'
    Invoke-Checked 'winget' @('install', '--id', 'Gyan.FFmpeg', '--exact', '--source', 'winget',
        '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
    # winget updates the next terminal's PATH; find its installed bin for this run.
    $PackageRoot = Join-Path $env:LOCALAPPDATA 'Microsoft/WinGet/Packages'
    if (Test-Path -LiteralPath $PackageRoot) {
        $Binaries = Get-ChildItem -LiteralPath $PackageRoot -Directory -Filter 'Gyan.FFmpeg*' |
            Get-ChildItem -Recurse -File -Filter 'ffmpeg.exe' |
            Select-Object -First 1
        if ($Binaries) {
            $env:PATH = $Binaries.DirectoryName + [IO.Path]::PathSeparator + $env:PATH
        }
    }
    Require-Command 'ffmpeg' 'Open a new terminal after installing FFmpeg, or add its bin directory to PATH.'
    Require-Command 'ffprobe' 'Install the full FFmpeg distribution including ffprobe.'
}

Push-Location -LiteralPath $ProjectRoot
try {
    Require-Command 'py' 'Install Python 3.12 from python.org with the Python launcher enabled.'
    Invoke-Checked 'py' @('-3.12', '-c', 'import sys; print(sys.version); assert sys.version_info >= (3, 12)')
    if (-not $SkipVideoTools) { Ensure-VideoTools }
    if (-not (Test-Path -LiteralPath $PythonPath)) {
        Invoke-Checked 'py' @('-3.12', '-m', 'venv', '.venv-task5')
    }
    Invoke-Checked $PythonPath @('-m', 'pip', 'install', '-r', 'requirements-dev.txt')
    Invoke-Checked $PythonPath @('-m', 'pip', 'check')
    # Keep Playwright's normal cache unless the caller explicitly selected one;
    # a child PowerShell process cannot persist a custom path in its parent shell.
    Invoke-Checked $PythonPath @('-m', 'playwright', 'install', 'chromium')

    $DownloadRoot = Join-Path $ProjectRoot '.downloads'
    New-Item -ItemType Directory -Force -Path $DownloadRoot | Out-Null
    $ZipPath = Join-Path $DownloadRoot 'qwfv-integration-chrome-extension-1.0.0.zip'
    if (-not (Test-Path -LiteralPath $ZipPath)) {
        Write-Step 'Download the pinned QWFV integration extension.'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri 'https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip' -OutFile $ZipPath
    }
    if ((Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ExtensionHash) {
        throw 'QWFV ZIP checksum mismatch. Remove only .downloads/qwfv-integration-chrome-extension-1.0.0.zip and retry.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $ExtensionRoot 'manifest.json'))) {
        Expand-Archive -LiteralPath $ZipPath -DestinationPath $ExtensionRoot
    }
    $Manifest = Get-Content -Raw -LiteralPath (Join-Path $ExtensionRoot 'manifest.json') | ConvertFrom-Json
    if ($Manifest.name -ne 'qWFV' -or $Manifest.version -ne '1.0') {
        throw 'Unexpected existing extension. Use a fresh checkout or the documented pinned QWFV version.'
    }
    if (-not (Test-Path -LiteralPath '.env')) {
        Copy-Item -LiteralPath '.env.example' -Destination '.env'
        Write-Step 'Created local .env from .env.example. Add your own DeepSeek key before a paid run.'
    } else {
        Write-Step 'Existing .env preserved.'
    }

    if (-not $SkipDocker) {
        Require-Command 'docker' 'Install Docker Desktop with the Linux-container engine and start it.'
        Invoke-Checked 'docker' @('info', '--format', '{{.ServerVersion}}')
        Invoke-Checked 'docker' @('compose', '-f', 'docker-compose.yml', '-f', 'docker-compose.qwfv.yml',
            'up', '--build', '-d', '--wait')
    }
    # Check local storage and HTTP without requiring or contacting DeepSeek.
    $StorageCheck = @'
import os
from dotenv import load_dotenv
load_dotenv('.env', override=False)
import company_data
import requests
company_data.check_address_video_storage(company_data.db_config_from_env())
server = os.getenv('QWFV_SERVER', 'http://127.0.0.1:8000').rstrip('/')
with requests.Session() as session:
    if __import__('urllib.parse', fromlist=['urlsplit']).urlsplit(server).hostname in ('localhost', '127.0.0.1', '::1'):
        session.trust_env = False
    response = session.get(server + '/health', timeout=(3, 5), allow_redirects=False)
    assert response.status_code == 200 and response.json().get('status') == 'ok', 'Video service is not healthy'
print('[FIX:setup] Database schema and upload service ready; no API call or data writes.')
'@
    Invoke-Checked $PythonPath @('-c', $StorageCheck)
    if (-not $SkipTests) {
        $TestArguments = @('scripts/verify_address_video.py', '--extension-dir', $ExtensionRoot)
        if (-not $SkipVideoTools) { $TestArguments += '--video-qa' }
        Invoke-Checked $PythonPath $TestArguments
    }
    Write-Step 'Installation complete. Configure your own DEEPSEEK_API_KEY in .env, then run capture_address_video.py --check-config.'
    Write-Step 'The setup and local checks do not call DeepSeek, import demo companies, or place orders.'
} catch {
    Write-Error "[FIX:setup] $($_.Exception.Message)"
    exit 1
} finally {
    Pop-Location
}
