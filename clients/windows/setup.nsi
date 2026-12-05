Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "nsDialogs.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

!define APP "ЧПУ.Технолог"
!define EXE "CNC Assistant.exe"
!define CLIENT_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CncAssistantClient"
!define OLD_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CncAssistantLocal"
!define PS "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"

Name "${APP}"
OutFile "${OUTPUT_FILE}"
InstallDir "$PROGRAMFILES64\CNC Assistant Client"
RequestExecutionLevel admin
ManifestDPIAware true
SetCompressor zlib
ShowInstDetails show
BrandingText "ЧПУ.Технолог"

Var Mode
Var RemoteRadio
Var LocalRadio
Var Address
Var DesktopBox
Var StartBox
Var DesktopShortcut
Var StartShortcut
Var PreviousFolder
Var PreviousMode
Var ClientStaged

!define MUI_ABORTWARNING
Page custom ChooseMode SaveMode
!define MUI_DIRECTORYPAGE_TEXT_TOP "Выберите папку программы. В режиме «На этом компьютере» службы расчёта хранятся отдельно в Program Files."
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE VerifyDirectory
!insertmacro MUI_PAGE_DIRECTORY
Page custom ChooseShortcuts SaveShortcuts
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Russian"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "Для приложения требуется 64-разрядная Windows." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  SetShellVarContext all
  SetRegView 64
  ReadRegStr $PreviousFolder HKLM "${CLIENT_KEY}" "InstallLocation"
  ReadRegStr $PreviousMode HKLM "${CLIENT_KEY}" "NodeMode"
  ${If} $PreviousFolder != ""
    StrCpy $INSTDIR $PreviousFolder
  ${EndIf}

  StrCpy $Mode "remote"
  StrCpy $Address ""
  StrCpy $DesktopShortcut ${BST_UNCHECKED}
  StrCpy $StartShortcut ${BST_CHECKED}
  ${If} $PreviousFolder != ""
    IfFileExists "$DESKTOP\${APP}.lnk" 0 +2
    StrCpy $DesktopShortcut ${BST_CHECKED}
    IfFileExists "$SMPROGRAMS\CNC Assistant\${APP}.lnk" +2 0
    StrCpy $StartShortcut ${BST_UNCHECKED}
  ${EndIf}
  ${GetParameters} $0
  ${GetOptions} $0 "/MODE=" $1
  ${If} $1 == "local"
    StrCpy $Mode "local"
  ${EndIf}
  ${GetOptions} $0 "/SERVER=" $Address
  ${GetOptions} $0 "/SHORTCUTS=" $1
  ${If} $1 == "none"
  ${OrIf} $1 == "desktop"
    StrCpy $StartShortcut ${BST_UNCHECKED}
  ${ElseIf} $1 == "both"
  ${OrIf} $1 == "start"
    StrCpy $StartShortcut ${BST_CHECKED}
  ${EndIf}
  ${If} $1 == "none"
  ${OrIf} $1 == "start"
    StrCpy $DesktopShortcut ${BST_UNCHECKED}
  ${ElseIf} $1 == "both"
  ${OrIf} $1 == "desktop"
    StrCpy $DesktopShortcut ${BST_CHECKED}
  ${EndIf}
FunctionEnd

Function ChooseMode
  !insertmacro MUI_HEADER_TEXT "Режим установки" "Выберите, на каком узле будут выполняться расчёты."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateRadioButton} 0 5u 100% 14u "Подключиться к серверу"
  Pop $RemoteRadio
  ${NSD_CreateLabel} 14u 24u 93% 25u "Устанавливает приложение. Расчёты и история находятся на существующем сервере."
  Pop $0
  ${NSD_CreateRadioButton} 0 60u 100% 14u "На этом компьютере"
  Pop $LocalRadio
  ${NSD_CreateLabel} 14u 79u 93% 28u "Устанавливает приложение и службы расчёта локально"
  Pop $0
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

Function ChooseShortcuts
  !insertmacro MUI_HEADER_TEXT "Ярлыки приложения" "Выберите, откуда удобно запускать ЧПУ.Технолог."
  nsDialogs::Create 1018
  Pop $0
  ${NSD_CreateCheckbox} 0 9u 100% 14u "Создать ярлык на рабочем столе"
  Pop $DesktopBox
  ${NSD_SetState} $DesktopBox $DesktopShortcut
  ${NSD_CreateCheckbox} 0 31u 100% 14u "Создать ярлык в меню «Пуск»"
  Pop $StartBox
  ${NSD_SetState} $StartBox $StartShortcut
  nsDialogs::Show
FunctionEnd

Function SaveShortcuts
  ${NSD_GetState} $DesktopBox $DesktopShortcut
  ${NSD_GetState} $StartBox $StartShortcut
FunctionEnd

Function StageClient
  ${If} $ClientStaged != "1"
    InitPluginsDir
    SetOutPath "$PLUGINSDIR\client"
    File /r "${CLIENT_PAYLOAD}\*"
    StrCpy $ClientStaged "1"
  ${EndIf}
FunctionEnd

Function ValidateAddress
  Call StageClient
  ClearErrors
  ExecWait '"$PLUGINSDIR\client\${EXE}" --validate-address "$Address"' $0
  ${If} ${Errors}
    StrCpy $0 1
  ${EndIf}
FunctionEnd

