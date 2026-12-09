"""Build dist/streambridge-VERSION.esapp: the EdgeShell app package.

Only what runs on the node goes in (manifest.json, requirements.txt, run.py,
the streambridge package, LICENSE); tests, CI and docs stay out. The format is
the one `esapp pack` makes (a gzip tarball, sorted, fixed times and owners),
so the same source always gives the same bytes and a rebuild of a version is
accepted as that version.

    python tools/pack.py
"""
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ['manifest.json', 'requirements.txt', 'run.py', 'LICENSE']
PACKAGE = 'streambridge'


def entries():
    out = [f for f in FILES if os.path.isfile(os.path.join(ROOT, f))]
    for base, dirs, files in os.walk(os.path.join(ROOT, PACKAGE)):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        for f in sorted(files):
            if not f.endswith('.pyc'):
                out.append(os.path.relpath(os.path.join(base, f), ROOT).replace(os.sep, '/'))
    return sorted(out)


def main():
    with open(os.path.join(ROOT, 'manifest.json'), encoding='utf-8') as f:
        m = json.load(f)
    sys.path.insert(0, ROOT)
    from streambridge.config import VERSION
    if m['version'] != VERSION:
        sys.exit(f'manifest.json says {m["version"]}, the code says {VERSION}')
    os.makedirs(os.path.join(ROOT, 'dist'), exist_ok=True)
    out = os.path.join(ROOT, 'dist', f'{m["name"]}-{m["version"]}.esapp')
    with open(out, 'wb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode='w', format=tarfile.GNU_FORMAT) as tf:
        for rel in entries():
            with open(os.path.join(ROOT, rel), 'rb') as fh:
                data = fh.read()
            ti = tarfile.TarInfo(rel)
            ti.size, ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = len(data), 0, 0, 0, 'root', 'root'
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))
    digest = hashlib.sha256(open(out, 'rb').read()).hexdigest()
    print(f'{os.path.relpath(out, ROOT)}  {len(entries())} files  {os.path.getsize(out)} bytes  sha256 {digest}')


if __name__ == '__main__':
    main()
