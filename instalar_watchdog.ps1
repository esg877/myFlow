# Instala (ou reinstala) a tarefa agendada "myFlow Watchdog": a cada 2 minutos roda o
# watchdog.py, que sobe o myFlow de novo se o processo sumiu. Não precisa de administrador.
#   Remover:  Unregister-ScheduledTask -TaskName 'myFlow Watchdog' -Confirm:$false
# Rode de novo se a pasta do app ou o Python mudarem de lugar (a tarefa guarda os caminhos).

$ErrorActionPreference = 'Stop'
$app = $PSScriptRoot

# mesmo pythonw que o autostart usa (HKCU\...\Run); se o autostart estiver desligado, o do PATH
$run = (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue).myFlow
if ($run) { $pythonw = $run.Split('"')[1] } else { $pythonw = (Get-Command pythonw.exe).Source }
if (-not (Test-Path $pythonw)) { throw "pythonw nao encontrado: $pythonw" }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$app\watchdog.py`"" -WorkingDirectory $app
# gatilho único no passado + repetição sem fim = "a cada 2 min, para sempre" (sobrevive a reboot)
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 2)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName 'myFlow Watchdog' -Force -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal `
    -Description 'Reinicia o myFlow (ditado por voz) se o processo cair. Ver watchdog.py na pasta do app.' | Out-Null

Get-ScheduledTask -TaskName 'myFlow Watchdog' | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime, LastRunTime, LastTaskResult
