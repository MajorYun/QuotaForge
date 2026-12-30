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
