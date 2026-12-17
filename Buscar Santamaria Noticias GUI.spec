# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [
    ('filtro_fuentes_bloqueadas.py', '.'),
    ('blindado_icon.ico', '.'),
    ('ia_evergreen.py', '.'),
    ('Fuentes_SEO.xlsx', '.'),
]
binaries = []
hiddenimports = [
    'filtro_fuentes_bloqueadas',
    'ia_evergreen',
    'groq',
    'core',
    'core.config',
    'core.search',
    'core.scraper',
    'core.filters',
    'core.ai_tags',
    'core.db',
    'core.excel_exporter',
    'core.logger',
    'httpx',
    'anyio',
    'sniffio',
    'distro',
    'aiohttp',
]
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

tmp_ret_babel = collect_all('babel')
datas += tmp_ret_babel[0]; binaries += tmp_ret_babel[1]; hiddenimports += tmp_ret_babel[2]


a = Analysis(
    ['app_gui.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='Buscador Santamaria 8.0 - Actualización',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='blindado_icon.ico',
)
