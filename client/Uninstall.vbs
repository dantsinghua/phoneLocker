Option Explicit
Dim sh, fs, programs, folder, item, p
If MsgBox("Remove the Cabinet Client shortcuts for this user?", 36, "Cabinet Client") <> 6 Then WScript.Quit 0
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
programs = fs.BuildPath(sh.SpecialFolders("Programs"), "ICBC Phone Cabinet")
For Each folder In Array(programs, sh.SpecialFolders("Desktop"))
  For Each item In Array("ICBC Phone Cabinet.lnk", "ICBC Phone Cabinet.url")
    p = fs.BuildPath(folder, item)
    If fs.FileExists(p) Then fs.DeleteFile p
  Next
Next
p = fs.BuildPath(programs, "Uninstall Cabinet Client.lnk")
If fs.FileExists(p) Then fs.DeleteFile p
If fs.FolderExists(programs) Then
  If fs.GetFolder(programs).Files.Count = 0 And fs.GetFolder(programs).SubFolders.Count = 0 Then fs.DeleteFolder programs
End If
p = fs.BuildPath(fs.BuildPath(sh.ExpandEnvironmentStrings("%LOCALAPPDATA%"), "ICBCPhoneCabinetClient"), "Uninstall.vbs")
If StrComp(WScript.ScriptFullName, p, vbTextCompare) = 0 Then
  fs.DeleteFile p
  folder = fs.GetParentFolderName(p)
  If fs.GetFolder(folder).Files.Count = 0 And fs.GetFolder(folder).SubFolders.Count = 0 Then fs.DeleteFolder folder
End If
MsgBox "Client shortcuts removed.", 64, "Cabinet Client"
