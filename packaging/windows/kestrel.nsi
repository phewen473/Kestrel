; Kestrel setup program for Windows (NSIS script).
; Built by build_windows.ps1, which passes three values:
;   /DVERSION=0.25   the specification version the program follows
;   /DCOMMIT=abc1234 the source commit it was built from
;   /DSRC=<folder>   the finished program folder to install (dist\Kestrel)
;   /DOUT=<file>     the setup program to write
;
; Kestrel's own update uses two more options (since 0.44R3; before that a PowerShell helper did this, and some
; antivirus programs blocked it):  Kestrel-Setup-x.exe /S /WAITPID=1234 /RESTART
;   /WAITPID=n  wait (up to 5 minutes) for process n, the running Kestrel, to close before installing; install nothing if it does not
;   /RESTART    when installed, start Kestrel again with the options in kestrel_restart.txt beside this setup program
; Each step is written to update_log.txt beside this setup program.
; It installs Kestrel for the current user under %LOCALAPPDATA%\Programs\Kestrel (since 0.42; no administrator
; rights needed, so Kestrel can update itself), adds Start-menu entries (and a desktop shortcut if chosen), and
; registers an uninstaller under Apps. An older all-users copy in Program Files is offered for removal.
; Each user's own settings, contacts and logs live in %LOCALAPPDATA%\Kestrel and are not touched.

Unicode true                                   ; Unicode text throughout
!include "MUI2.nsh"                            ; the standard modern installer pages
!include "x64.nsh"                             ; tests for 64-bit Windows
!include "LogicLib.nsh"                        ; ${If} and friends
!include "FileFunc.nsh"                        ; reading options from the command line (GetParameters, GetOptions)

Var WaitPid                                    ; an update: the Kestrel process to wait for before installing (since 0.44R3)
Var Restart                                    ; an update: start Kestrel again when done (1) or not (0)

Name "Kestrel ${VERSION}"                      ; the name shown in the installer
OutFile "${OUT}"                               ; the setup program to write
InstallDir "$LOCALAPPDATA\Programs\Kestrel"   ; installed for this user (since 0.42; was Program Files)
InstallDirRegKey HKCU "Software\Kestrel" "InstallDir"  ; a reinstall offers the folder used before
RequestExecutionLevel user                     ; no administrator rights: a per-user install (since 0.42)
SetCompressor /SOLID lzma                      ; the smallest setup program
BrandingText "Kestrel ${VERSION} (${COMMIT})"  ; shown at the bottom of each page

!define MUI_ICON "kestrel.ico"                 ; the installer's own icon
!define MUI_UNICON "kestrel.ico"               ; and the uninstaller's
!define MUI_ABORTWARNING                       ; ask before abandoning the installation
!define MUI_WELCOMEPAGE_TEXT "This will install Kestrel ${VERSION}, an adaptive amateur HF digital mode for short messages.$\r$\n$\r$\nEverything Kestrel needs is included: its own copy of Python and its libraries, and Hamlib's rig control program (rigctld) for tuning and keying the radio. Nothing else needs to be installed first.$\r$\n$\r$\nYou need an amateur radio license to transmit."  ; the first page
!define MUI_FINISHPAGE_RUN "$INSTDIR\Kestrel.exe"       ; offer to start Kestrel at the end
!define MUI_FINISHPAGE_RUN_TEXT "Start Kestrel now"     ; the words beside that tick box
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\README.txt" ; offer to show the getting-started notes
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Show the getting-started notes"  ; the words beside that tick box

!insertmacro MUI_PAGE_WELCOME                  ; welcome
!insertmacro MUI_PAGE_LICENSE "${SRC}\docs\LICENSES.txt"  ; the licenses (Kestrel, its specification, Hamlib)
!insertmacro MUI_PAGE_COMPONENTS               ; choose the optional desktop shortcut
!insertmacro MUI_PAGE_DIRECTORY                ; where to install
!insertmacro MUI_PAGE_INSTFILES                ; the copying
!insertmacro MUI_PAGE_FINISH                   ; done
!insertmacro MUI_UNPAGE_CONFIRM                ; uninstall: are you sure?
!insertmacro MUI_UNPAGE_INSTFILES              ; uninstall: the removing
!insertmacro MUI_LANGUAGE "English"            ; the installer's language

