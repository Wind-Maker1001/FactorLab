param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Store,
    [Parameter(Mandatory=$true)][string]$OutputRoot,
    [Parameter(Mandatory=$true)][string]$TaskName,
    [ValidateRange(1,1440)][int]$IntervalMinutes = 7,
    [switch]$RunNow
)
$ErrorActionPreference = 'Stop'
foreach ($path in @($Python, $Config, $Store, $OutputRoot)) {
    if (-not [IO.Path]::IsPathRooted($path) -or $path.Contains('"') -or $path.Contains("`n") -or $path.Contains("`r")) {
        throw 'Maintenance task paths must be absolute and unquoted'
    }
}
if ($RunNow) {
    & $Python -I -m factorlab.experiments.maintenance_cli tick --config $Config --store $Store --output $OutputRoot
    exit $LASTEXITCODE
}
$arguments = '-I -m factorlab.experiments.maintenance_cli tick --config "{0}" --store "{1}" --output "{2}"' -f $Config,$Store,$OutputRoot
$action = New-ScheduledTaskAction -Execute $Python -Argument $arguments -WorkingDirectory (Split-Path -Parent $Config)
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings
