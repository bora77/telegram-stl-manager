param([switch]$MachineSetup)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'Continue'
# Acknowledge before any installation changes, including elevated prerequisites.
Add-Type -AssemblyName System.Windows.Forms
$Notice = Get-Content (Join-Path $PSScriptRoot 'USAGE-NOTICE.md') -Raw -Encoding UTF8
$Consent = [System.Windows.Forms.MessageBox]::Show($Notice + "`r`n`r`nI have read and understood this notice and agree to continue.", 'Telegram STL Processing Worker - Required acknowledgment', [System.Windows.Forms.MessageBoxButtons]::YesNo, [System.Windows.Forms.MessageBoxIcon]::Warning, [System.Windows.Forms.MessageBoxDefaultButton]::Button2)
if ($Consent -ne [System.Windows.Forms.DialogResult]::Yes) { exit 1 }
# Only machine prerequisites run elevated. WSL registration and shortcuts remain
# owned by the original user, even when UAC asks for another admin's credentials.
if ($MachineSetup) {
    try {
        $Principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if (!$Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator approval is required for Windows setup.' }
        Write-Host 'Checking Windows Subsystem for Linux (administrator)...'
        Write-Host '> wsl.exe --status'
        & cmd.exe /d /c 'wsl.exe --status < NUL 2>&1' | ForEach-Object { $_ -replace "`0", '' }
        if ($LASTEXITCODE -eq 0) { exit 0 }
        Write-Host '> wsl.exe --install --no-distribution'
        & wsl.exe --install --no-distribution
        if ($LASTEXITCODE -notin @(0,3010)) { throw 'WSL installation did not finish. Retry setup after correcting the error shown above.' }
        exit 3010
    } catch {
        Write-Host $_.Exception.Message -ForegroundColor Red
        Read-Host 'Press Enter to close'
        exit 1
    }
}
$Distro = 'TelegramSTLWorker'
$HomeDir = Join-Path $env:LOCALAPPDATA 'TelegramSTLWorker'
$Installer = Join-Path $HomeDir 'installer'
$Support = Join-Path $Installer 'support'
$PackageRoot = Split-Path -Parent $PSScriptRoot
$WslImage = 'ubuntu-24.04.5-wsl-amd64.wsl'
$ImageHash = 'bb415d824822c4b878125729af451a5d18fb13d1cf5cbed9a7393ad64ac6039e'
function RunWSL([string[]]$Arguments) {
    Write-Host ('> wsl.exe ' + ($Arguments -join ' '))
    & wsl.exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Windows Linux environment reported an error ($LASTEXITCODE). Setup can be retried safely." }
}
try {
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'This test package requires a 64-bit Intel/AMD Windows PC.' }
    foreach ($Path in @($HomeDir,$Installer,(Join-Path $HomeDir 'environment'))) {
        if ((Test-Path -LiteralPath $Path) -and ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Worker installation folder is a link or junction; nothing was replaced.' }
    }
    New-Item -ItemType Directory -Force $Installer | Out-Null
    $SetupLog = Join-Path $Installer 'setup.log'
    Start-Transcript -Path $SetupLog -Append -Force | Out-Null
    Write-Host ('Setup started: ' + (Get-Date).ToString('s'))
    if ($PackageRoot -ne $Installer) { Copy-Item "$PackageRoot\*" $Installer -Recurse -Force }
    $Resume = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Support 'Worker-Install.ps1') + '"'
    $RunOnce = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'
    $Payload = Join-Path $Support 'telegram-stl-linux-x64.tar.gz'
    $Expected = ((Get-Content ($Payload + '.sha256') -Raw).Trim() -split '\s+')[0]
    if ((Get-FileHash $Payload -Algorithm SHA256).Hash -ne $Expected) { throw 'Application package checksum failed. Download the package again.' }
    Write-Host 'Requesting Windows administrator approval. Choose Yes in the prompt.'
    $MachineArguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Support 'Worker-Install.ps1') + '" -MachineSetup'
    $Process = Start-Process -FilePath "$PSHOME\powershell.exe" -ArgumentList $MachineArguments -Verb RunAs -Wait -PassThru
    if ($Process.ExitCode -eq 3010) {
        New-Item -Force $RunOnce | Out-Null
        New-ItemProperty $RunOnce -Name 'TelegramSTLWorkerSetup' -Value $Resume -PropertyType String -Force | Out-Null
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show('Restart Windows to finish enabling WSL. Telegram STL setup will continue at your next sign-in.','Telegram STL Processing Worker') | Out-Null
        exit 0
    }
    if ($Process.ExitCode -ne 0) { throw 'Windows prerequisite setup failed. Review the administrator console output and run Install-Worker-Windows.cmd again.' }
    $Installed = ((& wsl.exe --list --quiet) -replace "`0", '')
    if ($Installed -notcontains $Distro) {
        $Image = Join-Path $Installer $WslImage
        if (!(Test-Path $Image) -or (Get-FileHash $Image -Algorithm SHA256).Hash -ne $ImageHash) {
            Write-Host 'Downloading the private application environment from Ubuntu...'
            Write-Host ('> curl.exe: downloading ' + $WslImage + ' (progress, speed and errors below)')
            & curl.exe --fail --location --show-error --retry 3 --connect-timeout 30 --speed-limit 1024 --speed-time 60 --output ($Image + '.partial') ('https://releases.ubuntu.com/noble/' + $WslImage)
            if ($LASTEXITCODE -ne 0) { throw 'Ubuntu download failed. Check your Internet connection and run Install-Worker-Windows.cmd again.' }
            if ((Get-FileHash ($Image + '.partial') -Algorithm SHA256).Hash -ne $ImageHash) { throw 'Ubuntu image checksum failed.' }
            Move-Item ($Image + '.partial') $Image -Force
        }
        RunWSL -Arguments @('--import',$Distro,(Join-Path $HomeDir 'environment'),$Image,'--version','2')
        Set-Content (Join-Path $Installer 'owns-environment') 'TelegramSTLWorker' -Encoding ASCII
    } elseif (!(Test-Path (Join-Path $Installer 'owns-environment'))) {
        throw 'An unrelated WSL environment named TelegramSTLWorker already exists. It was not modified.'
    }
    $Records=@(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' | ForEach-Object {Get-ItemProperty $_.PSPath} | Where-Object {$_.DistributionName -eq $Distro})
    if ($Records.Count -ne 1) { throw 'Worker environment ownership could not be verified.' }
    $Actual=[IO.Path]::GetFullPath(($Records[0].BasePath -replace '^\\\\\?\\','')).TrimEnd('\','/')
    $Expected=[IO.Path]::GetFullPath((Join-Path $HomeDir 'environment')).TrimEnd('\','/')
    if (![string]::Equals($Actual,$Expected,[StringComparison]::OrdinalIgnoreCase)) { throw 'The worker environment belongs to a different installation; nothing was replaced.' }
    $LinuxPayload = ((& wsl.exe -d $Distro -u root --exec wslpath -u $Payload) -join "`n").Trim()
    if ($LASTEXITCODE -ne 0 -or !$LinuxPayload) { throw 'Could not locate the application payload inside WSL.' }
    $LinuxBootstrap = ((& wsl.exe -d $Distro -u root --exec wslpath -u (Join-Path $Support 'Worker-bootstrap.sh')) -join "`n").Trim()
    if ($LASTEXITCODE -ne 0 -or !$LinuxBootstrap) { throw 'Could not locate the bootstrap script inside WSL.' }
    Write-Host 'Installing application dependencies automatically...'
    & wsl.exe -d $Distro -u root --exec test -x /home/stl/telegram-stl/runtime/python/bin/python3
    if ($LASTEXITCODE -eq 0) {
        & wsl.exe -d $Distro -u stl --exec bash /home/stl/telegram-stl/tools/start-processing-worker.sh --check-idle
        if ($LASTEXITCODE -ne 0) {
            $StopWorker=[System.Windows.Forms.MessageBox]::Show('The worker is running. Stop its dedicated environment to install this update? Active processing may need retry; original files and other WSL environments are retained.','Update processing worker','YesNo','Question','Button2')
            if ($StopWorker -ne 'Yes') { throw 'Worker update cancelled before replacing application files.' }
            try { $ExitSignal=[Threading.EventWaitHandle]::OpenExisting('Local\TelegramSTLWorkerTrayExit');$ExitSignal.Set() | Out-Null;$ExitSignal.Dispose() } catch [Threading.WaitHandleCannotBeOpenedException] {}
            RunWSL -Arguments @('--terminate',$Distro)
        }
    }
    RunWSL -Arguments @('-d',$Distro,'-u','root','--exec','bash',$LinuxBootstrap,$LinuxPayload)
    $AppVersion = ((& wsl.exe -d $Distro -u stl --exec cat /home/stl/telegram-stl/VERSION) -join '').Trim()
    if ($LASTEXITCODE -ne 0 -or !$AppVersion) { throw 'Installed worker version could not be verified.' }
    Write-Host 'Creating desktop shortcuts and Windows uninstall entry...'
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Telegram STL Processing Worker.lnk'))
    $Shortcut.TargetPath = 'powershell.exe'
    $Shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Support 'Worker-Start.ps1') + '"'
    $Shortcut.WorkingDirectory = $Installer
    $Shortcut.IconLocation = (Join-Path $Support 'worker.ico')
    $Shortcut.Save()
    $UninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TelegramSTLWorker'
    New-Item -Force $UninstallKey | Out-Null
    $Properties = @{
        DisplayName = 'Telegram STL Processing Worker (Beta, WSL)'
        DisplayVersion = $AppVersion
        Publisher = 'Telegram STL Processing Worker'
        InstallLocation = $HomeDir
        UninstallString = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Support 'Worker-Uninstall.ps1') + '"'
    }
    foreach ($Property in $Properties.GetEnumerator()) {
        New-ItemProperty $UninstallKey -Name $Property.Key -Value $Property.Value -PropertyType String -Force | Out-Null
    }
    Remove-ItemProperty $RunOnce -Name 'TelegramSTLWorkerSetup' -ErrorAction SilentlyContinue
    Write-Host 'Starting the processing worker in the Windows tray. Use its icon for status, Pause, Resume or Stop and exit.'
    Write-Host 'Matching code updates from your paired manager install automatically when idle. You can turn this off in the tray menu. Runtime dependency updates still require this installer.'
    Start-Process powershell.exe -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Support 'Worker-Start.ps1') + '"')
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    $Failure = ($_ | Out-String) -replace "`0", ''
    if ([string]::IsNullOrWhiteSpace($Failure)) { $Failure = 'Setup failed without a readable error message.' }
    Write-Host $Failure
    $LogHint = if ($SetupLog) { "`n`nSetup log: $SetupLog" } else { '' }
    [System.Windows.Forms.MessageBox]::Show(($Failure + $LogHint),'Telegram STL Processing Worker setup') | Out-Null
    exit 1
} finally {
    try { Stop-Transcript | Out-Null } catch {}
}
