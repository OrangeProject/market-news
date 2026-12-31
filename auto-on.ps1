# 毎朝の自動実行を登録する（同じ名前の登録があれば置き換える）
$ErrorActionPreference = 'Stop'
$py = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $py)) { throw "見つかりません: $py" }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$task = @{
    TaskName    = 'market-news'
    Description = '市場ニュースの収集とAIの予想（平日7:30、有料）'
    Action      = New-ScheduledTaskAction -Execute $py -Argument '-m marketnews auto' -WorkingDirectory $PSScriptRoot
    Trigger     = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At '07:30'
    # 7:30に動けなかった日は、次に使える時に実行する。二重には動かさない
    Settings    = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Principal   = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
}
Register-ScheduledTask @task -Force | Out-Null
$next = (Get-ScheduledTaskInfo -TaskName 'market-news').NextRunTime
Write-Host "自動実行を登録しました。次回: $($next.ToString('yyyy-MM-dd HH:mm'))"
