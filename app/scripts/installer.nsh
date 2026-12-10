; ReFocus additions to the electron-builder NSIS installer (DECISION DEC-045).
;
; electron-builder keeps a full copy of the installer under %LOCALAPPDATA%\<name>-updater for
; its auto-updater and never removes it. ReFocus has no auto-update, so that copy (about 700 MB)
; is deleted again right after installing, and once more on uninstall in case one was left.

!macro refocusDropInstallerCopy
  !ifdef APP_INSTALLER_STORE_FILE
    Delete "$LOCALAPPDATA\${APP_INSTALLER_STORE_FILE}"
    RMDir "$LOCALAPPDATA\${APP_PACKAGE_NAME}-updater"
  !endif
!macroend

!macro customInstall
  !insertmacro refocusDropInstallerCopy
!macroend

!macro customUnInstall
  !insertmacro refocusDropInstallerCopy
!macroend
