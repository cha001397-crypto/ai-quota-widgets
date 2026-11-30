Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = scriptDir

pywPath = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%\Python\bin\pythonw.exe")
If Not fso.FileExists(pywPath) Then
    pywPath = "pythonw.exe"
End If

WshShell.Run """" & pywPath & """ """ & scriptDir & "\antigravity_quota_widget.pyw""", 0, False
