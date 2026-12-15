param([string]$PortableFolder)
$ErrorActionPreference = 'Stop'
if (Get-Process -Name AKL, AKL-Setup, RRM-Karaoke -ErrorAction SilentlyContinue) {
    throw 'Close AKL, its setup window and the stage before uninstalling.'
}
$aklLocal = [Environment]::GetFolderPath('LocalApplicationData')
if (-not [IO.Path]::IsPathRooted($aklLocal)) { throw 'Local application data path unavailable.' }
$aklTargets = @((Join-Path $aklLocal 'AKL'), (Join-Path $aklLocal 'RRM Karaoke'))
if (-not $PortableFolder -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'desktop\AKL.exe'))) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'desktop\Program.cs'))) {
        $PortableFolder = $PSScriptRoot
    }
}
if ($PortableFolder) {
    $aklPortable = (Resolve-Path -LiteralPath $PortableFolder).Path
    if (!(Test-Path -LiteralPath (Join-Path $aklPortable 'desktop\AKL.exe') -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $aklPortable 'runtime\python.exe') -PathType Leaf) -or
         (Test-Path -LiteralPath (Join-Path $aklPortable 'desktop\Program.cs'))) {
        throw 'Specify an extracted AKL release folder. Development folders are excluded.'
    }
    $aklTargets += $aklPortable
}
$aklTargets = @($aklTargets | Select-Object -Unique | Where-Object {Test-Path -LiteralPath $_})
if (!$aklTargets.Count) { Write-Output 'AKL installation and data were not found.'; exit }
Write-Host 'The following AKL folders, downloaded tracks, packs, settings and components will be deleted:'
$aklTargets | ForEach-Object {Write-Host $_}
if ((Read-Host 'Type DELETE AKL to confirm') -cne 'DELETE AKL') { exit }
foreach ($aklTarget in $aklTargets) {
    $aklItem = Get-Item -LiteralPath $aklTarget
    if ($aklItem.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing to traverse linked path $aklTarget."
    }
    Remove-Item -LiteralPath $aklItem.FullName -Recurse -Force
}
Write-Output 'AKL and its local data were removed.'
