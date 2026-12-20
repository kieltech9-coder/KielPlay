[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$VlcRuntimeDirectory,

    [Parameter(Mandatory = $true)]
    [string]$FfmpegBinDirectory,

    [Parameter(Mandatory = $true)]
    [string]$NodeExecutablePath,

    [Parameter(Mandatory = $true)]
    [string]$FfmpegContribNoticesDirectory,

    [Parameter(Mandatory = $true)]
    [string]$VlcContribNoticesDirectory,

    [string]$MakeAppxPath,

    [string]$OutputDirectory
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$manifestPath = Join-Path $PSScriptRoot "Package.appxmanifest"
$systemPython = Get-Command python -ErrorAction Stop
$dotnetCommand = Get-Command dotnet -ErrorAction Stop

if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $projectRoot "artifacts\msix"
}

$VlcRuntimeDirectory = (Resolve-Path -LiteralPath $VlcRuntimeDirectory).Path
$FfmpegBinDirectory = (Resolve-Path -LiteralPath $FfmpegBinDirectory).Path
$NodeExecutablePath = (Resolve-Path -LiteralPath $NodeExecutablePath).Path
$FfmpegContribNoticesDirectory = (
    Resolve-Path -LiteralPath $FfmpegContribNoticesDirectory
).Path
$VlcContribNoticesDirectory = (
    Resolve-Path -LiteralPath $VlcContribNoticesDirectory
).Path
foreach ($noticeFile in @(
    (Join-Path $FfmpegContribNoticesDirectory "README.txt"),
    (Join-Path $FfmpegContribNoticesDirectory "FFMPEG-SOURCE-NOTICE-CANDIDATES.csv"),
    (Join-Path $FfmpegContribNoticesDirectory "files")
)) {
    if (-not (Test-Path -LiteralPath $noticeFile)) {
        throw "Required FFmpeg notice-candidate input is missing: $noticeFile"
    }
}
foreach ($noticeFile in @(
    (Join-Path $VlcContribNoticesDirectory "README.txt"),
    (Join-Path $VlcContribNoticesDirectory "VLC-CONTRIB-NOTICE-CANDIDATES.csv"),
    (Join-Path $VlcContribNoticesDirectory "files")
)) {
    if (-not (Test-Path -LiteralPath $noticeFile)) {
        throw "Required VLC notice-candidate input is missing: $noticeFile"
    }
}
$ffmpegPath = Join-Path $FfmpegBinDirectory "ffmpeg.exe"
$ffprobePath = Join-Path $FfmpegBinDirectory "ffprobe.exe"
$ffmpegLicense = Join-Path (Split-Path $FfmpegBinDirectory -Parent) "LICENSE.txt"
$nodeLicense = Join-Path $PSScriptRoot "licenses\Node-v24.13.1-LICENSE.txt"

foreach ($requiredPath in @(
    (Join-Path $VlcRuntimeDirectory "libvlc.dll"),
    (Join-Path $VlcRuntimeDirectory "libvlccore.dll"),
    (Join-Path $VlcRuntimeDirectory "plugins"),
    $ffmpegPath,
    $ffprobePath,
    $ffmpegLicense,
    $nodeLicense,
    (Join-Path $projectRoot "LICENSE"),
    (Join-Path $projectRoot "packaging\THIRD_PARTY_NOTICES.txt"),
    (Join-Path $projectRoot "icon.ico"),
    (Join-Path $projectRoot "kielplay.jpg")
)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required packaging input is missing: $requiredPath"
    }
}

$nodeVersion = & $NodeExecutablePath --version
if ($LASTEXITCODE -ne 0 -or $nodeVersion.Trim() -ne "v24.13.1") {
    throw "Node.js v24.13.1 is required; found $nodeVersion"
}

