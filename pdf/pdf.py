# -*- coding: utf-8 -*-
""" pdfXBlock main Python class"""
from importlib.resources import files

from django.conf import settings
from django.urls import reverse
from mako.template import Template
from urllib.parse import urlparse
from xblock.core import XBlock
from xblock.fields import Scope, String, Boolean
from xblock.fragment import Fragment
from xblock.utils.settings import XBlockWithSettingsMixin, ThemableXBlockMixin

from .utils import _, DummyTranslationService


def get_html(path, data):
    source = files('pdf').joinpath(path).read_text(encoding='utf-8')
    tplt = Template(source)
    return tplt.render_unicode(**data)


def _studio_course_urls(course_id):
    """
    Studio paths for this course's uploads listing and asset handler.

    Named routes live in the CMS URLconf (uploads_handler, assets_handler).
    Reversing them here keeps course-key encoding and any mount prefix out of
    the editor script.
    """
    course_key = str(course_id)
    return {
        'uploads_url': reverse('uploads_handler', kwargs={'course_key_string': course_key}),
        'assets_url': reverse('assets_handler', kwargs={'course_key_string': course_key}),
    }


def _safe_pdf_url(value):
    """
    Accept only http(s) URLs and site-relative paths (a single leading slash).

    HTML escaping does not stop a javascript: or data: URL once it is written
    into href or data-src. Numbers and other non-text values are rejected.
    """
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or '\\' in url:
        return None
    for char in url:
        code = ord(char)
        if code < 33 or code == 127:
            return None
    # Protocol-relative ("//host") and backslash-normalized paths are not on-site.
    if url.startswith('/') and not url.startswith('//'):
        return url
    parsed = urlparse(url)
    scheme = (parsed.scheme or '').lower()
    if scheme in ('http', 'https') and parsed.netloc:
        return url
    return None


