<#
Checks a SIRR release folder on a Windows computer without internet, from the files to
the full test suite, and writes what it found to check-results\ next to this script.

    check-windows.cmd [-Target DIR] [-Python PATH]

1. Checks the SHA-256 of every file against SHA256SUMS.txt and the bundle's .sha256.
2. Installs the Windows package (its install.ps1, as install.cmd does) and the VS Code extension (when "code" is found).
3. Installs the offline bundle into -Target (default C:\sirr-test; an earlier installation
   there is removed first) with install-windows.cmd.
4. Runs the full test suite as continuous integration runs it: every test except the timing
   tests in parallel, then the timing tests alone (the failed ones once more if any fail).
5. Writes check-results\report.txt: the versions, the Python, the Kaitai Struct compiler,
   the skipped tests by reason, the failed tests, and the verdict.

Nothing is pushed anywhere. Bring the check-results folder back when something fails.
#>
param(
    [string]$Target = "C:\sirr-test",
    [string]$Python = ""
)
$ErrorActionPreference = "Continue"
$Here = $PSScriptRoot
$Results = Join-Path $Here "check-results"
$Report = Join-Path $Results "report.txt"
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

if (Test-Path $Results) { Remove-Item $Results -Recurse -Force }
New-Item -ItemType Directory -Path $Results | Out-Null
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$Problems = New-Object System.Collections.Generic.List[string]

function Note([string]$Text) {
    Write-Host $Text
    [IO.File]::AppendAllText($Report, "$Text`r`n", $Utf8)
}

function Step([string]$Title) {
    Note ""
    Note "== $Title"
}

function Problem([string]$Text) {
    $Problems.Add($Text)
    Write-Host "PROBLEM: $Text" -ForegroundColor Red
    [IO.File]::AppendAllText($Report, "PROBLEM: $Text`r`n", $Utf8)
}

function Invoke-Logged([string]$Log, [string]$Program, [string[]]$Arguments) {
    # Runs a program, shows its output and writes it to $Log; returns its exit code.
    $writer = New-Object System.IO.StreamWriter($Log, $false, $Utf8)
    try {
        & $Program @Arguments 2>&1 | ForEach-Object {
            $line = "$_"
            Write-Host $line
            $writer.WriteLine($line)
        }
        return $LASTEXITCODE
    } finally {
        $writer.Close()
    }
}

function Expand-Fresh([string]$Archive) {
    # Extracts into a new temporary folder; returns the archive's single top folder (or the folder).
    $folder = Join-Path ([IO.Path]::GetTempPath()) ("sirr-check-" + [Guid]::NewGuid())
    Expand-Archive -Path $Archive -DestinationPath $folder
    $top = @(Get-ChildItem $folder)
    if ($top.Count -eq 1 -and $top[0].PSIsContainer) { return $top[0].FullName }
    return $folder
}

Note "SIRR check, $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Note "Folder: $Here"
Note "Windows: $([Environment]::OSVersion.VersionString)"

# ---------------------------------------------------------------- 1. files
Step "1. Files"
$Expected = @{}
$Sums = Join-Path $Here "SHA256SUMS.txt"
if (-not (Test-Path $Sums)) { Problem "SHA256SUMS.txt is missing" }
else {
    foreach ($line in Get-Content $Sums) {
        if ($line -match '^([0-9a-fA-F]{64})\s+\*?(.+)$') { $Expected[$Matches[2].Trim()] = $Matches[1] }
    }
}
foreach ($file in Get-ChildItem $Here -Filter "*.bundle.sha256") {
    $line = (Get-Content $file.FullName | Select-Object -First 1)
    if ($line -match '^([0-9a-fA-F]{64})') { $Expected[$file.Name -replace '\.sha256$', ''] = $Matches[1] }
}
foreach ($name in ($Expected.Keys | Sort-Object)) {
    $path = Join-Path $Here $name
    if (-not (Test-Path $path)) { Problem "$name is missing"; continue }
    $hash = (Get-FileHash $path -Algorithm SHA256).Hash
    if ($hash -ieq $Expected[$name]) { Note "OK       $name" }
    else { Problem "$name has another SHA-256 ($hash); copy it again" }
}
if ($Problems.Count -gt 0) {
    Note ""
    Note "VERDICT: STOPPED at the files; nothing was installed."
    exit 1
}

