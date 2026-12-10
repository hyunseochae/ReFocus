"""Stage a self-contained backend for the installer (DECISION DEC-045).

  .venv/Scripts/python scripts/build_runtime.py --out ../app/stage           # stage
  .venv/Scripts/python scripts/build_runtime.py --out ../app/stage --check   # stage, then self-check

Run it with the project's venv Python. It copies the interpreter the venv was made from and the
venv's site-packages, so the installed app runs exactly what the tests ran:

  <out>/python/            python.exe, the standard library, site-packages, python311._pth
  <out>/backend/refocus/   the backend package, without devtools.py (FR-36: no simulation path)
  <out>/licenses/          THIRD_PARTY_NOTICES.txt, sbom.cdx.json, licence texts of the UI packages

The models are not copied here: the installer takes them straight from backend/models.

Left out on purpose:
  - the CUDA runtime (nvidia-*, about 1.9 GB): the installer would pass the 2 GB NSIS limit.
    Transcription falls back to CPU int8 (FR-26).
  - pytest, pip, setuptools: not used at run time.

The self-check opens no camera and no microphone and touches no stored key.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
MARKER = ".refocus-stage"

RUNTIME_FILES = ("python.exe", "python3.dll", "python311.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")
# Standard-library parts no run-time path needs.
STDLIB_SKIP = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv", "lib2to3", "__pycache__"}
DLLS_SKIP_PREFIX = ("_tkinter", "tcl", "tk", "_test", "_ctypes_test", "xxlimited")
# Top-level names in site-packages that stay out of the installer.
SITE_SKIP = {
    "nvidia", "pip", "setuptools", "pkg_resources", "_distutils_hack", "distutils-precedence.pth",
    "_pytest", "pytest", "py.py", "iniconfig", "pluggy", "pygments", "__pycache__",
}
SITE_SKIP_DIST = ("nvidia_", "pip-", "setuptools-", "pytest-", "iniconfig-", "pluggy-", "pygments-")
BACKEND_SKIP = {"devtools.py", "__pycache__"}
# Visual C++ run-time libraries: not part of Windows, so they travel with the app.
VC_RUNTIME_PREFIX = ("msvcp140", "vcruntime140", "concrt140", "vcomp140", "vccorlib140")

MODELS = {
    "face_landmarker.task": ("MediaPipe Face Landmarker (float16/1)", "Apache-2.0", "Google"),
    "faster-whisper-small": ("Whisper small, CTranslate2 conversion (Systran/faster-whisper-small)", "MIT", "OpenAI / SYSTRAN"),
}
UI_EXTRA = ("electron",)  # shipped as the shell, not listed under "dependencies"


def say(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------------------- staging
def clean(out: Path) -> None:
    if out.exists():
        if any(out.iterdir()) and not (out / MARKER).is_file():
            raise SystemExit(f"refusing to clear {out}: it is not a stage directory made by this script")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).write_text("made by backend/scripts/build_runtime.py - safe to delete\n", encoding="utf-8")


def copy_tree(src: Path, dst: Path, skip) -> None:
    shutil.copytree(src, dst, ignore=lambda d, names: [n for n in names if skip(Path(d), n)])


def stage_python(out: Path) -> Path:
    base = Path(sys.base_prefix)
    site = Path(sysconfig.get_paths()["purelib"])
    py = out / "python"
    py.mkdir()
    for name in RUNTIME_FILES:
        shutil.copy2(base / name, py / name)
    copy_tree(base / "DLLs", py / "DLLs", lambda d, n: n.lower().startswith(DLLS_SKIP_PREFIX))
    copy_tree(base / "Lib", py / "Lib", lambda d, n: n in STDLIB_SKIP or (n in ("test", "tests") and d != base / "Lib"))

    def skip_site(d: Path, n: str) -> bool:
        if n == "__pycache__":
            return True
        if d != site:
            return False
        return n in SITE_SKIP or (n.endswith(".dist-info") and n.lower().startswith(SITE_SKIP_DIST))

    copy_tree(site, py / "Lib" / "site-packages", skip_site)
    # A ._pth file makes the interpreter ignore PYTHON* variables, the registry and the user's
    # site-packages: the installed app cannot pick up another Python on the PC.
    (py / "python311._pth").write_text("Lib\nDLLs\nLib\\site-packages\n..\\backend\n", encoding="ascii")
    return py


def stage_backend(out: Path) -> None:
    copy_tree(ROOT / "refocus", out / "backend" / "refocus", lambda d, n: n in BACKEND_SKIP)


def precompile(py: Path, out: Path) -> None:
    # Byte-code is made now so the installed app starts fast and writes nothing next to its code.
    # - unchecked-hash: the installer does not keep file times, and time-stamped byte-code would
    #   be judged stale and rewritten on the first run of every install.
    # - the source path stored in it is made relative ("resources\python\Lib\..."), so it holds
    #   nothing of the build folder and this PC is no different from any other when testing.
    # -B and -f: the compiler must not leave its own time-stamped files for the modules it imports.
    for target, strict in ((py / "Lib", False), (out / "backend", True)):
        run = subprocess.run(
            [str(py / "python.exe"), "-B", "-m", "compileall", "-f", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", "-s", str(out), "-p", "resources", str(target)],
            capture_output=True,
            text=True,
        )
        if run.returncode != 0 and strict:
            raise SystemExit(f"byte-compiling {target} failed:\n{run.stdout}{run.stderr}")


def loose_bytecode(out: Path) -> list[str]:
    """Byte-code the interpreter wrote by itself (time-stamped) instead of the staged kind."""
    found = []
    for p in out.rglob("*.pyc"):
        with open(p, "rb") as f:
            head = f.read(8)
        if len(head) < 8 or struct.unpack_from("<I", head, 4)[0] != 1:
            found.append(str(p.relative_to(out)))
    return found


# ---------------------------------------------------------------------------- DLL closure
def pe_imports(path: Path) -> set[str]:
    """Names of the DLLs a PE file imports (normal and delay-loaded)."""
    data = path.read_bytes()
    if data[:2] != b"MZ":
        return set()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        return set()
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    dirs = opt + (112 if magic == 0x20B else 96)
    sections = []
    for i in range(nsec):
        s = opt + opt_size + 40 * i
        vsize, vaddr, rsize, raw = struct.unpack_from("<IIII", data, s + 8)
        sections.append((vaddr, max(vsize, rsize), raw))

    def off(rva: int) -> int | None:
        for vaddr, size, raw in sections:
            if vaddr <= rva < vaddr + size:
                return rva - vaddr + raw
        return None

    def name_at(rva: int) -> str | None:
        o = off(rva)
        if o is None:
            return None
        end = data.find(b"\0", o)
        return data[o:end].decode("ascii", "replace").lower()

    found: set[str] = set()
    for index, size, name_field in ((1, 20, 12), (13, 32, 4)):  # import table, delay-import table
        rva = struct.unpack_from("<I", data, dirs + 8 * index)[0]
        o = off(rva) if rva else None
        while o is not None and o + size <= len(data):
            entry = data[o : o + size]
            if not any(entry):
                break
            name = name_at(struct.unpack_from("<I", entry, name_field)[0])
            if name:
                found.add(name)
            o += size
    return found


def close_dll_set(py: Path) -> dict:
    """Every DLL the staged binaries need must be in the stage or be part of Windows."""
    binaries = [p for p in py.rglob("*") if p.suffix.lower() in (".pyd", ".dll", ".exe") and p.is_file()]
    present = {p.name.lower() for p in binaries}
    wanted: dict[str, str] = {}
    for p in binaries:
        try:
            for name in pe_imports(p):
                wanted.setdefault(name, p.name)
        except (struct.error, OSError):
            continue
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    copied, unresolved = [], []
    for name, user in sorted(wanted.items()):
        if name in present or name.startswith(("api-ms-win-", "ext-ms-")):
            continue
        if name.startswith(VC_RUNTIME_PREFIX):
            src = system32 / name
            if src.is_file():
                shutil.copy2(src, py / name)
                copied.append(name)
            else:
                unresolved.append(f"{name} (needed by {user})")
        elif not (system32 / name).is_file():
            unresolved.append(f"{name} (needed by {user})")
    return {"binaries": len(binaries), "copied": copied, "unresolved": unresolved}


# ---------------------------------------------------------------------------- notices / SBOM
def _license_of(meta) -> str:
    value = meta.get("License-Expression") or ""
    if not value:
        lic = (meta.get("License") or "").strip()
        value = lic.splitlines()[0][:80] if lic and len(lic) < 200 else ""
    if not value:
        tags = [c.split("::")[-1].strip() for c in meta.get_all("Classifier", []) if c.startswith("License ::")]
        value = " / ".join(tags)
    return value or "see the package's licence file"


def write_notices(out: Path, py: Path) -> int:
    lic_dir = out / "licenses"
    lic_dir.mkdir()
    components: list[dict] = [
        {"group": "runtime", "name": "Python", "version": sys.version.split()[0], "license": "PSF-2.0", "purl": f"pkg:generic/python@{sys.version.split()[0]}"}
    ]
    for dist in sorted(metadata.distributions(path=[str(py / "Lib" / "site-packages")]), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = dist.metadata["Name"]
        if name:
            components.append({"group": "python", "name": name, "version": dist.version, "license": _license_of(dist.metadata), "purl": f"pkg:pypi/{name.lower()}@{dist.version}"})

    app = REPO / "app"
    pkg = json.loads((app / "package.json").read_text(encoding="utf-8"))
    for name in (*UI_EXTRA, *sorted(pkg.get("dependencies", {}))):
        folder = app / "node_modules" / name
        info = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        components.append({"group": "ui", "name": name, "version": info["version"], "license": str(info.get("license", "see the package")), "purl": f"pkg:npm/{name.replace('@', '%40', 1)}@{info['version']}"})
        target = lic_dir / "ui" / name.replace("/", "__")
        target.mkdir(parents=True)
        texts = [f for f in folder.iterdir() if f.is_file() and f.name.upper().startswith(("LICENSE", "LICENCE", "NOTICE", "OFL"))]
        for f in texts:
            shutil.copy2(f, target / f.name)
        if not texts:
            # The package ships no licence text (Pretendard): say where its terms are published.
            repo, author = info.get("repository"), info.get("author")
            source = repo.get("url", "") if isinstance(repo, dict) else str(repo or "")
            holder = author.get("name", "") if isinstance(author, dict) else str(author or "").split("<")[0].strip()
            (target / "LICENSE-POINTER.txt").write_text(
                f"{name} {info['version']}\nLicence: {info.get('license', 'see the source')}\nAuthor: {holder}\nSource: {source}\n"
                "This package ships no licence text. Its terms are published at the source above.\n",
                encoding="utf-8",
            )
    for name, (label, lic, owner) in MODELS.items():
        components.append({"group": "model", "name": label, "version": name, "license": lic, "purl": "", "supplier": owner})

    width = max(len(c["name"]) for c in components)
    lines = [
        "ReFocus - third-party software and models",
        "",
        "This installer contains the components below. Each Python package keeps its own licence",
        "file under resources\\python\\Lib\\site-packages\\<name>.dist-info. The Python licence is",
        "resources\\python\\LICENSE.txt, the Electron and Chromium licences are in the install",
        "folder (LICENSE.electron.txt, LICENSES.chromium.html), and the licences of the UI packages",
        "are under resources\\licenses\\ui (a package that ships no licence text has a pointer file there).",
        "",
        "Microsoft Visual C++ run-time libraries (msvcp140*.dll, vcruntime140*.dll and similar) are",
        "included as redistributable components of Microsoft Visual Studio.",
        "",
    ]
    for group, title in (("runtime", "Runtime"), ("ui", "Shell and UI"), ("python", "Python packages"), ("model", "Models")):
        lines += [title, "-" * len(title)]
        lines += [f"{c['name']:<{width}}  {c['version']:<22}  {c['license']}" for c in components if c["group"] == group]
        lines.append("")
    (lic_dir / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(lines), encoding="utf-8")

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {"type": "application", "name": "ReFocus", "version": pkg["version"]}},
        "components": [
            {
                "type": "machine-learning-model" if c["group"] == "model" else "library",
                "name": c["name"],
                "version": c["version"],
                "licenses": [{"license": {"name": c["license"]}}],
                **({"purl": c["purl"]} if c["purl"] else {}),
            }
            for c in components
        ],
    }
    (lic_dir / "sbom.cdx.json").write_text(json.dumps(sbom, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(components)


# ---------------------------------------------------------------------------- self-check
def check(out: Path, py: Path) -> None:
    exe = str(py / "python.exe")
    model_dir = ROOT / "models"
    fixture = ROOT / "fixtures" / "lecture_ko.wav"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "REFOCUS_", "VIRTUAL_ENV"))}
    env["REFOCUS_MODEL_DIR"] = str(model_dir)

    say("check 1/3  imports, face model, CPU transcription (staged interpreter)")
    probe = Path(__file__).with_name("check_runtime.py")
    run = subprocess.run([exe, "-u", str(probe), str(out), str(model_dir), str(fixture)], env=env, cwd=tempfile.gettempdir())
    if run.returncode != 0:
        raise SystemExit(f"runtime self-check failed (exit {run.returncode})")

    say("check 2/3  transcription the way the app asks for it (GPU first, CPU fallback)")
    run = subprocess.run([exe, "-u", str(probe), str(out), str(model_dir), str(fixture), "--gpu-first"], env=env, cwd=tempfile.gettempdir())
    if run.returncode != 0:
        raise SystemExit(f"GPU-first transcription did not fall back cleanly (exit {run.returncode})")

    say("check 3/3  backend server starts, answers, and exits")
    with tempfile.TemporaryDirectory(prefix="refocus-stage-") as data_dir:
        token = os.urandom(32).hex()
        senv = dict(env, REFOCUS_TOKEN=token, REFOCUS_DATA_DIR=data_dir, REFOCUS_BUILD="release", REFOCUS_SECRET_STORE="memory", REFOCUS_PARENT_PID=str(os.getpid()))
        proc = subprocess.Popen([exe, "-u", "-m", "refocus.server"], env=senv, cwd=str(out / "backend"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            line = proc.stdout.readline().decode("utf-8", "replace").strip()
            ready = json.loads(line) if line.startswith("{") else {}
            if not ready.get("ready"):
                raise SystemExit(f"backend did not report ready: {line!r}")
            if ready.get("build") != "release":
                raise SystemExit(f"backend build is {ready.get('build')!r}, expected 'release'")
            base = f"http://127.0.0.1:{ready['port']}"

            def call(method: str, path: str) -> dict:
                req = urllib.request.Request(base + path, method=method, headers={"x-refocus-token": token})
                with urllib.request.urlopen(req, timeout=20) as res:
                    return json.loads(res.read() or b"null")

            state = call("GET", "/state")
            stt, cam, mic = state["setup"]["stt_model"], state["devices"]["camera"]["state"], state["devices"]["mic"]["state"]
            say(f"  state: phase={state['phase']} build={state['build']} stt_model={stt} camera={cam} mic={mic}")
            if (state["phase"], state["build"], stt, cam, mic) != ("IDLE", "release", "ready", "off", "off"):
                raise SystemExit("unexpected start state")
            call("POST", "/shutdown")
            code = proc.wait(timeout=20)
            if code != 0:
                raise SystemExit(f"backend exit code {code}")
            say("  backend exited cleanly")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)


def tree_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="stage directory (cleared first)")
    parser.add_argument("--check", action="store_true", help="run the staged runtime self-check")
    parser.add_argument("--check-only", action="store_true", help="self-check an existing stage")
    args = parser.parse_args()
    out = Path(args.out).resolve()

    if sys.platform != "win32" or sys.version_info[:2] != (3, 11):
        raise SystemExit("run this on Windows with the project's Python 3.11 venv")
    if sys.prefix == sys.base_prefix:
        raise SystemExit("run this with backend/.venv/Scripts/python (the venv decides what gets packaged)")
    for name in MODELS:
        if not (ROOT / "models" / name).exists():
            raise SystemExit(f"models/{name} is missing - run scripts/prepare_models.py first")

    py = out / "python"
    if not args.check_only:
        say(f"staging into {out}")
        clean(out)
        py = stage_python(out)
        stage_backend(out)
        dlls = close_dll_set(py)
        say(f"  binaries scanned: {dlls['binaries']}; VC++ run-time copied in: {', '.join(dlls['copied']) or 'none needed'}")
        if dlls["unresolved"]:
            raise SystemExit("DLLs that are neither staged nor part of Windows:\n  " + "\n  ".join(dlls["unresolved"]))
        precompile(py, out)
        loose = loose_bytecode(out)
        if loose:
            raise SystemExit(f"{len(loose)} byte-code files are not the staged kind, e.g. {loose[:3]}")
        count = write_notices(out, py)
        say(f"  notices: {count} components")
        say(f"  size: python {tree_bytes(py) / 1e6:,.0f} MB, backend {tree_bytes(out / 'backend') / 1e6:,.1f} MB")
    if args.check or args.check_only:
        before = tree_bytes(out), sum(1 for _ in out.rglob("*"))
        check(out, py)
        loose = loose_bytecode(out)
        if loose or (tree_bytes(out), sum(1 for _ in out.rglob("*"))) != before:
            raise SystemExit(f"the runtime wrote into its own folder while running (byte-code: {loose[:3]})")
        say("  the runtime wrote nothing into its own folder")
        say("self-check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
