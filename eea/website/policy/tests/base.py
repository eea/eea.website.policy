"""Base test fixture for eea.website.policy."""

from plone.app.testing import (
    TEST_USER_ID,
    FunctionalTesting,
    PloneSandboxLayer,
    applyProfile,
    setRoles,
)
from plone.testing import zope


class EEAWebsitePolicyFixture(PloneSandboxLayer):
    """EEA Website Policy testing layer."""

    def setUpZope(self, app, configurationContext):
        """Load ZCML and install product."""
        import eea.website.policy

        self.loadZCML(package=eea.website.policy)
        zope.installProduct(app, "eea.website.policy")

    def setUpPloneSite(self, portal):
        """Apply default profile and create sandbox folder."""
        applyProfile(portal, "eea.website.policy:default")
        setRoles(portal, TEST_USER_ID, ["Manager"])
        if "sandbox" not in portal:
            portal.invokeFactory("Document", "sandbox", title="Sandbox")

    def tearDownZope(self, app):
        """Uninstall product."""
        zope.uninstallProduct(app, "eea.website.policy")


EEA_WEBSITE_POLICY_FIXTURE = EEAWebsitePolicyFixture()
FUNCTIONAL_TESTING = FunctionalTesting(
    bases=(EEA_WEBSITE_POLICY_FIXTURE,),
    name="EEAWebsitePolicy:Functional",
)