$Package = Get-ChildItem $Here -Filter "sirr-*-windows-x64.zip" | Select-Object -First 1
$Vsix = Get-ChildItem $Here -Filter "sirr-*.vsix" | Select-Object -First 1
$Offline = Get-ChildItem $Here -Filter "sirr-offline-*.zip" | Select-Object -First 1
$Version = if ($Package) { $Package.Name -replace '^sirr-(.+)-windows-x64\.zip$', '$1' } else { "?" }
Note "Version: $Version"

# ---------------------------------------------------------------- 2. Windows package
Step "2. Windows package and VS Code extension"
if (-not $Package) { Problem "no sirr-*-windows-x64.zip here" }
else {
    $folder = Expand-Fresh $Package.FullName
    $code = Invoke-Logged (Join-Path $Results "install-package.txt") "powershell.exe" @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $folder "install.ps1"))
    if ($code -ne 0) { Problem "install.cmd of the Windows package ended with code $code (see install-package.txt)" }
    $Installed = Join-Path $env:LOCALAPPDATA "Programs\SIRR\bin\sirr.exe"
    if (Test-Path $Installed) {
        $found = (& $Installed --version 2>&1 | Select-Object -Last 1)
        Note "Installed sirr --version: $found"
        if ("$found" -notmatch [Regex]::Escape($Version)) { Problem "the installed sirr is not $Version" }
        $code = Invoke-Logged (Join-Path $Results "self-test.txt") $Installed @("--self-test")
        if ($code -eq 0) { Note "OK       sirr --self-test" } else { Problem "sirr --self-test failed (see self-test.txt)" }
    } else { Problem "$Installed is not there after install.cmd" }
}
$Code = Get-Command code -ErrorAction SilentlyContinue
if ($Vsix -and $Code) {
    $code = Invoke-Logged (Join-Path $Results "install-extension.txt") $Code.Source @("--install-extension", $Vsix.FullName, "--force")
    if ($code -eq 0) { Note "OK       VS Code extension $($Vsix.Name) (restart VS Code)" }
    else { Problem "the VS Code extension did not install (see install-extension.txt)" }
} elseif ($Vsix) { Note "SKIPPED  VS Code extension: no 'code' command on PATH" }

# ---------------------------------------------------------------- 3. offline bundle
Step "3. Offline bundle into $Target"
if (-not $Offline) { Problem "no sirr-offline-*.zip here"; $Ready = $false }
else {
    $folder = Expand-Fresh $Offline.FullName
    $arguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $folder "install-windows.ps1"), "-Target", $Target)
    if ($Python) { $arguments += @("-Python", $Python) }
    $code = Invoke-Logged (Join-Path $Results "install-offline.txt") "powershell.exe" $arguments
    $Ready = $code -eq 0
    if (-not $Ready) { Problem "install-windows.ps1 ended with code $code (see install-offline.txt)" }
}
$VenvPython = Join-Path $Target ".venv\Scripts\python.exe"
if ($Ready -and (Test-Path $VenvPython)) {
    $env:PATH = (Join-Path $Target ".venv\Scripts") + ";" + $env:PATH
    $env:VIRTUAL_ENV = Join-Path $Target ".venv"
    $facts = & $VenvPython -c @"
import shutil, subprocess, sys, sirr
print('Python      ', sys.version.split()[0], sys.executable)
print('sirr        ', sirr.__version__)
print('Kaitai      ', shutil.which('kaitai-struct-compiler'))
p = subprocess.Popen([sys.executable, '-c', 'import os; print(os.getpid(), os.getppid())'], stdout=subprocess.PIPE)
child, parent = map(int, p.communicate()[0].split())
print('Launcher    ', 'yes (python.exe starts the interpreter as its child)' if parent == p.pid and child != p.pid else 'no')
"@ 2>&1
    foreach ($line in $facts) { Note "$line" }
} elseif ($Ready) { Problem "$VenvPython is not there"; $Ready = $false }

