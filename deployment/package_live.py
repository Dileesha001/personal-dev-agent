"""Deterministic T41 source/SDK package with nonsecret code-bound configuration."""
import hashlib
import json
from pathlib import Path
import zipfile


PINS = {'aws-durable-execution-sdk-python': '3.0.1', 'boto3': '1.43.123', 'botocore': '1.43.123',
        'jmespath': '1.1.0', 'python-dateutil': '2.9.0.post0', 's3transfer': '0.19.3',
        'six': '1.17.0', 'urllib3': '2.8.0'}


def package(destination, configuration, dependencies=Path('.setup-temp/t41-sdk')):
    import email
    dependencies = Path(dependencies)
    installed = {}
    for path in dependencies.glob('*.dist-info/METADATA'):
        metadata = email.message_from_bytes(path.read_bytes())
        installed[metadata['Name'].lower().replace('_', '-')] = metadata['Version']
    if installed != PINS:
        raise ValueError('live_sdk_dependency_drift')
    if set(configuration) - {'account_id', 'region', 'owner', 'runtime_table', 'table', 'queue_url',
                             'queue_arn', 'model_version_arn', 'coordinator_version_arn',
                             'github_reader_version_arn', 'github_secret_binding'}:
        raise ValueError('unexpected_live_configuration')
    root = Path(__file__).resolve().parents[1]
    entries = {}
    for directory in (root / 'personal_dev_agent', dependencies):
        for path in sorted(directory.rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            if path.is_symlink():
                raise ValueError('unsafe_live_package')
            if directory.name == 'personal_dev_agent':
                if path.suffix not in {'.py', '.html', '.js', '.css'}:
                    continue
                name = path.relative_to(root).as_posix()
            else:
                if 'bin' in path.relative_to(directory).parts or path.suffix in {'.exe', '.cmd'}:
                    continue
                name = path.relative_to(directory).as_posix()
            if name in entries:
                raise ValueError('duplicate_live_package_path')
            entries[name] = path.read_bytes()
    entries['personal_dev_agent/live/hosted-config.json'] = json.dumps(configuration, sort_keys=True).encode()
    destination = Path(destination)
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in sorted(entries.items()):
            entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, value)
    return hashlib.sha256(destination.read_bytes()).hexdigest()
