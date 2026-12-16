# SPDX-License-Identifier: Apache-2.0
"""Build a Windows x64 ZIP and a wheel with uv. Run from the repository root."""

import hashlib
from importlib.util import source_from_cache
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = ROOT / "dist"
PYTHON = "3.12.13"
NAME = "colab-windows-x64"
ZIP_MODULES = {
    "annotated_doc",
    "filelock",
    "markdown_it",
    "mdurl",
    "packaging",
    "platformdirs",
    "pygments",
    "rich",
    "shellingham",
    "typer",
    "typing_extensions.py",
}


def run(*args, **kwargs):
    subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def launcher(base, bundle, version):
    """Use the relative launcher from the CPython distribution's bundled pip."""
    packages = base / "Lib/site-packages"
    stub = (packages / "pip/_vendor/distlib/t64.exe").read_bytes()
    license_file = next(
        packages.glob("pip-*.dist-info/licenses/src/pip/_vendor/distlib/LICENSE.txt")
    )
    shutil.copy2(license_file, bundle / "LICENSE-distlib.txt")
    script = io.BytesIO()
    with zipfile.ZipFile(script, "w") as archive:
        archive.writestr(
            "__main__.py",
            f"""import os
import sys

if sys.argv[1:] == ["version"] and not any(k.endswith("_COMPLETE") for k in os.environ):
    print({"Version: " + version!r})
else:
    from colab_cli.cli import main
    main()
""",
        )
    shebang = b"#!<launcher_dir>\\runtime\\python.exe -I -B -X utf8\n"
    (bundle / "colab.exe").write_bytes(stub + shebang + script.getvalue())


def precompile(target):
    """Compile the immutable bundle with its own interpreter before ZIP relocation.

    Hash headers survive ZIP timestamp changes. Store common Python modules in
    one archive to reduce Windows file lookups. Leave native extensions, CLI
    resources and libraries that read adjacent data on the filesystem.
    """
    lib = target / "Lib"
    run(
        target / "python.exe",
        "-I",
        "-B",
        "-m",
        "compileall",
        "-q",
        "-s",
        target,
        "--invalidation-mode",
        "unchecked-hash",
        lib,
    )
    with zipfile.ZipFile(target / "startup.zip", "w") as archive:
        for cache in sorted(lib.rglob("*.pyc")):
            source = Path(source_from_cache(str(cache)))
            relative = source.relative_to(lib)
            if relative.parts[0] == "site-packages":
                relative = source.relative_to(lib / "site-packages")
                if relative.parts[0] not in ZIP_MODULES:
                    continue
            elif relative.parts[0] in {"lib2to3", "venv", "unittest", "xml"}:
                continue
            archive.write(cache, relative.with_suffix(".pyc").as_posix())
            cache.unlink()


def runtime(base, packages, bundle):
    target = bundle / "runtime"
    target.mkdir()
    for name in (
        "python.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    ):
        shutil.copy2(base / name, target / name)
    shutil.copytree(
        base / "DLLs",
        target / "DLLs",
        ignore=shutil.ignore_patterns(
            "_test*", "_ctypes_test*", "_tkinter*", "tcl86t.dll", "tk86t.dll"
        ),
    )
    shutil.copytree(
        base / "Lib",
        target / "Lib",
        ignore=shutil.ignore_patterns(
            "site-packages",
            "__pycache__",
            "test",
            "tests",
            "idlelib",
            "tkinter",
            "turtledemo",
            "ensurepip",
        ),
    )
    shutil.copytree(
        packages,
        target / "Lib/site-packages",
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "direct_url.json", "uv_cache.json", "_virtualenv.*"
        ),
    )
    (target / "python312._pth").write_text(
        "startup.zip\nLib\nDLLs\nLib/site-packages\n", encoding="ascii"
    )
    (target / "colab-portable").touch()
    precompile(target)
    for name in ("LICENSE", "WINDOWS.md"):
        shutil.copy2(ROOT / name, bundle / name)
    packages_info = subprocess.check_output(
        [
            target / "python.exe",
            "-B",
            "-c",
            "import importlib.metadata as m,json; print(json.dumps({d.name:d.version for d in m.distributions()},sort_keys=True))",
        ],
        text=True,
    )
    info = {
        "source": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT
        ).strip(),
        "python": PYTHON,
        "platform": "windows-x86_64",
        "dependencies": json.loads(packages_info),
    }
    launcher(base, bundle, info["dependencies"]["google-colab-cli"])
    (bundle / "versions.json").write_text(
        json.dumps(info, indent=2) + "\n", encoding="utf-8"
    )


def build(stage):
    python_dir = BUILD / "python"
    run("uv", "python", "install", PYTHON, "--no-bin", "--install-dir", python_dir)
    base = python_dir / f"cpython-{PYTHON}-windows-x86_64-none"
    python = base / "python.exe"
    venv = stage / "venv"
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv), "UV_LINK_MODE": "copy"}
    run(
        "uv",
        "sync",
        "--locked",
        "--no-dev",
        "--no-install-project",
        "--python",
        python,
        env=env,
    )
    run("uv", "build", "--wheel", "--python", python, "--out-dir", stage)
    (wheel,) = stage.glob("*.whl")
    vpython = venv / "Scripts/python.exe"
    run("uv", "pip", "install", "--python", vpython, "--no-deps", wheel, env=env)
    run("uv", "pip", "check", "--python", vpython)
    bundle = stage / NAME
    bundle.mkdir()
    runtime(base, venv / "Lib/site-packages", bundle)
    package = Path(shutil.make_archive(str(stage / NAME), "zip", stage, NAME))
    extracted = stage / "移动 测试"
    with zipfile.ZipFile(package) as z:
        z.extractall(extracted)
    exe = extracted / NAME / "colab.exe"
    run(sys.executable, "integration/windows_native/test_bundle.py", exe)
    if "--keep-extracted" in sys.argv:
        destination = DIST / NAME
        if destination.exists() or destination.resolve().parent != DIST.resolve():
            raise FileExistsError(destination)
        if not exe.parent.resolve().is_relative_to(stage.resolve()):
            raise ValueError(exe.parent)
        exe.parent.rename(destination)
    checksums = []
    for artifact in (package, wheel):
        shutil.copy2(artifact, DIST / artifact.name)
        with (DIST / artifact.name).open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        checksums.append(f"{digest}  {artifact.name}\n")
    (DIST / "SHA256SUMS.txt").write_text("".join(checksums), encoding="ascii")
    print("".join(checksums))


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Run this build on Windows x64.")
    for folder in (BUILD, DIST):
        folder.mkdir(exist_ok=True)
    os.environ.setdefault("UV_CACHE_DIR", str(BUILD / "uv-cache"))
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="win-") as staging:
        build(Path(staging))
