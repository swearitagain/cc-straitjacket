param([Parameter(Mandatory=$true)][string]$Bin)
$ErrorActionPreference="Stop"
$base=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$Bin=(Resolve-Path -LiteralPath $Bin).Path
$target=Join-Path $base 'artifacts/tools'
[void](New-Item -Path $target -ItemType Directory -Force)
foreach($file in (Get-ChildItem -LiteralPath $Bin -File -Filter '*.dll')){
  $copy=Join-Path $target $file.Name
  if((-not (Test-Path -LiteralPath $copy)) -or ((Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $copy).Hash)){
    Copy-Item -LiteralPath $file.FullName -Destination $copy
  }
}
$csc=Join-Path $env:SystemRoot 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$exe=Join-Path $target "NativeParts.exe"
Copy-Item -LiteralPath (Join-Path $Bin 'Loom.exe.config') -Destination "$exe.config" -Force
& $csc /nologo /target:exe /platform:x64 /optimize+ /r:System.Numerics.dll /r:System.Web.Extensions.dll "/r:$target\SoulsFormats.dll" "/r:$target\System.Text.Encoding.CodePages.dll" "/out:$exe" "$base\src\NativeParts.cs"
if($LASTEXITCODE -ne 0){throw 'Build failed'}
Write-Output $exe

$cut=Join-Path $target "Cut.exe"
Copy-Item -LiteralPath "$exe.config" -Destination "$cut.config" -Force
& $csc /nologo /target:exe /platform:x64 /optimize+ /r:System.Numerics.dll /r:System.Web.Extensions.dll "/r:$target\SoulsFormats.dll" "/r:$target\System.Text.Encoding.CodePages.dll" "/out:$cut" "$base\src\Cut.cs"
if ($LASTEXITCODE -ne 0) { throw 'Cut build failed' }
Write-Output $cut
