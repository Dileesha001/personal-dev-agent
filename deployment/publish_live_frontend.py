"""Publish only the reviewed owner frontend to its existing private S3 origin."""
from datetime import datetime, timezone
import hashlib
import json
import mimetypes
from pathlib import Path
import time

from .aws_session import setup_session
from .package_application import package


def main(*, task='T41', login=None, expected_manifest=None):
    from botocore.config import Config
    if task not in {'T41', 'T42'}: raise RuntimeError('unexpected_frontend_task')
    prefix = task.lower()
    config = json.loads(Path('.setup-temp/t41-preflight.json').read_text())['login'] if login is None else login
    report_path = Path('.setup-temp/' + prefix + '-frontend-publication.json')
    if report_path.exists():
        raise RuntimeError('frontend_publish_intent_exists_reconcile_before_retry')
    directory = Path('.setup-temp/' + prefix + '-frontend')
    package(directory, domain=config['outputs']['AuthDomain'], client_id=config['outputs']['ClientId'])
    names = ('index.html', 'app.js', 'style.css', 'hosted-auth.js', 'live-chat.js', 'auth-config.json')
    if {p.name for p in directory.iterdir()} != set(names):
        raise RuntimeError('unexpected_frontend_assets')
    manifest = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names}
    if expected_manifest is not None and manifest != expected_manifest:
        raise RuntimeError('reviewed_frontend_drift')
    session = setup_session()
    options = Config(connect_timeout=5, read_timeout=30, retries={'total_max_attempts': 1})
    cf = session.client('cloudformation', config=options)
    distribution = cf.describe_stack_resource(StackName=config['stack_id'],
        LogicalResourceId='Distribution')['StackResourceDetail']['PhysicalResourceId']
    report = {'task': task, 'intent_at': datetime.now(timezone.utc).isoformat(),
        'origin': config['outputs']['Origin'], 'bucket': config['outputs']['Bucket'],
        'distribution': distribution, 'assets_sha256': manifest, 'uploaded_versions': {}}
    def save(): report_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    save()
    s3 = session.client('s3', config=options)
    for name in names:
        data = (directory / name).read_bytes()
        response = s3.put_object(Bucket=report['bucket'], Key=name, Body=data,
            ExpectedBucketOwner='145305170734', ServerSideEncryption='AES256',
            ContentType=mimetypes.guess_type(name)[0] or 'application/octet-stream',
            CacheControl='no-store' if name in {'index.html', 'auth-config.json'} else 'public,max-age=300',
            Metadata={'sha256': manifest[name]})
        report['uploaded_versions'][name] = response.get('VersionId')
        if not response.get('VersionId'):
            raise RuntimeError('frontend_version_unconfirmed')
        save()
    client = session.client('cloudfront', region_name='us-east-1', config=options)
    reference = prefix + '-' + hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    paths = ['/' + name for name in names] + ['/']
    response = client.create_invalidation(DistributionId=distribution,
        InvalidationBatch={'CallerReference': reference, 'Paths': {'Quantity': len(paths), 'Items': paths}})
    invalidation = response['Invalidation']['Id']
    report['invalidation_id'] = invalidation
    save()
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        status = client.get_invalidation(DistributionId=distribution, Id=invalidation)['Invalidation']['Status']
        if status == 'Completed':
            report['invalidation_complete'] = True
            save()
            print(json.dumps({'published': True, 'origin': report['origin'], 'asset_count': len(names)}))
            return
        time.sleep(3)
    raise RuntimeError('frontend_invalidation_unconfirmed')


if __name__ == '__main__':
    main()
