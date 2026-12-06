#define AppName "LoLrec Local Bridge"
#define AppVersion "1.0.0"
#define AppPublisher "LoLrec"

[Setup]
AppId={{7C5C50A8-BA42-4ED0-86C7-1B2D1321CC51}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\LoLrec
DefaultGroupName=LoLrec
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=LoLrecSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\LoLrecBridge.exe

[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 LoLrec 바로 가기 만들기"; GroupDescription: "추가 작업:"; Flags: unchecked

[Files]
Source: "..\dist\LoLrecBridge\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\LoLrec 로컬 앱"; Filename: "{app}\LoLrecBridge.exe"
Name: "{autodesktop}\LoLrec 로컬 앱"; Filename: "{app}\LoLrecBridge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LoLrecBridge.exe"; Description: "설치 후 LoLrec 로컬 앱 실행"; Flags: postinstall nowait skipifsilent