Function VerifyDirectory
  SetErrorLevel 0
  StrCpy $3 $INSTDIR
  System::Call 'kernel32::GetFullPathNameW(w r3, i ${NSIS_MAX_STRLEN}, w .r4, p 0) i .r5'
  StrCpy $3 $4 2 1
  ${If} $5 == 0
  ${OrIf} $5 >= ${NSIS_MAX_STRLEN}
  ${OrIf} $3 != ":\"
    MessageBox MB_ICONEXCLAMATION "Выберите папку на локальном диске." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  StrCpy $INSTDIR $4
  StrCpy $0 "$PROGRAMFILES64\CNC Assistant\"
  StrLen $1 $0
  StrCpy $2 "$INSTDIR\" $1
  ${If} $2 == $0
    MessageBox MB_ICONEXCLAMATION "Выберите папку за пределами каталога служб CNC Assistant." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${If} $PreviousFolder != ""
  ${AndIf} $INSTDIR != $PreviousFolder
    MessageBox MB_ICONEXCLAMATION "Для смены папки удалите установленную версию через список приложений Windows." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  IfFileExists "$INSTDIR\${EXE}" 0 done
  ${If} $PreviousFolder == ""
    MessageBox MB_ICONEXCLAMATION "В этой папке уже есть файл CNC Assistant.exe. Выберите другую папку." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
done:
FunctionEnd

Section
  Call VerifyDirectory
  Call StageClient
  ${If} $Mode == "remote"
    ${If} $Address != ""
      Call ValidateAddress
      ${If} $0 != 0
        MessageBox MB_ICONSTOP "Не указан корректный адрес сервера." /SD IDOK
        SetErrorLevel 1
        Abort
      ${EndIf}
    ${EndIf}
  ${Else}
    DetailPrint "Установка локального узла..."
    SetOutPath "$PLUGINSDIR\payload"
    File /r "${NATIVE_PAYLOAD}\*"
    nsExec::ExecToLog '"${PS}" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\payload\services.ps1" -Action Install -Payload "$PLUGINSDIR\payload"'
    Pop $0
    ${If} $0 != "0"
      MessageBox MB_ICONSTOP "Службы не запустились. Проверьте подробности установки и журнал в ProgramData\CNC Assistant\logs." /SD IDOK
      SetErrorLevel 1
      Abort
    ${EndIf}
    DeleteRegKey HKLM "${OLD_KEY}"
  ${EndIf}

  SetOutPath "$INSTDIR"
  ClearErrors
  CopyFiles /SILENT "$PLUGINSDIR\client\*.*" "$INSTDIR"
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "Не удалось скопировать приложение. Проверьте доступ к папке и закройте запущенный клиент." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  FileOpen $0 "$INSTDIR\node.txt" w
  ${If} ${Errors}
    MessageBox MB_ICONSTOP "Не удалось записать приложение в выбранную папку." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  FileWriteUTF16LE /BOM $0 "$Mode$\r$\n$Address"
  FileClose $0

  ${If} $Mode == "remote"
  ${AndIf} $PreviousMode == "local"
    CopyFiles /SILENT "$PROGRAMFILES64\CNC Assistant\services.ps1" "$PLUGINSDIR\services.ps1"
    nsExec::ExecToLog '"${PS}" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\services.ps1" -Action Remove'
    Pop $0
    ${If} $0 != "0"
      MessageBox MB_ICONSTOP "Не удалось удалить ранее установленный локальный узел. Проверьте журнал служб." /SD IDOK
      SetErrorLevel 1
      Abort
    ${EndIf}
  ${EndIf}

  ${If} $DesktopShortcut == ${BST_CHECKED}
    CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}"
  ${Else}
    Delete "$DESKTOP\${APP}.lnk"
  ${EndIf}
  ${If} $StartShortcut == ${BST_CHECKED}
    CreateDirectory "$SMPROGRAMS\CNC Assistant"
    CreateShortCut "$SMPROGRAMS\CNC Assistant\${APP}.lnk" "$INSTDIR\${EXE}"
  ${Else}
    Delete "$SMPROGRAMS\CNC Assistant\${APP}.lnk"
  ${EndIf}
  Delete "$SMPROGRAMS\CNC Assistant\Сервер.url"
  Delete "$SMPROGRAMS\CNC Assistant\Этот компьютер.url"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKLM "${CLIENT_KEY}" "DisplayName" "${APP}"
  WriteRegStr HKLM "${CLIENT_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${CLIENT_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${CLIENT_KEY}" "NodeMode" "$Mode"
  DetailPrint "Приложение установлено в $INSTDIR."
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  SetRegView 64
  ReadRegStr $0 HKLM "${CLIENT_KEY}" "InstallLocation"
  ${If} $0 != "$INSTDIR"
    SetErrorLevel 1
    Abort
  ${EndIf}
  ReadRegStr $Mode HKLM "${CLIENT_KEY}" "NodeMode"
  SetOutPath "$TEMP"
  ${If} $Mode == "local"
    InitPluginsDir
    CopyFiles /SILENT "$PROGRAMFILES64\CNC Assistant\services.ps1" "$PLUGINSDIR\services.ps1"
    nsExec::ExecToLog '"${PS}" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\services.ps1" -Action Remove'
    Pop $0
    ${If} $0 != "0"
      SetErrorLevel 1
      Abort
    ${EndIf}
  ${EndIf}
  Delete "$SMPROGRAMS\CNC Assistant\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  RMDir "$SMPROGRAMS\CNC Assistant"
  Delete "$INSTDIR\${EXE}"
  Delete "$INSTDIR\${EXE}.config"
  Delete "$INSTDIR\Microsoft.Web.WebView2.Core.dll"
  Delete "$INSTDIR\Microsoft.Web.WebView2.WinForms.dll"
  Delete "$INSTDIR\WebView2Loader.dll"
  Delete "$INSTDIR\WebView2-LICENSE.txt"
  Delete "$INSTDIR\node.txt"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKLM "${CLIENT_KEY}"
SectionEnd