@XBlock.wants('settings')
@XBlock.needs('i18n', 'user')
class PdfBlock(
    XBlock,
    XBlockWithSettingsMixin,
    ThemableXBlockMixin
):

    '''
    Icon of the XBlock. Values : [other (default), video, problem]
    '''
    icon_class = "other"

    '''
    Fields
    '''
    display_name = String(
        display_name=_("Display Name"),
        default=_("PDF"),
        scope=Scope.settings,
        help=_("This name appears in the horizontal navigation at the top of the page.")
    )

    url = String(
        display_name=_("PDF URL"),
        default=_(""),
        scope=Scope.content,
        help=_("The URL for your PDF.")
    )

    allow_download = Boolean(
        display_name=_("PDF Download Allowed"),
        default=True,
        scope=Scope.content,
        help=_("Display a download button for this PDF.")
    )

    source_text = String(
        display_name=_("Source document button text"),
        default="",
        scope=Scope.content,
        help=_(
            "Add a download link for the source file of your PDF. "
             "Use it for example to provide the PowerPoint file used to create this PDF."
        )
    )

    source_url = String(
        display_name=_("Source document URL"),
        default="",
        scope=Scope.content,
        help=_(
            "Add a download link for the source file of your PDF. "
             "Use it for example to provide the PowerPoint file used to create this PDF."
        )
    )

    '''
    Util functions
    '''
    def load_resource(self, resource_path):
        """
        Gets the content of a resource
        """
        return files('pdf').joinpath(resource_path.lstrip('/')).read_text(encoding='utf-8')

    def _assert_save_pdf_course_staff(self):
        """
        save_pdf must not run for learners on the LMS JSON handler path.

        Uses Platform's has_course_author_access (the same helper ILT uses) so the
        check matches who may edit the course (course staff/instructor and
        privilege-flag grants; global is_staff without course access is not allowed).

        Imports stay inside this helper so unit tests can import PdfBlock without the
        Platform student package. When no user service is available (standalone tests),
        the check is skipped. LMS/CMS runtimes always provide the student app; an
        ImportError there is denied access, not a skipped check.
        """
        from xblock.exceptions import JsonHandlerError

        user_service = self.runtime.service(self, 'user')
        if user_service is None:
            return
        try:
            from common.djangoapps.student.auth import has_course_author_access
        except ImportError:
            raise JsonHandlerError(403, _('Course staff access required'))

        user = user_service._django_user
        if user is None:
            raise JsonHandlerError(403, _('Course staff access required'))
        course_key = getattr(self, 'course_id', None) or self.scope_ids.usage_id.course_key
        # Use the Platform's own course-author (studio write) permission check so it
        # matches who may edit this course: it covers privilege-flag grants and does
        # not let global is_staff users without course access through.
        if not has_course_author_access(user, course_key):
            raise JsonHandlerError(403, _('Course staff access required'))

    '''
    Main functions
    '''
    def student_view(self, context=None):
        """
        The primary view of the XBlock, shown to students
        when viewing courses.
        """
        safe_url = _safe_pdf_url(self.url) or ''
        safe_source_url = _safe_pdf_url(self.source_url) or ''

        context = {
            'display_name': self.display_name,
            'url': safe_url,
            'allow_download': self.allow_download,
            'source_text': self.source_text,
            'source_url': safe_source_url,
            '_i18n_service': self.i18n_service
        }

        html = get_html('templates/html/pdf_view.html', context)

        event_type = 'edx.pdf.loaded'
        event_data = {
            'url': safe_url,
            'source_url': safe_source_url,
        }
        self.runtime.publish(self, event_type, event_data)

        frag = Fragment(html)
        frag.add_javascript(self.load_resource("static/js/pdf_view.js"))
        frag.initialize_js('pdfXBlockInitView', {
            'display_name': self.display_name,
            'url': safe_url,
            'allow_download': self.allow_download,
            'source_text': self.source_text,
            'source_url': safe_source_url,
            'iframe_url': '/static/pdf/web/viewer.html?file=' + safe_url
        })
        return frag

    def studio_view(self, context=None):
        """
        The secondary view of the XBlock, shown to teachers
        when editing the XBlock.
        """
        max_file_size = getattr(settings, 'MAX_ASSET_UPLOAD_FILE_SIZE_IN_MB', 10)
        studio_urls = _studio_course_urls(self.course_id)

        context = {
            'display_name': self.display_name,
            'name_help': _("This name appears in the horizontal navigation at the top of the page."),
            'url': self.url,
            'allow_download': self.allow_download,
            'source_text': self.source_text,
            'course_id': self.course_id,
            'source_url': self.source_url,
            'max_file_size_in_mbs': max_file_size,
        }
        html = get_html('templates/html/pdf_edit.html', context)
        frag = Fragment(html)
        frag.add_javascript(self.load_resource("static/js/pdf_edit.js"))
        frag.initialize_js('pdfXBlockInitEdit', {
            'uploads_url': studio_urls['uploads_url'],
            'assets_url': studio_urls['assets_url'],
            'current_url': self.url,
            'max_file_size_in_mbs': max_file_size,
        })
        return frag

    @XBlock.json_handler
    def on_download(self, data, suffix=''):
        """
        The download file event handler.

        Event payloads use the same URL allow-list as student_view (not rendered to learners).
        """
        event_type = 'edx.pdf.downloaded'
        event_data = {
            'url': _safe_pdf_url(self.url) or '',
            'source_url': _safe_pdf_url(self.source_url) or '',
        }
        self.runtime.publish(self, event_type, event_data)

    @XBlock.json_handler
    def save_pdf(self, data, suffix=''):
        """
        The saving handler.

        Validate every field before writing. A missing name or URL, a non-text
        value, or a URL whose scheme is not http, https, or a site-relative
        path is rejected and the stored values are left unchanged.

        Every URL is validated, including values already stored on the block,
        so javascript:, data: and other unsafe schemes cannot persist.
        """
        self._assert_save_pdf_course_staff()
        if not isinstance(data, dict) or 'display_name' not in data or 'url' not in data:
            return {
                'result': 'error',
                'message': _("Name and PDF URL are required."),
            }

        display_name = data.get('display_name')
        url = _safe_pdf_url(data.get('url'))
        if not isinstance(display_name, str) or not display_name.strip():
            return {
                'result': 'error',
                'message': _("Enter a name."),
            }
        if url is None:
            return {
                'result': 'error',
                'message': _("The PDF URL must be an http, https, or site-relative path."),
            }
        if 'allow_download' in data and not isinstance(data.get('allow_download'), bool):
            return {
                'result': 'error',
                'message': _("allow_download must be true or false."),
            }

        source_text = None
        if 'source_text' in data:
            source_text = data.get('source_text')
            if not isinstance(source_text, str):
                return {
                    'result': 'error',
                    'message': _("Source document text must be text."),
                }

        # Same scheme rules as the PDF URL: this value is written to a download href.
        source_url = None
        if 'source_url' in data:
            raw_source_url = data.get('source_url')
            if raw_source_url in (None, ''):
                source_url = ''
            else:
                source_url = _safe_pdf_url(raw_source_url)
                if source_url is None:
                    return {
                        'result': 'error',
                        'message': _("The source URL must be an http, https, or site-relative path."),
                    }

        self.display_name = display_name.strip()
        self.url = url
        if 'allow_download' in data:
            self.allow_download = data['allow_download']
        if source_text is not None:
            self.source_text = source_text
        if source_url is not None:
            self.source_url = source_url

        return {
            'result': 'success',
        }

    @property
    def i18n_service(self):
        """ Obtains translation service """
        i18n_service = self.runtime.service(self, "i18n")
        if i18n_service:
            return i18n_service
        else:
            return DummyTranslationService()
