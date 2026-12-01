# Spec di PyInstaller per Selecta (Fase 12). Uso, dalla radice del repository e con il pacchetto
# installato (non in modalità editable) insieme a requirements/build.txt:
#
#     pyinstaller --noconfirm --clean packaging/selecta.spec
#
# Risultato: dist/selecta/ con l'eseguibile `selecta` (o `selecta.exe`) e la cartella `_internal`;
# su macOS anche dist/Selecta.app (stesso contenuto, da aprire con un doppio clic).
# Windows e macOS: senza finestra console («windowed»): si avvia con un doppio clic, il browser
# si apre da solo e gli errori vanno in <cartella dati>/logs/selecta.log (backend/selecta/cli.py).
# Modalità «onedir» (cartella): un solo processo, avvio rapido, nessuna estrazione temporanea a
# ogni avvio. Il processo figlio dei RAW si chiude con il server (docs/distribution.md).
# PyInstaller non fa cross-compilazione: ogni sistema si costruisce sul proprio runner.

import importlib.metadata
import os
import importlib.util
import platform
import sys

WINDOWED = sys.platform in ("win32", "darwin")
# Logo ufficiale (generato da scripts/genera_icone.py): .ico nell'eseguibile Windows e .icns in
# Selecta.app da packaging/icons. Linux: selecta.svg/.png hanno una sola fonte,
# backend/selecta/icons (dati del pacchetto, anche nella wheel), copiata accanto all'eseguibile
# dal workflow.
ICONS = os.path.join(SPECPATH, "icons")  # noqa: F821 - definita da PyInstaller

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# Metadati del pacchetto: `selecta.__version__` li legge con importlib.metadata.
datas = copy_metadata("selecta-photo")
# Frontend compilato (selecta/web), tabella prezzi e profili.
datas += collect_data_files("selecta")

hiddenimports = []
# uvicorn sceglie protocolli e loop per nome (import dinamici).
hiddenimports += collect_submodules("uvicorn")
# Il figlio dei RAW importa questi moduli per nome (importlib), invisibili all'analisi.
hiddenimports += ["selecta.raw_child"]
if importlib.util.find_spec("rawpy") is not None:
    hiddenimports += collect_submodules("rawpy")
else:  # una build senza rawpy non deve passare inosservata
    raise SystemExit("rawpy is not installed: the executable must include RAW support")

a = Analysis(
    ["selecta_entry.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # Strumenti di sviluppo e interfacce grafiche: non servono all'app.
    # readline (libreadline è GPL-3) e curses: moduli interattivi della libreria standard, mai
    # usati da un server. psutil arriva solo da numpy.testing (import facoltativo).
    # packaging/binaries.py (GPL_LIBRARIES) e il test di fumo controllano che non rientrino.
    excludes=[
        "tkinter",
        "pytest",
        "_pytest",
        "IPython",
        "matplotlib",
        "PyInstaller",
        "readline",
        "curses",
        "_curses",
        "psutil",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="selecta",
    debug=False,
    strip=False,
    upx=False,  # UPX aumenta i falsi positivi degli antivirus
    # Linux: con console (il gestore di file avvia selecta.desktop senza terminale, e da terminale
    # si vedono URL e log). Windows e macOS: nessuna finestra console.
    console=not WINDOWED,
    icon=os.path.join(ICONS, "selecta.ico") if sys.platform == "win32" else None,
    # macOS: firma ad hoc automatica (necessaria su Apple Silicon); nessuna identità reale.
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="selecta")

if sys.platform == "darwin":
    # Selecta.app per arm64 e Intel. Senza icona del Dock (LSUIElement): non ha finestre né
    # menu; si chiude dalla pagina (Quit) o da sola quando la pagina si chiude.
    sys.path.insert(0, SPECPATH)  # noqa: F821 - definita da PyInstaller
    from targets import TARGETS

    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    minimum = TARGETS["macos-arm64" if arch == "arm64" else "macos-x86_64"]["macos_min"]
    version = importlib.metadata.version("selecta-photo")
    app = BUNDLE(
        coll,
        name="Selecta.app",
        icon=os.path.join(ICONS, "selecta.icns"),  # CFBundleIconFile
        bundle_identifier="io.github.leofrizzy28.selecta",
        version=version,
        info_plist={
            "CFBundleName": "Selecta",
            "CFBundleDisplayName": "Selecta",
            "CFBundleShortVersionString": version,
            "LSMinimumSystemVersion": minimum,
            "LSUIElement": True,
            "NSHighResolutionCapable": True,
        },
    )
