param([string]$Portrait, [string]$Output = $PSScriptRoot, [switch]$Test)
$ErrorActionPreference = "Stop"
$dir = [IO.Path]::GetFullPath($PSScriptRoot)
if (-not (Test-Path -LiteralPath $Output)) { New-Item -ItemType Directory -Path $Output | Out-Null }
$dest = (Resolve-Path -LiteralPath $Output).Path
$csc = "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) { throw '缺少 Windows .NET Framework 编译器。' }
$exe = Join-Path $dest 'CC皮肤管理器.exe'
$ico = Join-Path $dir 'avatar.ico'
$args0 = @('/nologo','/noconfig','/target:winexe','/optimize+','/platform:x64','/utf8output','/r:System.dll','/r:System.Core.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:System.Web.Extensions.dll',"/out:$exe","/win32manifest:$dir\app.manifest")
if ($Portrait) {
    $bytes = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Portrait).Path)
    if (($bytes.Length -lt 33) -or [BitConverter]::ToString($bytes,0,8) -ne '89-50-4E-47-0D-0A-1A-0A' -or [BitConverter]::ToString($bytes,16,8) -ne '00-00-01-00-00-00-01-00') {throw '头像应为 256×256 的 PNG。'}
    # Preserve original PNG bytes in a one-image Windows ICO resource.
    $header = [byte[]](0,0,1,0,1,0,0,0,0,0,1,0,32,0)
    [IO.File]::WriteAllBytes($ico, ($header + [BitConverter]::GetBytes([int]$bytes.Length) + [BitConverter]::GetBytes(22) + $bytes))
    $args0 += "/win32icon:$ico"
}
if ($Test) { $args0 += '/define:OFFSCREEN' }
& $csc @args0 "$dir\Manager.cs"
if ($LASTEXITCODE -ne 0) { throw '界面编译失败' }
Write-Output $exe
