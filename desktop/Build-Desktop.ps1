$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$provided = $env:RRM_WEBVIEW2_SDK
$sdk = if ($provided) { $provided } else { $root }
$core = Join-Path $sdk 'Microsoft.Web.WebView2.Core.dll'
$forms = Join-Path $sdk 'Microsoft.Web.WebView2.WinForms.dll'
$loader = Join-Path $sdk 'WebView2Loader.dll'
if (-not (Test-Path -LiteralPath $loader)) {
    $loader = Join-Path $sdk 'runtimes\win-x64\native\WebView2Loader.dll'
}
foreach ($file in @($core, $forms, $loader)) {
    if (-not (Test-Path -LiteralPath $file)) { throw "Missing $file. Set RRM_WEBVIEW2_SDK to the directory containing the .NET Framework WebView2 SDK assemblies and x64 loader." }
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$out = Join-Path $root 'AKL.new.exe'
& $compiler /nologo /target:winexe "/win32icon:$root\AKL.ico" /platform:x64 "/out:$out" "/reference:$core" "/reference:$forms" /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll /reference:System.Windows.Forms.dll (Join-Path $root 'Program.cs')
if ($LASTEXITCODE -ne 0) { throw 'Windows host compilation failed.' }
foreach ($file in @($core, $forms, $loader)) {
    if ((Split-Path -Parent $file) -ne $root) {
        Copy-Item -LiteralPath $file -Destination $root -Force
    }
}
$target = Join-Path $root 'AKL.exe'
if (Test-Path -LiteralPath $target) {
    [IO.File]::Replace($out, $target, (Join-Path $root 'AKL.previous.exe'))
} else {
    Move-Item -LiteralPath $out -Destination $target
}
Write-Output $target
