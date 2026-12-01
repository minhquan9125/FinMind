param([switch]$Check, [string]$Root = (Split-Path $PSScriptRoot -Parent))

function Invoke-FinMindProbe {
    param([string]$File, [string[]]$Arguments)
    try {
        $output = @(& $File @Arguments 2>$null)
        return [pscustomobject]@{ Code = $LASTEXITCODE; Text = ($output -join "`n") }
    } catch { return [pscustomobject]@{ Code = 1; Text = '' } }
}

function Find-FinMindPython {
    $candidates = @()
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        $candidates += [pscustomobject]@{Exe=$py.Source; Args=@('-3.12')}
        $candidates += [pscustomobject]@{Exe=$py.Source; Args=@('-3.13')}
    }
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) { $candidates += [pscustomobject]@{Exe=$python.Source; Args=@()} }
    foreach ($version in @('312','313')) {
        if ($env:LOCALAPPDATA) {
            $path = Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
            if (Test-Path -LiteralPath $path -PathType Leaf) { $candidates += [pscustomobject]@{Exe=$path; Args=@()} }
        }
    }
    foreach ($candidate in $candidates) {
        $probe = Invoke-FinMindProbe $candidate.Exe (@($candidate.Args) + @('-B','-c','import sys; print(str(sys.version_info.major)+chr(46)+str(sys.version_info.minor))'))
        if ($probe.Code -eq 0 -and $probe.Text.Trim() -in @('3.12','3.13')) { return $candidate }
    }
    return $null
}

function Get-FinMindState {
    param([string]$Root)
    $missing = [System.Collections.Generic.List[string]]::new()
    $blockers = [System.Collections.Generic.List[string]]::new()
    foreach ($relative in @('backend\package.json','backend\requirements.txt','frontend\package.json','frontend\package-lock.json')) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root $relative) -PathType Leaf)) { $blockers.Add("Thieu file du an: $relative") }
    }
    foreach ($port in @(8000,5173)) {
        $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $port)
        try { $listener.Start() } catch { $blockers.Add("Cong $port dang ban hoac khong kha dung; hay tu dung ung dung dang dung cong.") }
        finally { $listener.Stop() }
    }
    $node = Get-Command node.exe -ErrorAction SilentlyContinue
    $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
    $needNode = -not ($node -and $npm)
    if ($node) {
        $version = Invoke-FinMindProbe $node.Source @('--version')
        if ($version.Code -ne 0 -or $version.Text -notmatch '^v?(\d+)\.') { $needNode = $true }
        elseif ([int]$Matches[1] -lt 20) { $needNode = $true }
    }
    if ($needNode) { $missing.Add('Node.js LTS >=20 va npm') }
    $venv = Join-Path $Root '.venv'
    $python = Join-Path $venv 'Scripts\python.exe'
    $needVenv = -not (Test-Path -LiteralPath $python -PathType Leaf)
    if ($needVenv -and (Test-Path -LiteralPath $venv)) { $blockers.Add('.venv da ton tai nhung khong chay duoc. Khong tu ghi de; hay sua moi truong thu cong.') }
    if ($needVenv) {
        $missing.Add('Moi truong Python .venv tai goc FinMind')
        if (-not (Find-FinMindPython)) { $missing.Add('Python 3.12 (cai bang winget)') }
    } else {
        $version = Invoke-FinMindProbe $python @('-B','-c','import sys; print(str(sys.version_info.major)+chr(46)+str(sys.version_info.minor))')
        if ($version.Code -ne 0 -or $version.Text.Trim() -notin @('3.12','3.13')) { $blockers.Add('.venv can Python 3.12/3.13 va phai chay duoc. Khong tu xoa hay thay the moi truong cu.') }
    }
    $needBackend = $needVenv
    if (-not $needVenv) {
        $metadataCheck = @'
import importlib.metadata as metadata
import sys
from pip._vendor.packaging.requirements import Requirement
for line in open(sys.argv[1], encoding='utf-8-sig'):
    line = line.strip()
    if not line or line.startswith('#'): continue
    req = Requirement(line)
    if req.marker and not req.marker.evaluate(): continue
    version = metadata.version(req.name)
    if not req.specifier.contains(version, prereleases=True): raise SystemExit(1)
'@
        $probe = Invoke-FinMindProbe $python @('-B','-c',$metadataCheck,(Join-Path $Root 'backend\requirements.txt'))
        $needBackend = $probe.Code -ne 0
        if (-not $needBackend) { $needBackend = (Invoke-FinMindProbe $python @('-B','-m','pip','check')).Code -ne 0 }
    }
    if ($needBackend) { $missing.Add('pip va thu vien backend theo requirements.txt (Torch co the tai nhieu GB)') }
    $needFrontend = $needNode
    if (-not $needNode) {
        $probe = Invoke-FinMindProbe $npm.Source @('--prefix',(Join-Path $Root 'frontend'),'ls','--depth=0','--offline','--loglevel=silent')
        $needFrontend = $probe.Code -ne 0
    }
    if ($needFrontend) { $missing.Add('Thu vien frontend theo package-lock.json (npm ci)') }
    $hasConfig = (Test-Path -LiteralPath (Join-Path $Root '.env') -PathType Leaf) -or (Test-Path -LiteralPath (Join-Path $Root 'backend\.env') -PathType Leaf) -or ($env:DATABASE_URL -and $env:JWT_SECRET_KEY)
    if (-not $hasConfig) { $blockers.Add('Can .env hoac DATABASE_URL va JWT_SECRET_KEY. Nhan cau hinh cua nhom; launcher khong tao gia tri gia.') }
    return [pscustomobject]@{Ready=($missing.Count -eq 0 -and $blockers.Count -eq 0); Missing=$missing.ToArray(); Blockers=$blockers.ToArray(); NeedNode=$needNode; NeedVenv=$needVenv; NeedBackend=$needBackend; NeedFrontend=$needFrontend}
}

