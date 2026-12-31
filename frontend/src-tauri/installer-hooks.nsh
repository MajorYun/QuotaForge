; Remove only settings that still belong to this installation.
!macro NSIS_HOOK_POSTUNINSTALL
  Push $0
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "QuotaForge"
  StrCmp $0 '"$INSTDIR\${MAINBINARYNAME}.exe"' 0 +2
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "QuotaForge"
  ReadRegStr $0 SHCTX "${MANUPRODUCTKEY}" ""
  StrCmp $0 "$INSTDIR" 0 +2
    DeleteRegValue SHCTX "${MANUPRODUCTKEY}" ""
  DeleteRegKey /ifempty SHCTX "${MANUPRODUCTKEY}"
  DeleteRegKey /ifempty SHCTX "${MANUKEY}"
  Pop $0
!macroend

!macro QFCheckLink FOLDER
  ${If} ${FileExists} "${FOLDER}\QuotaForge.lnk"
    !insertmacro IsShortcutTarget "${FOLDER}\QuotaForge.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $ShortcutTargetMatches
    ${If} $ShortcutTargetMatches != 1
      Abort "Shortcut belongs to another installation"
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  ${If} $QFExistingDir != ""
  ${AndIf} $QFExistingDir != $INSTDIR
    Abort "Existing QuotaForge V1 directory required"
  ${EndIf}
  ${If} $QFExistingDir == ""
  ${AndIf} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
    Abort "Unregistered executable in destination"
  ${EndIf}
  ReadRegStr $0 HKCU "${MANUPRODUCTKEY}" ""
  ${If} $0 != ""
  ${AndIf} $0 != $INSTDIR
    Abort "Use the existing QuotaForge V1 directory"
  ${EndIf}
  !insertmacro QFCheckLink "$DESKTOP"
  !insertmacro QFCheckLink "$SMPROGRAMS"
!macroend

!macro QFMigrateLink FOLDER
  !insertmacro IsShortcutTarget "${FOLDER}\QuotaForge 1.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
  Pop $ShortcutTargetMatches
  ${If} $ShortcutTargetMatches = 1
    ${IfNot} ${FileExists} "${FOLDER}\QuotaForge.lnk"
      Rename "${FOLDER}\QuotaForge 1.lnk" "${FOLDER}\QuotaForge.lnk"
    ${Else}
      !insertmacro IsShortcutTarget "${FOLDER}\QuotaForge.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
      Pop $ShortcutTargetMatches
      ${If} $ShortcutTargetMatches = 1
        Delete "${FOLDER}\QuotaForge 1.lnk"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  !insertmacro QFMigrateLink "$DESKTOP"
  !insertmacro QFMigrateLink "$SMPROGRAMS"
!macroend


!macro NSIS_HOOK_PREUNINSTALL
  ReadRegStr $0 HKCU "${UNINSTKEY}" "UninstallString"
  ReadRegStr $1 HKCU "${UNINSTKEY}" "MainBinaryName"
  ${If} $0 != '"$INSTDIR\uninstall.exe"'
  ${OrIf} $1 != "${MAINBINARYNAME}.exe"
    Abort "Uninstall target mismatch"
  ${EndIf}
!macroend
