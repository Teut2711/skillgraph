# Install the skillgraph router into the current repo, from PowerShell 5.1 or newer:
#   irm https://raw.githubusercontent.com/Teut2711/skillgraph/master/router/install.ps1 | iex
# The same steps as install.sh, which also holds the list of files, so the two cannot differ.
# Runs in a block of its own and throws, never exits: under iex it shares the user's session.
& {
    $ErrorActionPreference = 'Stop'
    $base = if ($env:SKILLGRAPH_URL) { $env:SKILLGRAPH_URL } else { 'https://raw.githubusercontent.com/Teut2711/skillgraph/master/router' }
    $target = (Get-Location -PSProvider FileSystem).ProviderPath
    $home_ = Join-Path $target '.claude/skills/skillgraph'

    # uv is installed for this user if missing (official installer, https://docs.astral.sh/uv/).
    $uv = (Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    $own = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (-not $uv -and -not (Test-Path $own)) {
        Write-Host 'uv not found: installing it from https://astral.sh/uv'
        powershell -NoProfile -ExecutionPolicy ByPass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
    }
    if (-not $uv) { $uv = $own }
    if (-not (Test-Path $uv)) { throw 'uv could not be installed: see https://docs.astral.sh/uv/' }

    $venv = Join-Path $home_ '.venv'
    $python = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $python)) {
        Write-Host "creating $venv"
        & $uv venv --quiet --python 3.12 $venv
        if ($LASTEXITCODE) { throw 'uv could not create the environment' }
    }
    # Settings of an earlier version are converted once; nothing else here needs a package.
    if ((Test-Path "$home_/config.yaml") -and -not (Test-Path "$home_/config.json")) {
        & $uv pip install --quiet --python $python pyyaml
    }

    # Download beside the repo, then let sg.py copy: it knows which of the repo's own skills to leave alone.
    $stage = Join-Path ([IO.Path]::GetTempPath()) ('skillgraph-' + [guid]::NewGuid().ToString('N'))
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $web = New-Object Net.WebClient
    try {
        $listed = [regex]::Matches($web.DownloadString("$base/install.sh"), '(?m)^    (\.(?:claude|opencode)/[^\s;]+)')
        if (-not $listed.Count) { throw "no files are listed in $base/install.sh" }
        foreach ($found in $listed) {
            $file = $found.Groups[1].Value
            $copy = Join-Path $stage $file
            New-Item -ItemType Directory -Force (Split-Path $copy) | Out-Null
            $web.DownloadFile("$base/$file", $copy)
        }
        # Copies the files into the repo and adds the hooks.
        & $python (Join-Path $stage '.claude/skills/skillgraph/scripts/sg.py') install $target
        if ($LASTEXITCODE) { throw 'the installation did not finish' }
    }
    finally {
        $web.Dispose()
        if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
    }

    $git = (Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    $places = @($env:ProgramW6432, $env:ProgramFiles, ${env:ProgramFiles(x86)}) | Where-Object { $_ } | ForEach-Object { Join-Path $_ 'Git' }
    if ($env:LOCALAPPDATA) { $places += Join-Path $env:LOCALAPPDATA 'Programs\Git' }
    if ($git) { $places += Split-Path (Split-Path $git) }
    if (-not $env:CLAUDE_CODE_GIT_BASH_PATH -and -not ($places | Where-Object { Test-Path (Join-Path $_ 'bin\bash.exe') })) {
        Write-Warning 'Git Bash was not found. Until Git for Windows is installed (https://git-scm.com/downloads/win) the hooks and rules do nothing.'
    }
}