function Request-InstallConsent {
    param([string[]]$Items)
    Write-Host 'Can cai/thiet lap:'
    foreach ($item in $Items) { Write-Host "  - $item" }
    Write-Host 'Se tai tu mang (Torch co the nhieu GB), tao .venv cuc bo, cai thu vien va chap nhan dieu khoan goi/nguon winget neu can.'
    $answer = Read-Host 'Ban dong y tai/cai? [y/co = dong y, Enter/n = huy]'
    return ($null -ne $answer -and $answer.Trim().ToLowerInvariant() -in @('y','yes','c','co',([string][char]99 + [char]243)))
}

function Update-FinMindPath {
    $env:Path = $env:Path + ';' + [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
}

function Install-FinMindPackage {
    param([string]$Id)
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) { Write-Host 'Thieu winget: cai App Installer tu Microsoft Store, hoac Python tu python.org / Node tu nodejs.org, roi chay lai.'; return $false }
    & $winget.Source install --id $Id --exact --source winget --accept-package-agreements --accept-source-agreements | Out-Host
    if ($LASTEXITCODE -eq 3010) { Write-Host 'Can khoi dong lai Windows sau cai dat. Hay khoi dong lai va mo launcher.'; return $false }
    if ($LASTEXITCODE -ne 0) { Write-Host "Cai $Id that bai (ma $LASTEXITCODE)."; return $false }
    Update-FinMindPath
    return $true
}

function Install-FinMindRequirements {
    param([string]$Root, [psobject]$State)
    if ($State.NeedNode -and -not (Install-FinMindPackage 'OpenJS.NodeJS.LTS')) { return $false }
    $python = Join-Path $Root '.venv\Scripts\python.exe'
    if ($State.NeedVenv) {
        $runtime = Find-FinMindPython
        if (-not $runtime) {
            if (-not (Install-FinMindPackage 'Python.Python.3.12')) { return $false }
            $runtime = Find-FinMindPython
        }
        if (-not $runtime -or (Test-Path -LiteralPath (Join-Path $Root '.venv'))) { Write-Host 'Khong tim thay Python phu hop hoac .venv da ton tai; dung de tranh ghi de.'; return $false }
        $arguments = @($runtime.Args) + @('-B','-m','venv',(Join-Path $Root '.venv'))
        & $runtime.Exe @arguments | Out-Host
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { return $false }
    }
    if ($State.NeedBackend) {
        & $python -B -m ensurepip --upgrade | Out-Host
        if ($LASTEXITCODE -ne 0) { return $false }
        & $python -B -m pip install -r (Join-Path $Root 'backend\requirements.txt') | Out-Host
        if ($LASTEXITCODE -ne 0) { return $false }
    }
    if ($State.NeedFrontend) {
        $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
        if (-not $npm) { return $false }
        & $npm.Source --prefix (Join-Path $Root 'frontend') ci | Out-Host
        if ($LASTEXITCODE -ne 0) { return $false }
    }
    return $true
}

