param(
    [Parameter(Mandatory = $true)]
    [string]$Port,

    [string]$BrokerHost = "localhost",
    [int]$BrokerPort = 1883,
    [string]$BaseTopic = "test_relays/relay",
    [string]$ClientId = "modbusrtu2mqtt-win-smoke",
    [int]$HeartbeatSeconds = 5,
    [int]$Baud = 9600,
    [int]$Slave = 1
)

$ErrorActionPreference = "Stop"

function Get-MosquittoExe([string]$name) {
    $candidate = Join-Path "C:\Program Files\mosquitto" $name
    if (Test-Path $candidate) {
        return $candidate
    }

    $found = (Get-Command $name -ErrorAction SilentlyContinue)
    if ($found) {
        return $found.Source
    }

    throw "Could not find $name. Install Mosquitto or add it to PATH."
}

$mosqPub = Get-MosquittoExe "mosquitto_pub.exe"
$mosqSub = Get-MosquittoExe "mosquitto_sub.exe"

$runId = (Get-Date).ToString("yyyyMMdd-HHmmss")
$runBaseTopic = "$BaseTopic/smoke/$runId"
$runClientId = "$ClientId-$runId"

Write-Host "Using broker: ${BrokerHost}:$BrokerPort" -ForegroundColor Cyan
Write-Host "Using base topic: $runBaseTopic" -ForegroundColor Cyan
Write-Host "Using client id: $runClientId" -ForegroundColor Cyan

function Receive-OneEvent([scriptblock]$publishAction) {
    $tmpOut = New-TemporaryFile
    $tmpErr = New-TemporaryFile
    try {
        $sub = Start-Process -PassThru -NoNewWindow -FilePath $mosqSub -ArgumentList @(
            "-h", $BrokerHost,
            "-p", "$BrokerPort",
            "-t", "$runBaseTopic/bridge/events",
            "-C", "1",
            "-W", "5",
            "-v"
        ) -RedirectStandardOutput $tmpOut -RedirectStandardError $tmpErr

        Start-Sleep -Milliseconds 150
        & $publishAction

        $sub.WaitForExit(8000) | Out-Null
        $msg = (Get-Content -Path $tmpOut -Raw -ErrorAction SilentlyContinue).Trim()
        if (-not $msg) {
            $err = (Get-Content -Path $tmpErr -Raw -ErrorAction SilentlyContinue).Trim()
            if ($err) {
                throw "Event wait failed: $err"
            }
            throw "Did not receive event within timeout"
        }
        Write-Host $msg
    }
    finally {
        Remove-Item $tmpOut -Force -ErrorAction SilentlyContinue
        Remove-Item $tmpErr -Force -ErrorAction SilentlyContinue
    }
}

# Best-effort cleanup: stop any existing mqtt_bridge python processes so COM ports
# and MQTT client IDs aren't left hanging.
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
Where-Object { $_.CommandLine -match "-m\s+modbus_relay_control\.mqtt_bridge|python\s+-m\s+modbus_relay_control\.mqtt_bridge" } |
ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Get-CimInstance Win32_Process -Filter "Name='uv.exe'" |
Where-Object { $_.CommandLine -match "python\s+-m\s+modbus_relay_control\.mqtt_bridge" } |
ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# Start bridge in background
Write-Host "Starting mqtt_bridge..." -ForegroundColor Yellow
$bridge = Start-Process -PassThru -NoNewWindow -FilePath "uv" -ArgumentList @(
    "run",
    "python",
    "-m",
    "modbus_relay_control.mqtt_bridge",
    "--port",
    $Port,
    "--baud",
    "$Baud",
    "--slave",
    "$Slave",
    "--mqtt-host",
    $BrokerHost,
    "--mqtt-port",
    "$BrokerPort",
    "--mqtt-base-topic",
    $runBaseTopic,
    "--mqtt-client-id",
    $runClientId,
    "--mqtt-keepalive",
    "5",
    "--mqtt-heartbeat-seconds",
    "$HeartbeatSeconds",
    "--verbose"
)

try {
    Start-Sleep -Seconds 2

    if ($bridge.HasExited) {
        throw "mqtt_bridge exited early (COM port busy / config error)."
    }

    Write-Host "Expecting online status..." -ForegroundColor Yellow
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/bridge/status" -C 1 -W 5 -v

    Write-Host "Testing relay command: fan ON" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/fan/set" -m "on"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/fan" -C 1 -W 5 -v

    Write-Host "Testing relay command: fan OFF" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/fan/set" -m "off"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/fan" -C 1 -W 5 -v

    Write-Host "Testing relay command: red_led ON" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led/set" -m "on"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led" -C 1 -W 5 -v

    Write-Host "Testing relay command: red_led OFF" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led/set" -m "off"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led" -C 1 -W 5 -v

    Write-Host "Testing relay command: alarm ON" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/alarm/set" -m "on"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/alarm" -C 1 -W 5 -v

    Write-Host "Testing relay command: alarm OFF" -ForegroundColor Yellow
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/alarm/set" -m "off"
    }
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/alarm" -C 1 -W 5 -v

    Write-Host "Testing JSON command: green_led blink" -ForegroundColor Yellow
    $tmpJson = New-TemporaryFile
    Set-Content -Path $tmpJson -Encoding utf8 -NoNewline -Value '{"request_id":"smoke-green-blink-1","action":"blink","ms":150,"count":2}'
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/green_led/set" -f $tmpJson
    }
    Remove-Item $tmpJson -Force -ErrorAction SilentlyContinue

    Write-Host "Testing JSON command: red_led blink" -ForegroundColor Yellow
    $tmpJson = New-TemporaryFile
    Set-Content -Path $tmpJson -Encoding utf8 -NoNewline -Value '{"request_id":"smoke-red-blink-1","action":"blink","ms":150,"count":2}'
    Receive-OneEvent {
        & $mosqPub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led/set" -f $tmpJson
    }
    Remove-Item $tmpJson -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 400
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/red_led" -C 1 -W 5 -v

    Write-Host "Waiting for heartbeat..." -ForegroundColor Yellow
    & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/bridge/heartbeat" -C 1 -W 10 -v

    Write-Host "Force-killing bridge to test LWT..." -ForegroundColor Yellow
    # Kill the full process tree so the MQTT session drops immediately.
    & taskkill.exe /PID $bridge.Id /T /F | Out-Null
    Start-Sleep -Seconds 1

    Write-Host "Expecting offline status (LWT)..." -ForegroundColor Yellow
    $offlineSeen = $false
    for ($i = 0; $i -lt 25; $i++) {
        $msg = & $mosqSub -h $BrokerHost -p $BrokerPort -t "$runBaseTopic/bridge/status" -C 1 -W 5 -v
        Write-Host $msg
        if ($msg -match '"status"\s*:\s*"offline"' -and $msg -match $runClientId) {
            $offlineSeen = $true
            break
        }
        Start-Sleep -Seconds 1
    }
    if (-not $offlineSeen) {
        Write-Host "WARNING: Did not observe offline LWT within 25s" -ForegroundColor Red
    }

    Write-Host "Smoke test complete." -ForegroundColor Green
}
finally {
    if ($bridge -and -not $bridge.HasExited) {
        Stop-Process -Id $bridge.Id -Force -ErrorAction SilentlyContinue
    }
}
