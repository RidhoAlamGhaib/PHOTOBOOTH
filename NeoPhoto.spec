# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs

datas = [('EDSDK/Dll', 'EDSDK/Dll'), ('stickers', 'stickers'), ('foto_bareng', 'foto_bareng'), ('models', 'models')]
binaries = []
datas += collect_data_files('mediapipe')
datas += collect_data_files('googleapiclient')
datas += collect_data_files('certifi')
binaries += collect_dynamic_libs('mediapipe')


a = Analysis(
    ['NeoPhoto.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['canon_edsdk', 'effects', 'stickers', 'fotobareng', 'remote_sync', 'guide', 'PyQt5.QtSvg', 'beauty', 'looks', 'dnp_status', 'web_bridge', 'PyQt5.QtWebEngineWidgets', 'win32print', 'win32ui', 'win32con', 'qrcode', 'truststore', 'certifi', 'google.oauth2.credentials', 'google_auth_oauthlib.flow', 'google.auth.transport.requests', 'googleapiclient.discovery', 'googleapiclient.http', 'mediapipe'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='NeoPhoto',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX breaks Qt's DLLs (qwindows.dll): "Could not find the Qt platform plugin"
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