$makeAppx = $MakeAppxPath
if (-not $makeAppx) {
    $makeAppxCommand = Get-Command MakeAppx.exe -ErrorAction SilentlyContinue
    if ($makeAppxCommand) {
        $makeAppx = $makeAppxCommand.Source
    } else {
        $sdkRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
        if (Test-Path -LiteralPath $sdkRoot) {
            $sdkTool = Get-ChildItem -LiteralPath $sdkRoot -Filter MakeAppx.exe `
                -File -Recurse -ErrorAction SilentlyContinue |
                Sort-Object -Property FullName -Descending |
                Select-Object -First 1
            if ($sdkTool) {
                $makeAppx = $sdkTool.FullName
            }
        }
    }
}
if (-not $makeAppx -or -not (Test-Path -LiteralPath $makeAppx)) {
    throw "MakeAppx.exe is required. Install the Windows SDK or pass -MakeAppxPath."
}

$pythonVersion = & $systemPython.Source --version
if ($pythonVersion -notmatch "Python 3\.12\.") {
    throw "The MSIX build currently requires Python 3.12; found $pythonVersion"
}

$venvDirectory = Join-Path $projectRoot ".venv-msix"
$buildPython = Join-Path $venvDirectory "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $buildPython)) {
    & $systemPython.Source -m venv $venvDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Creating the isolated MSIX build environment failed."
    }
}
$dependencyFiles = @(
    (Join-Path $projectRoot "requirements-msix.txt"),
    (Join-Path $projectRoot "requirements-build.txt")
)
& $buildPython -m pip install --disable-pip-version-check -r $dependencyFiles[0] -r $dependencyFiles[1]
if ($LASTEXITCODE -ne 0) {
    throw "Installing the pinned MSIX build dependencies failed."
}
& $buildPython -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "The pinned PyInstaller dependency is unavailable."
}

$mediaToolValidator = Join-Path $PSScriptRoot "validate_media_tools.py"
& $buildPython $mediaToolValidator `
    --ffmpeg $ffmpegPath `
    --ffprobe $ffprobePath `
    --project-root $projectRoot
if ($LASTEXITCODE -ne 0) {
    throw "The supplied FFmpeg/ffprobe pair failed validation."
}
$version = "1.0.0.0"
$outputDirectory = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
$msixPath = Join-Path $outputDirectory "KielPlay-$version-x64.msix"
if (Test-Path -LiteralPath $msixPath) {
    throw "Output already exists; move it or choose another output directory: $msixPath"
}

$workDirectory = Join-Path $env:TEMP ("KielPlay-MSIX-" + [guid]::NewGuid().ToString("N"))
$distDirectory = Join-Path $workDirectory "dist"
$workPath = Join-Path $workDirectory "pyinstaller"
$helperDirectory = Join-Path $workDirectory "webview-host"
$packageDirectory = Join-Path $workDirectory "package"
New-Item -ItemType Directory -Path $workDirectory | Out-Null
New-Item -ItemType Directory -Path $packageDirectory | Out-Null

$completed = $false
try {
    & $dotnetCommand.Source publish `
        (Join-Path $projectRoot "youtube_webview\YoutubeWebViewHost.csproj") `
        --configuration Release `
        --runtime win-x64 `
        --self-contained true `
        --output $helperDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Publishing the WebView host failed."
    }

    $nugetRootOutput = & $dotnetCommand.Source nuget locals global-packages --list
    $nugetRoot = ($nugetRootOutput -replace "^global-packages:\s*", "").Trim()
    $webView2LicenseSource = Join-Path $nugetRoot `
        "microsoft.web.webview2\1.0.4370.26"
    $webView2LicenseDirectory = Join-Path `
        $packageDirectory "licenses\Microsoft.Web.WebView2"
    New-Item -ItemType Directory -Path $webView2LicenseDirectory -Force | Out-Null
    foreach ($noticeName in @("LICENSE.txt", "NOTICE.txt")) {
        $noticePath = Join-Path $webView2LicenseSource $noticeName
        if (-not (Test-Path -LiteralPath $noticePath)) {
            throw "WebView2 license file is missing: $noticePath"
        }
        Copy-Item -LiteralPath $noticePath -Destination $webView2LicenseDirectory
    }

    $pyinstallerArguments = @(
        "-m", "PyInstaller",
        "--noconfirm",
        "--onedir",
        "--windowed",
        "--name", "KielPlay",
        "--icon", (Join-Path $projectRoot "icon.ico"),
        "--contents-directory", ".",
        "--distpath", $distDirectory,
        "--workpath", $workPath,
        "--specpath", $workPath,
        "--hidden-import", "vlc",
        "--add-data", "$(Join-Path $projectRoot 'kielplay.jpg');.",
        "--add-data", "$(Join-Path $projectRoot 'icon.ico');.",
        "--add-data", "$helperDirectory;youtube_webview\publish",
        (Join-Path $projectRoot "app.py")
    )
    & $buildPython @pyinstallerArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Building the KielPlay executable with PyInstaller failed."
    }

    $packageSource = Join-Path $distDirectory "KielPlay"
    Copy-Item -Path (Join-Path $packageSource "*") `
        -Destination $packageDirectory -Recurse -Force
    Copy-Item -Path $VlcRuntimeDirectory `
        -Destination (Join-Path $packageDirectory "vlc") -Recurse
    $stagedVlc = Join-Path $packageDirectory "vlc"
    $stagedPlugins = Join-Path $stagedVlc "plugins"
    $pluginCache = Join-Path $stagedPlugins "plugins.dat"
    if (Test-Path -LiteralPath $pluginCache) {
        Remove-Item -LiteralPath $pluginCache -Force
    }
    $vlcCacheGenerator = Join-Path $stagedVlc "vlc-cache-gen.exe"
    if (Test-Path -LiteralPath $vlcCacheGenerator) {
        Remove-Item -LiteralPath $vlcCacheGenerator -Force
    }
    $vlcUninstallLog = Join-Path $stagedVlc "uninstall.log"
    if (Test-Path -LiteralPath $vlcUninstallLog) {
        Remove-Item -LiteralPath $vlcUninstallLog -Force
    }
    $vlcUninstaller = Join-Path $stagedVlc "uninstall.exe"
    if (Test-Path -LiteralPath $vlcUninstaller) {
        Remove-Item -LiteralPath $vlcUninstaller -Force
    }
    $vlcValidator = Join-Path $PSScriptRoot "validate_vlc_runtime.py"
    & $buildPython $vlcValidator --runtime-dir $stagedVlc
    if ($LASTEXITCODE -ne 0) {
        throw "The staged VLC runtime failed validation."
    }
    if (Test-Path -LiteralPath $pluginCache) {
        Remove-Item -LiteralPath $pluginCache -Force
    }

    Get-ChildItem -LiteralPath $FfmpegBinDirectory -File |
        Where-Object { $_.Name -eq "ffmpeg.exe" -or $_.Name -eq "ffprobe.exe" -or $_.Extension -eq ".dll" } |
        Copy-Item -Destination $packageDirectory
    Copy-Item -LiteralPath $NodeExecutablePath `
        -Destination (Join-Path $packageDirectory "node.exe")

    $licenseDirectory = Join-Path $packageDirectory "licenses\FFmpeg"
    New-Item -ItemType Directory -Path $licenseDirectory -Force | Out-Null
    Copy-Item -LiteralPath $ffmpegLicense -Destination $licenseDirectory
    $nodeLicenseDirectory = Join-Path $packageDirectory "licenses\Node"
    New-Item -ItemType Directory -Path $nodeLicenseDirectory -Force | Out-Null
    Copy-Item -LiteralPath $nodeLicense -Destination $nodeLicenseDirectory
    & $buildPython `
        (Join-Path $PSScriptRoot "copy_dependency_licenses.py") `
        --output (Join-Path $packageDirectory "licenses\Python")
    if ($LASTEXITCODE -ne 0) {
        throw "Collecting Python dependency licenses failed."
    }
    Copy-Item -LiteralPath (Join-Path $projectRoot "LICENSE") `
        -Destination $packageDirectory
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "THIRD_PARTY_NOTICES.txt") `
        -Destination $packageDirectory
    $ffmpegNoticeDestination = Join-Path `
        $packageDirectory "licenses\FFmpeg-Contrib-Candidates"
    New-Item -ItemType Directory -Path $ffmpegNoticeDestination -Force | Out-Null
    Copy-Item -Path (Join-Path $FfmpegContribNoticesDirectory "*") `
        -Destination $ffmpegNoticeDestination -Recurse -Force
    $vlcNoticeDestination = Join-Path `
        $packageDirectory "licenses\VLC-Contrib-Candidates"
    New-Item -ItemType Directory -Path $vlcNoticeDestination -Force | Out-Null
    Copy-Item -Path (Join-Path $VlcContribNoticesDirectory "*") `
        -Destination $vlcNoticeDestination -Recurse -Force
    Copy-Item -LiteralPath $manifestPath `
        -Destination (Join-Path $packageDirectory "AppxManifest.xml")

    $assetDirectory = Join-Path $packageDirectory "Assets"
    & $buildPython `
        (Join-Path $PSScriptRoot "generate_store_assets.py") `
        --source (Join-Path $projectRoot "icon.ico") `
        --output $assetDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Generating the Store logo assets failed."
    }

    & $makeAppx pack /d $packageDirectory /p $msixPath
    if ($LASTEXITCODE -ne 0) {
        throw "MakeAppx failed to create the MSIX package."
    }
    $verificationDirectory = Join-Path $workDirectory "unpacked"
    & $makeAppx unpack /p $msixPath /d $verificationDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "MakeAppx could not unpack the generated MSIX package."
    }

    foreach ($requiredPackageFile in @(
        "AppxManifest.xml",
        "KielPlay.exe",
        "vlc\libvlc.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        "node.exe",
        "youtube_webview\publish\YoutubeWebViewHost.exe",
        "LICENSE",
        "THIRD_PARTY_NOTICES.txt",
        "licenses\FFmpeg\LICENSE.txt",
        "licenses\Node\Node-v24.13.1-LICENSE.txt"
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $verificationDirectory $requiredPackageFile))) {
            throw "Required file is missing from the MSIX: $requiredPackageFile"
        }
    }
    foreach ($requiredEjsScript in @(
        "yt_dlp_ejs\yt\solver\core.min.js",
        "yt_dlp_ejs\yt\solver\lib.min.js"
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $verificationDirectory $requiredEjsScript))) {
            throw "Required yt-dlp EJS script is missing from the MSIX: $requiredEjsScript"
        }
    }
    foreach ($requiredNoticeFile in @(
        "licenses\FFmpeg-Contrib-Candidates\README.txt",
        "licenses\FFmpeg-Contrib-Candidates\FFMPEG-SOURCE-NOTICE-CANDIDATES.csv",
        "licenses\VLC-Contrib-Candidates\README.txt",
        "licenses\VLC-Contrib-Candidates\VLC-CONTRIB-NOTICE-CANDIDATES.csv"
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $verificationDirectory $requiredNoticeFile))) {
            throw "Required notice-candidate file is missing from the MSIX: $requiredNoticeFile"
        }
    }
    $manifestXml = [xml](Get-Content -LiteralPath `
        (Join-Path $verificationDirectory "AppxManifest.xml") -Raw)
    $namespaceManager = New-Object System.Xml.XmlNamespaceManager($manifestXml.NameTable)
    $namespaceManager.AddNamespace(
        "m",
        "http://schemas.microsoft.com/appx/manifest/foundation/windows10"
    )
    $identityNode = $manifestXml.SelectSingleNode(
        "/m:Package/m:Identity",
        $namespaceManager
    )
    if ($null -eq $identityNode -or
        $identityNode.GetAttribute("Name") -ne "KielTech.KielPlay" -or
        $identityNode.GetAttribute("Publisher") -ne "CN=9E21755C-5A1F-4788-9973-539B412589BF") {
        throw "The generated MSIX identity does not match the Partner Center identity."
    }
    if (Get-ChildItem -LiteralPath $verificationDirectory -Filter "cookies.txt" `
        -File -Recurse -ErrorAction SilentlyContinue) {
        throw "A cookies.txt file was unexpectedly included in the MSIX."
    }
    if (Test-Path -LiteralPath (Join-Path $verificationDirectory "vlc\uninstall.exe")) {
        throw "The VLC uninstaller was unexpectedly included in the MSIX."
    }
    $completed = $true
} finally {
    if ($completed -and (Test-Path -LiteralPath $workDirectory)) {
        $cleaned = $false
        for ($attempt = 1; $attempt -le 3 -and -not $cleaned; $attempt++) {
            try {
                Remove-Item -LiteralPath $workDirectory -Recurse -Force
                $cleaned = $true
            } catch {
                if ($attempt -lt 3) {
                    Start-Sleep -Seconds 1
                } else {
                    Write-Warning "The MSIX was validated, but temporary build files could not be removed from ${workDirectory}: $($_.Exception.Message)"
                }
            }
        }
    } else {
        Write-Warning "Build files were kept for diagnosis at $workDirectory"
    }
}

Write-Host "Validated MSIX: $msixPath"
