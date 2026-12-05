Unicode true
RequestExecutionLevel user
Name "Рабочее место технолога ЧПУ"
!include "LogicLib.nsh"
!ifdef LAUNCHER
OutFile "../../dist/CNC-Workplace.exe"
SilentInstall silent
Section
  ReadINIStr $0 "$EXEDIR\workplace.ini" "server" "url"
  StrCpy $1 $0 7
  StrCpy $2 $0 8
  ${If} $1 != "http://"
  ${AndIf} $2 != "https://"
    MessageBox MB_ICONSTOP "Укажите адрес HTTP или HTTPS в файле workplace.ini рядом с приложением."
    Quit
  ${EndIf}
  ExecShell "open" "$0"
  IfErrors 0 +2
    MessageBox MB_ICONSTOP "Не удалось открыть адрес сервера в браузере."
SectionEnd
!else
!include "MUI2.nsh"
!include "nsDialogs.nsh"
OutFile "../../dist/CNC-Workplace-Setup.exe"
InstallDir "$LOCALAPPDATA\CNC-Workplace"
Var UrlBox
Var ServerUrl
Page custom ServerPage SaveServer
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"
Function ServerPage
  !insertmacro MUI_HEADER_TEXT "Подключение к серверу" "Укажите адрес рабочего места технолога."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 35u "Для запуска рядом с Docker используйте адрес с этого компьютера. Для заводского сервера введите адрес из внутренней сети."
  Pop $0
  ReadINIStr $ServerUrl "$INSTDIR\workplace.ini" "server" "url"
  ${If} $ServerUrl == ""
    StrCpy $ServerUrl "http://127.0.0.1:18080/"
  ${EndIf}
  ${NSD_CreateText} 0 40u 100% 14u "$ServerUrl"
  Pop $UrlBox
  nsDialogs::Show
FunctionEnd
Function SaveServer
  ${NSD_GetText} $UrlBox $ServerUrl
  StrCpy $1 $ServerUrl 7
  StrCpy $2 $ServerUrl 8
  ${If} $1 != "http://"
  ${AndIf} $2 != "https://"
    MessageBox MB_ICONEXCLAMATION "Введите адрес, начинающийся с http:// или https://."
    Abort
  ${EndIf}
FunctionEnd
Section
  SetOutPath "$INSTDIR"
  File "..\..\dist\CNC-Workplace.exe"
  WriteINIStr "$INSTDIR\workplace.ini" "server" "url" "$ServerUrl"
  CreateShortcut "$SMPROGRAMS\Технолог ЧПУ.lnk" "$INSTDIR\CNC-Workplace.exe"
  CreateShortcut "$DESKTOP\Технолог ЧПУ.lnk" "$INSTDIR\CNC-Workplace.exe"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CNCWorkplace" "DisplayName" "Рабочее место технолога ЧПУ"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CNCWorkplace" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd
Section "Uninstall"
  Delete "$SMPROGRAMS\Технолог ЧПУ.lnk"
  Delete "$DESKTOP\Технолог ЧПУ.lnk"
  Delete "$INSTDIR\workplace.ini"
  Delete "$INSTDIR\CNC-Workplace.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\CNCWorkplace"
SectionEnd
!endif
