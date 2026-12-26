$ErrorActionPreference='Stop'
$src=$PSScriptRoot
$w=Split-Path $src -Parent
$dist=Join-Path $w 'dist\CC皮肤'
$null=New-Item -ItemType Directory -Path $dist -Force
$private=Join-Path $w '.local'
$null=New-Item -ItemType Directory -Path $private -Force
$cert=Join-Path $private 'pack-signing.xml'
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
foreach($n in 8,9){
 $app=Join-Path $w "lab\beta$n\Launcher\App"
 $libs="System.Private.CoreLib System.Runtime System.Console System.Collections System.Text.Json NightreignModLauncher.Core NightreignModLauncher.Infrastructure System.IO System.Memory System.Runtime.Extensions System.Linq System.Text.Encoding.Extensions System.Text.RegularExpressions System.Security.Cryptography System.Diagnostics.Process System.ComponentModel.Primitives System.Threading System.Collections.Concurrent"
 $refs=$libs.Split(" ") | ForEach-Object {"/r:$app\$_.dll"}
 & $csc /nologo /noconfig /nostdlib /codepage:65001 /target:exe /optimize+ "/out:$dist\Import$n.dll" $refs "$src\Import.cs"
 if($LASTEXITCODE){throw 'Import'}
}

