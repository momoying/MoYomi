Option Explicit

Dim shell, files, folder, python, exitCode
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
python = files.BuildPath(folder, ".venv\Scripts\python.exe")

If Not files.FileExists(python) Then
    MsgBox "MoYomi could not find .venv\Scripts\python.exe.", vbExclamation, "MoYomi"
    WScript.Quit 1
End If

shell.CurrentDirectory = folder
exitCode = shell.Run("""" & python & """ ui.py", 0, True)
If exitCode <> 0 Then
    MsgBox "MoYomi exited with an error. Run start_ui.bat to see the details.", vbExclamation, "MoYomi"
End If
WScript.Quit exitCode
