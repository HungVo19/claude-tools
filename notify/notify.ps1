# Claude Code hook: show a Windows toast when a session is waiting for you.
# Used by the Stop and Notification hooks. Reads the hook's JSON payload from stdin.
$ErrorActionPreference = 'SilentlyContinue'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8

$raw = [Console]::In.ReadToEnd()
$data = $null
if ($raw) { $data = $raw | ConvertFrom-Json }

# Only notify for the main conversation. Skip a hook that runs inside a subagent,
# and a Stop while subagents, workflows or teammates are still running: Claude resumes when they finish.
if ($data -and $data.agent_id) { exit 0 }
if ($data -and $data.hook_event_name -eq 'Stop' -and
    @($data.background_tasks | Where-Object { @('subagent', 'workflow', 'teammate') -contains $_.type -and $_.status -eq 'running' }).Count -gt 0) { exit 0 }

$project = 'Claude Code'
if ($data -and $data.cwd) { $project = Split-Path -Leaf $data.cwd }

$event = if ($data) { $data.hook_event_name } else { '' }
switch ($event) {
    'Stop'         { $title = "Claude finished - $project"; $body = 'Done. Waiting for your next message.' }
    'Notification' { $title = "Claude needs you - $project"; $body = if ($data.message) { $data.message } else { 'Claude is waiting for your input.' } }
    default        { $title = "Claude Code - $project"; $body = 'Claude is waiting for you.' }
}

function Escape-Xml([string]$s) { [System.Security.SecurityElement]::Escape($s) }

# Find the claude process that ran this hook (so a click can focus its window),
# plus the first visible window up the parent chain as a fallback (e.g. VS Code).
function Get-SessionTarget {
    $procs = @{}
    Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name |
        ForEach-Object { $procs[[int]$_.ProcessId] = $_ }
    $claudePid = 0; $hwnd = 0; $id = $PID
    for ($i = 0; $i -lt 25; $i++) {
        $p = $procs[$id]; if (-not $p) { break }
        if (-not $claudePid -and $p.Name -like 'claude*') { $claudePid = $id }
        if ($claudePid -and $id -ne $claudePid) {
            $gp = Get-Process -Id $id -ErrorAction SilentlyContinue
            if ($gp -and $gp.MainWindowHandle -ne 0 -and $gp.ProcessName -ne 'explorer') { $hwnd = [int64]$gp.MainWindowHandle; break }
        }
        $id = [int]$p.ParentProcessId; if (-not $id) { break }
    }
    "$claudePid/$hwnd"
}

# Clicking the toast opens claude-focus:<pid>/<hwnd>, handled by focus.pyw (registered by install.py).
$launch = ''
if (Test-Path 'HKCU:\Software\Classes\claude-focus') {
    $target = Get-SessionTarget
    if ($target -ne '0/0') { $launch = " activationType=`"protocol`" launch=`"claude-focus:$target`"" }
}

try {
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

    $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
    $xml.LoadXml(@"
<toast$launch>
  <visual><binding template="ToastGeneric">
    <text>$(Escape-Xml $title)</text>
    <text>$(Escape-Xml $body)</text>
  </binding></visual>
  <audio src="ms-winsoundevent:Notification.Default"/>
</toast>
"@)
    # Windows PowerShell's registered AppUserModelID, so the toast is allowed to show.
    $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show(
        [Windows.UI.Notifications.ToastNotification]::new($xml))
} catch {
    # Fallback: tray balloon
    Add-Type -AssemblyName System.Windows.Forms
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = [System.Drawing.SystemIcons]::Information
    $n.Visible = $true
    $n.ShowBalloonTip(5000, $title, $body, 'Info')
    Start-Sleep -Seconds 6
    $n.Dispose()
}
exit 0
