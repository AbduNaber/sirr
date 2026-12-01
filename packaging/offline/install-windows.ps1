<#
Offline installation of SIRR on Windows; no network access is needed.

    install-windows.cmd [-Target DIR] [-Python PATH] [-Test]

-Target defaults to %USERPROFILE%\sirr and must not exist yet, so that an
existing installation is never overwritten.
-Test runs the test suite after installing. -Python selects the interpreter
(default: the "py -3" launcher, otherwise "python"; Python 3.11 to 3.14).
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

# Interpreter: an explicit -Python, the py launcher, or python on PATH.
if ($Python) {
    $PythonCommand = @($Python)
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonCommand = @("py", "-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonCommand = @("python")
} else {
    Fail "Python not found; Python 3.11 to 3.14 is required (use -Python C:\path\to\python.exe)"
}
$PythonProgram = $PythonCommand[0]
$PythonArguments = @($PythonCommand | Select-Object -Skip 1)

$Found = (& $PythonProgram @PythonArguments -c "import sys; print('%d.%d' % sys.version_info[:2])") | Select-Object -Last 1
& $PythonProgram @PythonArguments -c "import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 14)))"
if ($LASTEXITCODE -ne 0) {
    Fail ("$($PythonCommand -join ' ') is Python $Found; this bundle supports Python 3.11 to 3.14 " +
          "(its PyYAML package exists only for those). Choose an installed one with -Python, for example:`n" +
          "  install-windows.cmd -Test -Python C:\Python314\python.exe`n" +
          "`"py -0p`" lists the installed Pythons and their paths.")
}
if (Test-Path $Target) { Fail "$Target already exists; choose another directory with -Target" }

Write-Host "Installing into $Target"
New-Item -ItemType Directory -Path $Target | Out-Null
$Target = (Resolve-Path $Target).Path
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
New-Item -ItemType Directory -Path $Tools | Out-Null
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
    & $VenvPython -m pytest -q -p no:cacheprovider
    $Result = $LASTEXITCODE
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