Function UpdateLog                             ; add the line on the stack to update_log.txt beside this setup program (updates only)
  Exch $0                                      ; the line
  Push $1                                      ; saved
  Push $2                                      ; saved
  Push $3                                      ; saved
  Push $4                                      ; saved
  Push $5                                      ; saved
  Push $6                                      ; saved
  System::Call '*(&i2,&i2,&i2,&i2,&i2,&i2,&i2,&i2) p .r1'  ; room for a SYSTEMTIME
  System::Call 'kernel32::GetLocalTime(p r1)'  ; the local date and time
  System::Call '*$1(&i2 .r2, &i2 .r3, &i2, &i2 .r4, &i2 .r5, &i2 .r6, &i2 .r7, &i2)'  ; year, month, day, hour, minute, second
  System::Free $1                              ; given back
  IntFmt $3 "%02d" $3                          ; month, two digits
  IntFmt $4 "%02d" $4                          ; day, two digits
  IntFmt $5 "%02d" $5                          ; hour, two digits
  IntFmt $6 "%02d" $6                          ; minute, two digits
  IntFmt $7 "%02d" $7                          ; second, two digits
  FileOpen $1 "$EXEDIR\update_log.txt" a       ; the log, to add to
  ${If} $1 != ""                               ; it opened
    FileSeek $1 0 END                          ; at its end
    FileWrite $1 "$2-$3-$4 $5:$6:$7 $0$\r$\n"  ; one dated line
    FileClose $1                               ; done
  ${EndIf}                                     ; (a log that will not open is not a reason to stop)
  Pop $6                                       ; restored
  Pop $5                                       ; restored
  Pop $4                                       ; restored
  Pop $3                                       ; restored
  Pop $2                                       ; restored
  Pop $1                                       ; restored
  Pop $0                                       ; restored
FunctionEnd

!macro Log text                                ; write one line to the update log, only during Kestrel's own update
  ${If} $WaitPid != ""                         ; an update started by Kestrel
    Push "${text}"                             ; the line
    Call UpdateLog                             ; written
  ${EndIf}                                     ; an ordinary install writes no log
!macroend

Function WaitForKestrel                        ; an update: wait for the running Kestrel to close (since 0.44R3)
  !insertmacro Log "setup waiting for Kestrel (process $WaitPid) to close"  ; recorded
  System::Call 'kernel32::OpenProcess(i 0x00100000, i 0, i $WaitPid) p .r0'  ; SYNCHRONIZE access to that process; 0 if it has already gone
  ${If} $0 P<> 0                               ; it is still there
    System::Call 'kernel32::WaitForSingleObject(p r0, i 300000) i .r1'  ; wait for it to end, at most 5 minutes
    System::Call 'kernel32::CloseHandle(p r0)'  ; given back
    ${If} $1 <> 0                              ; it did not end in time (or the wait failed)
      !insertmacro Log "Kestrel did not close within 5 minutes; nothing was installed"  ; recorded
      SetErrorLevel 3                          ; the reason, for anyone who asks
      Quit                                     ; never install over a running Kestrel
    ${EndIf}                                   ; it ended
  ${EndIf}                                     ; gone
  Sleep 1500                                   ; let Windows release Kestrel's files and the radio's port
  !insertmacro Log "Kestrel has closed; installing Kestrel ${VERSION}"  ; recorded
FunctionEnd

Function .onInit                               ; before anything is shown
  ${IfNot} ${RunningX64}                       ; 32-bit Windows
    MessageBox MB_ICONSTOP "Kestrel needs 64-bit Windows 10 or 11."  ; cannot run there
    Abort                                      ; stop
  ${EndIf}
  SetRegView 64                                ; use the 64-bit registry
  ${GetParameters} $R0                         ; this setup program's own options
  ${GetOptions} $R0 "/WAITPID=" $WaitPid       ; an update from Kestrel names the process to wait for
  ${If} ${Errors}                              ; not given
    StrCpy $WaitPid ""                         ; an ordinary install
  ${EndIf}                                     ; read
  ClearErrors                                  ; fresh for the next test
  StrCpy $Restart 0                            ; not unless asked
  ${GetOptions} $R0 "/RESTART" $R1             ; start Kestrel again afterwards?
  ${IfNot} ${Errors}                           ; asked
    StrCpy $Restart 1                          ; yes
  ${EndIf}                                     ; read
  ClearErrors                                  ; fresh again
  ${If} $WaitPid != ""                         ; an update started by Kestrel
    Call WaitForKestrel                        ; wait for it to close first (quits if it never does)
  ${EndIf}                                     ; ready to install
  ReadRegStr $1 HKLM "Software\Kestrel" "InstallDir"  ; an all-users copy installed by 0.41 or earlier, if any
  ${If} $1 != ""                               ; there is one
  ${AndIf} ${FileExists} "$1\Uninstall.exe"     ; and its uninstaller is still there
    IfSilent oldkept                           ; a silent install never asks (an update from 0.42 on finds none)
    MessageBox MB_YESNO|MB_ICONQUESTION "An older Kestrel is installed for all users in$\r$\n$1$\r$\n$\r$\nKestrel now installs for you alone, so it can update itself. Remove the old copy now? Windows will ask for permission. Your settings, contacts and logs are kept either way." IDNO oldkept  ; ask
    ExecShellWait "runas" "$1\Uninstall.exe" "/S _?=$1"  ; run its uninstaller with administrator rights, silently, and wait
    RMDir /r "$1"                               ; its folder (and the uninstaller, which _?= leaves behind), if Windows allows
    oldkept:                                   ; carry on either way
  ${EndIf}                                     ; done with the old copy
