"""Bounded development manifests and trusted-host checks; no provider credentials.

The source snapshot must come from the trusted pinned reader, never the model.
Only this module's normalized manifest may enter the disposable host.
"""
from dataclasses import asdict
import difflib
import hashlib
import json
import re

from personal_dev_agent.github.auth import REPOSITORY, REPOSITORY_ID
from personal_dev_agent.state.redaction import SecretRedactor
from .development import DevelopmentError, FileEdit, _apply
from .docker import CHECK_COMMAND, WorkerError, _payload


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def manifest(snapshot, proposal, *, read_paths, write_paths):
    """Validate both edit phases before any worker is launched.

    Paths are the explicit owner grant. Proposal text has no authority to alter
    the repository, revision, files, command, runtime, deadline or permissions.
    """
    try:
        if (type(snapshot) is not dict or set(snapshot) != {'repository', 'repository_id', 'revision', 'files'}
                or snapshot['repository'] != REPOSITORY or snapshot['repository_id'] != REPOSITORY_ID
                or not isinstance(snapshot['revision'], str)
                or not re.fullmatch('[a-f0-9]{40}', snapshot['revision'])
                or type(read_paths) is not list or type(write_paths) is not list
                or not 1 <= len(read_paths) <= 90 or not 1 <= len(write_paths) <= 30
                or any(type(p) is not str for p in read_paths + write_paths)
                or len(set(read_paths)) != len(read_paths) or len(set(write_paths)) != len(write_paths)
                or set(snapshot['files']) != set(read_paths)):
            raise DevelopmentError('invalid_development_scope')
        _payload({p: '' for p in read_paths + write_paths}, None, 'stage')
        original = snapshot['files']
        _payload(original, None, 'stage')
        redactor = SecretRedactor()
        if redactor.clean(original) != original:
            raise DevelopmentError('sensitive_source_denied')
        if not any(p.startswith('tests/') and p.endswith('.py') for p in original):
            raise DevelopmentError('tests_directory_required')
        if type(proposal) is not dict or set(proposal) != {'edits', 'regression_edits'}:
            raise DevelopmentError('invalid_development_proposal')
        def edits(items):
            if type(items) is not list or not 1 <= len(items) <= 30:
                raise DevelopmentError('invalid_development_proposal')
            result = []
            for item in items:
                if type(item) is not dict or set(item) != {'path', 'expected_sha256', 'content'}:
                    raise DevelopmentError('invalid_development_proposal')
                # Initial hosted scope is create/modify only.
                if type(item['path']) is not str or type(item['content']) is not str:
                    raise DevelopmentError('invalid_development_proposal')
                result.append(FileEdit(**item))
            return tuple(result)
        regression = _apply(original, edits(proposal['regression_edits']), frozenset(write_paths), redactor, tests_only=True)
        final = _apply(regression, edits(proposal['edits']), frozenset(write_paths), redactor)
        # The fix may not rewrite the regression which demonstrates the defect.
        if any(final.get(p) != text for p, text in regression.items()
               if p.startswith('tests/') or p.rsplit('/', 1)[-1].startswith('test_')):
            raise DevelopmentError('regression_tests_must_be_preserved')
        if regression == original or final == regression:
            raise DevelopmentError('empty_development_patch')
        value = {'operation': 'development', 'repository': REPOSITORY, 'repository_id': REPOSITORY_ID,
                 'revision': snapshot['revision'], 'read_paths': sorted(read_paths),
                 'write_paths': sorted(write_paths), 'proposal': proposal,
                 'original': original, 'regression': regression, 'final': final}
        if len(encoded(value)) > 1_048_576:
            raise DevelopmentError('development_manifest_limit')
        return json.loads(encoded(value))
    except (KeyError, TypeError, UnicodeError, WorkerError):
        raise DevelopmentError('invalid_development_manifest') from None


def validate_manifest(value):
    try:
        rebuilt = manifest({'repository': value['repository'], 'repository_id': value['repository_id'],
                            'revision': value['revision'], 'files': value['original']}, value['proposal'],
                           read_paths=value['read_paths'], write_paths=value['write_paths'])
        if rebuilt != value:
            raise DevelopmentError('development_manifest_drift')
        return rebuilt
    except (KeyError, TypeError):
        raise DevelopmentError('invalid_development_manifest') from None


