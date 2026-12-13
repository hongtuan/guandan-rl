"""Pull the shared libraries out of a PyInstaller one-file executable.

In the one-file build everything is compressed inside the executable, so the build script
cannot scan the package's ELF files directly to find out which glibc version it needs.
This extracts them again so the check sees what the target will actually run.

Usage: onefile_extract.py <exe> <out-dir>
"""
import os
import sys


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    exe, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)

    from PyInstaller.archive.readers import CArchiveReader

    reader = CArchiveReader(exe)
    n = 0
    for name in list(reader.toc):
        base = os.path.basename(name)
        if ".so" not in base:
            continue
        try:
            data = reader.extract(name)
        except Exception:
            continue
        dest = os.path.join(out, name.lstrip("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        n += 1
    print(n)


if __name__ == "__main__":
    main()
