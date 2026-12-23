"""Tests for captcha verification, registration, and settings migration."""

import json
import unittest
import urllib.error
from io import BytesIO
from unittest.mock import MagicMock, patch

from plone import api
from plone.app.testing import TEST_USER_ID, setRoles
from plone.registry.interfaces import IRegistry
from zope.component import getUtility, queryMultiAdapter
from zope.interface import alsoProvides, noLongerProvides

from eea.kitkat.browser.captcha import ICaptchaSettings as ILegacyCaptchaSettings
from eea.website.policy.browser.captcha import (
    DEFAULT_CAPTCHA_TIMEOUT,
    MAX_CAPTCHA_RESPONSE_BYTES,
    PREVIOUS_DEFAULT_TIMEOUT,
    Captcha,
    ICaptchaSettings,
    _NoRedirectHandler,
    get_captcha_setting,
)
from eea.website.policy.interfaces import IEeaWebsitePolicyLayer
from eea.website.policy.restapi.get import CaptchaKeyGet
from eea.website.policy.restapi.post import CaptchaVerifyPost
from eea.website.policy.tests.base import FUNCTIONAL_TESTING
from eea.website.policy.upgrades.evolve52 import migrate_captcha_settings

CAPTCHA_MODULE = "eea.website.policy.browser.captcha"


