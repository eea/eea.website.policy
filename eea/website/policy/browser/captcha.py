"""Captcha settings, control panel, and verification helper."""

import json
import logging
import urllib.request
from contextlib import closing
from urllib.parse import urlencode, urlparse

from plone.app.registry.browser import controlpanel
from plone.registry.interfaces import IRegistry
from Products.Five.browser import BrowserView
from zope import schema
from zope.component import getUtility
from zope.interface import Interface

from eea.website.policy import EEAMessageFactory as _

logger = logging.getLogger("eea.website.policy")

DEFAULT_CAPTCHA_TIMEOUT = 5
PREVIOUS_DEFAULT_TIMEOUT = 15
MAX_CAPTCHA_RESPONSE_BYTES = 64 * 1024
LEGACY_CAPTCHA_PREFIX = "eea.kitkat.browser.captcha.ICaptchaSettings."


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevent outbound captcha verification requests from following redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Reject any HTTP redirect response."""
        return


class ICaptchaSettings(Interface):
    """Client settings for friendly captcha."""

    server = schema.TextLine(
        title=_("Captcha URL"),
        description=_("Captcha siteverify URL"),
        default="https://api.friendlycaptcha.com/api/v1/siteverify",
    )

    username = schema.TextLine(
        title=_("Captcha API KEY"), description=("Captcha API KEY"), default=""
    )

    password = schema.TextLine(  # betterleaks:allow
        title=_("Captcha API SECRET"),
        description=("Captcha API SECRET"),
        default="",
    )

    timeout = schema.Int(
        title=_("Timeout"),
        description=_("Request timeout"),
        default=DEFAULT_CAPTCHA_TIMEOUT,
    )


def get_captcha_setting(name, default):
    """Read a captcha setting with fallback to legacy eea.kitkat registry keys."""
    registry = getUtility(IRegistry)
    key = f"{ICaptchaSettings.__identifier__}.{name}"
    if key in registry:
        return registry[key]
    legacy_key = f"{LEGACY_CAPTCHA_PREFIX}{name}"
    if legacy_key in registry:
        value = registry[legacy_key]
        if name == "timeout" and value == PREVIOUS_DEFAULT_TIMEOUT:
            return DEFAULT_CAPTCHA_TIMEOUT
        return value
    return default


class ControlPanelForm(controlpanel.RegistryEditForm):
    """Friendly Captcha control panel."""

    id = "captcha"
    label = _("Captcha settings")
    schema = ICaptchaSettings


class ControlPanelView(controlpanel.ControlPanelFormWrapper):
    """Friendly Captcha control panel wrapper."""

    form = ControlPanelForm


class Captcha(BrowserView):
    """Friendly Captcha verification helper."""

    @property
    def password(self):
        """Captcha secret."""
        return get_captcha_setting("password", "")

    @property
    def username(self):
        """Captcha key."""
        return get_captcha_setting("username", "")

    @property
    def server(self):
        """Captcha siteverify URL."""
        return get_captcha_setting("server", "")

    @property
    def timeout(self):
        """Request timeout in seconds."""
        return get_captcha_setting("timeout", DEFAULT_CAPTCHA_TIMEOUT)

    def __call__(self):
        """Verify a Friendly Captcha solution against the configured endpoint."""
        solution = self.request.get("solution")
        if (
            not isinstance(solution, str)
            or not solution.strip()
            or not self.server
            or not self.username
            or not self.password
        ):
            return json.dumps({"success": False}).encode("utf-8")

        parsed = urlparse(self.server)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            logger.warning("Refusing captcha verification with invalid server URL")
            return json.dumps({"success": False}).encode("utf-8")

        try:
            req = urllib.request.Request(
                self.server,
                headers={"Accept": "application/json"},
                data=urlencode(
                    {
                        "sitekey": self.username,
                        "secret": self.password,
                        "solution": solution,
                    }
                ).encode("utf-8"),
            )
            opener = urllib.request.build_opener(_NoRedirectHandler)
            with closing(opener.open(req, timeout=self.timeout)) as conn:
                data = conn.read(MAX_CAPTCHA_RESPONSE_BYTES + 1)
                if len(data) > MAX_CAPTCHA_RESPONSE_BYTES:
                    logger.warning("Captcha verification response exceeded size limit")
                    return json.dumps({"success": False}).encode("utf-8")
                return data
        except Exception:
            logger.exception("Captcha verification request failed")
            return json.dumps({"success": False}).encode("utf-8")
