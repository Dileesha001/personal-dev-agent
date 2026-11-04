"""Explicit owner-selected repository context. No model-directed tools or writes."""
from datetime import datetime, timezone
import hashlib
import json
import time
from types import SimpleNamespace

from .auth import GitHubAPI, GitHubError, REPOSITORY, REPOSITORY_ID
from .hosted import HostedTokenBroker, ScopedInstallationToken
from .reader import APP_ID, PREFIX, RepositoryReader, file_path, sha
from personal_dev_agent.state.redaction import SecretRedactor


def selection(value):
    if (type(value) is not dict or set(value) - {'repository', 'revision', 'path', 'issue', 'pull_request'}
            or not {'repository', 'revision', 'path'} <= set(value) or value['repository'] != REPOSITORY):
        raise GitHubError('github_invalid_context_selection')
    sha(value['revision'])
    file_path(value['path'])
    for key in ('issue', 'pull_request'):
        if key in value:
            RepositoryReader._number(value[key])
    return dict(value)


class BoundedAPI:
    """One deadline/request ceiling includes broker verification and read calls."""
    def __init__(self, admitted, *, api=None, clock=time.monotonic):
        self.api = GitHubAPI() if api is None else api
        self.admitted, self.clock = admitted, clock
        self.deadline, self.requests = clock() + 90, 0

    def request(self, method, path, bearer=None, body=None):
        # Revocation must remain possible after cancellation/deadline.
        if not (method == 'DELETE' and path == '/installation/token'):
            if self.admitted() is not True or self.clock() >= self.deadline or self.requests >= 64:
                raise GitHubError('github_hosted_read_stopped')
            self.requests += 1
        return self.api.request(method, path, bearer, body)


class TokenReader(RepositoryReader):
    """Reuse the existing read validators with an already downscoped token."""
    def __init__(self, token, api):
        if type(token) is not ScopedInstallationToken or token.purpose != 'read' or token.expires_at <= time.time():
            raise GitHubError('github_invalid_read_token')
        super().__init__(SimpleNamespace(app_id=APP_ID), api=api)
        self._token = token.token
        self._deadline = time.monotonic() + 90
        # Token lifecycle belongs to the outer broker context, never this reader.


def inspect_context(request, broker):
    request = selection(request)
    if not isinstance(broker, HostedTokenBroker) or broker.source.binding.purpose != 'read':
        raise GitHubError('github_invalid_read_broker')
    with broker.issue() as token:
        reader = TokenReader(token, broker.api)
        commit = reader._get(PREFIX + '/git/commits/' + request['revision'])
        if not isinstance(commit, dict) or commit.get('sha') != request['revision']:
            raise GitHubError('github_commit_identity_mismatch')
        evidence = {'repository': REPOSITORY, 'repository_id': REPOSITORY_ID,
            'revision': request['revision'], 'untrusted_data': True,
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'file': reader.read_file(request['path'], request['revision'])}
        if 'issue' in request:
            evidence['issue'] = reader.issue(request['issue'])
        if 'pull_request' in request:
            evidence['pull_request'] = reader.pull_request(request['pull_request'])
            if evidence['pull_request']['data']['head_sha'] != request['revision']:
                raise GitHubError('github_pull_request_revision_drift')
        # Mutable issue/comment text is observed context, not commit-pinned code.
        evidence = SecretRedactor().clean(evidence)
        encoded = json.dumps(evidence, sort_keys=True, ensure_ascii=True)
        if len(encoded.encode()) > 12000:
            raise GitHubError('github_hosted_context_limit')
        evidence['evidence_sha256'] = hashlib.sha256(encoded.encode()).hexdigest()
    # No success can escape before scoped-token revocation succeeds.
    return evidence


def validate_evidence(evidence, request):
    """Revalidate a remote reader result before persistence or model use."""
    request = selection(request)
    if type(evidence) is not dict:
        raise GitHubError('github_invalid_context_evidence')
    value = dict(evidence)
    digest = value.pop('evidence_sha256', None)
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=True)
    if (len(encoded.encode()) > 12000 or hashlib.sha256(encoded.encode()).hexdigest() != digest
            or value.get('repository') != REPOSITORY or value.get('repository_id') != REPOSITORY_ID
            or value.get('revision') != request['revision'] or value.get('untrusted_data') is not True
            or set(value) != {'repository', 'repository_id', 'revision', 'untrusted_data', 'observed_at', 'file'}
                | ({'issue'} if 'issue' in request else set())
                | ({'pull_request'} if 'pull_request' in request else set())):
        raise GitHubError('github_context_binding_mismatch')
    for key, operation in [('file', 'file'), ('issue', 'issue'), ('pull_request', 'pull_request')]:
        if key not in value:
            continue
        item = value[key]
        if (type(item) is not dict or item.get('repository') != REPOSITORY
                or item.get('repository_id') != REPOSITORY_ID or item.get('untrusted_data') is not True
                or item.get('operation') != operation or item.get('mode') != 'github_read_only'):
            raise GitHubError('github_context_binding_mismatch')
    data = value['file']['data']
    if data.get('revision') != request['revision'] or data.get('path') != request['path']:
        raise GitHubError('github_context_binding_mismatch')
    if 'issue' in value and value['issue']['data']['issue']['number'] != request['issue']:
        raise GitHubError('github_context_binding_mismatch')
    if 'pull_request' in value and (value['pull_request']['data']['pull_request']['number'] != request['pull_request']
            or value['pull_request']['data']['head_sha'] != request['revision']):
        raise GitHubError('github_context_binding_mismatch')
    return evidence
