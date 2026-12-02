<#
Offline installation of SIRR on Windows; no network access is needed.

    install-windows.cmd [-Target DIR] [-Python PATH] [-Test]

-Target defaults to %USERPROFILE%\sirr. An earlier installation made by this script
(also one that stopped halfway) is removed first and installed again; any other
existing folder is never touched.
-Test runs the test suite after installing, as continuous integration runs it.
-Python selects the interpreter. Without it, the first of "python", "py -3",
"py -3.14" ... "py -3.11" that runs and is Python 3.11 to 3.14 is used.
#>
param(
    [string]$Target = (Join-Path $env:USERPROFILE "sirr"),
    [string]$Python = "",
    [switch]$Test
)
$ErrorActionPreference = "Stop"
$Bundle = $PSScriptRoot

function Fail([string]$Message) {
    Write-Host "install-windows: $Message" -ForegroundColor Red
    exit 1
}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { Fail "command failed: $Program $($Arguments -join ' ')" }
}

function Get-PythonVersion([string[]]$Command) {
    # "3.13" when the command runs a Python; $null when it does not run.
    $ErrorActionPreference = "Continue"  # here only: a missing py version writes to stderr
    try {
        $program = $Command[0]
        $arguments = @($Command | Select-Object -Skip 1)
        $version = (& $program @arguments -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null) | Select-Object -Last 1
        if ($LASTEXITCODE -eq 0 -and $version -match '^\d+\.\d+$') { return $version }
    } catch { }
    return $null
}

function Test-Supported([string]$Version) {
    $parts = $Version.Split(".") | ForEach-Object { [int]$_ }
    return $parts[0] -eq 3 -and $parts[1] -ge 11 -and $parts[1] -le 14
}

