param([string]$ReleaseDir=(Join-Path $PSScriptRoot '..\dist\v0.2.0'))
$ErrorActionPreference='Stop'
$zip=Join-Path $ReleaseDir 'AKL-Portable-CPU.zip'
$digest=(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$hashFile=Join-Path $ReleaseDir 'AKL-Portable-CPU.zip.sha256'
[IO.File]::WriteAllText($hashFile,$digest)
$csc=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:winexe /platform:x64 /codepage:65001 "/out:$ReleaseDir\AKL-Setup.exe" "/win32icon:$PSScriptRoot\AKL.ico" "/resource:$hashFile,payload.sha256" /r:System.Management.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.FileSystem.dll "$PSScriptRoot\Launcher.cs"
if ($LASTEXITCODE) {throw 'Launcher build failed'}