def patch(value):
    changes, chunks = [], []
    for path in sorted(value['final']):
        before, after = value['original'].get(path), value['final'][path]
        if before == after:
            continue
        changes.append({'path': path, 'before_sha256': None if before is None else hashlib.sha256(before.encode()).hexdigest(),
                        'after_sha256': hashlib.sha256(after.encode()).hexdigest(), 'content': after})
        chunks.extend(difflib.unified_diff((before or '').splitlines(keepends=True), after.splitlines(keepends=True),
                                         fromfile='/dev/null' if before is None else 'a/' + path, tofile='b/' + path))
    diff = ''.join(chunks)
    if not changes or len(diff.encode()) > 262144:
        raise DevelopmentError('development_diff_limit')
    return changes, diff


def run_checks(value, worker, *, cancel):
    """Run independent credential-free containers; retain bounded failure proof."""
    value = validate_manifest(value)
    changes, diff = patch(value)
    report = {'manifest_sha256': digest(value), 'repository': value['repository'],
              'revision': value['revision'], 'checks': [], 'changed_files': changes,
              'diff': diff, 'patch_sha256': hashlib.sha256(diff.encode()).hexdigest(),
              'status': 'failed', 'reason': None, 'publication': 'not_published'}
    minimum = 1
    for phase in ('baseline', 'regression', 'final'):
        if cancel.is_set():
            report.update(status='cancelled', reason='development_cancelled')
            break
        files = value['original' if phase == 'baseline' else phase]
        result = worker.run_checks(files, cancel=cancel)
        check = {k: v for k, v in asdict(result).items() if k != 'files_json'}
        check.update(phase=phase, source_sha256=digest(files), command=list(CHECK_COMMAND),
                     files_match=result.files == files)
        counts = re.findall(r'(?m)^Ran ([0-9]+) tests? in ', result.stderr)
        check['reported_test_count'] = int(counts[-1]) if counts else 0
        report['checks'].append(check)
        expected_status, expected_code = ('failed', 1) if phase == 'regression' else ('completed', 0)
        if (result.status != expected_status or result.exit_code != expected_code
                or result.cleanup_confirmed is not True or result.artifact_error is not None
                or not check['files_match'] or check['reported_test_count'] < minimum):
            report['reason'] = phase + '_checks_unconfirmed'
            break
        minimum = check['reported_test_count']
    else:
        report['status'] = 'checked'
    # A check report is still not publication authority or EC2 cleanup evidence.
    return SecretRedactor().clean(report)


def validate_report_binding(report, value):
    """Validate bounded provenance even when checks failed and logs are useful."""
    value = validate_manifest(value)
    changes, diff = patch(value)
    if (type(report) is not dict or report.get('manifest_sha256') != digest(value)
            or report.get('repository') != value['repository'] or report.get('revision') != value['revision']
            or report.get('changed_files') != changes or report.get('diff') != diff
            or report.get('patch_sha256') != hashlib.sha256(diff.encode()).hexdigest()
            or report.get('publication') != 'not_published' or len(encoded(report)) > 1_048_576
            or SecretRedactor().clean(report) != report):
        raise DevelopmentError('development_proof_binding_mismatch')
    return report


def validate_report(report, value, *, image_id):
    """Recompute bindings; only trusted host/artifact transport may call this."""
    validate_report_binding(report, value)
    if report.get('status') != 'checked' or report.get('reason') is not None:
        raise DevelopmentError('development_checks_failed')
    checks = report.get('checks')
    if type(checks) is not list or len(checks) != 3:
        raise DevelopmentError('development_checks_missing')
    minimum, containers = 1, set()
    for phase, check in zip(('baseline', 'regression', 'final'), checks):
        files = value['original' if phase == 'baseline' else phase]
        count = check.get('reported_test_count')
        name = check.get('container_name')
        if (check.get('phase') != phase or check.get('source_sha256') != digest(files)
                or check.get('command') != list(CHECK_COMMAND) or check.get('image_id') != image_id
                or check.get('status') != ('failed' if phase == 'regression' else 'completed')
                or type(check.get('exit_code')) is not int or check['exit_code'] != (1 if phase == 'regression' else 0)
                or check.get('cleanup_confirmed') is not True or check.get('files_match') is not True
                or check.get('artifact_error') is not None or type(count) is not int or count < minimum
                or type(name) is not str or not name or name in containers):
            raise DevelopmentError('development_checks_unconfirmed')
        containers.add(name)
        minimum = count
    return report
