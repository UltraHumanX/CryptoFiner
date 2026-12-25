"""Rebuild the Windows development DLL with MSVC and fat LTO."""
import argparse
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from .catalog import runtime_sections
else:
    from catalog import runtime_sections

ROOT = Path(__file__).resolve().parents[1]


def msvc_command(rustc, dll, tool=None):
    flags = []
    if tool is not None:
        tool = Path(tool).resolve()
        flags = ["--sysroot", tool / "sysroot", "-Clinker=" + str(tool / "bin/link.exe"),
                 "-Lnative=" + str(tool / "lib")]
    return [rustc, "--edition", "2021", "--crate-type", "cdylib", "-O", "core.rs",
            "--target=x86_64-pc-windows-msvc", *flags, "-Clto=fat", "-Ccodegen-units=1",
            "-Clink-arg=/Brepro", "-o", dll]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rustc", default="rustc")
    parser.add_argument("--msvc", type=Path, help="Portable bin, lib and sysroot directory")
    parser.add_argument("--output", type=Path, default=ROOT / "cf310.dll")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        dll = Path(temp).resolve() / "cf310.dll"
        subprocess.run(msvc_command(args.rustc, dll, args.msvc), cwd=ROOT, check=True)
        runtime_sections(dll.read_bytes(), stripped=True)
        dll.replace(args.output)


if __name__ == "__main__":
    main()