class TestCaptchaVerification(unittest.TestCase):
    """Functional tests for captcha verification and upgrade."""

    layer = FUNCTIONAL_TESTING

    def setUp(self):
        self.portal = self.layer["portal"]
        self.request = self.layer["request"]
        setRoles(self.portal, TEST_USER_ID, ["Manager"])

    def _configure_captcha(
        self,
        server="https://api.friendlycaptcha.com/api/v1/siteverify",
        username="test-sitekey",
        secret_value="test-value",
        timeout=DEFAULT_CAPTCHA_TIMEOUT,
    ):
        api.portal.set_registry_record("server", server, interface=ICaptchaSettings)
        api.portal.set_registry_record("username", username, interface=ICaptchaSettings)
        api.portal.set_registry_record(
            "password", secret_value, interface=ICaptchaSettings
        )
        api.portal.set_registry_record("timeout", timeout, interface=ICaptchaSettings)

    def test_captcha_verify_browser_view_is_not_registered(self):
        request_with_layer = self.request.clone()
        alsoProvides(request_with_layer, IEeaWebsitePolicyLayer)
        self.assertIsNone(
            queryMultiAdapter((self.portal, request_with_layer), name="captcha-verify")
        )
        self.assertIsNone(
            queryMultiAdapter(
                (self.portal["sandbox"], request_with_layer), name="captcha-verify"
            )
        )

    def test_controlpanel_and_services_require_policy_browser_layer(self):
        request_with_layer = self.request.clone()
        alsoProvides(request_with_layer, IEeaWebsitePolicyLayer)
        self.assertIsNotNone(
            queryMultiAdapter(
                (self.portal, request_with_layer), name="captcha-controlpanel"
            )
        )
        self.assertIsNotNone(
            queryMultiAdapter(
                (self.portal, request_with_layer),
                name="POST_application_json_@captchaverify",
            )
        )
        self.assertIsNotNone(
            queryMultiAdapter(
                (self.portal, request_with_layer),
                name="GET_application_json_@captchakey",
            )
        )

        request_without_layer = self.request.clone()
        noLongerProvides(request_without_layer, IEeaWebsitePolicyLayer)
        self.assertIsNone(
            queryMultiAdapter(
                (self.portal, request_without_layer), name="captcha-controlpanel"
            )
        )
        self.assertIsNone(
            queryMultiAdapter(
                (self.portal, request_without_layer),
                name="POST_application_json_@captchaverify",
            )
        )
        self.assertIsNone(
            queryMultiAdapter(
                (self.portal, request_without_layer),
                name="GET_application_json_@captchakey",
            )
        )

    def test_default_timeout_is_five_seconds(self):
        timeout = api.portal.get_registry_record("timeout", interface=ICaptchaSettings)
        self.assertEqual(timeout, DEFAULT_CAPTCHA_TIMEOUT)
        self.assertEqual(timeout, 5)

    def test_upgrade_step_migrates_legacy_records_and_lowers_default_timeout(self):
        registry = getUtility(IRegistry)
        registry.registerInterface(ILegacyCaptchaSettings)
        api.portal.set_registry_record(
            "server",
            "https://eu-api.friendlycaptcha.eu/api/v1/siteverify",
            interface=ILegacyCaptchaSettings,
        )
        api.portal.set_registry_record(
            "username", "legacy-key", interface=ILegacyCaptchaSettings
        )
        api.portal.set_registry_record(
            "password", "legacy-secret", interface=ILegacyCaptchaSettings
        )
        api.portal.set_registry_record(
            "timeout", PREVIOUS_DEFAULT_TIMEOUT, interface=ILegacyCaptchaSettings
        )

        migrate_captcha_settings()

        self.assertEqual(
            api.portal.get_registry_record("server", interface=ICaptchaSettings),
            "https://eu-api.friendlycaptcha.eu/api/v1/siteverify",
        )
        self.assertEqual(
            api.portal.get_registry_record("username", interface=ICaptchaSettings),
            "legacy-key",
        )
        self.assertEqual(
            api.portal.get_registry_record("password", interface=ICaptchaSettings),
            "legacy-secret",
        )
        self.assertEqual(
            api.portal.get_registry_record("timeout", interface=ICaptchaSettings),
            DEFAULT_CAPTCHA_TIMEOUT,
        )

    def test_upgrade_step_preserves_custom_legacy_timeout(self):
        registry = getUtility(IRegistry)
        registry.registerInterface(ILegacyCaptchaSettings)
        api.portal.set_registry_record("timeout", 3, interface=ILegacyCaptchaSettings)

        migrate_captcha_settings()

        self.assertEqual(
            api.portal.get_registry_record("timeout", interface=ICaptchaSettings), 3
        )

    def test_legacy_fallback_reads_kitkat_records_before_upgrade(self):
        registry = getUtility(IRegistry)
        registry.registerInterface(ILegacyCaptchaSettings)
        api.portal.set_registry_record(
            "username", "pre-upgrade-key", interface=ILegacyCaptchaSettings
        )
        api.portal.set_registry_record(
            "timeout", PREVIOUS_DEFAULT_TIMEOUT, interface=ILegacyCaptchaSettings
        )
        for field in ("server", "username", "password", "timeout"):
            del registry.records[f"{ICaptchaSettings.__identifier__}.{field}"]

        self.assertEqual(get_captcha_setting("username", ""), "pre-upgrade-key")
        self.assertEqual(
            get_captcha_setting("timeout", DEFAULT_CAPTCHA_TIMEOUT),
            DEFAULT_CAPTCHA_TIMEOUT,
        )

    def test_missing_or_empty_solution_skips_outbound_request(self):
        self._configure_captcha()
        for value in (None, "", "   ", 123):
            with self.subTest(solution=value):
                request = self.request.clone()
                if value is not None:
                    request.form["solution"] = value
                view = Captcha(self.portal, request)
                with patch(
                    f"{CAPTCHA_MODULE}.urllib.request.build_opener"
                ) as mock_opener:
                    raw = view()
                mock_opener.assert_not_called()
                self.assertIsInstance(raw, bytes)
                self.assertEqual(json.loads(raw.decode("utf-8")), {"success": False})

    def test_unconfigured_credentials_skip_outbound_request(self):
        self._configure_captcha(username="", secret_value="")
        request = self.request.clone()
        request.form["solution"] = "valid-solution"
        view = Captcha(self.portal, request)
        with patch(f"{CAPTCHA_MODULE}.urllib.request.build_opener") as mock_opener:
            raw = view()
        mock_opener.assert_not_called()
        self.assertEqual(json.loads(raw.decode("utf-8")), {"success": False})

    def test_invalid_server_scheme_skips_outbound_request(self):
        self._configure_captcha(server="ftp://example.invalid/siteverify")
        request = self.request.clone()
        request.form["solution"] = "valid-solution"
        view = Captcha(self.portal, request)
        with patch(f"{CAPTCHA_MODULE}.urllib.request.build_opener") as mock_opener:
            raw = view()
        mock_opener.assert_not_called()
        self.assertEqual(json.loads(raw.decode("utf-8")), {"success": False})

    def test_valid_request_uses_configured_timeout_and_no_redirect_opener(self):
        self._configure_captcha()
        request = self.request.clone()
        request.form["solution"] = "solved-token"
        view = Captcha(self.portal, request)

        fake_opener = MagicMock()
        fake_opener.open.return_value = BytesIO(b'{"success": true}')

        with patch(
            f"{CAPTCHA_MODULE}.urllib.request.build_opener",
            return_value=fake_opener,
        ) as mock_build:
            raw = view()

        mock_build.assert_called_once_with(_NoRedirectHandler)
        _, kwargs = fake_opener.open.call_args
        self.assertEqual(kwargs["timeout"], 5)
        self.assertEqual(raw, b'{"success": true}')

    def test_no_redirect_handler_rejects_redirects(self):
        handler = _NoRedirectHandler()
        self.assertIsNone(
            handler.redirect_request(
                req=None,
                fp=None,
                code=302,
                msg="Found",
                headers={},
                newurl="https://example.invalid/",
            )
        )

    def test_oversized_response_returns_false_bytes(self):
        self._configure_captcha()
        request = self.request.clone()
        request.form["solution"] = "solved-token"
        view = Captcha(self.portal, request)

        fake_opener = MagicMock()
        fake_opener.open.return_value = BytesIO(
            b"a" * (MAX_CAPTCHA_RESPONSE_BYTES + 10)
        )

        with patch(
            f"{CAPTCHA_MODULE}.urllib.request.build_opener",
            return_value=fake_opener,
        ):
            raw = view()

        self.assertIsInstance(raw, bytes)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"success": False})

    def test_upstream_timeout_returns_false_bytes(self):
        self._configure_captcha()
        request = self.request.clone()
        request.form["solution"] = "solved-token"
        view = Captcha(self.portal, request)

        fake_opener = MagicMock()
        fake_opener.open.side_effect = urllib.error.URLError("timed out")

        with patch(
            f"{CAPTCHA_MODULE}.urllib.request.build_opener",
            return_value=fake_opener,
        ):
            raw = view()

        self.assertIsInstance(raw, bytes)
        parsed = json.loads(raw.decode("utf-8"))
        self.assertEqual(parsed, {"success": False})
        self.assertNotIn("errors", parsed)

    def test_restapi_get_returns_configured_sitekey(self):
        self._configure_captcha(username="my-sitekey")
        service = CaptchaKeyGet()
        service.context = self.portal
        service.request = self.request.clone()
        self.assertEqual(service.reply(), "my-sitekey")

    def test_restapi_post_handles_success_timeout_and_invalid_payloads(self):
        self._configure_captcha()

        def call_service(body, side_effect=None, response_bytes=b'{"success": true}'):
            request = self.request.clone()
            service = CaptchaVerifyPost()
            service.context = self.portal
            service.request = request
            fake_opener = MagicMock()
            if side_effect is not None:
                fake_opener.open.side_effect = side_effect
            else:
                fake_opener.open.return_value = BytesIO(response_bytes)
            with (
                patch("eea.website.policy.restapi.post.json_body", return_value=body),
                patch(
                    f"{CAPTCHA_MODULE}.urllib.request.build_opener",
                    return_value=fake_opener,
                ),
            ):
                return service.reply()

        self.assertTrue(call_service({"solution": "ok"}))
        self.assertFalse(call_service({}))
        self.assertFalse(call_service(["not-a-dict"]))
        self.assertFalse(
            call_service(
                {"solution": "ok"},
                side_effect=urllib.error.URLError("timed out"),
            )
        )
        self.assertFalse(
            call_service(
                {"solution": "ok"},
                response_bytes=b"<html>502 Bad Gateway</html>",
            )
        )


if __name__ == "__main__":
    unittest.main()
