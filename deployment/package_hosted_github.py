"""Reuse already staged/pinned T40 Linux crypto wheels and T41 SDK, no install."""
import email
import hashlib
from pathlib import Path
import zipfile
from .package_live import package as base_package

CRYPTO_PINS = {'cryptography': '50.0.2', 'cffi': '2.1.1', 'pycparser': '3.11'}


def package(destination, configuration):
    source = Path('.setup-temp/t40-lambda-deps')
    installed = {}
    for path in source.glob('*.dist-info/METADATA'):
        meta = email.message_from_bytes(path.read_bytes())
        installed[meta['Name'].lower()] = meta['Version']
    if installed != CRYPTO_PINS:
        raise RuntimeError('hosted_crypto_dependency_drift')
    destination = Path(destination)
    base = destination.with_suffix('.base.zip')
    base_package(base, configuration)
    with zipfile.ZipFile(base) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    for path in source.rglob('*'):
        if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc' or path.name == '.lock':
            continue
        relative = path.relative_to(source)
        if path.is_symlink() or 'bin' in relative.parts:
            continue
        name = relative.as_posix()
        if name in entries:
            raise RuntimeError('hosted_crypto_path_collision')
        entries[name] = path.read_bytes()
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(entries.items()):
            entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, content)
    return hashlib.sha256(destination.read_bytes()).hexdigest()
