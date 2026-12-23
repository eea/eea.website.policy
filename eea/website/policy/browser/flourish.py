"""Flourish visualization upload and download views."""

import logging
import mimetypes
from collections.abc import Mapping
from urllib.parse import unquote
from zipfile import ZipFile, is_zipfile

import requests
from persistent.mapping import PersistentMapping
from plone.namedfile.file import NamedBlobFile
from plone.namedfile.utils import set_headers, stream_data
from plone.transformchain.interfaces import DISABLE_TRANSFORM_REQUEST_KEY
from Products.Five.browser import BrowserView
from zExceptions import HTTPBadGateway, HTTPGatewayTimeout
from zope.annotation.interfaces import IAnnotations
from zope.interface import implementer
from zope.publisher.interfaces import IPublishTraverse, NotFound
from ZPublisher.HTTPRangeSupport import expandRanges, parseRange

logger = logging.getLogger("eea.website.policy")

FLOURISH_HOST = "https://public.flourish.studio/"
FLOURISH_PREFIX = "flourish-studio"
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 15
MAX_BYTES = 25 * 1024 * 1024
CHUNK_SIZE = 65536
BLOCKED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
    }
)


def fix_index_html(text):
    """Localize external Flourish Studio URLs inside index.html."""
    return text.replace(b"https://public.flourish.studio/", b"./flourish-studio/")


class IOWrapper:
    """In-memory file wrapper compatible with plone.namedfile.utils.stream_data."""

    def __init__(self, content, content_type):
        self.data = content
        self.content_type = content_type

    def getSize(self):
        """Return byte length of the wrapped payload."""
        return len(self.data)


def _build_external_url(bits):
    """Build a validated upstream URL under FLOURISH_HOST from traversed segments."""
    if not bits:
        return None
    for segment in bits:
        decoded = unquote(segment)
        if (
            not segment
            or segment in (".", "..")
            or decoded in (".", "..")
            or any(
                ch in segment or ch in decoded
                for ch in ("/", "\\", "?", "#", "\r", "\n")
            )
        ):
            return None
    return FLOURISH_HOST + "/".join(bits)


def apply_external_content(url, request, context=None):
    """Fetch an external Flourish asset with timeout, type, and size limits."""
    try:
        with requests.get(
            url,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            allow_redirects=False,
            stream=True,
        ) as resp:
            if not (200 <= resp.status_code < 300):
                raise NotFound(context, url, request)

            content_type = resp.headers.get("Content-Type", "text/plain")
            media_type = content_type.split(";", 1)[0].strip().lower()
            if media_type in BLOCKED_CONTENT_TYPES:
                raise NotFound(context, url, request)

            content_length = resp.headers.get("Content-Length")
            if content_length is not None:
                try:
                    if int(content_length) > MAX_BYTES:
                        raise NotFound(context, url, request)
                except ValueError:
                    pass

            chunks = bytearray()
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                chunks.extend(chunk)
                if len(chunks) > MAX_BYTES:
                    raise NotFound(context, url, request)
    except requests.Timeout as err:
        logger.warning("Timed out fetching external Flourish asset")
        raise HTTPGatewayTimeout("Upstream request timed out") from err
    except requests.RequestException as err:
        logger.warning(
            "Failed fetching external Flourish asset: %s", type(err).__name__
        )
        raise HTTPBadGateway("Upstream request failed") from err

    request.response.setHeader("Content-Type", content_type)
    request.response.setHeader("X-Content-Type-Options", "nosniff")
    return IOWrapper(bytes(chunks), content_type)


class FlourishUpload(BrowserView):
    """Upload a zip file, extract it, and store members in context annotations."""

    def list(self):
        """Process upload/delete actions and return current annotation state."""
        response = {}
        response["title"] = self.context.title
        response["portal_type"] = self.context.portal_type
        response["url"] = self.context.absolute_url()
        response["annotations"] = []
        response["message"] = None
        annotations = IAnnotations(self.context)
        fileUploaded = self.request.form.get("fileToUpload", None)
        if fileUploaded:
            if is_zipfile(fileUploaded):
                annot_data = PersistentMapping()
                with ZipFile(fileUploaded.file) as myzip:
                    for file_name in myzip.namelist():
                        with myzip.open(file_name) as file_content:
                            data = file_content.read()
                            if file_name == "index.html":
                                data = fix_index_html(data)
                            file = NamedBlobFile(filename=file_name, data=data)
                            annot_data[file_name] = file
                annotations["flourish_zip"] = annot_data
            else:
                response["message"] = (
                    "The file sent was either empty or not a valid zip archive."
                )
        elif self.request.form.get("delete", None):
            annotations["flourish_zip"] = []

        if "flourish_zip" in annotations:
            response["annotations"] = annotations["flourish_zip"]

        return response


def get_content_type(filename):
    """Return mimetype guessed from filename."""
    mime_type, _ = mimetypes.guess_type(filename)
    return mime_type or "application/octet-stream"


@implementer(IPublishTraverse)
class FlourishDownload(BrowserView):
    """Serve extracted Flourish archive members via ../context/@@flourish/filename."""

    def __init__(self, context, request):
        super().__init__(context, request)
        self.filename = []

    def publishTraverse(self, request, name):
        """Record traversed path segments."""
        self.filename += [name]
        return self

    def __call__(self):
        self.request.response.setHeader("X-Theme-Disabled", "1")
        file = self._getFile()

        request_range = self.handle_request_range(file)
        self.request.environ[DISABLE_TRANSFORM_REQUEST_KEY] = True

        return stream_data(file, **request_range)

    def handle_request_range(self, file):
        """Parse and apply single-range HTTP Range headers."""
        default = {}
        header_range = self.request.getHeader("Range", None)
        if header_range is None:
            return default
        if_range = self.request.getHeader("If-Range", None)
        if if_range is not None:
            return default
        ranges = parseRange(header_range)
        if not ranges or len(ranges) != 1:
            return default
        try:
            length = file.getSize()
            [(start, end)] = expandRanges(ranges, length)
            size = end - start
            self.request.response.setHeader("Content-Length", size)
            self.request.response.setHeader(
                "Content-Range", f"bytes {start}-{end - 1}/{length}"
            )
            self.request.response.setStatus(206)
            return {"start": start, "end": end}
        except ValueError:
            return default

    def _getFile(self):
        """Resolve a local Flourish archive member or an external asset."""
        if not self.filename:
            raise NotFound(self, "", self.request)

        context = getattr(self.context, "aq_explicit", self.context)
        annotations = IAnnotations(context)
        data = annotations.get("flourish_zip", {})
        if not isinstance(data, Mapping) or not data:
            raise NotFound(self, self.filename[0], self.request)

        if len(self.filename) > 1:
            if self.filename[0] != FLOURISH_PREFIX:
                raise NotFound(self, self.filename[0], self.request)
            url = _build_external_url(self.filename[1:])
            if url is None:
                raise NotFound(self, "/".join(self.filename), self.request)
            return apply_external_content(url, self.request, context=self)

        filename = self.filename[0]
        file = data.get(filename, None)

        if file is None:
            raise NotFound(self, filename, self.request)

        set_headers(file, self.request.response)
        return file
