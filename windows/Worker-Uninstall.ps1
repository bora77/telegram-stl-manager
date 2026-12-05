$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName System.Windows.Forms
    $HomeDir = Join-Path $env:LOCALAPPDATA 'TelegramSTLWorker'
    $Installer = Join-Path $HomeDir 'installer'
    $Environment = Join-Path $HomeDir 'environment'
    foreach ($Path in @($HomeDir,$Installer,$Environment)) {
        if ((Test-Path -LiteralPath $Path) -and ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Worker folder is a link or junction; nothing was removed.' }
    }
    if (!(Test-Path -LiteralPath (Join-Path $Installer 'owns-environment'))) { throw 'Worker ownership marker is missing; nothing was removed.' }
    $Records = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DistributionName -eq 'TelegramSTLWorker' })
    if ($Records.Count -gt 1) { throw 'Ambiguous worker registration; nothing was removed.' }
    if ($Records.Count -eq 1) {
        $Actual = [IO.Path]::GetFullPath(($Records[0].BasePath -replace '^\\\\\?\\','')).TrimEnd('\','/')
        $Expected = [IO.Path]::GetFullPath($Environment).TrimEnd('\','/')
        if (![string]::Equals($Actual,$Expected,[StringComparison]::OrdinalIgnoreCase)) { throw 'This worker environment belongs to another installation.' }
    }
    $Answer = [System.Windows.Forms.MessageBox]::Show('Stop and uninstall the processing worker? Its private WSL environment, pairing settings and temporary processing files will be deleted. Original files on network shares and Windows drives are never deleted. Other WSL environments, the manager and Ollama remain unchanged. Do not keep personal files inside this dedicated worker environment.','Uninstall processing worker','YesNo','Warning','Button2')
    if ($Answer -ne 'Yes') { exit 0 }
    try { $ExitSignal=[Threading.EventWaitHandle]::OpenExisting('Local\TelegramSTLWorkerTrayExit');$ExitSignal.Set() | Out-Null;$ExitSignal.Dispose() } catch [Threading.WaitHandleCannotBeOpenedException] {}
    if ($Records.Count -eq 1) {
        & wsl.exe -d TelegramSTLWorker -u stl --exec /home/stl/telegram-stl/runtime/python/bin/python3 /home/stl/telegram-stl/windows/worker-storage-guard.py
        if ($LASTEXITCODE -ne 0) { throw 'Storage safety check failed. The worker environment was retained.' }
        & wsl.exe --terminate TelegramSTLWorker
        if ($LASTEXITCODE -ne 0) { throw 'Could not stop the worker environment.' }
        & wsl.exe --unregister TelegramSTLWorker
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove the worker environment.' }
    }
    Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'TelegramSTLWorkerSetup' -ErrorAction SilentlyContinue
    Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TelegramSTLWorker' -Recurse -ErrorAction SilentlyContinue
    $ShortcutPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Telegram STL Processing Worker.lnk'
    if (Test-Path -LiteralPath $ShortcutPath) {
        $Shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($ShortcutPath)
        if ($Shortcut.WorkingDirectory -eq $Installer) { Remove-Item -LiteralPath $ShortcutPath }
    }
    Remove-Item -LiteralPath $HomeDir -Recurse -Force
    [System.Windows.Forms.MessageBox]::Show('Worker removed. External storage and other WSL environments were not changed.','Processing worker') | Out-Null
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
