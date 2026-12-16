# SPIKE (#38): import partsmith as a locked-down WSL2 distro and check it.
# Not an installer. It changes nothing outside WSL and one folder under
# %LOCALAPPDATA%, and it does not edit Claude Desktop's configuration.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Tar .\partsmith-wsl2-rootfs.tar
#
# To remove everything it made:  wsl --unregister partsmith-spike

param(
    [Parameter(Mandatory = $true)][string]$Tar,
    [string]$Name = "partsmith-spike",
    [string]$InstallDir = "$env:LOCALAPPDATA\partsmith-spike\distro"
)

$ErrorActionPreference = "Stop"
$results = [ordered]@{}

function Step($label, [scriptblock]$body) {
    Write-Host "== $label"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $out = & $body
    $sw.Stop()
    $results[$label] = "{0:N1}s" -f $sw.Elapsed.TotalSeconds
    return $out
}

if (-not (Test-Path $Tar)) { throw "Not found: $Tar" }

Step "WSL is present" {
    $null = & wsl.exe --status
    if ($LASTEXITCODE -ne 0) {
        throw "WSL is not installed or not enabled. Record that as a finding, then run 'wsl --install --no-distribution' as administrator and reboot."
    }
    & wsl.exe --version
} | Out-Host

Step "Import the distro" {
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    & wsl.exe --import $Name $InstallDir $Tar --version 2
    if ($LASTEXITCODE -ne 0) { throw "wsl --import failed" }
} | Out-Host

$checks = [ordered]@{}

$checks["runs as the unprivileged user"] = Step "Default user" {
    (& wsl.exe -d $Name --exec /usr/bin/id -un).Trim() -eq "app"
}

$checks["Windows drives are not mounted"] = Step "No Windows drives" {
    $r = & wsl.exe -d $Name --exec /bin/sh -c "ls /mnt/c >/dev/null 2>&1 && echo MOUNTED || echo absent"
    $r.Trim() -eq "absent"
}

$checks["Windows programs cannot be started"] = Step "No interop" {
    $r = & wsl.exe -d $Name --exec /bin/sh -c "command -v cmd.exe >/dev/null 2>&1 && echo FOUND || echo absent"
    $r.Trim() -eq "absent"
}

$checks["cannot become root"] = Step "No sudo" {
    $r = & wsl.exe -d $Name --exec /bin/sh -c "command -v sudo >/dev/null 2>&1 && echo FOUND || echo absent"
    $r.Trim() -eq "absent"
}

$checks["MCP answers over stdio"] = Step "MCP handshake (first start loads the CAD stack)" {
    $init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"spike","version":"0"}}}'
    $reply = $init | & wsl.exe -d $Name --exec /usr/local/bin/partsmith-stdio 2>$null
    ($reply | Select-Object -First 1) -match '"serverInfo"'
}

# Recorded, not pass/fail: WSL2 cannot cut the network for one distro.
$net = Step "Outbound network (expected: reachable)" {
    & wsl.exe -d $Name --exec /usr/local/bin/python -c "import urllib.request as u; print('reachable' if u.urlopen('https://example.com', timeout=8).status == 200 else 'odd')" 2>$null
}

Write-Host ""
Write-Host "RESULTS  (copy this block into the spike issue)"
Write-Host "-----------------------------------------------"
foreach ($k in $checks.Keys) { Write-Host ("{0,-40} {1}" -f $k, $(if ($checks[$k]) { "PASS" } else { "FAIL" })) }
Write-Host ("{0,-40} {1}" -f "outbound network from the distro", $(if ($net) { $net } else { "not reachable" }))
Write-Host ""
foreach ($k in $results.Keys) { Write-Host ("{0,-55} {1}" -f $k, $results[$k]) }
Write-Host ("{0,-55} {1:N0} MB" -f "tar size", ((Get-Item $Tar).Length / 1MB))
Write-Host ("{0,-55} {1:N0} MB" -f "installed size", ((Get-ChildItem $InstallDir -Recurse | Measure-Object Length -Sum).Sum / 1MB))
Write-Host ""
Write-Host "Add this to %APPDATA%\Claude\claude_desktop_config.json, then restart Claude Desktop:"
Write-Host ""
Write-Host @"
{
  "mcpServers": {
    "partsmith-spike": {
      "command": "wsl.exe",
      "args": ["-d", "$Name", "--exec", "/usr/local/bin/partsmith-stdio"]
    }
  }
}
"@
Write-Host ""
Write-Host "Exports are readable from Windows at  \\wsl.localhost\$Name\workspace"
