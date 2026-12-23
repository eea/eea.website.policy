"""@captchaverify POST service."""

import json

import plone.protect.interfaces
from plone.restapi.deserializer import json_body
from plone.restapi.serializer.converters import json_compatible
from plone.restapi.services import Service
from zope.interface import alsoProvides, implementer
from zope.publisher.interfaces import IPublishTraverse

from eea.website.policy.browser.captcha import Captcha


@implementer(IPublishTraverse)
class CaptchaVerifyPost(Service):
    """Verify a submitted Friendly Captcha solution."""

    def reply(self):
        """Return whether the submitted captcha solution is valid."""
        data = json_body(self.request)
        if not isinstance(data, dict):
            return json_compatible(False)

        if "IDisableCSRFProtection" in dir(plone.protect.interfaces):
            alsoProvides(self.request, plone.protect.interfaces.IDisableCSRFProtection)

        self.request.form = data
        captcha = Captcha(self.context, self.request)
        raw = captcha()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        try:
            response = json.loads(raw)
        except ValueError:
            return json_compatible(False)
        if isinstance(response, dict) and response.get("success"):
            return json_compatible(True)
        return json_compatible(False)
