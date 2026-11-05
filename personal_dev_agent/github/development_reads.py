"""T43 trusted source snapshot; uses the existing private read-token broker."""
import hashlib
import json

from .auth import GitHubError, REPOSITORY, REPOSITORY_ID
from .hosted import HostedTokenBroker
from .hosted_reads import TokenReader, selection
from .reader import PREFIX, file_path, sha


def inspect_snapshot(request, read_paths, write_paths, broker):
    request = selection(request)
    if (not isinstance(broker, HostedTokenBroker) or broker.source.binding.purpose != 'read'
            or type(read_paths) is not list or type(write_paths) is not list
            or not 1 <= len(read_paths) <= 12 or not 1 <= len(write_paths) <= 12
            or any(type(p) is not str for p in read_paths + write_paths)
            or len(set(read_paths)) != len(read_paths) or len(set(write_paths)) != len(write_paths)
            or request['path'] not in read_paths):
        raise GitHubError('github_development_scope_denied')
    for path in read_paths + write_paths:
        file_path(path)
    with broker.issue() as token:
        reader = TokenReader(token, broker.api)
        commit = reader._get(PREFIX + '/git/commits/' + request['revision'])
        if type(commit) is not dict or commit.get('sha') != request['revision'] or type(commit.get('tree')) is not dict:
            raise GitHubError('github_commit_identity_mismatch')
        tree_sha = sha(commit['tree'].get('sha'))
        tree = reader._get(PREFIX + '/git/trees/' + tree_sha + '?recursive=1')
        if (type(tree) is not dict or tree.get('sha') != tree_sha or tree.get('truncated') is not False
                or type(tree.get('tree')) is not list or len(tree['tree']) > 10000):
            raise GitHubError('github_incomplete_tree')
        entries = {}
        for entry in tree['tree']:
            if type(entry) is not dict or type(entry.get('path')) is not str or entry['path'] in entries:
                raise GitHubError('github_invalid_read_response')
            entries[entry['path']] = entry
        for path in write_paths:
            if path in entries and path not in read_paths:
                raise GitHubError('github_existing_edit_target_not_selected')
            # A proposed new path cannot replace a directory or traverse a link.
            for index in range(1, len(path.split('/'))):
                parent = entries.get('/'.join(path.split('/')[:index]))
                if parent is not None and (parent.get('type') != 'tree' or parent.get('mode') != '040000'):
                    raise GitHubError('github_link_or_submodule_refused')
        files = {}
        for path in read_paths:
            entry = entries.get(path, {})
            if entry.get('type') != 'blob' or entry.get('mode') not in {'100644', '100755'}:
                raise GitHubError('github_link_or_submodule_refused')
            data = reader.read_file(path, request['revision'])['data']
            if (data.get('blob_sha') != entry.get('sha') or data.get('revision') != request['revision']
                    or data.get('path') != path or type(data.get('text')) is not str
                    or hashlib.sha256(data['text'].encode()).hexdigest() != data.get('sha256')):
                raise GitHubError('github_development_source_integrity_failed')
            files[path] = data['text']
        value = {'repository': REPOSITORY, 'repository_id': REPOSITORY_ID, 'revision': request['revision'], 'files': files}
        if len(json.dumps(value).encode()) > 262144:
            raise GitHubError('github_development_source_limit')
    # Token cleanup must succeed before the source can authorize a worker.
    return value
