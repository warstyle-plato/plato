"""Build-only pinned model installation. Never called by the runtime reader."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
from pathlib import Path
import stat
import sys
import time
from types import SimpleNamespace
import urllib.request

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))
from contracts_body_ocr_model import load_manifest, MANIFEST, MAX_DOWNLOAD_BYTES

LICENSE = ROOT / 'third_party/licenses/tesseract-tessdata-Apache-2.0.txt'
SECONDS = 60


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise ValueError('Model installation transport deadline exceeded')
    return left


@contextlib.contextmanager
def source_bytes(model, source, deadline):
    if source is not None:
        source = Path(source)
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as handle:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != model['bytes']:
                raise ValueError('Retained model input size/type differs from the pin')
            yield handle
            stamp = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_nlink,
                               s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            if stamp(before) != stamp(os.fstat(fd)) or stamp(before) != stamp(source.lstat()):
                raise ValueError('Retained model input changed')
    else:
        # URL comes only from the versioned official-commit manifest. No redirects,
        # caller URL, application credentials, retries or runtime downloader.
        request = urllib.request.Request(model['url'], headers={'User-Agent': 'DevelopAid-Model-Build/1'})
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(request, timeout=remaining(deadline)) as response:
            if response.status != 200:
                raise ValueError('Pinned official model response is not successful')
            length = response.headers.get('Content-Length')
            if length is not None and int(length) != model['bytes']:
                raise ValueError('Pinned official model length differs')
            # CPython's HTTPS response uses this same socket through its buffered
            # reader. Refresh the remaining deadline for each single body read,
            # rather than restarting a 60-second timeout for each full chunk.
            socket = response.fp.raw._sock
            def read(size):
                # HTTPResponse closes the socket on the last Content-Length byte.
                if response.isclosed():
                    return b""
                socket.settimeout(remaining(deadline))
                return response.read1(size)
            yield SimpleNamespace(read=read)


def install(manifest_path=MANIFEST, license_path=LICENSE, *, source=None, destination=None):
    metadata = load_manifest(manifest_path)
    model = metadata['model']
    with Path(license_path).open('rb') as handle:
        license_bytes = handle.read(64 * 1024 + 1)
    if len(license_bytes) > 64 * 1024 or hashlib.sha256(license_bytes).hexdigest() != metadata['license']['sha256']:
        raise ValueError('Pinned model license differs')
    target = Path(destination) if destination is not None else Path(metadata['directory'])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.mkdir(mode=0o755, exist_ok=False)
    if target.resolve(strict=True) != target.absolute():
        raise ValueError('Model installation directory has an alias')
    temporary = target / '.rus.partial'
    deadline, count, digest = time.monotonic() + SECONDS, 0, hashlib.sha256()
    try:
        with source_bytes(model, source, deadline) as incoming:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'wb') as output:
                while True:
                    remaining(deadline)
                    block = incoming.read(min(1024**2, model['bytes'] - count + 1))
                    remaining(deadline)
                    if not block:
                        break
                    count += len(block)
                    if count > model['bytes'] or count > MAX_DOWNLOAD_BYTES:
                        raise ValueError('Pinned model byte bound exceeded')
                    digest.update(block)
                    output.write(block)
                if count != model['bytes'] or digest.hexdigest() != model['sha256']:
                    raise ValueError('Pinned model SHA/size differs')
                output.flush()
                os.fsync(output.fileno())
                os.fchmod(output.fileno(), 0o444)
        remaining(deadline)
        os.replace(temporary, target / 'rus.traineddata')
        target.chmod(0o555)
    finally:
        temporary.unlink(missing_ok=True)
    return {'sha256': digest.hexdigest(), 'bytes': count, 'directory': str(target)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=MANIFEST)
    parser.add_argument('--license', type=Path, default=LICENSE)
    parser.add_argument('--source', type=Path, help='Exact retained artifact; omit for the fixed official URL')
    args = parser.parse_args()
    result = install(args.manifest, args.license, source=args.source)
    print('Installed pinned contracts BODY model:', result['sha256'], result['bytes'])


if __name__ == '__main__':
    main()
