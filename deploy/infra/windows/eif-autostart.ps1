<#
.SYNOPSIS
Starts EIF when the current Windows user signs in.
.DESCRIPTION
Enable registers a scheduled task for the current user, Disable removes it, Status shows it, and Run is what the task
runs: it waits until the configured graph database answers, then runs the normal deploy/manage-eif.ps1 -Action Start.
It stores no password and needs no administrator rights. Nothing starts before somebody signs in.
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][ValidateSet('Enable','Disable','Status','Run')][string]$Action,
  [string]$EnvFile = '.env.local',
  [string]$TaskName = 'EIF start at sign-in',
  [ValidateRange(1,3600)][int]$PollSeconds = 15,
  [ValidateRange(1,3600)][int]$RetrySeconds = 60,
  [ValidateRange(1,10)][int]$Attempts = 3
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$envPath = if([IO.Path]::IsPathRooted($EnvFile)){$EnvFile}else{Join-Path $root $EnvFile}
$tracking = Join-Path $root 'logs\windows-services'
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Write-AutostartLog([string]$Message) {
  New-Item -ItemType Directory -Path $tracking -Force | Out-Null
  $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')+' '+$Message
  [IO.File]::AppendAllText((Join-Path $tracking 'autostart.log'),$line+[Environment]::NewLine,[Text.UTF8Encoding]::new($false))
  Write-Host $line
}

function Test-GraphDatabase([Uri]$Address) {
  $tcp = [Net.Sockets.TcpClient]::new()
  try { return $tcp.ConnectAsync($Address.Host,$(if($Address.Port -gt 0){$Address.Port}else{7687})).Wait(5000) -and $tcp.Connected }
  catch { return $false }
  finally { $tcp.Dispose() }
}

function Remove-TrackingFromEarlierBoot {
  # Process ids written before Windows started cannot belong to EIF any more. Windows may have given them to its own
  # processes, and the start would then ask for administrator rights with nobody there to answer.
  $boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime
  $old = @(Get-ChildItem -LiteralPath $tracking -Filter '*.pid' -File -ErrorAction SilentlyContinue | Where-Object {$_.LastWriteTime -lt $boot})
  foreach($file in $old){Remove-Item -LiteralPath $file.FullName -Force}
  if($old.Count){Write-AutostartLog "Removed $($old.Count) process record(s) from before Windows started."}
}

function Test-ManagementRunning {
  return [bool]@(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains('manage-eif.ps1') -and $_.ProcessId -ne $PID}).Count
}

switch($Action) {
  'Enable' {
    if(-not (Test-Path -LiteralPath $envPath -PathType Leaf)){throw "Environment file not found: $envPath"}
    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Action Run -EnvFile "{1}"' -f $PSCommandPath,$envPath
    # No time limit: the task waits for the graph database. Priority 5 is normal; the default would slow down every service.
    Register-ScheduledTask -TaskName $TaskName -Force -Description 'Starts the Engineering Intelligence Fabric after sign-in, once its graph database answers.' `
      -Action (New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $root) `
      -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
      -Principal (New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited) `
      -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -MultipleInstances IgnoreNew -Priority 5 -ExecutionTimeLimit ([TimeSpan]::Zero)) | Out-Null
    Write-Host "EIF now starts when this user signs in to Windows (task '$TaskName')."
  }
  'Disable' {
    if(Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue){
      Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
      Write-Host "EIF no longer starts at sign-in. Running services were not stopped."
    } else {Write-Host 'EIF was not set to start at sign-in.'}
  }
  'Status' {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if(-not $task){Write-Host 'EIF is not set to start at sign-in.';break}
    $info = $task | Get-ScheduledTaskInfo
    $last = if($info.LastTaskResult -eq 267011){'Not run yet.'}else{"Last run: $($info.LastRunTime), result $($info.LastTaskResult) (0 is success)."}
    Write-Host "EIF starts at sign-in. Task state: $($task.State). $last"
  }
  'Run' {
    try {
      . (Join-Path $PSScriptRoot 'runtime-config.ps1')
      $values = Read-EifEnvironment -Root $root -EnvFile $envPath
      $address = @($values.NEO4J_URI,$values.NEO4J_URL) | Where-Object {$_} | Select-Object -First 1
      if($address -and -not (Test-GraphDatabase $address)) {
        Write-AutostartLog 'Waiting for the graph database. Start it (for example in Neo4j Desktop) and EIF follows by itself.'
        while(-not (Test-GraphDatabase $address)){Start-Sleep -Seconds $PollSeconds}
        Write-AutostartLog 'The graph database answers.'
      }
      for($attempt=1;$attempt -le $Attempts;$attempt++) {
        while(Test-ManagementRunning){Start-Sleep -Seconds $PollSeconds}   # somebody is starting or stopping EIF
        Remove-TrackingFromEarlierBoot
        Write-AutostartLog "Starting EIF (attempt $attempt of $Attempts)."
        # -ElevatedRetry: fail and log instead of asking for administrator rights at sign-in.
        $start = Start-Process -FilePath $powershell -WindowStyle Hidden -PassThru -WorkingDirectory $root -ArgumentList (
          '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -Action Start -EnvFile "{1}" -ElevatedRetry' -f (Join-Path $root 'deploy\manage-eif.ps1'),$envPath)
        $null = $start.Handle
        $start.WaitForExit()   # only the start command; the services it started stay
        if($start.ExitCode -eq 0){Write-AutostartLog 'EIF is running.';exit 0}
        Write-AutostartLog "The start failed (code $($start.ExitCode)). See the latest manage-Start log in logs/installation/runs."
        if($attempt -lt $Attempts){Start-Sleep -Seconds $RetrySeconds}
      }
    } catch {Write-AutostartLog "EIF could not be started: $($_.Exception.Message)"}
    exit 1
  }
}
