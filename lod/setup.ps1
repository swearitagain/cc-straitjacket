param(
    [string] $SourceBin = (Join-Path (Split-Path -Parent $PSScriptRoot) '.local\bin'),
    [string] $GameDir = 'C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING NIGHTREIGN\Game'
)
$ErrorActionPreference = 'Stop'
$bin = Join-Path $PSScriptRoot '.local\bin'
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$libs = @('SoulsFormats.dll','System.Numerics.Vectors.dll','System.Text.Encoding.CodePages.dll',
          'System.Memory.dll','System.Buffers.dll','System.Runtime.CompilerServices.Unsafe.dll')
foreach($name in $libs){
    $dst = Join-Path $bin $name
    $src = Join-Path $SourceBin $name
    if(-not (Test-Path -LiteralPath $dst)){
        Copy-Item -LiteralPath $src -Destination $dst
    }
}
$oodle='oo2core_9_win64.dll'
if(-not (Test-Path -LiteralPath (Join-Path $bin $oodle))){
    Copy-Item -LiteralPath (Join-Path $GameDir $oodle) -Destination $bin
}
$csc=Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$refs=@('/r:System.Numerics.dll','/r:System.Web.Extensions.dll',"/r:$(Split-Path -Parent $csc)\netstandard.dll",
        "/r:$bin\System.Numerics.Vectors.dll","/r:$bin\System.Text.Encoding.CodePages.dll","/r:$bin\SoulsFormats.dll")
& $csc /nologo /platform:x64 /optimize+ @refs "/out:$bin\MipTail.exe" (Join-Path $PSScriptRoot 'src\MipTail.cs')
if($LASTEXITCODE -ne 0) {throw 'Conversion helper compilation failed.'}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'src\app.config') -Destination "$bin\MipTail.exe.config" -Force
