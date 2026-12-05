param(
    [string]$OutDir = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) "NetBonder_Portable")
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PyExe = (py -c "import sys; print(sys.executable)")
$PyRoot = Split-Path -Parent $PyExe

Write-Host "Building portable NetBonder Pro in: $OutDir"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

# Copy application sources
Copy-Item (Join-Path $RepoRoot "NetBonder.py") (Join-Path $OutDir "NetBonder.py") -Force
$PkgDst = Join-Path $OutDir "netbonder"
robocopy (Join-Path $RepoRoot "netbonder") $PkgDst /E /XD __pycache__ /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null

# Copy isolated signed Python runtime if not already present
$RtDst = Join-Path $OutDir "runtime"
if (-not (Test-Path (Join-Path $RtDst "pythonw.exe"))) {
    New-Item -ItemType Directory -Force -Path $RtDst | Out-Null
    Copy-Item "$PyRoot\python.exe", "$PyRoot\pythonw.exe", "$PyRoot\python3.dll", "$PyRoot\python39.dll", "$PyRoot\vcruntime140.dll", "$PyRoot\vcruntime140_1.dll" $RtDst -Force -ErrorAction SilentlyContinue
    robocopy "$PyRoot\DLLs" "$RtDst\DLLs" /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
    robocopy "$PyRoot\tcl" "$RtDst\tcl" /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
    robocopy "$PyRoot\Lib" "$RtDst\Lib" /E /XD site-packages test idlelib ensurepip __pycache__ /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
}

@"
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywExe = baseDir & "\runtime\pythonw.exe"
scriptPath = baseDir & "\NetBonder.py"
If Not fso.FileExists(pywExe) Then pywExe = "pyw.exe"
sh.CurrentDirectory = baseDir
sh.Run """" & pywExe & """ -I """ & scriptPath & """", 0, False
"@ | Set-Content -Path (Join-Path $OutDir "NetBonder Pro.vbs") -Encoding ASCII

@"
@echo off
cd /d "%~dp0"
if exist "%~dp0runtime\pythonw.exe" (
    start "" "%~dp0runtime\pythonw.exe" -I "%~dp0NetBonder.py"
) else (
    start "" pyw.exe "%~dp0NetBonder.py"
)
"@ | Set-Content -Path (Join-Path $OutDir "Spustit_NetBonder.cmd") -Encoding ASCII

@"
@echo off
title Opravit Internet (Reset Proxy)
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /t REG_SZ /d "" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Google\Chrome" /v QuicAllowed /f >nul 2>&1
reg delete "HKCU\Software\Policies\Microsoft\Edge" /v QuicAllowed /f >nul 2>&1
reg delete "HKCU\Software\Policies\BraveSoftware\Brave" /v QuicAllowed /f >nul 2>&1
echo Hotovo! Internet a systemova proxy jsou v puvodnim stavu.
timeout /t 2 >nul
"@ | Set-Content -Path (Join-Path $OutDir "Opravit_Internet.cmd") -Encoding ASCII

Write-Host "Portable bundle ready at: $OutDir"
