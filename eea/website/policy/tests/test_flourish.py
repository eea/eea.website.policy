"""Tests for the @@flourish browser view and registration."""

import unittest
from unittest.mock import patch

import requests
from persistent.mapping import PersistentMapping
from plone.namedfile.file import NamedFile
from zExceptions import HTTPBadGateway, HTTPGatewayTimeout
from zope.annotation.interfaces import IAnnotations
from zope.component import queryMultiAdapter
from zope.interface import alsoProvides, implementer, noLongerProvides
from zope.publisher.interfaces import NotFound

from eea.website.policy.browser import flourish
from eea.website.policy.interfaces import IEeaWebsitePolicyLayer
from eea.website.policy.tests.base import FUNCTIONAL_TESTING

MODULE = "eea.website.policy.browser.flourish"


class DummyResponse:
    """Minimal Zope response capturing headers."""

    def __init__(self):
        self.headers = {}
        self.status = 200

    def setHeader(self, name, value):
        self.headers[name] = value

    def setStatus(self, status):
        self.status = status


class DummyRequest:
    """Minimal request stub with response and environ."""

    def __init__(self):
        self.response = DummyResponse()
        self.environ = {}

    def getHeader(self, name, default=None):
        return default


@implementer(IAnnotations)
class AnnotatedContext(dict):
    """Context that directly adapts to IAnnotations."""


