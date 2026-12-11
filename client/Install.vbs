Option Explicit
Dim sh, fs, url, match, edge, target, programs, folder, desktop, shortcut, installed, item
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
If WScript.Arguments.Count > 0 Then
  url = Trim(WScript.Arguments(0))
Else
  url = Trim(InputBox("Enter the department server URL (HTTP or HTTPS):", "Cabinet Client Setup", "http://127.0.0.1:18769/"))
End If
If Len(url) = 0 Then WScript.Quit 0
Set match = New RegExp
match.Pattern = "^https?://([a-z0-9][a-z0-9.-]*|\[[a-f0-9:]+\])(:[0-9]{1,5})?(/[a-z0-9][a-z0-9_-]*)?/?$"
match.IgnoreCase = True
If Not match.Test(url) Then
  MsgBox "Enter an HTTP or HTTPS application address, for example https://infra.greydan.xin/phonelocker/.", 48, "Cabinet Client Setup"
  WScript.Quit 2
End If
If Right(url, 1) <> "/" Then url = url & "/"
edge = ""
For Each item In Array("%ProgramFiles(x86)%", "%ProgramFiles%", "%LOCALAPPDATA%")
  target = fs.BuildPath(sh.ExpandEnvironmentStrings(item), "Microsoft\Edge\Application\msedge.exe")
  If fs.FileExists(target) Then
    edge = target
    Exit For
  End If
Next
programs = fs.BuildPath(sh.SpecialFolders("Programs"), "ICBC Phone Cabinet")
If Not fs.FolderExists(programs) Then fs.CreateFolder programs
desktop = sh.SpecialFolders("Desktop")
installed = fs.BuildPath(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%"), "ICBCPhoneCabinetClient")
If Not fs.FolderExists(installed) Then fs.CreateFolder installed
For Each folder In Array(programs, desktop)
  If Len(edge) > 0 Then
    Set shortcut = sh.CreateShortcut(fs.BuildPath(folder, "ICBC Phone Cabinet.lnk"))
    shortcut.TargetPath = edge
    shortcut.Arguments = "--app=""" & url & """"
    shortcut.Description = "Department phone cabinet approvals"
  Else
    Set shortcut = sh.CreateShortcut(fs.BuildPath(folder, "ICBC Phone Cabinet.url"))
    shortcut.TargetPath = url
  End If
  shortcut.Save
Next
target = fs.BuildPath(fs.GetParentFolderName(WScript.ScriptFullName), "Uninstall.vbs")
fs.CopyFile target, fs.BuildPath(installed, "Uninstall.vbs"), True
Set shortcut = sh.CreateShortcut(fs.BuildPath(programs, "Uninstall Cabinet Client.lnk"))
shortcut.TargetPath = fs.BuildPath(sh.ExpandEnvironmentStrings("%SystemRoot%"), "System32\wscript.exe")
shortcut.Arguments = """" & fs.BuildPath(installed, "Uninstall.vbs") & """"
shortcut.Save
MsgBox "Client shortcuts are ready on the desktop and in the Start menu.", 64, "Cabinet Client Setup"
