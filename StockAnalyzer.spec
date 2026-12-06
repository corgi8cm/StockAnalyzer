# PyInstaller build of the desktop GUI: dist\StockAnalyzer\StockAnalyzer.exe.
#   python -m PyInstaller StockAnalyzer.spec --noconfirm
# A folder build (not one file): it starts faster and Shioaji's native
# libraries load from a fixed place. Zip dist\StockAnalyzer to share it.
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas = [("logging_config.json", "."), ("src/gui/assets", "src/gui/assets")]
# The Sun Valley theme is Tcl scripts and images next to the package.
datas += collect_data_files("sv_ttk")
binaries = []
hiddenimports = []
# Shioaji and pysolace import from compiled modules, which PyInstaller cannot
# follow, so take the whole packages.
for package in ("shioaji", "pysolace"):
    package_datas, package_binaries, package_imports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_imports

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "mypy", "ruff", "IPython", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StockAnalyzer",
    console=False,
    icon="src/gui/assets/app.ico",
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="StockAnalyzer", upx=False)
