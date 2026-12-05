Unicode true
!include "LogicLib.nsh"
!include "nsDialogs.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

!define APP "CNC Assistant"
!define LOCAL_URL "http://127.0.0.1:8000/"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CncAssistantLocal"
!ifndef OUTPUT_FILE
  !define OUTPUT_FILE "dist\CNC-Assistant-Setup.exe"
!endif

Name "${APP}"
OutFile "${OUTPUT_FILE}"
InstallDir "$PROGRAMFILES64\${APP}"
!ifdef NATIVE_PAYLOAD
  RequestExecutionLevel admin
!else
  RequestExecutionLevel user
!endif
SetCompressor /SOLID zlib
ShowInstDetails show

Var Mode
!ifdef NATIVE_PAYLOAD
  Var RemoteRadio
  Var LocalRadio
!endif
Var AddressBox
Var Address

!ifdef NATIVE_PAYLOAD
  Page custom ChooseMode SaveMode
!endif
Page custom ReadAddress SaveAddress
Page instfiles
!ifdef NATIVE_PAYLOAD
  UninstPage uninstConfirm
  UninstPage instfiles
!endif

Function .onInit
  StrCpy $Mode "remote"
  StrCpy $Address "http://127.0.0.1:8000/"
  !ifdef NATIVE_PAYLOAD
    SetShellVarContext all
    SetRegView 64
    ${GetParameters} $0
    ${GetOptions} $0 "/MODE=" $1
    ${If} $1 == "local"
      StrCpy $Mode "local"
    ${EndIf}
  !else
    SetShellVarContext current
  !endif
FunctionEnd

!ifdef NATIVE_PAYLOAD
Function ChooseMode
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 24u "Выберите, где будут выполняться расчёты."
  Pop $0
  ${NSD_CreateRadioButton} 0 27u 100% 14u "Подключиться к API на сервере"
  Pop $RemoteRadio
  ${NSD_CreateRadioButton} 0 50u 100% 14u "Установить на этот ПК без Docker"
  Pop $LocalRadio
  ${If} $Mode == "local"
    ${NSD_Check} $LocalRadio
  ${Else}
    ${NSD_Check} $RemoteRadio
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function SaveMode
  ${NSD_GetState} $LocalRadio $0
  ${If} $0 == ${BST_CHECKED}
    StrCpy $Mode "local"
  ${Else}
    StrCpy $Mode "remote"
  ${EndIf}
FunctionEnd
!endif

Function ReadAddress
  ${If} $Mode == "local"
    Abort
  ${EndIf}
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateLabel} 0 0 100% 18u "Адрес узла, например http://192.168.1.20:8000/"
  Pop $0
  ${NSD_CreateText} 0 24u 100% 14u "$Address"
  Pop $AddressBox
  nsDialogs::Show
FunctionEnd

Function SaveAddress
  ${NSD_GetText} $AddressBox $Address
  StrCpy $0 $Address 7
  StrCpy $1 $Address 8
  StrCpy $2 ""
  ${If} $0 == "http://"
    StrCpy $2 $Address "" 7
  ${ElseIf} $1 == "https://"
    StrCpy $2 $Address "" 8
  ${EndIf}
  ${If} $2 == ""
    MessageBox MB_ICONEXCLAMATION "Введите полный адрес узла с http:// или https://."
    Abort
  ${EndIf}
FunctionEnd

Section
  CreateDirectory "$SMPROGRAMS\${APP}"
  ${If} $Mode == "remote"
    WriteINIStr "$SMPROGRAMS\${APP}\Сервер.url" "InternetShortcut" "URL" "$Address"
    DetailPrint "Ярлык сервера добавлен в меню «Пуск»."
  ${Else}
    !ifdef NATIVE_PAYLOAD
      ${IfNot} ${RunningX64}
        MessageBox MB_ICONSTOP "Для локального узла требуется 64-разрядная Windows." /SD IDOK
        SetErrorLevel 1
        Abort
      ${EndIf}
      StrCpy $INSTDIR "$PROGRAMFILES64\${APP}"
      InitPluginsDir
      SetOutPath "$PLUGINSDIR\payload"
      File /r "${NATIVE_PAYLOAD}\*"
      nsExec::ExecToLog '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\payload\services.ps1" -Action Install -Payload "$PLUGINSDIR\payload"'
      Pop $0
      ${If} $0 != "0"
        MessageBox MB_ICONSTOP "Службы не запустились. Проверьте подробности установки и журнал в ProgramData\${APP}\logs." /SD IDOK
        SetErrorLevel 1
        Abort
      ${EndIf}
      WriteINIStr "$SMPROGRAMS\${APP}\Этот компьютер.url" "InternetShortcut" "URL" "${LOCAL_URL}"
      WriteUninstaller "$INSTDIR\Uninstall.exe"
      WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "${APP} — локальный узел"
      WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
      WriteRegStr HKLM "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
    !endif
  ${EndIf}
SectionEnd

!ifdef NATIVE_PAYLOAD
Section "Uninstall"
  SetShellVarContext all
  SetRegView 64
  ${If} $INSTDIR != "$PROGRAMFILES64\${APP}"
    Abort
  ${EndIf}
  SetOutPath "$TEMP"
  InitPluginsDir
  CopyFiles /SILENT "$INSTDIR\services.ps1" "$PLUGINSDIR\services.ps1"
  nsExec::ExecToLog '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\services.ps1" -Action Remove'
  Pop $0
  ${If} $0 != "0"
    SetErrorLevel 1
    Abort
  ${EndIf}
  Delete "$SMPROGRAMS\${APP}\Этот компьютер.url"
  RMDir "$SMPROGRAMS\${APP}"
  DeleteRegKey HKLM "${UNINSTALL_KEY}"
SectionEnd
!endif