# Interpreter: an explicit -Python, else the first supported one of the usual commands.
if ($Python) {
    $PythonCommand = @($Python)
    $Found = Get-PythonVersion $PythonCommand
    if (-not $Found) { Fail "$Python does not run; give the path of python.exe with -Python" }
    if (-not (Test-Supported $Found)) {
        Fail ("$Python is Python $Found; this bundle supports Python 3.11 to 3.14 " +
              "(its PyYAML package exists only for those). `"py -0p`" lists the installed Pythons and their paths.")
    }
} else {
    $PythonCommand = $null
    $Tried = @()
    foreach ($candidate in @(@("python"), @("py", "-3"), @("py", "-3.14"), @("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"))) {
        $version = Get-PythonVersion $candidate
        $Tried += "  $($candidate -join ' '): " + $(if ($version) { "Python $version" } else { "does not run" })
        if ($version -and (Test-Supported $version)) { $PythonCommand = $candidate; break }
    }
    if (-not $PythonCommand) {
        Fail ("no Python 3.11 to 3.14 found; tried:`n" + ($Tried -join "`n") +
              "`nGive one with -Python, for example: install-windows.cmd -Python C:\Python313\python.exe")
    }
}
$PythonProgram = $PythonCommand[0]
$PythonArguments = @($PythonCommand | Select-Object -Skip 1)
Write-Host "Python: $($PythonCommand -join ' ')"

$Marker = ".sirr-offline-installation"
if (Test-Path $Target) {
    # Only an earlier installation of this script is replaced: one with its marker (also one
    # that stopped halfway), or one of 1.0.5 and before (an environment and sirr's source).
    $Old = (Test-Path (Join-Path $Target ".venv\pyvenv.cfg")) -and
           (Test-Path (Join-Path $Target "pyproject.toml")) -and
           (Select-String -Path (Join-Path $Target "pyproject.toml") -Pattern '^name = "sirr"' -Quiet)
    $Earlier = (Test-Path (Join-Path $Target $Marker)) -or $Old
    if (-not $Earlier) { Fail "$Target exists and is not an earlier installation of this script; choose another directory with -Target" }
    Write-Host "Removing the earlier installation in $Target"
    try {
        Remove-Item -Path $Target -Recurse -Force
    } catch {
        Fail ("could not remove $Target ($($_.Exception.Message)). Close what runs from it " +
              "(a terminal with its environment active running Python, VS Code, sirr) and try again.")
    }
}

Write-Host "Installing into $Target"
New-Item -ItemType Directory -Path $Target | Out-Null
$Target = (Resolve-Path $Target).Path
Set-Content -Path (Join-Path $Target $Marker) -Value "Made by install-windows.ps1 of the SIRR offline bundle; it replaces this folder." -Encoding Ascii
Copy-Item -Path (Join-Path $Bundle "project\*") -Destination $Target -Recurse

# --without-pip, then pip from the bundled wheel: no network and no ensurepip needed.
Invoke-Checked $PythonProgram ($PythonArguments + @("-m", "venv", "--without-pip", (Join-Path $Target ".venv")))
$Scripts = Join-Path $Target ".venv\Scripts"
$VenvPython = Join-Path $Scripts "python.exe"
$Wheels = Join-Path $Bundle "wheels"
$PipWheel = (Get-ChildItem (Join-Path $Wheels "pip-*.whl") | Select-Object -First 1).FullName
# Run as a module from the wheel: pip refuses to replace itself on Windows when the
# program name is "pip", as it is for "python pip.whl\pip".
$RunPip = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('pip', run_name='__main__', alter_sys=True)"
Invoke-Checked $VenvPython @("-c", $RunPip, $PipWheel, "install", "--quiet", "--no-index", "--find-links", $Wheels, "pip")
Invoke-Checked $VenvPython @("-m", "pip", "install", "--quiet", "--no-index", "--find-links", $Wheels, "sirr[dev]")

function Expand-Single([string]$Archive, [string]$Destination) {
    # The archives contain one top-level directory; its content goes to $Destination.
    $Temporary = Join-Path ([System.IO.Path]::GetTempPath()) ([System.Guid]::NewGuid())
    Expand-Archive -Path $Archive -DestinationPath $Temporary
    $Top = Get-ChildItem $Temporary | Select-Object -First 1
    Move-Item -Path $Top.FullName -Destination $Destination
    Remove-Item $Temporary -Recurse -Force
}

$Tools = Join-Path $Target "tools"
# The source has a tools folder of its own (tools\build_vsix.py): Java and the compiler go beside it.
New-Item -ItemType Directory -Path $Tools -Force | Out-Null
$JavaArchive = Get-ChildItem (Join-Path $Bundle "tools\OpenJDK*windows*.zip") -ErrorAction SilentlyContinue | Select-Object -First 1
$CompilerArchive = Get-ChildItem (Join-Path $Bundle "tools\kaitai-struct-compiler-*.zip") -ErrorAction SilentlyContinue | Select-Object -First 1
if ($JavaArchive) {
    Write-Host "Installing the Java runtime..."
    Expand-Single $JavaArchive.FullName (Join-Path $Tools "java")
}
if ($CompilerArchive) {
    Write-Host "Installing the Kaitai Struct compiler..."
    Expand-Single $CompilerArchive.FullName (Join-Path $Tools "kaitai-struct-compiler")
    $Wrapper = @("@echo off", "rem Runs the bundled Kaitai Struct compiler, with the bundled Java runtime if present.", "setlocal")
    if ($JavaArchive) {
        $Wrapper += 'set "JAVA_HOME=%~dp0..\..\tools\java"'
        $Wrapper += 'set "PATH=%JAVA_HOME%\bin;%PATH%"'
    }
    $Wrapper += 'call "%~dp0..\..\tools\kaitai-struct-compiler\bin\kaitai-struct-compiler.bat" %*'
    Set-Content -Path (Join-Path $Scripts "kaitai-struct-compiler.cmd") -Value $Wrapper -Encoding Ascii
}

Write-Host ""
Invoke-Checked (Join-Path $Scripts "sirr.exe") @("--version")
if ($CompilerArchive) {
    Invoke-Checked (Join-Path $Scripts "kaitai-struct-compiler.cmd") @("--version")
}
if ($Test) {
    Write-Host "Running the tests..."
    Push-Location $Target
    $env:PATH = "$Scripts;$env:PATH"
    # As continuous integration runs it: the timing tests alone, after the others.
    & $VenvPython -m pytest -n auto -m "not performance"
    $Result = $LASTEXITCODE
    & $VenvPython -m pytest -m performance
    if ($LASTEXITCODE -ne 0) { $Result = $LASTEXITCODE }
    Pop-Location
    if ($Result -ne 0) { Fail "tests failed" }
}

Write-Host @"

Installed. To start, in PowerShell:

    Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
    & "$Scripts\Activate.ps1"
    cd "$Target"
    sirr run demo_with_rule --port 5000

or in Command Prompt:

    "$Scripts\activate.bat"
    cd /d "$Target"
    sirr run demo_with_rule --port 5000

Synthetic test traffic, in a second window (after the same activation and cd):

    sirr send demo_with_rule --port 5000 --invalid 10
"@
