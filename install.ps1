# ai-dev-guide setup for Windows. Paste this one line in PowerShell:
#   irm https://raw.githubusercontent.com/theguyjmp/ai-dev-guide/main/install.ps1 | iex
#
# Installs what is missing (Git, Python, the GitHub CLI, Claude Code), signs in to GitHub, installs the ai-dev-guide
# skills, then opens Claude Code in Documents\AppDevelopment and starts dev-setup, which asks for the first project's
# name, creates its folder and walks on into dev-prep. Safe to run again: finished steps are skipped.
#
# Ownership: this script only gets a computer to the point where dev-setup can run. dev-setup
# (skills/dev-setup/SKILL.md) owns everything after that; check_skills.py owns installing and updating the skills.
#
# Test switches: AI_DEV_GUIDE_DRY_RUN=1 prints each install instead of running it and changes nothing;
# AI_DEV_GUIDE_NO_LAUNCH=1 stops before Claude Code opens.
#
# Runs inside a script block so nothing leaks into the caller's session, and never calls `exit`
# (under `irm | iex` that would close the caller's window).

& {
    Set-StrictMode -Version 2
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $RawBase = 'https://raw.githubusercontent.com/theguyjmp/ai-dev-guide/main'
    $ClaudeInstaller = 'https://claude.ai/install.ps1'
    $SetupPrompt = 'Run the dev-setup skill and set me up for my first project.'
    $DryRun = $env:AI_DEV_GUIDE_DRY_RUN -eq '1'
    $NoLaunch = $env:AI_DEV_GUIDE_NO_LAUNCH -eq '1'

    function Write-Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor Cyan }
    function Write-Note([string]$Text) { Write-Host "    $Text" }

    # Runs a program quietly and returns its exit status and output. Windows PowerShell 5.1 turns redirected
    # stderr into errors, so the redirect runs under 'Continue' in this function's own scope.
    function Invoke-Quiet([string]$Exe, [string[]]$ArgList) {
        $ErrorActionPreference = 'Continue'
        $out = & $Exe @ArgList 2>&1 | ForEach-Object { "$_" }
        [pscustomobject]@{ Ok = ($LASTEXITCODE -eq 0); Text = (@($out) -join "`n").Trim() }
    }

    # Installers change PATH in the registry, not in this window: add the registry entries this window lacks,
    # after this window's own entries so their order still wins.
    function Update-SessionPath {
        $seen = @{}
        $parts = New-Object System.Collections.Generic.List[string]
        $sources = @($env:Path, [Environment]::GetEnvironmentVariable('Path', 'Machine'),
                     [Environment]::GetEnvironmentVariable('Path', 'User'))
        foreach ($source in $sources) {
            if (-not $source) { continue }
            foreach ($p in $source -split ';') {
                $key = $p.Trim().TrimEnd('\')
                if ($key -and -not $seen.ContainsKey($key)) { $seen[$key] = $true; $parts.Add($p.Trim()) }
            }
        }
        $env:Path = $parts -join ';'
    }

    # Adds a folder to the user's PATH for new windows too, keeping %VARIABLES% in the existing value unexpanded.
    function Add-UserPath([string]$Dir) {
        if ($DryRun) { Write-Note "(dry run) would add $Dir to your PATH"; return }
        $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
        try {
            $old = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            if (($old -split ';') -contains $Dir) { return }
            $new = (@($old.TrimEnd(';'), $Dir) | Where-Object { $_ }) -join ';'
            $key.SetValue('Path', $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
        } finally { $key.Close() }
        # Setting any user variable through .NET tells Windows that the environment changed, so new windows see PATH.
        [Environment]::SetEnvironmentVariable('AI_DEV_GUIDE_PATH_REFRESH', '1', 'User')
        [Environment]::SetEnvironmentVariable('AI_DEV_GUIDE_PATH_REFRESH', $null, 'User')
    }

    # Full path of a program: on PATH, else at one of its usual install places (then put on PATH).
    function Find-Tool([string]$Name, [string[]]$Places) {
        Update-SessionPath
        $cmd = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { return $cmd.Source }
        foreach ($place in $Places) {
            if ($place -and (Test-Path -LiteralPath $place)) {
                $dir = Split-Path -Parent $place
                $env:Path = "$dir;$env:Path"
                Add-UserPath $dir
                return $place
            }
        }
        return $null
    }

    # One tool: reuse it when present and working, else install it with winget and look again.
    function Initialize-Tool([string]$Label, [string]$Name, [string]$WingetId, [string[]]$Places, [scriptblock]$Works) {
        $path = Find-Tool $Name $Places
        if ($path -and (& $Works $path)) { Write-Note "$Label is already installed."; return $path }
        if ($DryRun) { Write-Note "(dry run) would run: winget install --id $WingetId -e --source winget"; return $path }
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw "winget is missing. Install 'App Installer' from the Microsoft Store (or run Windows Update), then paste the line again."
        }
        Write-Note "Installing $Label. If Windows asks whether to allow changes, click Yes."
        # Out-Host: winget shows its progress and its output never joins the path this function returns.
        # winget's exit code is not trusted (it fails on 'already installed'); finding the tool afterwards decides.
        & winget install --id $WingetId -e --source winget --accept-package-agreements --accept-source-agreements --silent | Out-Host
        $wingetCode = $LASTEXITCODE
        $path = Find-Tool $Name $Places
        if (-not ($path -and (& $Works $path))) {
            throw "$Label did not install (winget exit code $wingetCode). Close PowerShell, open a new window and paste the line again."
        }
        Write-Note "$Label installed."
        return $path
    }

    $anyPath = { param($p) $true }
    $python310 = {
        param($p)
        $r = Invoke-Quiet $p @('-3', '-c', 'import sys; print(int(sys.version_info >= (3, 10)))')
        $r.Ok -and $r.Text -eq '1'
    }

    try {
        Write-Host 'ai-dev-guide setup: installs what is missing, then opens Claude Code to set up your first project.'
        if ($DryRun) { Write-Host '(dry run: nothing is installed or changed)' -ForegroundColor Yellow }

        Write-Step 'Git'
        $git = Initialize-Tool 'Git' 'git' 'Git.Git' @("$env:ProgramFiles\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe") $anyPath

        Write-Step 'Python'
        $py = Initialize-Tool 'Python 3' 'py' 'Python.Python.3.12' @("$env:LOCALAPPDATA\Programs\Python\Launcher\py.exe", "$env:SystemRoot\py.exe") $python310

        Write-Step 'GitHub CLI'
        $gh = Initialize-Tool 'The GitHub CLI' 'gh' 'GitHub.cli' @("$env:ProgramFiles\GitHub CLI\gh.exe", "$env:LOCALAPPDATA\Programs\GitHub CLI\gh.exe") $anyPath

        Write-Step 'Claude Code'
        $claudePlaces = @("$env:USERPROFILE\.local\bin\claude.exe")
        $claude = Find-Tool 'claude' $claudePlaces
        if ($claude) {
            Write-Note 'Claude Code is already installed.'
        } elseif ($DryRun) {
            Write-Note "(dry run) would run the official installer: irm $ClaudeInstaller | iex"
        } else {
            Write-Note 'Installing Claude Code with the official installer from claude.ai.'
            # Its own window process: the official installer calls `exit`, which must not close this window.
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm $ClaudeInstaller | iex"
            $claude = Find-Tool 'claude' $claudePlaces
            if (-not $claude) { throw 'Claude Code did not install. Close PowerShell, open a new window and paste the line again.' }
            Write-Note 'Claude Code installed.'
        }

        Write-Step 'GitHub sign-in'
        if (-not $gh) {
            Write-Note '(dry run) would sign in to GitHub in the browser'
        } elseif ((Invoke-Quiet $gh @('auth', 'status', '--hostname', 'github.com')).Ok) {
            Write-Note 'Already signed in to GitHub.'
        } elseif ($DryRun) {
            Write-Note '(dry run) would run: gh auth login --web'
        } else {
            Write-Note 'Your browser opens to sign in to GitHub (you can make a free account there).'
            Write-Note 'Copy the one-time code shown below, press Enter, paste the code in the browser and approve.'
            & $gh auth login --hostname github.com --git-protocol https --web
            if (-not (Invoke-Quiet $gh @('auth', 'status', '--hostname', 'github.com')).Ok) {
                Write-Note 'Not signed in yet. dev-setup helps with this in a moment.'
            }
        }
        if ($gh -and -not $DryRun -and (Invoke-Quiet $gh @('auth', 'status', '--hostname', 'github.com')).Ok) {
            # Git uses the GitHub sign-in for pushes (dev-setup step 2.5 checks the same).
            $null = Invoke-Quiet $gh @('auth', 'setup-git', '--hostname', 'github.com')
        }

        Write-Step 'ai-dev-guide skills'
        $skillsDir = Join-Path $env:USERPROFILE '.claude\skills'
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ('ai-dev-guide-' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmp | Out-Null
        try {
            $checker = Join-Path $tmp 'check_skills.py'
            Invoke-WebRequest -UseBasicParsing -Uri "$RawBase/skills/dev-setup/scripts/check_skills.py" -OutFile $checker
            if ($DryRun -or -not $py) {
                Write-Note "(dry run) would run check_skills.py --force into $skillsDir"
            } else {
                $r = Invoke-Quiet $py @('-3', '-I', $checker, '--force')
                Write-Note $r.Text
                if (-not (Test-Path -LiteralPath (Join-Path $skillsDir 'dev-setup\SKILL.md'))) {
                    throw "the skills did not install into $skillsDir."
                }
            }
        } finally {
            Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
        }

        Write-Step 'Projects folder'
        $root = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'AppDevelopment'
        if ($DryRun) {
            Write-Note "(dry run) would create $root"
        } else {
            New-Item -ItemType Directory -Force -Path $root | Out-Null
            Write-Note "Your projects go in $root"
        }

        Write-Step 'Starting Claude Code'
        Write-Note 'The first time, Claude asks you to sign in in your browser and whether you trust this folder: say yes.'
        Write-Note "Then it runs dev-setup, which asks for your first project's name. If it just waits, type /dev-setup and press Enter."
        Write-Note 'Later, to come back: open PowerShell, cd to your project folder and type claude.'
        if ($DryRun -or $NoLaunch -or -not $claude) { Write-Note '(test switch set: Claude Code not started)'; return }
        Set-Location -LiteralPath $root
        & $claude $SetupPrompt
    } catch {
        Write-Host ''
        Write-Host "Setup stopped: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host 'Fix that, then paste the same line again. Finished steps are skipped.'
    }
}