function Get-FinMindEnvValue {
    param([string]$Root, [string]$Name)
    foreach ($file in @('backend\.env', '.env')) {
        $path = Join-Path $Root $file
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        foreach ($line in Get-Content -LiteralPath $path) {
            if ($line -match ('^\s*' + [regex]::Escape($Name) + '\s*=\s*(.*?)\s*$')) { return $Matches[1].Trim('"').Trim("'") }
        }
    }
    return $null
}

# Local port -> port on the VPS: Postgres, then Neo4j bolt and browser. All go through one ssh login.
$FinMindForwards = @(
    [pscustomobject]@{ Local = 15433; Remote = 5433 },
    [pscustomobject]@{ Local = 17687; Remote = 7687 },
    [pscustomobject]@{ Local = 17474; Remote = 7474 })

function Test-FinMindPort { param([int]$Port) return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) }

function Start-FinMindTunnel {
    param([string]$Root)
    # Only teams whose database sits behind the VPS set FINMIND_TUNNEL_TARGET (user@host) in backend\.env.
    $target = Get-FinMindEnvValue $Root 'FINMIND_TUNNEL_TARGET'
    if (-not $target) { return $true }
    # A port already forwarded (e.g. a Neo4j tunnel opened by hand) is left alone; ExitOnForwardFailure would fail on it.
    $pending = @($FinMindForwards | Where-Object { -not (Test-FinMindPort $_.Local) })
    if ($pending.Count -eq 0) { Write-Host 'Tunnel DB (15433) va Neo4j (17687, 17474) da mo san.'; return $true }
    $closed = @($pending | ForEach-Object { $_.Local })
    $forwards = @($pending | ForEach-Object { '-L'; "127.0.0.1:$($_.Local):127.0.0.1:$($_.Remote)" })
    # One password prompt and no retry: the VPS blocks this IP after a few wrong passwords.
    $options = @('-N','-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=30','-o','NumberOfPasswordPrompts=1')
    $password = Get-FinMindEnvValue $Root 'FINMIND_TUNNEL_PASSWORD'
    try {
        if ($password) {
            $env:SSH_ASKPASS = Join-Path $Root 'scripts\ssh-askpass.cmd'
            $env:SSH_ASKPASS_REQUIRE = 'force'
            $env:FINMIND_TUNNEL_PASSWORD = $password
            $options += @('-o','PubkeyAuthentication=no','-o','PreferredAuthentications=password')
        } else { $options += @('-o','BatchMode=yes') }
        $process = Start-Process -FilePath 'ssh.exe' -ArgumentList ($options + $forwards + @($target)) -WindowStyle Hidden -PassThru -ErrorAction Stop
    } finally {
        # The backend and frontend windows started next must not inherit the password.
        foreach ($name in @('SSH_ASKPASS','SSH_ASKPASS_REQUIRE','FINMIND_TUNNEL_PASSWORD')) { Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue }
    }
    foreach ($attempt in 1..20) {
        Start-Sleep -Seconds 1
        if ($process.HasExited) { break }
        if (@($closed | Where-Object { -not (Test-FinMindPort $_) }).Count -eq 0) {
            Write-Host "Da mo tunnel cong $($closed -join ', ') (15433 = DB, 17687/17474 = Neo4j; SSH PID $($process.Id))."
            return $true
        }
    }
    if (-not $process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
    Write-Host '[LOI] Khong mo duoc tunnel DB/Neo4j. Kiem tra mang va FINMIND_TUNNEL_PASSWORD trong backend\.env; khong tu thu lai vi VPS khoa IP khi sai mat khau nhieu lan.'
    return $false
}

function Start-FinMind {
    param([string]$Root)
    if (-not (Start-FinMindTunnel $Root)) { return $false }
    Start-Process -FilePath $env:ComSpec -WorkingDirectory (Join-Path $Root 'backend') -ArgumentList '/k npm.cmd run dev' -WindowStyle Normal -ErrorAction Stop
    Start-Process -FilePath $env:ComSpec -WorkingDirectory (Join-Path $Root 'frontend') -ArgumentList '/k npm.cmd run dev -- --host localhost --port 5173 --strictPort' -WindowStyle Normal -ErrorAction Stop
    Write-Host 'Da mo terminal backend va frontend. Dang kiem tra API...'
    if (-not (Wait-FinMindHealth 'http://127.0.0.1:8000/api/health' 120)) {
        Write-Host '[LOI] API backend cong 8000 chua san sang. Xem terminal backend.'
        return $false
    }
    if (-not (Wait-FinMindHealth 'http://localhost:5173/api/health' 60)) {
        Write-Host '[LOI] Frontend cong 5173 chua ket noi duoc API. Xem terminal frontend.'
        return $false
    }
    Open-FinMind
    return $true
}

function Open-FinMind {
    Write-Host '[OK] FinMind san sang tai http://localhost:5173/. Ctrl+C trong tung terminal de dung server.'
    try { Start-Process 'http://localhost:5173/' -ErrorAction Stop }
    catch { Write-Host '[CANH BAO] Tu mo http://localhost:5173/ trong trinh duyet.' }
}

function Test-FinMindHealth {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ($response.StatusCode -ne 200) { return $false }
        $health = $response.Content | ConvertFrom-Json -ErrorAction Stop
        return ($health.status -eq 'ok' -and $null -ne $health.research_warmup)
    } catch { return $false }
}

