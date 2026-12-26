$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$bin = Join-Path $root ".local\bin"
$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$refs = @(
    "/r:System.Numerics.dll", "/r:System.Web.Extensions.dll",
    "/r:$(Split-Path -Parent $csc)\netstandard.dll",
    "/r:$bin\System.Numerics.Vectors.dll",
    "/r:$bin\System.Text.Encoding.CodePages.dll",
    "/r:$bin\SoulsFormats.dll"
)
foreach ($name in @("cc_flver_build", "nr_flver_inspect", "mount", "verify_layer")) {
    & $csc /nologo @refs "/out:$bin\$name.exe" "$PSScriptRoot\$name.cs"
    if ($LASTEXITCODE -ne 0) { throw "Compilation failed for $name" }
    Copy-Item -LiteralPath "$PSScriptRoot\app.config" -Destination "$bin\$name.exe.config" -Force
}
