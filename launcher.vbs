Set WShell = CreateObject("WScript.Shell")
WShell.CurrentDirectory = "C:\Users\Dell\Documents\VS code documents\Video downloader"
WShell.Run """C:\Users\Dell\AppData\Local\Programs\Python\Python312\pythonw.exe"" ""C:\Users\Dell\Documents\VS code documents\Video downloader\kielplay_qt.py""", 1, False