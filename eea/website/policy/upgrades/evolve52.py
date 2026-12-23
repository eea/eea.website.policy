"""Upgrade to version 5.2."""

import logging

from plone.registry.interfaces import IRegistry
from zope.component import getUtility

from eea.website.policy.browser.captcha import (
    DEFAULT_CAPTCHA_TIMEOUT,
    LEGACY_CAPTCHA_PREFIX,
    PREVIOUS_DEFAULT_TIMEOUT,
    ICaptchaSettings,
)

logger = logging.getLogger("eea.website.policy")


def migrate_captcha_settings(*args, **kwargs):
    """Copy captcha settings from eea.kitkat and lower the legacy default timeout."""
    registry = getUtility(IRegistry)
    new_prefix = f"{ICaptchaSettings.__identifier__}."

    for field in ("server", "username", "password"):
        old_key = f"{LEGACY_CAPTCHA_PREFIX}{field}"
        new_key = f"{new_prefix}{field}"
        if old_key in registry and new_key in registry:
            value = registry[old_key]
            if value:
                registry[new_key] = value

    old_timeout_key = f"{LEGACY_CAPTCHA_PREFIX}timeout"
    new_timeout_key = f"{new_prefix}timeout"
    if old_timeout_key in registry and new_timeout_key in registry:
        old_timeout = registry[old_timeout_key]
        if old_timeout != PREVIOUS_DEFAULT_TIMEOUT:
            registry[new_timeout_key] = old_timeout
        else:
            registry[new_timeout_key] = DEFAULT_CAPTCHA_TIMEOUT
        logger.info("Migrated captcha settings to %s", ICaptchaSettings.__identifier__)