# ---------------------------------------------------------------- 4. tests
Step "4. Full test suite"
$Failed = @()
$Skipped = @()
if ($Ready) {
    Push-Location $Target
    $log = Join-Path $Results "tests.txt"
    Note "Every test except the timing tests, in parallel (about 5 to 10 minutes)..."
    $code = Invoke-Logged $log $VenvPython @("-m", "pytest", "-n", "auto", "-m", "not performance", "-rs")
    $text = Get-Content $log -Encoding UTF8
    Note ("  " + ($text | Where-Object { $_ -match '^=+ .*(passed|failed|error).* =+$' } | Select-Object -Last 1))
    if ($code -ne 0) { Problem "tests failed (see tests.txt)" }
    $Failed += $text | Where-Object { $_ -match '^(FAILED|ERROR) ' }
    $Skipped += $text | Where-Object { $_ -match '^SKIPPED ' }

    Note "The timing tests, alone (about 5 minutes; leave the computer idle)..."
    $log = Join-Path $Results "timing-tests.txt"
    $code = Invoke-Logged $log $VenvPython @("-m", "pytest", "-m", "performance", "-rs")
    $text = Get-Content $log -Encoding UTF8
    Note ("  " + ($text | Where-Object { $_ -match '^=+ .*(passed|failed|error).* =+$' } | Select-Object -Last 1))
    $Skipped += $text | Where-Object { $_ -match '^SKIPPED ' }
    if ($code -ne 0) {
        $first = $text | Where-Object { $_ -match '^(FAILED|ERROR) ' }
        Note "  Failed once: $($first.Count); running those again, alone..."
        $log = Join-Path $Results "timing-tests-again.txt"
        $code = Invoke-Logged $log $VenvPython @("-m", "pytest", "-m", "performance", "--lf")
        $text = Get-Content $log -Encoding UTF8
        Note ("  " + ($text | Where-Object { $_ -match '^=+ .*(passed|failed|error).* =+$' } | Select-Object -Last 1))
        if ($code -ne 0) {
            Problem "timing tests failed twice (see timing-tests.txt and timing-tests-again.txt)"
            $Failed += $text | Where-Object { $_ -match '^(FAILED|ERROR) ' }
        } else {
            Note "  Passed the second time: the computer was busy the first time."
        }
    }
    Pop-Location
} else { Note "SKIPPED  the offline bundle is not installed" }

# ---------------------------------------------------------------- 5. report
Step "5. Skipped tests, by reason"
$Groups = @{}
foreach ($line in $Skipped) {
    if ($line -match '^SKIPPED \[(\d+)\] .+?:\d+: (.*)$') { $Groups[$Matches[2]] = [int]$Groups[$Matches[2]] + [int]$Matches[1] }
}
foreach ($entry in ($Groups.GetEnumerator() | Sort-Object Value -Descending)) { Note ("{0,5}  {1}" -f $entry.Value, $entry.Key) }

if ($Failed.Count -gt 0) {
    Step "Failed tests"
    foreach ($line in $Failed) { Note $line }
}

Note ""
if ($Problems.Count -eq 0) {
    Note "VERDICT: ALL PASSED ($Version)"
} else {
    Note "VERDICT: $($Problems.Count) PROBLEM(S)"
    foreach ($text in $Problems) { Note "  - $text" }
    Note "Bring the folder $Results back."
}
Write-Host ""
Write-Host "The report: $Report"
if ($Problems.Count -gt 0) { exit 1 }
