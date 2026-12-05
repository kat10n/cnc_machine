[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Install', 'Remove')]
    [string] $Action,
    [string] $Payload
)

$ErrorActionPreference = 'Stop'
$programFiles = [Environment]::GetEnvironmentVariable('ProgramW6432')
if (-not $programFiles) { throw 'The local node requires Windows x64.' }
$programFiles = (Resolve-Path -LiteralPath $programFiles).Path
$installDir = Join-Path $programFiles 'CNC Assistant'
$dataRoot = Join-Path $env:ProgramData 'CNC Assistant'
$wrappers = [ordered]@{
    CncAssistantApi = 'cnc-api.exe'
    CncAssistantPipeline = 'cnc-pipeline.exe'
}
$startOrder = @($wrappers.Keys)
$stopOrder = @('CncAssistantPipeline', 'CncAssistantApi')
$wait = [TimeSpan]::FromSeconds(40)

function Remove-AppDirectory([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $item = Get-Item -LiteralPath $Path -Force
    if ((Split-Path -Parent $item.FullName) -ne $programFiles -or
        $item.Name -notmatch '^CNC Assistant(?:\.(?:stage|backup)-[a-f0-9]{32})?$' -or
        ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected installation path: $Path"
    }
    Remove-Item -LiteralPath $item.FullName -Recurse -Force
}

function Stop-AppService([string] $Name) {
    $service = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if ($service -and $service.Status -ne 'Stopped') {
        Stop-Service -Name $Name
        $service.WaitForStatus('Stopped', $wait)
    }
}

function Invoke-Wrapper([string] $Name, [string] $Command) {
    & (Join-Path $installDir $wrappers[$Name]) $Command
    if ($LASTEXITCODE) { throw "$Name failed to $Command (exit $LASTEXITCODE)." }
}

$mutex = [Threading.Mutex]::new($false, 'Global\CncAssistantLocalSetup')
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'CNC Assistant setup is already running.' }

    if (Test-Path -LiteralPath $installDir) {
        $directory = Get-Item -LiteralPath $installDir -Force
        if (($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            -not (Test-Path -LiteralPath (Join-Path $installDir 'services.ps1') -PathType Leaf)) {
            throw "Existing folder is not a CNC Assistant installation: $installDir"
        }
    }

    $installed = @()
    $running = @()
    foreach ($name in $startOrder) {
        $service = Get-Service -Name $name -ErrorAction SilentlyContinue
        if ($service) {
            $registered = (Get-ItemProperty -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\$name" -Name ImagePath).ImagePath
            $expected = Join-Path $installDir $wrappers[$name]
            if ($registered.Trim('"') -ne $expected) {
                throw "Service $name belongs to a different installation."
            }
            $installed += $name
            if ($service.Status -eq 'Running') { $running += $name }
        }
    }

    if ($Action -eq 'Remove') {
        foreach ($name in $stopOrder) {
            if ($name -in $installed) {
                Stop-AppService $name
                Invoke-Wrapper $name 'uninstall'
            }
        }
        Remove-AppDirectory $installDir
        Write-Output "Calculation history kept in $dataRoot"
        return
    }

    if (-not $Payload) { throw 'The local runtime payload is required.' }
    $source = (Resolve-Path -LiteralPath $Payload).Path
    foreach ($file in 'python\python.exe','app\static\index.html','cnc-api.exe','cnc-pipeline.exe','cnc-api.xml','cnc-pipeline.xml','services.ps1') {
        if (-not (Test-Path -LiteralPath (Join-Path $source $file) -PathType Leaf)) {
            throw "Incomplete local package: $file"
        }
    }

    $id = [guid]::NewGuid().ToString('N')
    $staged = "$installDir.stage-$id"
    $backup = "$installDir.backup-$id"
    $added = @()
    $activated = $false
    try {
        New-Item -ItemType Directory -Path $staged | Out-Null
        foreach ($item in Get-ChildItem -LiteralPath $source -Force) {
            Copy-Item -LiteralPath $item.FullName -Destination $staged -Recurse
        }
        foreach ($name in $stopOrder) { Stop-AppService $name }
        $listener = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
        if ($listener) { throw 'Port 8000 is in use. Stop the other local node before installing.' }

        New-Item -ItemType Directory -Force -Path $dataRoot, (Join-Path $dataRoot 'data'), (Join-Path $dataRoot 'logs') | Out-Null
        icacls.exe $dataRoot /grant:r '*S-1-5-19:(OI)(CI)M' | Out-Null
        if ($LASTEXITCODE) { throw 'Cannot grant LocalService access to the data directory.' }

        if (Test-Path -LiteralPath $installDir) { Move-Item -LiteralPath $installDir -Destination $backup }
        Move-Item -LiteralPath $staged -Destination $installDir
        $activated = $true
        foreach ($name in $startOrder) {
            if ($name -notin $installed) {
                Invoke-Wrapper $name 'install'
                $added += $name
            }
            Start-Service -Name $name
            (Get-Service -Name $name).WaitForStatus('Running', $wait)
        }

        $ready = $false
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            try {
                $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2
                $page = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/' -UseBasicParsing -TimeoutSec 2
                if ($health.status -eq 'ok' -and [string] $page.Headers['Content-Type'] -like 'text/html*') {
                    $ready = $true
                    break
                }
            } catch {
                Start-Sleep -Seconds 1
            }
        }
        if (-not $ready) { throw "Local WebUI failed its startup check. See $dataRoot\logs." }
        foreach ($name in $startOrder) {
            if ((Get-Service -Name $name).Status -ne 'Running') {
                throw "Service $name stopped after startup. See $dataRoot\logs."
            }
        }
    } catch {
        $installError = $_
        if ($activated) {
            foreach ($name in $stopOrder) {
                Stop-AppService $name
                if ($name -in $added) { Invoke-Wrapper $name 'uninstall' }
            }
            Remove-AppDirectory $installDir
        }
        if (Test-Path -LiteralPath $backup) { Move-Item -LiteralPath $backup -Destination $installDir }
        foreach ($name in $running) { Start-Service -Name $name }
        throw $installError
    } finally {
        Remove-AppDirectory $staged
    }
    Remove-AppDirectory $backup
    Write-Output 'Local WebUI ready at http://127.0.0.1:8000/'
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
