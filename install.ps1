# Install or upgrade Sutra VSM on Windows (docs/packaging.md), in PowerShell:
#
#   irm https://raw.githubusercontent.com/sankalpasawa/sutra/main/sutra-vsm/install.ps1 | iex
#
# It installs uv if it is missing (astral's official installer), finds the latest sutra-vsm-v* release, installs its
# wheel as the `sutra-vsm` command with `uv tool install --force` (so running it again upgrades), and checks for the
# Claude Code CLI. Environment, for testing:
#   $env:SUTRA_VSM_REPO = 'owner/repo'    where the releases are (default sankalpasawa/sutra)
#   $env:SUTRA_VSM_TAG = 'sutra-vsm-vX.Y.Z'   install this release instead of the latest
#   $env:SUTRA_VSM_PRERELEASE = '1'       prereleases count as "latest" too
#   $env:GITHUB_TOKEN                     sent to the GitHub API if set (rate limits)
# Run through `| iex` it must never `exit` (that would close the user's window), so everything is in one function.

function Install-SutraVsm {
    # 'Continue': in Windows PowerShell 5.1 a native command's stderr (uv prints progress there) would stop the script
    $ErrorActionPreference = 'Continue'
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $repo = if ($env:SUTRA_VSM_REPO) { $env:SUTRA_VSM_REPO } else { 'sankalpasawa/sutra' }
    $wantTag = $env:SUTRA_VSM_TAG
    $pre = $env:SUTRA_VSM_PRERELEASE -eq '1'

    # 1. uv
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        foreach ($d in @("$env:USERPROFILE\.local\bin", "$env:USERPROFILE\.cargo\bin")) {
            if (Test-Path "$d\uv.exe") { $env:Path = "$d;$env:Path" }
        }
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host 'Installing uv (https://docs.astral.sh/uv/)...'
        powershell -NoProfile -ExecutionPolicy ByPass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        $env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            throw 'uv was installed but is not on PATH; open a new PowerShell window and run this again'
        }
    }

    # 2. the release
    Write-Host "Looking for the latest Sutra VSM release in $repo..."
    $headers = @{ Accept = 'application/vnd.github+json'; 'User-Agent' = 'sutra-vsm-install' }
    if ($env:GITHUB_TOKEN) { $headers.Authorization = "Bearer $env:GITHUB_TOKEN" }
    $releases = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases?per_page=100" -Headers $headers -ErrorAction Stop
    $tag = $null; $url = $null
    foreach ($r in $releases) {
        $name = [string]$r.tag_name
        if (-not $name.StartsWith('sutra-vsm-v') -or $r.draft) { continue }
        if ($wantTag -and $name -ne $wantTag) { continue }
        if (-not $wantTag -and $r.prerelease -and -not $pre) { continue }
        $asset = $r.assets | Where-Object { $_.name -match '^sutra_vsm-[0-9][^/]*-py3-none-any\.whl$' } | Select-Object -First 1
        if ($asset) { $tag = $name; $url = $asset.browser_download_url; break }
    }
    if (-not $url) {
        $which = if ($wantTag) { " (tag $wantTag)" } else { '' }
        throw "no sutra-vsm release with a wheel found in $repo$which"
    }

    # 3. install (or upgrade)
    Write-Host "Installing $tag..."
    uv tool install --force --python 3.12 $url
    if ($LASTEXITCODE -ne 0) {
        throw 'uv tool install failed. If Sutra VSM is running, stop it (Ctrl+C in its window) and run this again.'
    }
    uv tool update-shell *> $null
    $toolBin = (uv tool dir --bin).Trim()
    if ($toolBin -and ($env:Path -split ';') -notcontains $toolBin) { $env:Path = "$toolBin;$env:Path" }

    # 4. Claude Code
    Write-Host ''
    $claude = Get-Command claude -ErrorAction SilentlyContinue
    if ($claude) {
        $v = (& $claude.Source --version | Select-Object -Last 1)
        Write-Host "Claude Code: $v"
    } else {
        Write-Host "Sutra VSM needs Claude Code, which isn't installed yet:"
        Write-Host '  1. Install it:  irm https://claude.ai/install.ps1 | iex'
        Write-Host '  2. Log in: run  claude  once and follow the sign-in, then type /exit'
    }

    Write-Host ''
    Write-Host "Sutra VSM $tag is installed. Start it with:"
    Write-Host ''
    Write-Host '  sutra-vsm'
    Write-Host ''
    Write-Host '(In a new window if this one says sutra-vsm is not recognised.)'
}

try {
    Install-SutraVsm
} catch {
    Write-Host "Sutra VSM install failed: $($_.Exception.Message)" -ForegroundColor Red
}
