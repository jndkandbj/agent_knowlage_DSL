# Windows PowerShell 5.1 or PowerShell 7. Run from any directory.
# Offline inputs next to Lattice: .work\python (CPython 3.13.12 embedded x64)
# and .work\webview (extracted Microsoft.Web.WebView2 1.0.3537.50 NuGet).
# Supply -SitePackages for a different local installation of pypdf 6.21.4.
[CmdletBinding()]
param(
    [switch]$Zip,
    [switch]$SideBySide,
    [string]$SitePackages = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (!$SitePackages) {
    $SitePackages = Join-Path (Join-Path $PSScriptRoot '..') '.work\site-packages'
}

$root = [IO.Directory]::GetParent($PSScriptRoot).FullName
$work = Join-Path $root '.work'
$target = Join-Path $root 'Lattice-Windows'
if ($SideBySide) { $target = Join-Path $root 'Lattice-Windows-v0.3' }
$archive = Join-Path $root 'Lattice-Windows-x64.zip'
$sdk = Join-Path $work 'webview'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'

function Assert-PlainPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing link or junction: $Path"
    }
}

Assert-PlainPath $work
Assert-PlainPath $PSScriptRoot
if (Test-Path -LiteralPath $target) {
    Assert-PlainPath $target
    if (!(Test-Path -LiteralPath "$target\Lattice.exe" -PathType Leaf) -or
        !(Test-Path -LiteralPath "$target\app\app.py" -PathType Leaf)) {
        throw "The output folder already exists and is not a Lattice build: $target"
    }
}
if ($Zip -and (Test-Path -LiteralPath $archive)) {
    Assert-PlainPath $archive
    if (!(Test-Path -LiteralPath $archive -PathType Leaf)) { throw "Expected a file: $archive" }
}

# Stage a new tree so source deletions cannot leave stale files in a release.
# Only the explicitly selected code, static assets and licenses are shipped.
$stage = Join-Path $work ('lattice-' + [Guid]::NewGuid().ToString('N'))
$package = Join-Path $stage 'Lattice-Windows'
$runtime = Join-Path $package 'runtime'
$app = Join-Path $package 'app'
$licenses = Join-Path $package 'licenses'
$null = New-Item -ItemType Directory -Path $stage
foreach ($folder in @($package, $runtime, $app, "$app\web", $licenses)) {
    $null = [IO.Directory]::CreateDirectory($folder)
}
function Copy-LatticeFiles([string]$From, [string]$To, [string[]]$Extensions, [switch]$Tree) {
    Assert-PlainPath $From
    foreach ($item in Get-ChildItem -LiteralPath $From) {
        if ($item.PSIsContainer) {
            if ($Tree -and $item.Name -ne '__pycache__') {
                $child = Join-Path $To $item.Name
                $null = [IO.Directory]::CreateDirectory($child)
                Copy-LatticeFiles $item.FullName $child $Extensions -Tree
            }
        } elseif (!$Extensions -or $item.Extension -in $Extensions) {
            Assert-PlainPath $item.FullName
            [IO.File]::Copy($item.FullName, (Join-Path $To $item.Name))
        }
    }
}

$core = "$sdk\lib\net462\Microsoft.Web.WebView2.Core.dll"
$forms = "$sdk\lib\net462\Microsoft.Web.WebView2.WinForms.dll"
foreach ($dll in @($core, $forms, "$sdk\runtimes\win-x64\native\WebView2Loader.dll")) {
    Copy-Item -LiteralPath $dll -Destination $package
}
& $csc /nologo /codepage:65001 /target:winexe /optimize+ /platform:x64 `
    "/out:$package\Lattice.exe" "/win32icon:$PSScriptRoot\assets\Lattice.ico" `
    "/reference:$core" "/reference:$forms" /reference:System.Windows.Forms.dll `
    /reference:System.Drawing.dll "$PSScriptRoot\Desktop.cs"
if ($LASTEXITCODE -ne 0) { throw "C# compiler failed ($LASTEXITCODE)" }

Copy-LatticeFiles "$work\python" $runtime -Tree
[IO.File]::WriteAllLines("$runtime\python313._pth", [string[]]@('python313.zip', '.', '..\app'), [Text.Encoding]::ASCII)
$null = [IO.Directory]::CreateDirectory("$runtime\pypdf")
Copy-LatticeFiles "$SitePackages\pypdf" "$runtime\pypdf" @('.py', '.typed') -Tree
Copy-LatticeFiles $PSScriptRoot $app @('.py')
Copy-LatticeFiles "$PSScriptRoot\web" "$app\web" @('.js', '.css', '.html', '.svg') -Tree
Copy-LatticeFiles $PSScriptRoot $package @('.md')
Copy-LatticeFiles "$PSScriptRoot\examples" "$app\examples" @('.py', '.md', '.zip') -Tree
Copy-LatticeFiles "$PSScriptRoot\licenses" $licenses -Tree
Copy-Item -LiteralPath "$sdk\LICENSE.txt" -Destination "$licenses\webview2.txt"
Copy-Item -LiteralPath "$sdk\NOTICE.txt" -Destination "$licenses\webview2-notice.txt"
Copy-Item -LiteralPath "$SitePackages\pypdf-6.21.4.dist-info\licenses\LICENSE" -Destination "$licenses\pypdf.txt"

& "$runtime\python.exe" -B -X utf8 -c "import app, pypdf, sys; assert app.WEB.joinpath('index.html').is_file(); assert sys.version_info[:2] == (3, 13) and pypdf.__version__ == '6.21.4'"
if ($LASTEXITCODE -ne 0) { throw 'Packaged runtime check failed' }
if ($Zip) {
    # zipfile uses portable forward slashes even under Windows PowerShell 5.
    & "$runtime\python.exe" -B -X utf8 -m zipfile -c "$stage\release.zip" $package
    if ($LASTEXITCODE -ne 0) { throw 'Archive creation failed' }
    & "$runtime\python.exe" -B -X utf8 -c "import zipfile, sys; z = zipfile.ZipFile(sys.argv[1]); assert z.testzip() is None and 'Lattice-Windows/Lattice.exe' in z.namelist()" "$stage\release.zip"
    if ($LASTEXITCODE -ne 0) { throw 'Archive check failed' }
}

# Never delete an earlier build or merge a new package into an existing tree.
# Keep previous files under this unique staging directory for recovery.
$backup = Join-Path $stage 'previous'
if ([IO.Directory]::Exists($target)) {
    [IO.Directory]::Move($target, $backup)
    Write-Output "Previous package retained in $backup"
}
try {
    [IO.Directory]::Move($package, $target)
} catch {
    if ([IO.Directory]::Exists($backup) -and ![IO.Directory]::Exists($target)) {
        [IO.Directory]::Move($backup, $target)
    }
    throw
}
Write-Output "Built $target\Lattice.exe"
if ($Zip) {
    if ([IO.File]::Exists($archive)) {
        [IO.File]::Replace("$stage\release.zip", $archive, "$stage\previous.zip")
    } else {
        [IO.File]::Move("$stage\release.zip", $archive)
    }
    Write-Output "Created $archive"
}
