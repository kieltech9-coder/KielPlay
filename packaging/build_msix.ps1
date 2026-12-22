[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$VlcRuntimeDirectory,

    [Parameter(Mandatory = $true)]
    [string]$FfmpegBinDirectory,

    [Parameter(Mandatory = $true)]
    [string]$NodeExecutablePath,

    [Parameter(Mandatory = $true)]
    [string]$FfmpegSourceNoticesDirectory,

    [Parameter(Mandatory = $true)]
    [string]$VlcSourceNoticesDirectory,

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
$FfmpegSourceNoticesDirectory = (
    Resolve-Path -LiteralPath $FfmpegSourceNoticesDirectory
).Path
$VlcSourceNoticesDirectory = (
    Resolve-Path -LiteralPath $VlcSourceNoticesDirectory
).Path
foreach ($noticeFile in @(
    (Join-Path $FfmpegSourceNoticesDirectory "README.txt"),
    (Join-Path $FfmpegSourceNoticesDirectory "FFMPEG-SOURCE-NOTICE-CANDIDATES.csv"),
    (Join-Path $FfmpegSourceNoticesDirectory "files")
)) {
    if (-not (Test-Path -LiteralPath $noticeFile)) {
        throw "Required FFmpeg notice-candidate input is missing: $noticeFile"
    }
}
foreach ($noticeFile in @(
    (Join-Path $VlcSourceNoticesDirectory "README.txt"),
    (Join-Path $VlcSourceNoticesDirectory "VLC-SOURCE-NOTICE-CANDIDATES.csv"),
    (Join-Path $VlcSourceNoticesDirectory "files")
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
$pythonBasePrefix = & $systemPython.Source -c "import sys; print(sys.base_prefix)"
if ($LASTEXITCODE -ne 0 -or -not $pythonBasePrefix) {
    throw "Could not determine the base installation directory for Python."
}
$pythonBasePrefix = $pythonBasePrefix.Trim()
$pythonLicense = Join-Path $pythonBasePrefix "LICENSE.txt"
if (-not (Test-Path -LiteralPath $pythonLicense)) {
    throw "The Python runtime license file is missing: $pythonLicense"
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
    $hostFxrPath = Join-Path $helperDirectory "hostfxr.dll"
    if (-not (Test-Path -LiteralPath $hostFxrPath -PathType Leaf)) {
        throw "The published .NET runtime is missing hostfxr.dll: $hostFxrPath"
    }
    $runtimeProductVersion = (Get-Item -LiteralPath $hostFxrPath).VersionInfo.ProductVersion
    if ($runtimeProductVersion -notmatch "^(\d+\.\d+\.\d+)") {
        throw "Could not determine the version from the published hostfxr.dll: $runtimeProductVersion"
    }
    $dotnetRuntimeVersion = $Matches[1]
    $dotnetRuntimeLicenseSource = Join-Path `
        $nugetRoot "microsoft.netcore.app.runtime.win-x64\$dotnetRuntimeVersion"
    foreach ($runtimeNoticeName in @(
        "LICENSE.TXT",
        "THIRD-PARTY-NOTICES.TXT"
    )) {
        if (-not (Test-Path -LiteralPath `
            (Join-Path $dotnetRuntimeLicenseSource $runtimeNoticeName) `
            -PathType Leaf)) {
            throw "The .NET runtime license file is missing: $runtimeNoticeName"
        }
    }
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
    $dotnetRuntimeLicenseDirectory = Join-Path `
        $packageDirectory "licenses\DotNetRuntime"
    New-Item -ItemType Directory -Path $dotnetRuntimeLicenseDirectory -Force | Out-Null
    foreach ($runtimeNoticeName in @(
        "LICENSE.TXT",
        "THIRD-PARTY-NOTICES.TXT"
    )) {
        Copy-Item -LiteralPath `
            (Join-Path $dotnetRuntimeLicenseSource $runtimeNoticeName) `
            -Destination $dotnetRuntimeLicenseDirectory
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
    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $buildPython @pyinstallerArguments
        $pyinstallerExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }
    if ($pyinstallerExitCode -ne 0) {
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
    $vlcLicenseDirectory = Join-Path $packageDirectory "licenses\VLC"
    New-Item -ItemType Directory -Path $vlcLicenseDirectory -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $stagedVlc "COPYING.txt") `
        -Destination (Join-Path $vlcLicenseDirectory "COPYING.txt")
    $vlcNoticeIndex = Import-Csv -LiteralPath (Join-Path `
        $VlcSourceNoticesDirectory "VLC-SOURCE-NOTICE-CANDIDATES.csv")
    $lgpl21Candidates = @(
        $vlcNoticeIndex | Where-Object {
            $_.source_archive -match "^additional/vlc-source-[^/]+\.tar\.gz$" -and
            $_.archive_path -ceq "COPYING.LIB"
        }
    )
    if ($lgpl21Candidates.Count -ne 1 -or
        $lgpl21Candidates[0].collected_path -notmatch "^files/[^/]+/COPYING\.LIB$") {
        throw "Expected one root COPYING.LIB from the pinned VLC source archive."
    }
    $vlcLgpl21Source = Join-Path $VlcSourceNoticesDirectory `
        ($lgpl21Candidates[0].collected_path -replace "/", "\")
    if (-not (Test-Path -LiteralPath $vlcLgpl21Source -PathType Leaf)) {
        throw "The pinned VLC LGPL-2.1 license text is missing: $vlcLgpl21Source"
    }
    Copy-Item -LiteralPath $vlcLgpl21Source `
        -Destination (Join-Path $vlcLicenseDirectory "COPYING.LIB")
    $nodeLicenseDirectory = Join-Path $packageDirectory "licenses\Node"
    New-Item -ItemType Directory -Path $nodeLicenseDirectory -Force | Out-Null
    Copy-Item -LiteralPath $nodeLicense -Destination $nodeLicenseDirectory
    & $buildPython `
        (Join-Path $PSScriptRoot "copy_dependency_licenses.py") `
        --output (Join-Path $packageDirectory "licenses\Python")
    if ($LASTEXITCODE -ne 0) {
        throw "Collecting Python dependency licenses failed."
    }
    $pythonRuntimeLicenseDirectory = Join-Path `
        $packageDirectory "licenses\PythonRuntime"
    New-Item -ItemType Directory -Path $pythonRuntimeLicenseDirectory -Force | Out-Null
    Copy-Item -LiteralPath $pythonLicense `
        -Destination (Join-Path $pythonRuntimeLicenseDirectory "LICENSE.txt")
    Copy-Item -LiteralPath (Join-Path $projectRoot "LICENSE") `
        -Destination $packageDirectory
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "THIRD_PARTY_NOTICES.txt") `
        -Destination (Join-Path $packageDirectory "THIRD-PARTY-NOTICES.txt")
    $ffmpegNoticeDestination = Join-Path `
        $packageDirectory "licenses\FFmpeg-Source-Candidates"
    New-Item -ItemType Directory -Path $ffmpegNoticeDestination -Force | Out-Null
    Copy-Item -Path (Join-Path $FfmpegSourceNoticesDirectory "*") `
        -Destination $ffmpegNoticeDestination -Recurse -Force
    $vlcNoticeDestination = Join-Path `
        $packageDirectory "licenses\VLC-Source-Candidates"
    New-Item -ItemType Directory -Path $vlcNoticeDestination -Force | Out-Null
    Copy-Item -Path (Join-Path $VlcSourceNoticesDirectory "*") `
        -Destination $vlcNoticeDestination -Recurse -Force
    Copy-Item -LiteralPath $manifestPath `
        -Destination (Join-Path $packageDirectory "AppxManifest.xml")

    $vcRuntimeFilePattern = '^(VCRUNTIME140(?:_1)?|MSVCP140(?:_1|_2|_codecvt_ids)?|ucrtbase|api-ms-win-crt-.+)\.dll$'
    $vcRuntimeFiles = @(
        Get-ChildItem -LiteralPath $packageDirectory -Filter "*.dll" `
            -File -Recurse |
            Where-Object { $_.Name -match $vcRuntimeFilePattern }
    )
    foreach ($vcRuntimeFile in $vcRuntimeFiles) {
        Remove-Item -LiteralPath $vcRuntimeFile.FullName -Force
    }

    $nativeDllInventory = Join-Path `
        $packageDirectory "licenses\NATIVE-DLL-INVENTORY.txt"
    $nativeDlls = Get-ChildItem -LiteralPath $packageDirectory `
        -Filter "*.dll" -File -Recurse |
        Sort-Object -Property FullName
    $nativeDllInventoryLines = @(
        "SHA-256 inventory of DLL files staged in this package."
        "This inventory identifies files; it does not determine license applicability."
        ""
    )
    foreach ($nativeDll in $nativeDlls) {
        $relativePath = $nativeDll.FullName.Substring(
            $packageDirectory.Length
        ).TrimStart("\")
        $digest = (Get-FileHash -LiteralPath $nativeDll.FullName `
            -Algorithm SHA256).Hash.ToLowerInvariant()
        $nativeDllInventoryLines += "$digest  $relativePath"
    }
    [System.IO.File]::WriteAllLines(
        $nativeDllInventory,
        $nativeDllInventoryLines,
        [System.Text.Encoding]::UTF8
    )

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
        "THIRD-PARTY-NOTICES.txt",
        "licenses\FFmpeg\LICENSE.txt",
        "licenses\VLC\COPYING.txt",
        "licenses\VLC\COPYING.LIB",
        "licenses\PythonRuntime\LICENSE.txt",
        "licenses\DotNetRuntime\LICENSE.TXT",
        "licenses\DotNetRuntime\THIRD-PARTY-NOTICES.TXT",
        "licenses\NATIVE-DLL-INVENTORY.txt",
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
        "licenses\FFmpeg-Source-Candidates\README.txt",
        "licenses\FFmpeg-Source-Candidates\FFMPEG-SOURCE-NOTICE-CANDIDATES.csv",
        "licenses\VLC-Source-Candidates\README.txt",
        "licenses\VLC-Source-Candidates\VLC-SOURCE-NOTICE-CANDIDATES.csv"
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
    $vclibsDependencyNode = $manifestXml.SelectSingleNode(
        "/m:Package/m:Dependencies/m:PackageDependency[@Name='Microsoft.VCLibs.140.00.UWPDesktop']",
        $namespaceManager
    )
    if ($null -eq $vclibsDependencyNode -or
        $vclibsDependencyNode.GetAttribute("MinVersion") -ne "14.0.33728.0" -or
        $vclibsDependencyNode.GetAttribute("Publisher") -ne
            "CN=Microsoft Corporation, O=Microsoft Corporation, L=Redmond, S=Washington, C=US") {
        throw "The MSIX does not declare the verified x64 VCLibs framework dependency."
    }
    $packagedVcRuntimeFiles = @(
        Get-ChildItem -LiteralPath $verificationDirectory -Filter "*.dll" `
            -File -Recurse |
            Where-Object { $_.Name -match $vcRuntimeFilePattern }
    )
    if ($packagedVcRuntimeFiles.Count -gt 0) {
        $runtimePaths = $packagedVcRuntimeFiles |
            ForEach-Object {
                $_.FullName.Substring($verificationDirectory.Length).TrimStart("\")
            }
        throw "App-local VC runtime files remain in the MSIX: $($runtimePaths -join ', ')"
    }
    if (Get-ChildItem -LiteralPath $verificationDirectory -Filter "cookies.txt" `
        -File -Recurse -ErrorAction SilentlyContinue) {
        throw "A cookies.txt file was unexpectedly included in the MSIX."
    }
    if (Test-Path -LiteralPath (Join-Path $verificationDirectory "vlc\uninstall.exe")) {
        throw "The VLC uninstaller was unexpectedly included in the MSIX."
    }

    $pythonDistributionJson = & $buildPython -c `
        "import importlib.metadata as m, json; print(json.dumps([{'name': d.metadata.get('Name', ''), 'version': d.version, 'license_expression': d.metadata.get('License-Expression', ''), 'license_classifiers': [c for c in (d.metadata.get_all('Classifier') or []) if c.startswith('License ::')]} for d in m.distributions()], sort_keys=True))"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not capture installed Python distribution metadata."
    }
    $pythonDistributions = @(
        ConvertFrom-Json -InputObject ($pythonDistributionJson -join [Environment]::NewLine)
    )
    $pyInstallerDistribution = $pythonDistributions |
        Where-Object { $_.name -ieq "PyInstaller" } |
        Select-Object -First 1
    $pysideDistribution = $pythonDistributions |
        Where-Object { $_.name -ieq "PySide6" } |
        Select-Object -First 1
    $shibokenDistribution = $pythonDistributions |
        Where-Object { $_.name -ieq "shiboken6" } |
        Select-Object -First 1
    foreach ($requiredDistribution in @(
        $pyInstallerDistribution,
        $pysideDistribution,
        $shibokenDistribution
    )) {
        if ($null -eq $requiredDistribution) {
            throw "Required Python component metadata is missing from the build environment."
        }
    }
    $ffmpegVersionLines = & $ffmpegPath -version 2>&1
    if ($LASTEXITCODE -ne 0 -or -not $ffmpegVersionLines) {
        throw "Could not read the FFmpeg version from the packaged build input."
    }
    $ffmpegVersion = ($ffmpegVersionLines | Select-Object -First 1).ToString().Trim()
    $vlcVersion = (Get-Item -LiteralPath `
        (Join-Path $VlcRuntimeDirectory "libvlc.dll")).VersionInfo.ProductVersion
    if (-not $vlcVersion) {
        $vlcVersion = "Not embedded in libvlc.dll PE version metadata"
    }
    $peVersionRows = foreach ($packageFile in Get-ChildItem `
        -LiteralPath $verificationDirectory -File -Recurse |
        Where-Object { $_.Extension -in @(".dll", ".exe", ".pyd") }) {
        $fileVersionInfo = $packageFile.VersionInfo
        [PSCustomObject]@{
            package_path = $packageFile.FullName.Substring(
                $verificationDirectory.Length
            ).TrimStart("\").Replace("\", "/")
            file_version = $fileVersionInfo.FileVersion
            product_version = $fileVersionInfo.ProductVersion
            company_name = $fileVersionInfo.CompanyName
            original_filename = $fileVersionInfo.OriginalFilename
        }
    }
    $peVersionsPath = Join-Path $workDirectory "MSIX-PE-FILE-VERSIONS.csv"
    $peVersionRows | Export-Csv -LiteralPath $peVersionsPath `
        -NoTypeInformation -Encoding UTF8
    $buildMetadataPath = Join-Path $workDirectory "MSIX-BUILD-COMPONENTS.json"
    $componentBuildMetadata = [ordered]@{
        source_commit = $env:KIELPLAY_SOURCE_COMMIT
        source_workflow_runs = [ordered]@{
            ffmpeg = $env:FFMPEG_RUN_ID
            vlc = $env:VLC_RUN_ID
        }
        versions = @(
            [ordered]@{
                name = "KielPlay"
                version = $identityNode.GetAttribute("Version")
                evidence = "MSIX AppxManifest identity"
            },
            [ordered]@{
                name = "FFmpeg"
                version = $ffmpegVersion
                evidence = "ffmpeg.exe -version output"
            },
            [ordered]@{
                name = "VLC"
                version = $vlcVersion
                evidence = "libvlc.dll PE product version"
            },
            [ordered]@{
                name = "CPython"
                version = $pythonVersion.Trim()
                evidence = "MSIX build interpreter"
            },
            [ordered]@{
                name = "PyInstaller"
                version = $pyInstallerDistribution.version
                evidence = "installed distribution metadata"
            },
            [ordered]@{
                name = "PySide6"
                version = $pysideDistribution.version
                evidence = "installed distribution metadata"
            },
            [ordered]@{
                name = "shiboken6"
                version = $shibokenDistribution.version
                evidence = "installed distribution metadata"
            },
            [ordered]@{
                name = "Node.js"
                version = $nodeVersion.Trim()
                evidence = "node.exe --version output"
            },
            [ordered]@{
                name = ".NET runtime"
                version = $dotnetRuntimeVersion
                evidence = "hostfxr.dll PE product version"
            },
            [ordered]@{
                name = "Microsoft.Web.WebView2"
                version = "1.0.4370.26"
                evidence = "pinned NuGet package path"
            },
            [ordered]@{
                name = "Microsoft.VCLibs.140.00.UWPDesktop"
                version = $vclibsDependencyNode.GetAttribute("MinVersion")
                evidence = "MSIX framework dependency minimum version"
            }
        )
        build_environment_distributions = $pythonDistributions
        build_environment_disclaimer = "Installed distribution versions and license metadata are build-environment evidence, not proof that every listed distribution is present in the MSIX. Consult the package-file inventory and exact source matches."
    }
    [System.IO.File]::WriteAllText(
        $buildMetadataPath,
        ($componentBuildMetadata | ConvertTo-Json -Depth 10),
        [System.Text.Encoding]::UTF8
    )
    $sourceRoots = @(
        "FFmpeg-runtime=$FfmpegBinDirectory",
        "FFmpeg-license=$ffmpegLicense",
        "FFmpeg-notices=$FfmpegSourceNoticesDirectory",
        "VLC-runtime=$VlcRuntimeDirectory",
        "VLC-notices=$VlcSourceNoticesDirectory",
        "Python-runtime=$pythonBasePrefix",
        "Python-packages=$(Join-Path $venvDirectory 'Lib\site-packages')",
        "Node.js=$NodeExecutablePath",
        "WebView-host=$helperDirectory",
        "DotNet-runtime-package=$dotnetRuntimeLicenseSource",
        "WebView2-package=$webView2LicenseSource",
        "PyInstaller-output=$packageSource"
    )
    $inventoryArguments = @(
        (Join-Path $PSScriptRoot "create_msix_component_inventory.py"),
        "--msix", $msixPath,
        "--inventory-csv", (Join-Path $outputDirectory "MSIX-PACKAGE-FILE-INVENTORY.csv"),
        "--component-json", (Join-Path $outputDirectory "MSIX-COMPONENT-INVENTORY.json"),
        "--build-metadata-json", $buildMetadataPath,
        "--pe-versions-csv", $peVersionsPath
    )
    foreach ($sourceRoot in $sourceRoots) {
        $inventoryArguments += @("--source-root", $sourceRoot)
    }
    & $buildPython @inventoryArguments
    if ($LASTEXITCODE -ne 0) {
        throw "Creating the exact MSIX component inventory failed."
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
