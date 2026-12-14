' Claude Code usage widget launcher (no console window; single instance)
Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = scriptDir

candidates = Array( _
    "%LOCALAPPDATA%\Python\bin\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe" _
)

pywPath = "pythonw.exe"
For Each c In candidates
    expanded = WshShell.ExpandEnvironmentStrings(c)
    If fso.FileExists(expanded) Then
        pywPath = expanded
        Exit For
    End If
Next

WshShell.Run """" & pywPath & """ """ & scriptDir & "\claude_quota_widget.pyw""", 0, False