FunctionEnd

Section "Kestrel (required)" SecMain           ; the program itself
  SectionIn RO                                 ; always installed
  SetShellVarContext current                   ; Start-menu entries for this user
  RMDir /r "$INSTDIR\_internal"                ; an older version's libraries go first, so none are left behind
  SetOutPath "$INSTDIR"                        ; copy into the installation folder
  File /r "${SRC}\*.*"                         ; everything in the finished program folder
  CreateDirectory "$SMPROGRAMS\Kestrel"        ; the Start-menu folder
  CreateShortcut "$SMPROGRAMS\Kestrel\Kestrel.lnk" "$INSTDIR\Kestrel.exe"  ; start the panel
  CreateShortcut "$SMPROGRAMS\Kestrel\Kestrel - second radio.lnk" "$INSTDIR\Kestrel.exe" "--profile second"  ; a second panel with its own settings, for a second radio
  CreateShortcut "$SMPROGRAMS\Kestrel\Getting started.lnk" "$INSTDIR\README.txt"  ; the notes
  CreateShortcut "$SMPROGRAMS\Kestrel\Uninstall Kestrel.lnk" "$INSTDIR\Uninstall.exe"  ; remove it
  WriteUninstaller "$INSTDIR\Uninstall.exe"    ; the uninstaller
  WriteRegStr HKCU "Software\Kestrel" "InstallDir" "$INSTDIR"  ; remember where it went
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "DisplayName" "Kestrel"  ; listed under Apps
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "DisplayVersion" "${VERSION} (${COMMIT})"  ; its version
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "Publisher" "Kestrel project"  ; who it is from
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "DisplayIcon" "$INSTDIR\Kestrel.exe"  ; its icon
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "UninstallString" '"$INSTDIR\Uninstall.exe"'  ; how to remove it
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "NoModify" 1  ; no "change" button
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel" "NoRepair" 1  ; no "repair" button
SectionEnd

Function .onInstSuccess                        ; the files are in place
  !insertmacro Log "Kestrel ${VERSION} installed"  ; recorded
  ${If} $Restart == 1                          ; Kestrel asked to be started again
    StrCpy $1 ""                               ; its options, if any
    FileOpen $0 "$EXEDIR\kestrel_restart.txt" r  ; written by Kestrel before it closed
    ${If} $0 != ""                             ; there is one
      FileRead $0 $1                           ; its one line
      FileClose $0                             ; done
      ${Do}                                    ; drop any line ending at its end (Kestrel writes none, but an edited file may have one)
        StrCpy $2 $1 1 -1                      ; the last character
        ${If} $2 == "$\r"                      ; a carriage return
        ${OrIf} $2 == "$\n"                    ; or a line feed
          StrCpy $1 $1 -1                      ; removed
        ${Else}                                ; anything else
          ${ExitDo}                            ; done
        ${EndIf}                               ; checked
      ${Loop}                                  ; look again
    ${EndIf}                                   ; read
    SetOutPath "$INSTDIR"                      ; Kestrel starts in its own folder
    ClearErrors                                ; so a refusal below is this one
    Exec '"$INSTDIR\Kestrel.exe" $1'           ; started again, with the same options (its profile)
    ${If} ${Errors}                            ; Windows would not start it
      !insertmacro Log "Kestrel could not be started again; start it from the Start menu"  ; recorded
    ${Else}                                    ; started
      !insertmacro Log "Kestrel started again"  ; recorded
    ${EndIf}                                   ; done
  ${EndIf}                                     ; done
FunctionEnd

Function .onInstFailed                         ; the copying failed
  !insertmacro Log "installing failed; Kestrel was not started again"  ; recorded
FunctionEnd

Section "Desktop shortcut" SecDesktop          ; optional
  SetShellVarContext current                   ; for this user
  CreateShortcut "$DESKTOP\Kestrel.lnk" "$INSTDIR\Kestrel.exe"  ; the shortcut
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN    ; the descriptions shown on the components page
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} "The Kestrel control panel, its own Python, and Hamlib's rig control program."  ; the program
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "A Kestrel shortcut on the desktop."  ; the shortcut
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"                            ; removing Kestrel
  SetShellVarContext current                   ; the entries made for this user
  SetRegView 64                                ; the 64-bit registry
  RMDir /r "$INSTDIR"                          ; the program folder
  RMDir /r "$SMPROGRAMS\Kestrel"               ; the Start-menu folder
  Delete "$DESKTOP\Kestrel.lnk"                ; the desktop shortcut, if made
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\Kestrel"  ; the Apps entry
  DeleteRegKey HKCU "Software\Kestrel"         ; the remembered folder
  MessageBox MB_ICONINFORMATION "Kestrel has been removed.$\r$\n$\r$\nYour own settings, contacts and logs were kept, in the Kestrel folder under %LOCALAPPDATA%. Delete that folder too if you no longer want them." /SD IDOK  ; say what was kept
SectionEnd
