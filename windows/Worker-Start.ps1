param([switch]$Tray, [switch]$Configure)
& (Join-Path $PSScriptRoot 'Worker-Tray.ps1') @PSBoundParameters