function Wait-FinMindHealth {
    param([string]$Url, [int]$Seconds)
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        if (Test-FinMindHealth $Url) { return $true }
        if ((Get-Date) -ge $deadline) { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    return $false
}

function Test-FinMindRunning {
    if (-not ((Test-FinMindPort 8000) -and (Test-FinMindPort 5173))) { return $false }
    try {
        $pageResponse = Invoke-WebRequest -Uri 'http://localhost:5173/' -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ($pageResponse.StatusCode -ne 200 -or $pageResponse.Content -notmatch '<title>\s*FinMind(?:\s|</title>)') { return $false }
    } catch { return $false }
    return (Test-FinMindHealth 'http://127.0.0.1:8000/api/health') -and (Test-FinMindHealth 'http://localhost:5173/api/health')
}

function Invoke-FinMind {
    param([string]$Root, [switch]$Check)
    try {
        if (Test-FinMindRunning) {
            if ($Check) { Write-Host '[OK] FinMind dang chay tai http://localhost:5173/.' }
            else { Open-FinMind }
            return 0
        }
        $state = Get-FinMindState $Root
        foreach ($item in @($state.Missing)) { Write-Host "[THIEU] $item" }
        foreach ($item in @($state.Blockers)) { Write-Host "[LOI] $item" }
        if (@($state.Blockers).Count -gt 0) { return 1 }
        if (@($state.Missing).Count -gt 0) {
            if ($Check) { return 1 }
            if (-not (Request-InstallConsent $state.Missing)) { Write-Host 'Da huy; khong cai dat hay khoi dong.'; return 1 }
            if (-not (Install-FinMindRequirements $Root $state)) { Write-Host 'Cai dat khong hoan tat. Chua khoi dong ung dung.'; return 1 }
            $state = Get-FinMindState $Root
            if (-not $state.Ready) {
                foreach ($item in @($state.Missing) + @($state.Blockers)) { Write-Host "[CHUA SAN SANG] $item" }
                return 1
            }
        }
        if (-not $state.Ready) { return 1 }
        if ($Check) { Write-Host '[OK] Moi truong cuc bo san sang; ket noi DB/OAuth se duoc ung dung xac nhan khi chay.'; return 0 }
        if (-not (Start-FinMind $Root)) { return 1 }
        return 0
    } catch { Write-Host '[LOI] Khong hoan tat kiem tra/cai/khoi dong. Kiem tra duong dan, quyen truy cap va cai dat thu cong neu can.'; return 1 }
}

if ($MyInvocation.InvocationName -ne '.') { exit (Invoke-FinMind -Root $Root -Check:$Check) }