class FakeUpstreamResponse:
    """Context-manager fake for requests.get(stream=True)."""

    def __init__(self, status_code=200, headers=None, chunks=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = list(chunks if chunks is not None else [b"console.log(1);"])
        self.closed = False
        self.iterated = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    def iter_content(self, chunk_size=65536):
        self.iterated = True
        yield from self._chunks


class TestFlourishDownload(unittest.TestCase):
    """Unit tests for FlourishDownload and apply_external_content."""

    def _make_view(self, annotations_data=None, segments=()):
        context = AnnotatedContext()
        if annotations_data is not None:
            context["flourish_zip"] = annotations_data
        request = DummyRequest()
        view = flourish.FlourishDownload(context, request)
        for segment in segments:
            view.publishTraverse(request, segment)
        return view, request

    def _sample_flourish_data(self):
        data = PersistentMapping()
        data["index.html"] = NamedFile(
            filename="index.html",
            data=b"<html><body>chart</body></html>",
        )
        return data

    def test_serves_local_archive_member(self):
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["index.html"],
        )
        with patch(f"{MODULE}.requests.get") as mock_get:
            result = view._getFile()

        mock_get.assert_not_called()
        self.assertEqual(result.filename, "index.html")

    def test_empty_traversal_returns_not_found_without_outbound_request(self):
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=[],
        )
        with patch(f"{MODULE}.requests.get") as mock_get, self.assertRaises(NotFound):
            view._getFile()

        mock_get.assert_not_called()

    def test_plain_object_without_annotation_never_proxies(self):
        view, _ = self._make_view(
            annotations_data=None,
            segments=["flourish-studio", "resources", "embed.js"],
        )
        with patch(f"{MODULE}.requests.get") as mock_get, self.assertRaises(NotFound):
            view._getFile()

        mock_get.assert_not_called()

    def test_deleted_flourish_list_annotation_never_proxies(self):
        view, _ = self._make_view(
            annotations_data=[],
            segments=["flourish-studio", "resources", "embed.js"],
        )
        with patch(f"{MODULE}.requests.get") as mock_get, self.assertRaises(NotFound):
            view._getFile()

        mock_get.assert_not_called()

    def test_non_flourish_studio_prefix_is_rejected(self):
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["other-prefix", "resources", "embed.js"],
        )
        with patch(f"{MODULE}.requests.get") as mock_get, self.assertRaises(NotFound):
            view._getFile()

        mock_get.assert_not_called()

    def test_invalid_external_path_segments_are_rejected(self):
        invalid_paths = [
            ["flourish-studio", "..", "other"],
            ["flourish-studio", "%2e%2e", "other"],
            ["flourish-studio", "resources", "embed.js?x=1"],
            ["flourish-studio", "resources", "embed.js#frag"],
            ["flourish-studio", "resources", "a\\b"],
            ["flourish-studio", "resources", ""],
        ]
        for segments in invalid_paths:
            with self.subTest(segments=segments):
                view, _ = self._make_view(
                    annotations_data=self._sample_flourish_data(),
                    segments=segments,
                )
                with (
                    patch(f"{MODULE}.requests.get") as mock_get,
                    self.assertRaises(NotFound),
                ):
                    view._getFile()
                mock_get.assert_not_called()

    def test_valid_external_asset_uses_configured_request_options(self):
        upstream = FakeUpstreamResponse(
            status_code=200,
            headers={"Content-Type": "application/javascript; charset=utf-8"},
            chunks=[b"window.Flourish=", b"{};"],
        )
        view, request = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["flourish-studio", "resources", "embed.js"],
        )
        with patch(f"{MODULE}.requests.get", return_value=upstream) as mock_get:
            result = view._getFile()

        mock_get.assert_called_once_with(
            "https://public.flourish.studio/resources/embed.js",
            timeout=(flourish.CONNECT_TIMEOUT, flourish.READ_TIMEOUT),
            allow_redirects=False,
            stream=True,
        )
        self.assertTrue(upstream.closed)
        self.assertEqual(result.data, b"window.Flourish={};")
        self.assertEqual(
            request.response.headers["Content-Type"],
            "application/javascript; charset=utf-8",
        )
        self.assertEqual(
            request.response.headers["X-Content-Type-Options"],
            "nosniff",
        )

    def test_upstream_redirect_or_error_status_raises_not_found_and_closes(self):
        for status_code in (301, 302, 404, 500):
            with self.subTest(status_code=status_code):
                upstream = FakeUpstreamResponse(status_code=status_code)
                view, _ = self._make_view(
                    annotations_data=self._sample_flourish_data(),
                    segments=["flourish-studio", "resources", "embed.js"],
                )
                with (
                    patch(f"{MODULE}.requests.get", return_value=upstream),
                    self.assertRaises(NotFound),
                ):
                    view._getFile()
                self.assertTrue(upstream.closed)
                self.assertFalse(upstream.iterated)

    def test_html_content_types_raise_not_found_without_reading(self):
        for content_type in (
            "text/html",
            "text/html; charset=utf-8",
            "TEXT/HTML",
            "application/xhtml+xml",
        ):
            with self.subTest(content_type=content_type):
                upstream = FakeUpstreamResponse(
                    status_code=200,
                    headers={"Content-Type": content_type},
                    chunks=[b"<html><body>page</body></html>"],
                )
                view, _ = self._make_view(
                    annotations_data=self._sample_flourish_data(),
                    segments=["flourish-studio", "visualisation", "123", "embed"],
                )
                with (
                    patch(f"{MODULE}.requests.get", return_value=upstream),
                    self.assertRaises(NotFound),
                ):
                    view._getFile()
                self.assertTrue(upstream.closed)
                self.assertFalse(upstream.iterated)

    def test_oversized_content_length_raises_not_found_before_streaming(self):
        upstream = FakeUpstreamResponse(
            status_code=200,
            headers={
                "Content-Type": "application/javascript",
                "Content-Length": str(flourish.MAX_BYTES + 1),
            },
            chunks=[b"x"],
        )
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["flourish-studio", "resources", "big.js"],
        )
        with (
            patch(f"{MODULE}.requests.get", return_value=upstream),
            self.assertRaises(NotFound),
        ):
            view._getFile()
        self.assertTrue(upstream.closed)
        self.assertFalse(upstream.iterated)

    def test_oversized_streamed_body_stops_reading_and_raises_not_found(self):
        chunks_yielded = []

        class CountingStreamResponse(FakeUpstreamResponse):
            def iter_content(self, chunk_size=65536):
                self.iterated = True
                for i in range(10):
                    chunks_yielded.append(i)
                    yield b"a" * 8

        upstream = CountingStreamResponse(
            status_code=200,
            headers={"Content-Type": "application/javascript"},
        )
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["flourish-studio", "resources", "huge.js"],
        )
        with (
            patch(f"{MODULE}.MAX_BYTES", 16),
            patch(f"{MODULE}.requests.get", return_value=upstream),
            self.assertRaises(NotFound),
        ):
            view._getFile()

        self.assertTrue(upstream.closed)
        self.assertEqual(len(chunks_yielded), 3)

    def test_upstream_timeout_raises_gateway_timeout(self):
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["flourish-studio", "resources", "slow.js"],
        )
        with (
            patch(
                f"{MODULE}.requests.get",
                side_effect=requests.ReadTimeout("timed out"),
            ),
            self.assertRaises(HTTPGatewayTimeout) as ctx,
        ):
            view._getFile()

        self.assertNotIn("flourish.studio", str(ctx.exception))

    def test_upstream_connection_error_raises_bad_gateway(self):
        view, _ = self._make_view(
            annotations_data=self._sample_flourish_data(),
            segments=["flourish-studio", "resources", "down.js"],
        )
        with (
            patch(
                f"{MODULE}.requests.get",
                side_effect=requests.ConnectionError("connection refused"),
            ),
            self.assertRaises(HTTPBadGateway) as ctx,
        ):
            view._getFile()

        self.assertNotIn("flourish.studio", str(ctx.exception))


class TestFlourishRegistration(unittest.TestCase):
    """Functional tests for Flourish view browser-layer scoping and FTI."""

    layer = FUNCTIONAL_TESTING

    def setUp(self):
        self.portal = self.layer["portal"]
        self.request = self.layer["request"]

    def test_flourish_fti_is_registered(self):
        self.assertIn("flourish_visualization", self.portal.portal_types)

    def test_flourish_views_require_policy_browser_layer(self):
        request_with_layer = self.request.clone()
        alsoProvides(request_with_layer, IEeaWebsitePolicyLayer)
        self.assertIsNotNone(
            queryMultiAdapter((self.portal, request_with_layer), name="flourish")
        )
        self.assertIsNotNone(
            queryMultiAdapter((self.portal, request_with_layer), name="flourish_upload")
        )

        request_without_layer = self.request.clone()
        noLongerProvides(request_without_layer, IEeaWebsitePolicyLayer)
        self.assertIsNone(
            queryMultiAdapter((self.portal, request_without_layer), name="flourish")
        )
        self.assertIsNone(
            queryMultiAdapter(
                (self.portal, request_without_layer), name="flourish_upload"
            )
        )


if __name__ == "__main__":
    unittest.main()
