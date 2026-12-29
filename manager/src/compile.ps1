param([string]$ReferenceRoot, [string]$Beta11App, [string]$Output, [string]$SigningKeyPath)
$ErrorActionPreference='Stop'
$src=$PSScriptRoot
$w=Split-Path $src -Parent
if(!$ReferenceRoot){$ReferenceRoot=Join-Path $w 'lab'}
$dist=if($Output){$Output}else{Join-Path $w 'dist\CC皮肤'}
$null=New-Item -ItemType Directory -Path $dist -Force
$private=Join-Path $w '.local'
$null=New-Item -ItemType Directory -Path $private -Force
$cert=if($SigningKeyPath){(Resolve-Path -LiteralPath $SigningKeyPath).Path}else{Join-Path $private 'pack-signing.xml'}
$rsa=New-Object System.Security.Cryptography.RSACryptoServiceProvider 3072
$rsa.PersistKeyInCsp=$false
if(Test-Path -LiteralPath $cert){
 $rsa.FromXmlString([IO.File]::ReadAllText($cert))
} else {
 if(Test-Path -LiteralPath "$dist\Bridge.exe"){throw 'Never replace the signing identity without a migration'}
 [IO.File]::WriteAllText($cert,$rsa.ToXmlString($true))
}
$pub=$rsa.ToXmlString($false)
$rsa.Dispose()
$srcdata=([IO.File]::ReadAllText("$src\Bridge.cs.in")).Replace('@@PUBLIC@@',$pub)
[IO.File]::WriteAllText("$private\Bridge.cs",$srcdata,[Text.UTF8Encoding]::new($true))
$csc="$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /platform:x64 /optimize+ "/out:$dist\Bridge.exe" "$private\Bridge.cs"
if($LASTEXITCODE){throw 'Bridge'}
$versions=Get-Content -LiteralPath "$src\versions.json" -Raw -Encoding UTF8|ConvertFrom-Json
foreach($n in 8,9,11){
 $app=if($n -eq 11 -and $Beta11App){$Beta11App}else{Join-Path $ReferenceRoot "beta$n\Launcher\App"}
 foreach($lib in 'NightreignModLauncher.Core.dll','NightreignModLauncher.Infrastructure.dll','coreclr.dll'){
  if((Get-FileHash -LiteralPath "$app\$lib" -Algorithm SHA256).Hash -ne $versions."2.8.2-preview-$n".$lib){throw "Different reference $n $lib"}
 }
 $libs="System.Private.CoreLib System.Runtime System.Console System.Collections System.Text.Json NightreignModLauncher.Core NightreignModLauncher.Infrastructure System.IO System.Memory System.Runtime.Extensions System.Linq System.Text.Encoding.Extensions System.Text.RegularExpressions System.Security.Cryptography System.Diagnostics.Process System.ComponentModel.Primitives System.Threading System.Collections.Concurrent"
 $refs=$libs.Split(" ") | ForEach-Object {"/r:$app\$_.dll"}
 & $csc /nologo /noconfig /nostdlib /codepage:65001 /target:exe /optimize+ "/out:$dist\Import$n.dll" $refs "$src\Import.cs"
 if($LASTEXITCODE){throw 'Import'}
}

