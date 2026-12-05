param([switch]$Tray, [switch]$Configure)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$HomeDir=Join-Path $env:LOCALAPPDATA 'TelegramSTLWorker'
$Script='/home/stl/telegram-stl/tools/start-processing-worker.sh'
$Title='Telegram STL Processing Worker (Beta)'
function Invoke-Worker([string[]]$Arguments) {
    $Lines=& wsl.exe -d TelegramSTLWorker -u stl --exec bash $Script @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Worker command failed. Open the logs or run configuration again.' }
    return (($Lines -join "`n") | ConvertFrom-Json)
}
try {
    if (!(Test-Path -LiteralPath (Join-Path $HomeDir 'installer\owns-environment'))) { throw 'Run Install-Worker-Windows.cmd first.' }
    $HostStorage=((& wsl.exe -d TelegramSTLWorker -u stl --exec wslpath -u ([IO.Path]::GetPathRoot($HomeDir))) -join "`n").Trim()
    if ($LASTEXITCODE -ne 0 -or !$HostStorage) { throw 'Worker environment unavailable. Retry the installer.' }
    if (!$Tray) {
        $Status=Invoke-Worker -Arguments @('--status')
        if ($Configure -or !$Status.configured) {
            if ($Status.running) { throw 'Use Stop and exit in the worker tray before configuring it.' }
            & wsl.exe -d TelegramSTLWorker -u stl --exec bash $Script --configure-only --host-storage $HostStorage
            if ($LASTEXITCODE -ne 0) { throw 'Worker configuration did not finish.' }
        }
        Start-Process "$PSHOME\powershell.exe" -ArgumentList ('-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$PSCommandPath+'" -Tray') -WindowStyle Hidden
        exit
    }
    $Created=$false
    $Mutex=New-Object Threading.Mutex($true,'Local\TelegramSTLWorkerTray',[ref]$Created)
    if (!$Created) { $Mutex.Dispose(); exit }
    $ExitSignal=New-Object Threading.EventWaitHandle($false,[Threading.EventResetMode]::AutoReset,'Local\TelegramSTLWorkerTrayExit')
    $Context=New-Object System.Windows.Forms.ApplicationContext
    $Icon=New-Object System.Windows.Forms.NotifyIcon
    $Menu=New-Object System.Windows.Forms.ContextMenuStrip
    $StatusItem=$Menu.Items.Add('Starting worker...');$StatusItem.Enabled=$false
    $Menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
    $Start=$Menu.Items.Add('Start worker');$Pause=$Menu.Items.Add('Pause after current jobs');$Resume=$Menu.Items.Add('Resume accepting jobs');$Logs=$Menu.Items.Add('View logs')
    $Updates=$Menu.Items.Add('Automatic updates from manager');$Updates.CheckOnClick=$false
    $Menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
    $Quit=$Menu.Items.Add('Stop and exit')
    $IconPath=Join-Path $PSScriptRoot 'worker.ico'
    $AppIcon=if (Test-Path -LiteralPath $IconPath) {New-Object System.Drawing.Icon($IconPath)} else {$null}
    $Icon.Icon=if ($AppIcon) {$AppIcon} else {[System.Drawing.SystemIcons]::Application};$Icon.Text=$Title;$Icon.ContextMenuStrip=$Menu;$Icon.Visible=$true
    $LogDir=Join-Path $HomeDir ('logs\'+(Get-Date -Format 'yyyyMMdd-HHmmss'));New-Item -ItemType Directory -Force $LogDir | Out-Null
    $State=@{Process=$null;Stopping=$false;Alerted=$false;Build=(Invoke-Worker -Arguments @('--status')).build;RestartTray=$false}
    function Start-Worker {
        $Current=Invoke-Worker -Arguments @('--status')
        if (!$Current.running) {
            $State.Process=Start-Process wsl.exe -ArgumentList @('-d','TelegramSTLWorker','-u','stl','--exec','bash',$Script,'--host-storage',$HostStorage) -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDir 'worker.log') -RedirectStandardError (Join-Path $LogDir 'worker-errors.log')
        }
        $State.Stopping=$false;$State.Alerted=$false
    }
    $Start.add_Click({try {Start-Worker} catch {[System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title) | Out-Null}})
    $Pause.add_Click({try {Invoke-Worker -Arguments @('--pause') | Out-Null} catch {[System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title) | Out-Null}})
    $Resume.add_Click({try {Invoke-Worker -Arguments @('--resume-worker') | Out-Null} catch {[System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title) | Out-Null}})
    $Logs.add_Click({Start-Process explorer.exe -ArgumentList ('"'+$LogDir+'"')})
    $Updates.add_Click({try {Invoke-Worker -Arguments @(if ($Updates.Checked) {'--updates-off'} else {'--updates-on'}) | Out-Null} catch {[System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title) | Out-Null}})
    $Icon.add_DoubleClick({[System.Windows.Forms.MessageBox]::Show($StatusItem.Text+"`n`nClosing ordinary windows does not stop the tray worker. Use Stop and exit here.",$Title) | Out-Null})
    $Quit.add_Click({
        if ([System.Windows.Forms.MessageBox]::Show('Stop the worker and cancel active processing jobs? Original files are retained.',$Title,'YesNo','Question','Button2') -eq 'Yes') {
            try {Invoke-Worker -Arguments @('--stop-worker') | Out-Null;$State.Stopping=$true} catch {[System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title) | Out-Null}
        }
    })
    Start-Worker
    $Icon.ShowBalloonTip(5000,$Title,'Running in the tray. Ordinary windows can be closed. Right-click for Pause, Resume, logs or Stop and exit.',[System.Windows.Forms.ToolTipIcon]::Info)
    $Timer=New-Object System.Windows.Forms.Timer;$Timer.Interval=1000
    $Timer.add_Tick({
        try {
            if ($ExitSignal.WaitOne(0)) {$Context.ExitThread();return}
            $Current=Invoke-Worker -Arguments @('--status')
            $Updates.Checked=$Current.auto_updates
            if ($Current.build -and $State.Build -and $Current.build -ne $State.Build) {
                $Icon.Icon=[System.Drawing.SystemIcons]::Application
                if ($AppIcon) {$AppIcon.Dispose();$AppIcon=$null}
                $Source='\\wsl.localhost\TelegramSTLWorker\home\stl\telegram-stl\windows'
                foreach ($Name in @('Worker-Tray.ps1','Worker-Start.ps1','worker.ico')) {
                    Copy-Item -LiteralPath (Join-Path $Source $Name) -Destination (Join-Path $PSScriptRoot ($Name+'.new')) -Force
                    Move-Item -LiteralPath (Join-Path $PSScriptRoot ($Name+'.new')) -Destination (Join-Path $PSScriptRoot $Name) -Force
                }
                $State.RestartTray=$true;$Context.ExitThread();return
            }
            $Count=if ($Current.jobs) {@($Current.jobs.PSObject.Properties).Count} else {0}
            $StatusItem.Text=if ($State.Stopping) {'Stopping worker...'} elseif ($Current.updating) {'Updating worker...'} elseif (!$Current.running) {'Worker stopped'} elseif ($Count) {"Processing $Count job(s)"} elseif ($Current.update_message) {$Current.update_message} elseif ($Current.paused) {'Paused - no new jobs'} else {'Ready for processing jobs'}
            $Text=$Title+' - '+$StatusItem.Text;$Icon.Text=$Text.Substring(0,[Math]::Min(63,$Text.Length))
            $Start.Enabled=!$Current.running;$Pause.Enabled=$Current.running -and !$Current.paused;$Resume.Enabled=$Current.running -and $Current.paused
            if ($State.Stopping -and !$Current.running) {$Context.ExitThread();return}
            if (!$Current.running -and !$Current.updating -and !$State.Stopping -and !$State.Alerted) {$State.Alerted=$true;$Icon.ShowBalloonTip(8000,$Title,'Worker stopped. View logs or choose Start worker.',[System.Windows.Forms.ToolTipIcon]::Warning)}
        } catch {$StatusItem.Text='Worker status unavailable - view logs';$Start.Enabled=$true}
    })
    $Timer.Start();[System.Windows.Forms.Application]::Run($Context)
} catch {
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message,$Title,'OK','Error') | Out-Null
    exit 1
} finally {
    if ($Timer) {$Timer.Stop();$Timer.Dispose()}
    if ($Icon) {$Icon.Visible=$false;$Icon.Dispose()}
    if ($AppIcon) {$AppIcon.Dispose()}
    if ($Menu) {$Menu.Dispose()}
    if ($Context) {$Context.Dispose()}
    if ($ExitSignal) {$ExitSignal.Dispose()}
    if ($Mutex -and $Created) {$Mutex.ReleaseMutex();$Mutex.Dispose()}
}
if ($State.RestartTray) {Start-Process "$PSHOME\powershell.exe" -ArgumentList ('-NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$PSCommandPath+'" -Tray') -WindowStyle Hidden}
