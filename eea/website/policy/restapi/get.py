"""@captchakey GET service."""

from plone.restapi.serializer.converters import json_compatible
from plone.restapi.services import Service

from eea.website.policy.browser.captcha import get_captcha_setting


class CaptchaKeyGet(Service):
    """Return the configured Friendly Captcha sitekey."""

    def reply(self):
        """Return captcha sitekey from registry."""
        result = get_captcha_setting("username", "")
        return json_compatible(result)
