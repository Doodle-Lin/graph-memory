param([ValidateSet('Enable','Disable','Status')][string]$Action='Status')
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$script=Join-Path $PSScriptRoot 'team\supervisor.py'
$data=Join-Path $env:LOCALAPPDATA 'GraphMemory\workspace-v1'
$cache=Join-Path $data 'roundtable'
$flag=Join-Path $cache 'login.enabled'
$path=Join-Path ([Environment]::GetFolderPath('Startup')) 'Graph Memory.lnk'
$backup=Join-Path $cache 'previous-startup.lnk'
$legacy=Join-Path $root 'startup.vbs'
$arguments='-B "'+$script+'" --data-dir "'+$data+'"'
$link=(New-Object -ComObject WScript.Shell).CreateShortcut($path)
$owned=($link.Arguments -eq $arguments -and (Split-Path $link.TargetPath -Leaf) -eq 'pythonw.exe')
if ($Action -eq 'Enable') {
    $python=(Get-Command pythonw.exe -CommandType Application | Select-Object -First 1).Source
    if (!(Test-Path -LiteralPath $script) -or !(Test-Path -LiteralPath (Join-Path $root 'src-tauri\target\debug\graph-memory-service.exe'))) {
        throw 'Build graph-memory-service before enabling team startup.'
    }
    [void][IO.Directory]::CreateDirectory($cache)
    if ((Test-Path -LiteralPath $path) -and !$owned) {
        if ($link.TargetPath -ne $legacy -or (Test-Path -LiteralPath $legacy)) {
            throw 'Existing startup shortcut belongs to another application.'
        }
        if (!(Test-Path -LiteralPath $backup)) { Copy-Item -LiteralPath $path -Destination $backup }
    }
    $link.TargetPath=$python
    $link.Arguments=$arguments
    $link.WorkingDirectory=$root
    $link.Description='Graph Memory team supervisor'
    $link.Save()
    [IO.File]::WriteAllText($flag,'enabled')
    Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden
    $owned=$true
}
if ($Action -eq 'Disable') {
    if (Test-Path -LiteralPath $flag) { Remove-Item -LiteralPath $flag }
    if ($owned) {
        if (Test-Path -LiteralPath $backup) { Copy-Item -LiteralPath $backup -Destination $path -Force }
        else { Remove-Item -LiteralPath $path }
    }
}
[pscustomobject]@{Enabled=($owned -and (Test-Path -LiteralPath $flag));Shortcut=$path;Log=(Join-Path $cache 'supervisor.log')}
