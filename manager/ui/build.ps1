param([string]$Output, [switch]$Proof, [switch]$ToolOnly, [string]$IconPath)
$ErrorActionPreference = 'Stop'
if (-not $Output) { $Output = Join-Path $PSScriptRoot '..\dist\CC皮肤' }
$null = New-Item -Type Directory -Path $Output -Force
$compiler = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$wpf = Join-Path (Split-Path $compiler) 'WPF'
$target = Join-Path $Output $(if ($Proof) { 'Proof.exe' } else { 'CC皮肤管理器.exe' })
$opts = @('/nologo','/target:winexe','/platform:x64','/codepage:65001','/optimize+','/warn:4',
          "/out:$target","/lib:$wpf",'/r:WindowsBase.dll,PresentationCore.dll,PresentationFramework.dll,System.Xaml.dll',
          '/r:System.Web.Extensions.dll,System.Windows.Forms.dll,System.Drawing.dll',
          "/resource:$PSScriptRoot\Window.xaml,Window.xaml","/win32manifest:$PSScriptRoot\app.manifest")
if (-not $ToolOnly) {
    $ico = if ($IconPath) { (Resolve-Path -LiteralPath $IconPath).Path } else { Join-Path $PSScriptRoot 'avatar.ico' }
    if (Test-Path -LiteralPath $ico -PathType Leaf) { $opts += "/win32icon:$ico" }
}
$files = @('Core.cs','Manager.cs','Choices.cs','Emblems.cs')
if ($Proof) { $opts += '/define:PROOF'; $files += 'Proof.cs' }
foreach ($name in $files) { $opts += (Join-Path $PSScriptRoot $name) }
& $compiler @opts
if ($LASTEXITCODE -ne 0) { throw 'Manager build failed' }
if (-not $ToolOnly) {
    $looksOut = Join-Path $Output 'looks'
    foreach ($name in 'straitjacket','pilot','ashford','traveler','chess_gown','gothic_witch') {
        $file = Join-Path $PSScriptRoot "looks\$name.png"
        if (Test-Path -LiteralPath $file -PathType Leaf) {
            $null = New-Item -Type Directory -Path $looksOut -Force
            Copy-Item -LiteralPath $file -Destination (Join-Path $looksOut "$name.png") -Force
        }
    }
}
Write-Output $target