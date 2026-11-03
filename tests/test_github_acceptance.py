"""Live acceptance must reject a token still usable after revocation."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from deployment.verify_github_acceptance import verify
from personal_dev_agent.github.auth import GitHubError


class GitHubAcceptanceTests(unittest.TestCase):
    def run_verification(self, error):
        review = {"digest": "approved-digest", "decision": "approved", "plan": {}, "steps": {}}
        service = Mock()
        service.review.return_value = review
        service._reconcile.return_value = {"verified": True}
        reader = Mock()
        reader._token = "disposable-in-memory-test-token"
        reader.api.request.side_effect = error
        context = Mock()
        context.__enter__ = Mock(return_value=reader)
        context.__exit__ = Mock(return_value=False)
        with patch("deployment.verify_github_acceptance.PublicationService", return_value=service), \
                patch("deployment.verify_github_acceptance.PublicationSession", return_value=context), \
                patch("deployment.verify_github_acceptance.CredentialVault"):
            return verify(Path.cwd(), {"id": "publication", "digest": "approved-digest"})

    def test_only_remote_authentication_denial_confirms_revocation(self):
        result = self.run_verification(GitHubError("github_http_401"))
        self.assertTrue(result["all_passed"])
        self.assertNotIn("disposable-in-memory-test-token", str(result))
        for code in ("github_transport_failed", "github_http_403", "github_http_404"):
            with self.subTest(code=code), self.assertRaisesRegex(GitHubError, code):
                self.run_verification(GitHubError(code))

    def test_still_usable_token_fails_acceptance(self):
        with self.assertRaisesRegex(GitHubError, "revoked_token_still_accepted"):
            self.run_verification(None)
