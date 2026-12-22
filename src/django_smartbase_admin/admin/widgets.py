import json
from functools import partial
from html.parser import HTMLParser

import nh3
from ckeditor.widgets import CKEditorWidget
from ckeditor_uploader.widgets import CKEditorUploadingWidget
from django import forms
from django.conf import settings
from django.contrib.admin.widgets import (
    AdminURLFieldWidget,
)
from django.contrib.auth.forms import ReadOnlyPasswordHashWidget
from django.core.exceptions import (
    FieldDoesNotExist,
    ImproperlyConfigured,
    PermissionDenied,
    ValidationError,
)
from django.db.models import ForeignKey, OneToOneField, QuerySet
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.formats import get_format
from django.utils.safestring import mark_safe
from django.utils.timezone import get_current_timezone_name
from django.utils.translation import gettext_lazy as _, get_language
from django.views.generic.base import ContextMixin
from filer.fields.file import AdminFileWidget as FilerAdminFileWidget
from filer.fields.image import AdminImageWidget

from django_smartbase_admin.admin.site import sb_admin_site
from django_smartbase_admin.engine.admin_base_view import (
    SBADMIN_PARENT_INSTANCE_FIELD_NAME_VAR,
    SBADMIN_PARENT_INSTANCE_LABEL_VAR,
    SBADMIN_PARENT_INSTANCE_PK_VAR,
)
from django_smartbase_admin.engine.const import (
    ACTION_AUTOCOMPLETE_MODIFIER_SEPARATOR,
    Action,
)
from django_smartbase_admin.engine.filter_widgets import (
    AutocompleteFilterWidget,
    SBAdminTreeWidgetMixin,
)
from django_smartbase_admin.services.media_picker import (
    MEDIA_PICKER_TYPE_FILE,
    MEDIA_PICKER_TYPE_IMAGE,
    FilerMediaPickerService,
)
from django_smartbase_admin.services.request_cache import (
    RequestCacheKey,
    cache_on_request,
)
from django_smartbase_admin.services.thread_local import SBAdminThreadLocalService
from django_smartbase_admin.templatetags.sb_admin_tags import (
    SBAdminJSONEncoder,
)
from django_smartbase_admin.utils import (
    convert_django_to_flatpickr_format,
    is_modal,
)

try:
    # Django >= 5.0
    from django.contrib.admin.exceptions import NotRegistered
except ImportError:
    from django.contrib.admin.sites import NotRegistered

try:
    from django.contrib.postgres.forms import RangeWidget
except ImportError:
    # psycopg not installed: SBAdminDateTimeRangeWidget is defined but never registered
    RangeWidget = forms.MultiWidget


def get_datetime_placeholder(lang=None):
    lang = lang or get_language()
    sb_admin_settings = getattr(settings, "SB_ADMIN_SETTINGS", {})
    placeholder_setting = sb_admin_settings.get("DATETIME_PLACEHOLDER", {})
    return placeholder_setting.get(
        lang,
        placeholder_setting.get("default", {"date": "mm.dd.yyyy", "time": "hh:mm"}),
    )


class SBAdminBaseWidget(ContextMixin):
    sb_admin_widget = True

    def __init__(self, form_field=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.form_field = form_field

    def init_widget_static(self, owner, field_name, request):
        """Called when an admin builds the form class, there is no form yet."""

    def init_widget_dynamic(self, form, form_field, field_name, view, request):
        self.form_field = form_field

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["form_field"] = self.form_field
        opts = None

        if self.form_field:
            view = getattr(self.form_field, "view", None)
            if view:
                if hasattr(view, "opts"):
                    opts = view.opts
                elif hasattr(view, "view") and hasattr(view.view, "opts"):
                    opts = view.view.opts

        if opts:
            modal_prefix = ""
            try:
                modal_prefix = (
                    "modal_"
                    if is_modal(SBAdminThreadLocalService.get_request())
                    else ""
                )
            except Exception:
                pass
            widget_id = f"{modal_prefix}{opts.app_label}_{opts.model_name}_{context['widget']['attrs']['id']}"
            context["widget"]["attrs"]["id"] = widget_id
            # needed for BoundField.id_for_label to work correctly
            self.attrs["id"] = widget_id
        return context


class SBAdminInputAffixMixin:
    def __init__(
        self,
        *args,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
        prefix_button_attrs=None,
        suffix_button_attrs=None,
        media_js=(),
        **kwargs,
    ):
        self.validate_affix_config(
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
        )
        self.prefix = prefix
        self.suffix = suffix
        self.prefix_icon = prefix_icon
        self.suffix_icon = suffix_icon
        self.prefix_button_attrs = self.get_affix_button_attrs(
            (prefix_button_attrs or {}) if prefix_icon else None
        )
        self.suffix_button_attrs = self.get_affix_button_attrs(
            (suffix_button_attrs or {}) if suffix_icon else None
        )
        self.media_js = media_js
        super().__init__(*args, **kwargs)

    def validate_affix_config(
        self,
        *,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
    ):
        if prefix and prefix_icon:
            raise ImproperlyConfigured("Use either prefix or prefix_icon, not both.")
        if suffix and suffix_icon:
            raise ImproperlyConfigured("Use either suffix or suffix_icon, not both.")

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["prefix"] = self.prefix
        context["widget"]["suffix"] = self.suffix
        context["widget"]["prefix_icon"] = self.prefix_icon
        context["widget"]["suffix_icon"] = self.suffix_icon
        context["widget"]["prefix_button_attrs"] = (
            self.get_positioned_affix_button_attrs(
                self.prefix_button_attrs, "input-affix__prefix"
            )
        )
        context["widget"]["suffix_button_attrs"] = (
            self.get_positioned_affix_button_attrs(
                self.suffix_button_attrs, "input-affix__suffix"
            )
        )
        return context

    def get_affix_button_attrs(self, attrs):
        if attrs is None:
            return None
        attrs = dict(attrs)
        attrs.setdefault("type", "button")
        attrs["class"] = " ".join(
            filter(
                None,
                (
                    "input-affix__addon input-affix__button text-dark-900",
                    attrs.get("class", ""),
                ),
            )
        )
        return attrs

    def get_positioned_affix_button_attrs(self, attrs, position_class):
        if attrs is None:
            return None
        attrs = dict(attrs)
        attrs["class"] = " ".join(
            filter(None, (attrs.get("class", ""), position_class))
        )
        return attrs

    def get_attrs_with_affix_classes(
        self,
        attrs,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
    ):
        attrs = dict(attrs or {})
        classes = attrs.get("class", "")
        if prefix or prefix_icon:
            classes = f"{classes} rounded-l-none".strip()
        if suffix or suffix_icon:
            classes = f"{classes} rounded-r-none".strip()
        attrs["class"] = classes
        return attrs

    @property
    def media(self):
        media = super().media
        if self.media_js:
            media += forms.Media(js=self.media_js)
        return media


class SBAdminTextInputWidget(
    SBAdminInputAffixMixin, SBAdminBaseWidget, forms.TextInput
):
    template_name = "sb_admin/widgets/text.html"

    def __init__(
        self,
        form_field=None,
        attrs=None,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
        prefix_button_attrs=None,
        suffix_button_attrs=None,
        media_js=(),
    ):
        attrs = self.get_attrs_with_affix_classes(
            {"class": "input", **(attrs or {})},
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
        )
        super().__init__(
            form_field,
            attrs=attrs,
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
            prefix_button_attrs=prefix_button_attrs,
            suffix_button_attrs=suffix_button_attrs,
            media_js=media_js,
        )


class SBAdminCopyableTextInputWidget(SBAdminTextInputWidget):
    def __init__(
        self,
        form_field=None,
        attrs=None,
        prefix=None,
        suffix=None,
        *,
        copy_label="Copy",
        copied_label="Copied",
        copy_notification_label=None,
        copy_icon="Minus-the-top",
    ):
        copy_notification_label = copy_notification_label or copied_label
        super().__init__(
            form_field=form_field,
            attrs=attrs,
            prefix=prefix,
            suffix=suffix,
            suffix_icon=copy_icon,
            suffix_button_attrs={
                "title": copy_label,
                "aria-label": copy_label,
                "data-sbadmin-copy-button": True,
                "data-sbadmin-copy-label": copy_label,
                "data-sbadmin-copied-label": copied_label,
                "data-sbadmin-copy-notification-label": copy_notification_label,
            },
        )


class SBAdminTextTagsWidget(SBAdminBaseWidget, forms.TextInput):
    template_name = "sb_admin/widgets/text_tags.html"
    input_type = "text"

    def __init__(self, form_field=None, attrs=None, *, delimiter: str = ","):
        super().__init__(
            form_field,
            attrs={
                "class": "input js-sbadmin-text-tags",
                "data-choices-delimiter": delimiter,
                "autocomplete": "off",
                "dir": "ltr",
                **(attrs or {}),
            },
        )


class SBAdminPasswordInputWidget(SBAdminBaseWidget, forms.PasswordInput):
    template_name = "sb_admin/widgets/password.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "input", **(attrs or {})})


class SBAdminTextareaWidget(SBAdminBaseWidget, forms.Textarea):
    template_name = "sb_admin/widgets/textarea.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "input", **(attrs or {})})


def _parse_richtext_image_id(value):
    if not value or not value.isascii() or not value.isdigit() or value.startswith("0"):
        return None
    try:
        return int(value)
    except ValueError:
        return None


class _RichTextImageIdParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.image_ids = []

    def handle_starttag(self, tag, attrs):
        if tag.casefold() != "img":
            return
        image_id = _parse_richtext_image_id(dict(attrs).get("data-filer-image-id"))
        if image_id is not None:
            self.image_ids.append(image_id)


_RICH_TEXT_ALLOWED_ATTRIBUTES = {
    tag: set(attributes) for tag, attributes in nh3.ALLOWED_ATTRIBUTES.items()
}
_RICH_TEXT_ALLOWED_ATTRIBUTES["*"] = {"class", "style"}
_RICH_TEXT_ALLOWED_ATTRIBUTES.setdefault("img", set()).update(
    {"data-filer-image-id", "loading", "title"}
)
_RICH_TEXT_ALLOWED_ATTRIBUTES.setdefault("td", set()).add("colwidth")
_RICH_TEXT_ALLOWED_ATTRIBUTES.setdefault("th", set()).add("colwidth")
_RICH_TEXT_ALLOWED_ATTRIBUTES.setdefault("span", set()).update(
    {"data-type", "data-id", "data-label", "data-mention-suggestion-char"}
)


def _sanitize_rich_text(value):
    """Sanitize submitted HTML while preserving the attributes Tiptap emits.

    The nh3 defaults provide the security allowlist, but omit ``class``, ``style``, filer image
    IDs, image metadata, table ``colwidth`` and the data of mentions. Those attributes are added above,
    with CSS still restricted to the properties supported by this editor.
    ``link_rel`` is disabled because Tiptap does not emit ``rel`` without ``target``.
    """
    if value is None or value == "":
        return value
    return nh3.clean(
        str(value),
        tags=nh3.ALLOWED_TAGS,
        attributes=_RICH_TEXT_ALLOWED_ATTRIBUTES,
        filter_style_properties={"color", "text-align", "text-transform", "width"},
        link_rel=None,
    )


class SBAdminRichTextWidget(SBAdminTextareaWidget):
    template_name = "sb_admin/widgets/richtext.html"
    button_template = "sb_admin/widgets/includes/richtext/action_button.html"
    toolbar_actions = (
        {
            "name": "block",
            "template": "sb_admin/widgets/includes/richtext/block.html",
        },
        {"name": "bold", "label": _("Bold"), "icon": "Text-bold"},
        {"name": "italic", "label": _("Italic"), "icon": "Text-italic"},
        {
            "name": "underline",
            "label": _("Underline"),
            "icon": "Text-underline",
        },
        {
            "name": "color",
            "label": _("Text color"),
            "template": "sb_admin/widgets/includes/richtext/color.html",
        },
        {
            "name": "text-transform",
            "template": "sb_admin/widgets/includes/richtext/text_transform.html",
        },
        {
            "name": "align-left",
            "label": _("Align left"),
            "icon": "Align-text-left",
        },
        {
            "name": "align-center",
            "label": _("Align center"),
            "icon": "Align-text-center",
        },
        {
            "name": "align-right",
            "label": _("Align right"),
            "icon": "Align-text-right",
        },
        {
            "name": "align-justify",
            "label": _("Justify"),
            "icon": "Align-text-both",
        },
        {
            "name": "link",
            "label": _("Link"),
            "icon": "Link",
            "dialog_template": "sb_admin/widgets/includes/richtext/link_dialog.html",
        },
        {
            "name": "image",
            "label": _("Image"),
            "icon": "Add-picture",
            "template": "sb_admin/widgets/includes/richtext/image.html",
        },
        {
            "name": "table",
            "label": _("Insert table"),
            "icon": "Insert-table",
        },
        {
            "name": "bullet-list",
            "label": _("Bulleted list"),
            "icon": "List-two",
        },
        {
            "name": "ordered-list",
            "label": _("Numbered list"),
            "icon": "List-numbers",
        },
        {"name": "outdent", "label": _("Outdent"), "icon": "Indent-left"},
        {"name": "indent", "label": _("Indent"), "icon": "Indent-right"},
        {
            "name": "clear",
            "label": _("Clear formatting"),
            "icon": "Clear-format",
        },
        {"name": "source", "label": _("HTML source"), "icon": "Code"},
        {
            "name": "table-menu",
            "label": _("Table options"),
            "requires": "table",
            "template": "sb_admin/widgets/includes/richtext/table_menu.html",
        },
    )

    class Media:
        extend = False
        js = [
            "sb_admin/dist/media_picker.js",
            "sb_admin/dist/richtext.js",
        ]

    def __init__(
        self,
        form_field=None,
        attrs=None,
        *,
        is_public=True,
        disabled_actions=(),
        mention_url=None,
    ):
        self.form = None
        self.field_name = None
        self.view = None
        self.request = None
        self.is_public = is_public
        self.disabled_actions = tuple(disabled_actions)
        self.mention_url = mention_url
        attrs = attrs or {}
        super().__init__(
            form_field=form_field,
            attrs={
                "class": (
                    f"input sbadmin-richtext__source hidden "
                    f"{attrs.get('class') or ''}"
                ).strip(),
                "rows": 8,
                **{key: value for key, value in attrs.items() if key != "class"},
            },
        )

    def init_widget_dynamic(self, form, form_field, field_name, view, request):
        super().init_widget_dynamic(form, form_field, field_name, view, request)
        self.form = form
        self.field_name = field_name
        self.view = view
        self.request = request

    def get_request(self):
        return self.request or SBAdminThreadLocalService.get_request()

    def value_from_datadict(self, data, files, name):
        return _sanitize_rich_text(super().value_from_datadict(data, files, name))

    @staticmethod
    def image_ids(value):
        parser = _RichTextImageIdParser()
        parser.feed(str(value or ""))
        parser.close()
        return tuple(dict.fromkeys(parser.image_ids))

    def image_items(self, value):
        image_ids = self.image_ids(value)
        request = self.get_request()
        if not image_ids or request is None or not hasattr(request, "request_data"):
            return {}
        queryset = FilerMediaPickerService.accessible_item_queryset(
            request,
            MEDIA_PICKER_TYPE_IMAGE,
        ).filter(pk__in=image_ids)
        if self.is_public is not None:
            queryset = queryset.filter(is_public=self.is_public)
        return {
            str(image.pk): {
                "label": item["name"],
                "thumbnail_url": item["thumbnail_url"],
                "original_url": item["original_url"],
            }
            for image in queryset
            for item in (FilerMediaPickerService.item_data(image),)
        }

    def get_toolbar_actions(self):
        disabled_actions = set(self.disabled_actions)
        actions = []
        for definition in self.toolbar_actions:
            if definition["name"] in disabled_actions:
                continue
            if definition.get("requires") in disabled_actions:
                continue
            action = {"template": self.button_template, **definition}
            if action["name"] == "image":
                action["media_picker_url"] = (
                    f"{reverse('sb_admin:media_picker')}?picker_type=image"
                    f"&is_public={str(self.is_public).lower()}"
                )
            actions.append(action)
        return tuple(actions)

    def get_mention_url(self):
        """URL of the @mention suggestions, None turns mentions off.

        It answers ``?q=<text>`` with ``{"results": [{"id": ..., "label": ...}]}``. A
        picked person is stored as ``<span data-type="mention" data-id data-label>``.
        """
        return self.mention_url

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget = context["widget"]
        widget["items"] = self.image_items(value)
        widget["is_readonly"] = bool(
            widget["attrs"].get("readonly") or widget["attrs"].get("disabled")
        )
        # The textarea is hidden behind Tiptap, so native required validation cannot
        # focus it. Django remains responsible for required-field validation and the
        # surrounding form templates render the resulting bound-field errors.
        widget["attrs"].pop("required", None)
        widget["disabled_actions"] = self.disabled_actions
        widget["toolbar_actions"] = self.get_toolbar_actions()
        widget["mention_url"] = self.get_mention_url()
        return context


class SBAdminEmailInputWidget(
    SBAdminInputAffixMixin, SBAdminBaseWidget, forms.EmailInput
):
    template_name = "sb_admin/widgets/email.html"

    def __init__(
        self,
        form_field=None,
        attrs=None,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
        prefix_button_attrs=None,
        suffix_button_attrs=None,
        media_js=(),
    ):
        attrs = self.get_attrs_with_affix_classes(
            {"class": "input", **(attrs or {})},
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
        )
        super().__init__(
            form_field,
            attrs=attrs,
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
            prefix_button_attrs=prefix_button_attrs,
            suffix_button_attrs=suffix_button_attrs,
            media_js=media_js,
        )


class SBAdminURLFieldWidget(SBAdminBaseWidget, AdminURLFieldWidget):
    template_name = "sb_admin/widgets/url.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "input", **(attrs or {})})


class SBAdminNumberWidget(SBAdminInputAffixMixin, SBAdminBaseWidget, forms.NumberInput):
    class_name = "input"
    template_name = "sb_admin/widgets/number.html"

    def __init__(
        self,
        form_field=None,
        attrs=None,
        prefix=None,
        suffix=None,
        prefix_icon=None,
        suffix_icon=None,
        prefix_button_attrs=None,
        suffix_button_attrs=None,
        media_js=(),
    ):
        attrs = self.get_attrs_with_affix_classes(
            {"class": self.class_name, **(attrs or {})},
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
        )
        super().__init__(
            form_field,
            attrs=attrs,
            prefix=prefix,
            suffix=suffix,
            prefix_icon=prefix_icon,
            suffix_icon=suffix_icon,
            prefix_button_attrs=prefix_button_attrs,
            suffix_button_attrs=suffix_button_attrs,
            media_js=media_js,
        )


class SBAdminCheckboxWidget(SBAdminBaseWidget, forms.CheckboxInput):
    template_name = "sb_admin/widgets/checkbox.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "checkbox", **(attrs or {})})


class SBAdminToggleWidget(SBAdminBaseWidget, forms.CheckboxInput):
    template_name = "sb_admin/widgets/toggle.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "toggle", **(attrs or {})})


class SBAdminCKEditorWidget(SBAdminBaseWidget, CKEditorWidget):
    dynamic_region_trigger_event = "SBAdminCKEditorChange"

    def __init__(
        self,
        config_name="default",
        extra_plugins=None,
        external_plugin_resources=None,
        form_field=None,
        attrs=None,
    ):
        super().__init__(
            form_field,
            template_name="sb_admin/widgets/ckeditor.html",
            attrs=attrs,
            config_name=config_name,
            extra_plugins=extra_plugins,
            external_plugin_resources=external_plugin_resources,
        )


class SBAdminCKEditorUploadingWidget(CKEditorUploadingWidget, SBAdminCKEditorWidget):
    pass


class SBAdminSelectWidget(SBAdminBaseWidget, forms.Select):
    template_name = "sb_admin/widgets/select.html"
    option_template_name = "sb_admin/widgets/select_option.html"

    def __init__(
        self,
        form_field=None,
        attrs=None,
        choices=(),
        disable_empty_option=True,
    ):
        self.disable_empty_option = disable_empty_option
        super().__init__(
            form_field, attrs={"class": "input", **(attrs or {})}, choices=choices
        )

    def create_option(
        self, name, value, label, selected, index, subindex=None, attrs=None
    ):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs
        )
        if (
            self.disable_empty_option
            and (value is None or str(value) == "")
            and self.form_field is not None
            and getattr(self.form_field, "required", False)
        ):
            option_attrs = dict(option.get("attrs") or {})
            option_attrs["disabled"] = True
            option["attrs"] = option_attrs
        return option


class SBAdminRadioWidget(SBAdminBaseWidget, forms.RadioSelect):
    template_name = "sb_admin/widgets/radio.html"
    option_template_name = "sb_admin/widgets/radio_option.html"

    def __init__(self, form_field=None, attrs=None, choices=()):
        super().__init__(
            form_field, attrs={"class": "radio", **(attrs or {})}, choices=choices
        )


class SBAdminRadioDropdownWidget(SBAdminBaseWidget, forms.RadioSelect):
    template_name = "sb_admin/widgets/radio_dropdown.html"
    option_template_name = "sb_admin/widgets/radio_option.html"

    def __init__(self, form_field=None, attrs=None, choices=()):
        super().__init__(
            form_field,
            attrs={"class": "radio radio-list", **(attrs or {})},
            choices=choices,
        )


class SBAdminMultipleChoiceWidget(SBAdminBaseWidget, forms.CheckboxSelectMultiple):
    template_name = "sb_admin/widgets/checkbox_dropdown.html"
    option_template_name = "sb_admin/widgets/checkbox_option.html"

    def __init__(self, form_field=None, attrs=None, choices=()):
        super().__init__(
            form_field,
            choices=choices,
            attrs={"class": "checkbox", **(attrs or {})},
        )


class SBAdminMultipleChoiceInlineWidget(SBAdminMultipleChoiceWidget):
    template_name = "sb_admin/widgets/checkbox_group.html"
    option_template_name = "sb_admin/widgets/checkbox.html"


class SBAdminChoiceSearchableWidget(SBAdminBaseWidget, forms.Select):
    """Single-choice dropdown with client-side search (Choices.js).

    Shares the autocomplete UI shell with ``SBAdminAutocompleteWidget`` but the
    options are rendered inline as ``<option>`` tags — no API fetch, no
    pagination. The native ``<select>`` submits as a single value, so a plain
    ``ChoiceField`` is enough on the backend.

    ``full_width`` is a class attribute so subclasses can flip the default
    without re-declaring ``__init__`` — useful when wiring this widget as the
    project-wide default via ``get_form_field_widget_class``.
    """

    template_name = "sb_admin/widgets/choice_search.html"
    full_width = False

    def __init__(self, form_field=None, attrs=None, choices=(), full_width=None):
        if full_width is not None:
            self.full_width = full_width
        super().__init__(
            form_field, attrs={"class": "input", **(attrs or {})}, choices=choices
        )

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["full_width"] = self.full_width
        return context


class SBAdminMultipleChoiceSearchableWidget(SBAdminBaseWidget, forms.SelectMultiple):
    """Multi-choice dropdown with client-side search (Choices.js).

    Same UI shell as ``SBAdminChoiceSearchableWidget`` but renders a
    ``<select multiple>`` and pairs with ``MultipleChoiceField``.
    """

    template_name = "sb_admin/widgets/choice_search.html"
    full_width = False

    def __init__(self, form_field=None, attrs=None, choices=(), full_width=None):
        if full_width is not None:
            self.full_width = full_width
        super().__init__(
            form_field, attrs={"class": "input", **(attrs or {})}, choices=choices
        )

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["full_width"] = self.full_width
        return context


class SBAdminNullBooleanSelectWidget(SBAdminBaseWidget, forms.NullBooleanSelect):
    template_name = "sb_admin/widgets/select.html"
    option_template_name = "sb_admin/widgets/select_option.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(form_field, attrs={"class": "input", **(attrs or {})})


class SBAdminDateWidget(SBAdminBaseWidget, forms.DateInput):
    template_name = "sb_admin/widgets/date.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(
            form_field,
            format="%Y-%m-%d",
            attrs={
                "class": "input js-datepicker",
                "data-sbadmin-datepicker": self.get_data(),
                "placeholder": get_datetime_placeholder()["date"],
                **(attrs or {}),
            },
        )

    def get_data(self):
        return json.dumps(
            {
                "flatpickrOptions": {
                    "dateFormat": "Y-m-d",
                    "altInput": True,
                    "altFormat": convert_django_to_flatpickr_format(
                        get_format("SHORT_DATE_FORMAT")
                    ),
                    "displayTimezoneLabel": get_current_timezone_name(),
                },
            },
            cls=SBAdminJSONEncoder,
        )


class SBAdminTimeWidget(SBAdminBaseWidget, forms.TimeInput):
    template_name = "sb_admin/widgets/time.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(
            form_field,
            attrs={
                "class": "input js-timepicker",
                "data-sbadmin-datepicker": self.get_data(),
                "placeholder": get_datetime_placeholder()["time"],
                "autocomplete": "do-not-autofill",
                **(attrs or {}),
            },
        )

    def get_data(self):
        return json.dumps(
            {
                "flatpickrOptions": {
                    "displayTimezoneLabel": get_current_timezone_name(),
                },
            },
            cls=SBAdminJSONEncoder,
        )


class SBAdminDateTimeWidget(SBAdminBaseWidget, forms.DateTimeInput):
    template_name = "sb_admin/widgets/datetime.html"

    def __init__(self, form_field=None, attrs=None, format=None):
        super().__init__(
            form_field,
            format="%Y-%m-%d %H:%M",
            attrs={
                "class": "input js-datetimepicker",
                "data-sbadmin-datepicker": self.get_data(),
                "placeholder": get_datetime_placeholder()["date"],
                **(attrs or {}),
            },
        )

    def get_data(self):
        return json.dumps(
            {
                "flatpickrOptions": {
                    "dateFormat": "Y-m-d H:i",
                    "altInput": True,
                    "altFormat": convert_django_to_flatpickr_format(
                        get_format("SHORT_DATETIME_FORMAT")
                    ),
                    "displayTimezoneLabel": get_current_timezone_name(),
                },
            },
            cls=SBAdminJSONEncoder,
        )


class SBAdminSplitDateTimeWidget(SBAdminBaseWidget, forms.SplitDateTimeWidget):
    template_name = "sb_admin/widgets/splitdatetime.html"

    def __init__(self, form_field=None, attrs=None):
        self.form_field = form_field
        widgets = [SBAdminDateWidget, SBAdminTimeWidget]
        # init of forms.MultiWidget with form_field attribute during widget instancing
        if isinstance(widgets, dict):
            self.widgets_names = [("_%s" % name) if name else "" for name in widgets]
            widgets = widgets.values()
        else:
            self.widgets_names = ["_%s" % i for i in range(len(widgets))]
        self.widgets = [w(form_field) if isinstance(w, type) else w for w in widgets]
        forms.Widget.__init__(self, attrs)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["form_field"] = self.form_field
        return context


class SBAdminArrayWidget(SBAdminTextInputWidget):
    template_name = "sb_admin/widgets/array.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget = context.get("widget", None)
        array_widgets = []
        template_widget = {"attrs": {"class": "input"}}
        if widget:
            value = widget.get("value")
            if value:
                value_array = value.split(self.form_field.delimiter)
                array_widgets = [
                    {"value": value, **template_widget} for value in value_array
                ]
        context["array_widgets"] = array_widgets
        context["template_widget"] = template_widget
        return context


class SBAdminAttributesWidget(SBAdminTextInputWidget):
    template_name = "sb_admin/widgets/attributes.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget = context.get("widget", None)
        dict_widgets = []
        template_widget = {"attrs": {"class": "input"}}
        if widget and value:
            if isinstance(value, str):
                value = json.loads(value)
            dict_widgets = [
                {
                    "key": {"value": key, **template_widget},
                    "value": {"value": value, **template_widget},
                }
                for key, value in value.items()
            ]
        context["dict_widgets"] = dict_widgets
        context["template_widget"] = template_widget
        return context


class SBAdminJsonEditorWidget(SBAdminBaseWidget, forms.TextInput):
    """JSON Schema editor backed by @json-editor/json-editor.

    Subclasses ``TextInput`` (not ``HiddenInput``) so SBAdmin's fieldset
    template doesn't hide the surrounding wrapper; the underlying input is
    hidden via the ``sbadmin-json-editor-input`` CSS class instead.
    """

    template_name = "sb_admin/widgets/json_editor.html"
    INPUT_HIDE_CLASS = "sbadmin-json-editor-input"
    jsoneditor_cdn_url = "https://cdn.jsdelivr.net/npm/@json-editor/json-editor@2.16.0/dist/jsoneditor.min.js"
    default_editor_options = {
        "theme": "sbadmin",
        "iconlib": "sbadmin",
        "disable_edit_json": True,
        "disable_properties": True,
        "disable_array_delete_all_rows": True,
        "disable_array_delete_last_row": True,
        "disable_array_reorder": False,
        "no_additional_properties": True,
        "prompt_before_delete": False,
    }

    def __init__(
        self,
        form_field=None,
        *,
        schema,
        attrs=None,
        editor_options=None,
        jsoneditor_cdn_url=None,
        add_to_top=False,
    ):
        self.schema = schema
        self.editor_options = {
            **self.default_editor_options,
            **(editor_options or {}),
        }
        self.add_to_top = add_to_top
        if jsoneditor_cdn_url is not None:
            self.jsoneditor_cdn_url = jsoneditor_cdn_url
        super().__init__(form_field, attrs=attrs)

    def format_value(self, value):
        return json.dumps(self._normalize_value(value), cls=SBAdminJSONEncoder)

    def get_context(self, name, value, attrs):
        normalized_value = self._normalize_value(value)
        attrs = dict(attrs or {})
        existing_class = attrs.get("class", "")
        if self.INPUT_HIDE_CLASS not in existing_class.split():
            attrs["class"] = (existing_class + " " + self.INPUT_HIDE_CLASS).strip()
        context = super().get_context(name, value, attrs)
        widget = context["widget"]
        widget_id = widget["attrs"].get("id") or f"id_{name}"
        # `form_name_root` namespaces generated input `name` attrs so two
        # editors on the same page can't collide on overlapping schema fields.
        editor_options = {
            **self.editor_options,
            "form_name_root": widget_id,
        }
        widget.update(
            {
                "json_editor_cdn_url": self.jsoneditor_cdn_url,
                "json_editor_editor_id": f"{widget_id}_editor",
                "json_editor_schema": self.schema,
                "json_editor_schema_id": f"{widget_id}_schema",
                "json_editor_value": normalized_value,
                "json_editor_value_id": f"{widget_id}_value",
                "json_editor_options": editor_options,
                "json_editor_options_id": f"{widget_id}_options",
                "json_editor_add_to_top": bool(self.add_to_top),
            }
        )
        return context

    def _empty_value(self):
        # Match the root schema type so non-array editors don't seed `[]`
        # into the hidden input (which then fails schema validation on a
        # plain submit without edits).
        schema_type = (self.schema or {}).get("type")
        if schema_type == "array":
            return []
        if schema_type == "object":
            return {}
        return None

    def _normalize_value(self, value):
        if value in (None, ""):
            return self._empty_value()
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return self._empty_value()
        return value

    def run_schema_validation(self, value):
        """Validate ``value`` against the widget's schema; raise ValidationError on failure."""
        if value in (None, "") or not self.schema:
            return
        import jsonschema

        validator = jsonschema.Draft7Validator(
            self._get_validation_schema(),
            format_checker=jsonschema.Draft7Validator.FORMAT_CHECKER,
        )
        errors = sorted(
            validator.iter_errors(value), key=lambda e: list(e.absolute_path)
        )
        if not errors:
            return
        details = [
            f"{'.'.join(str(p) for p in err.absolute_path) or '(root)'}: {err.message}"
            for err in errors
        ]
        raise ValidationError(details)

    def _get_validation_schema(self):
        """Schema copy with ``additionalProperties: false`` injected (mirrors json-editor's ``no_additional_properties``)."""
        cached = getattr(self, "_validation_schema_cache", None)
        if cached is not None:
            return cached
        hardened = self._harden_schema_no_additional_properties(self.schema)
        self._validation_schema_cache = hardened
        return hardened

    @staticmethod
    def _harden_schema_no_additional_properties(schema):
        if not isinstance(schema, dict):
            return schema
        recurse = SBAdminJsonEditorWidget._harden_schema_no_additional_properties
        out = {}
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                out[key] = {k: recurse(v) for k, v in value.items()}
            elif key == "items" and isinstance(value, dict):
                out[key] = recurse(value)
            else:
                out[key] = value
        if (
            out.get("type") == "object" or "properties" in out
        ) and "additionalProperties" not in out:
            out["additionalProperties"] = False
        return out


class SBAdminJsonEditorField(forms.JSONField):
    def __init__(
        self,
        *,
        schema,
        add_to_top=False,
        editor_options=None,
        widget=None,
        **kwargs,
    ):
        if widget is None:
            widget = SBAdminJsonEditorWidget(
                schema=schema,
                add_to_top=add_to_top,
                editor_options=editor_options,
            )
        kwargs["widget"] = widget
        super().__init__(**kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            if hasattr(self.widget, "_empty_value"):
                return self.widget._empty_value()
            return None
        return super().to_python(value)

    def validate(self, value):
        super().validate(value)
        if hasattr(self.widget, "run_schema_validation"):
            self.widget.run_schema_validation(value)


class SBAdminAutocompleteWidget(
    SBAdminBaseWidget, AutocompleteFilterWidget, forms.Widget
):
    template_name = "sb_admin/widgets/autocomplete.html"
    dynamic_region_trigger_event = "SBAutocompleteChange"
    view = None
    form = None
    field_name = None
    # The admin whose formfield_for_* created the widget, None for a declared field.
    owner = None
    created_object = None
    created_from_value = None
    allow_add = None
    create_value_field = None
    default_create_data = None
    forward_to_create = None
    reload_on_save = None
    full_width = False

    def __init__(self, form_field=None, *args, **kwargs):
        attrs = kwargs.pop("attrs", None)
        self.reload_on_save = kwargs.pop("reload_on_save", False)
        self.allow_add = kwargs.pop("allow_add", None)
        self.create_value_field = kwargs.pop("create_value_field", None)
        self.forward_to_create = kwargs.pop("forward_to_create", [])
        self.full_width = kwargs.pop("full_width", self.full_width)
        super().__init__(form_field, *args, **kwargs)
        self.attrs = {} if attrs is None else attrs.copy()
        if self.multiselect and self.allow_add:
            raise ImproperlyConfigured(
                "Multiselect with creation is currently not supported."
            )

    def get_id(self):
        base_id = super().get_id()
        owner = self.owner or self.form
        if owner:
            base_id += f"_{owner.__class__.__name__}"
            action_id = getattr(owner, "sbadmin_action_id", None)
            if action_id:
                separator = ACTION_AUTOCOMPLETE_MODIFIER_SEPARATOR
                base_id = f"{action_id}{separator}{base_id}"
        return base_id

    def get_autocomplete_url(self):
        request = SBAdminThreadLocalService.get_request()
        object_id = getattr(getattr(request, "request_data", None), "object_id", None)
        return self.view.get_action_url(
            Action.AUTOCOMPLETE.value,
            modifier=self.get_id(),
            object_id=object_id,
        )

    def init_widget_static(self, owner, field_name, request):
        self.owner = owner
        self.view = owner
        self.field_name = field_name
        # A field can be missing in the form autocomplete is resolved with, the add
        # form differs from the change form. The form instance replaces the entry.
        request.request_data.autocomplete_map.setdefault(self.get_id(), self)

    def init_widget_dynamic(
        self, form, form_field, field_name, view, request, default_create_data=None
    ):
        super().init_widget_dynamic(form, form_field, field_name, view, request)
        if self.form is form:
            return
        self.field_name = field_name
        self.view = view
        self.form = form
        self.default_create_data = default_create_data or {}
        self.created_object = None
        self.created_from_value = None
        if isinstance(form, forms.BaseForm):
            # Cleaning is the only step where a value may be checked or created:
            # Django also reads the widget value to render and to detect changes.
            field_clean = type(form_field).clean.__get__(form_field)
            form_field.clean = partial(self.clean_form_field, field_clean)
        request_data = getattr(request, "request_data", None)
        self.init_autocomplete_widget_static(
            self.field_name,
            self.model,
            getattr(request_data, "configuration", None),
        )
        if request_data is not None:
            request_data.register_autocomplete_view(self)

    def get_field_name(self):
        return self.field_name

    def get_selected_option_cache_key(self, request):
        formset = getattr(self.form, "_sbadmin_formset", None)
        formset_prefix = getattr(formset, "prefix", "") or ""
        return RequestCacheKey.autocomplete_selected_options(
            self.get_id(),
            formset_prefix,
            # Defensive: value_field changes how submitted values map back to rows.
            self.get_value_field(),
        )

    def get_selected_option_items_from_cache(self, request, parsed_value):
        formset = getattr(self.form, "_sbadmin_formset", None)
        if formset is None:
            return None

        def load_items_by_value():
            values = []
            value_set = set()
            for form in formset.forms:
                field = form.fields.get(self.field_name)
                if field is None or not isinstance(
                    field.widget, SBAdminAutocompleteWidget
                ):
                    continue
                raw_value = form[self.field_name].value()
                for value in field.widget.parse_value_list_from_input(
                    request, raw_value
                ):
                    value_key = str(value)
                    if value_key in value_set:
                        continue
                    value_set.add(value_key)
                    values.append(value)

            items_by_value = {}
            if values:
                for item in self.get_queryset(request).filter(
                    **{f"{self.get_value_field()}__in": values}
                ):
                    items_by_value[str(self.get_value(request, item))] = item
            return items_by_value

        items_by_value = cache_on_request(
            self.get_selected_option_cache_key(request),
            load_items_by_value,
            request=request,
        )
        parsed_values = (
            parsed_value if isinstance(parsed_value, list) else [parsed_value]
        )
        return [
            items_by_value[str(value)]
            for value in parsed_values
            if str(value) in items_by_value
        ]

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        self.input_id = (
            context["widget"]["attrs"]["id"] or f"id_{context['widget']['name']}"
        )

        context["widget"]["type"] = "hidden"
        context["widget"]["attrs"]["id"] = self.input_id
        context["widget"]["attrs"]["class"] = "js-autocomplete-detail"
        context["widget"]["attrs"]["data-empty-label"] = (
            getattr(self.form_field, "empty_label", "---------") or "---------"
        )
        query_suffix = "__in"
        threadsafe_request = SBAdminThreadLocalService.get_request()
        if not self.is_multiselect():
            query_suffix = ""
            self.multiselect = False
        parsed_value = None
        selected_options = []
        has_bound_value = bool(value)
        if value and self.created_object is not None:
            parsed_value = self.get_value(threadsafe_request, self.created_object)
            selected_options.append(
                {
                    "value": parsed_value,
                    "label": self.get_label(threadsafe_request, self.created_object),
                }
            )
        elif value:
            parsed_value = self.parse_value_from_input(threadsafe_request, value)
            is_create = self.is_create_submitted(threadsafe_request, name)
            if is_create:
                errors = getattr(self.form, "errors", {})
                if errors.get(self.field_name):
                    parsed_value = None
            if parsed_value:
                if self.is_multiselect() and not isinstance(parsed_value, list):
                    parsed_value = [parsed_value]
                elif not self.is_multiselect() and isinstance(parsed_value, list):
                    parsed_value = next(iter(parsed_value), None)

                try:
                    items = self.get_selected_option_items_from_cache(
                        threadsafe_request, parsed_value
                    )
                    if items is None:
                        items = self.get_queryset(threadsafe_request).filter(
                            **{f"{self.get_value_field()}{query_suffix}": parsed_value}
                        )
                    for item in items:
                        selected_options.append(
                            {
                                "value": self.get_value(threadsafe_request, item),
                                "label": self.get_label(threadsafe_request, item),
                            }
                        )
                except ValueError:
                    if is_create and getattr(self.form, "is_bound", False):
                        self.form.add_error(
                            self.field_name,
                            _(
                                "The new value was created but became unselected due to another validation error. Please select it again."
                            ),
                        )

        elif self._should_preselect_parent_instance(threadsafe_request):
            parsed_value = threadsafe_request.GET.get(SBADMIN_PARENT_INSTANCE_PK_VAR)
            selected_options = [
                {
                    "value": parsed_value,
                    "label": threadsafe_request.GET.get(
                        SBADMIN_PARENT_INSTANCE_LABEL_VAR, ""
                    ),
                }
            ]

        if has_bound_value or selected_options:
            context["widget"]["value"] = json.dumps(selected_options)
            context["widget"]["value_list"] = selected_options

        if (
            threadsafe_request.request_data.configuration.autocomplete_show_related_buttons(
                self.model,
                field_name=self.field_name,
                current_view=self.view,
                request=threadsafe_request,
            )
            and not self.is_multiselect()
        ):
            self.add_related_buttons_urls(parsed_value, threadsafe_request, context)
            context["reload_on_save"] = self.reload_on_save

        return context

    def _should_preselect_parent_instance(self, request):
        parent_field = request.GET.get(SBADMIN_PARENT_INSTANCE_FIELD_NAME_VAR)
        parent_pk = request.GET.get(SBADMIN_PARENT_INSTANCE_PK_VAR)
        return parent_field == self.input_id and bool(parent_pk)

    def add_related_buttons_urls(self, parsed_value, request, context):
        try:
            if hasattr(sb_admin_site, "get_model_admin"):
                # Django >= 5.0
                related_model_admin = sb_admin_site.get_model_admin(self.model)
            else:
                related_model_admin = sb_admin_site._registry.get(self.model)
                if not related_model_admin:
                    return
            if parsed_value and related_model_admin.has_view_or_change_permission(
                request
            ):
                value_field = self.get_value_field()
                pk_field = self.model._meta.pk.name
                if value_field == pk_field:
                    context["widget"]["attrs"]["related_edit_url"] = (
                        related_model_admin.get_detail_url(parsed_value)
                    )
                else:
                    try:
                        related_row = (
                            related_model_admin.get_queryset(request)
                            .filter(**{value_field: parsed_value})
                            .values("pk")
                            .first()
                        )
                    except (ValueError, TypeError):
                        related_row = None
                    if related_row is not None:
                        context["widget"]["attrs"]["related_edit_url"] = (
                            related_model_admin.get_detail_url(related_row["pk"])
                        )
            if related_model_admin.has_add_permission(request):
                context["widget"]["attrs"]["related_add_url"] = (
                    related_model_admin.get_new_url(request)
                )
        except NotRegistered:
            pass

    def is_multiselect(self):
        if self.multiselect is not None:
            return self.multiselect
        model_field = getattr(self.field, "model_field", None)
        return not (model_field and (model_field.one_to_one or model_field.many_to_one))

    def get_submitted_data(self, request):
        if getattr(self.form, "is_bound", False):
            return self.form.data
        return getattr(request.request_data, "request_post", {})

    def is_create_submitted(self, request, name):
        is_create = self.parse_is_create_from_input(
            request, self.get_submitted_data(request).get(name)
        )
        return True in is_create if isinstance(is_create, list) else bool(is_create)

    def get_forward_data(self, request, name):
        """Resolve ``self.forward`` field names against the submitted form
        prefix and return ``{forward_field: raw_post_value}``. FK values are
        validated against the source field's (restricted) queryset before
        being returned, so any downstream consumer — ``filter_search_lambda``,
        ``Model.objects.create`` via ``get_forward_data_to_create``,
        ``validate`` — only ever sees PKs the user is allowed to reference.
        """
        forward_data = {}
        if not getattr(self, "forward", None):
            return forward_data

        post_data = self.get_submitted_data(request)
        if not post_data:
            return forward_data

        for forward_field in self.forward:
            name_parts = name.split("-")
            if not (name_parts and name_parts[-1] == self.field_name):
                continue
            name_parts[-1] = forward_field
            forward_field_name = "-".join(name_parts)
            if forward_field_name not in post_data:
                continue

            raw_value = self.get_forwarded_raw_value(
                post_data, forward_field, forward_field_name
            )
            self._validate_forwarded_value(request, forward_field, raw_value)
            forward_data[forward_field] = raw_value

        return forward_data

    def get_forwarded_raw_value(self, post_data, field_name, html_name):
        """The value autocomplete.js forwards while the user searches."""
        source_field = getattr(self.form, "fields", {}).get(field_name)
        source_widget = getattr(source_field, "widget", None)
        if hasattr(post_data, "getlist"):
            values = post_data.getlist(html_name)
            if len(values) > 1:
                if isinstance(source_widget, forms.CheckboxSelectMultiple):
                    return values
                if isinstance(source_widget, forms.SelectMultiple):
                    return values[0]
        return post_data.get(html_name)

    def references_model(self, field_name):
        """Whether the forwarded field is a foreign key of the form model, or of
        the object that is going to be created with it."""
        models = [
            getattr(getattr(self.form, "_meta", None), "model", None)
            or getattr(self.form, "model", None)
        ]
        if field_name in (self.forward_to_create or []):
            models.append(self.model)
        for model in filter(None, models):
            try:
                model_field = model._meta.get_field(field_name)
            except FieldDoesNotExist:
                continue
            if isinstance(model_field, (ForeignKey, OneToOneField)):
                return True
        return False

    def _validate_forwarded_value(self, request, field_name, raw_value):
        source_field = getattr(self.form, "fields", {}).get(field_name)
        if not isinstance(
            source_field, forms.ModelChoiceField
        ) and not self.references_model(field_name):
            return

        values = self.parse_value_list_from_input(request, raw_value)
        if source_field is not None:
            initial = self.get_initial_values(request, source_field, field_name)
            values = [value for value in values if str(value) not in initial]
        if not values:
            return

        source_widget = getattr(source_field, "widget", None)
        get_qs = getattr(source_widget, "get_queryset", None)
        qs = (
            get_qs(request)
            if callable(get_qs)
            else getattr(source_field, "queryset", None)
        )
        # Fail closed: the source field references a model but we can't
        # locate a queryset to validate against, so we can't prove the PK
        # is reachable for the current user.
        key = getattr(source_field, "to_field_name", None) or "pk"
        if qs is None or self.find_unreachable_value(qs, key, values) is not None:
            raise self.get_invalid_choice_error(raw_value)

    def get_forward_data_to_create(self, request, forward_data):
        forward_data_to_create = {}
        for field_name in self.forward_to_create:
            value = forward_data.get(field_name)
            if value is None:
                continue
            # If forwarding a FK value from the parent form (e.g. for dependent dropdowns),
            # store it under `<field>_id` so `Model(**kwargs)` accepts the raw PK.
            store_key = field_name
            try:
                model_field = self.model._meta.get_field(field_name)
            except FieldDoesNotExist:
                model_field = None
            if isinstance(model_field, (ForeignKey, OneToOneField)):
                store_key = model_field.attname

            parsed_value = self.parse_value_from_input(request, value)
            if not self.is_multiselect() and isinstance(parsed_value, list):
                parsed_value = next(iter(parsed_value), None)
            forward_data_to_create[store_key] = parsed_value

        return forward_data_to_create

    def value_from_datadict(self, data, files, name):
        input_value = super().value_from_datadict(data, files, name)
        parsed_value = self.parse_value_from_input(
            SBAdminThreadLocalService.get_request(), input_value
        )
        if self.is_multiselect():
            return parsed_value
        if isinstance(parsed_value, list):
            return next(iter(parsed_value), None)
        return None if parsed_value == "" else parsed_value

    def get_initial_values(self, request, form_field, field_name):
        initial = self.form.get_initial_for_field(form_field, field_name)
        if isinstance(initial, (QuerySet, tuple, set)):
            initial = list(initial)
        return {
            str(form_field.prepare_value(value))
            for value in self.parse_value_list_from_input(request, initial)
        }

    @staticmethod
    def find_unreachable_value(queryset, key, values):
        """First of ``values`` the queryset does not contain, None if it has all."""
        try:
            found = set(
                queryset.filter(**{f"{key}__in": values}).values_list(key, flat=True)
            )
        except (TypeError, ValueError, ValidationError):
            return values[0]
        if len(found) == len({str(value) for value in values}):
            return None
        found = {str(value) for value in found}
        return next((value for value in values if str(value) not in found), values[0])

    def get_invalid_choice_error(self, value):
        return ValidationError(
            self.form_field.error_messages.get(
                "invalid_choice",
                forms.ModelChoiceField.default_error_messages["invalid_choice"],
            ),
            code="invalid_choice",
            params={"value": value},
        )

    def keeps_field_queryset(self):
        """Whether the queryset of the form field has to offer the value as well.

        A field built by the admin carries ``limit_choices_to`` and the querysets
        set in ``formfield_for_*``. For a declared field only the widget decides.
        """
        return self.owner is not None

    def clean_form_field(self, field_clean, value):
        """Runs instead of ``clean`` of the form field.

        A newly selected value has to be one the widget offers to the user. A value
        that was there before passes, so older records stay editable.
        """
        form_field = self.form_field
        if (
            form_field.widget is not self
            or form_field.disabled
            or value in list(form_field.empty_values)
        ):
            return field_clean(value)

        request = SBAdminThreadLocalService.get_request()
        name = self.form.add_prefix(self.field_name)
        is_create = self.should_create_new_obj() and self.is_create_submitted(
            request, name
        )
        values = self.parse_value_list_from_input(request, value)
        initial = self.get_initial_values(request, form_field, self.field_name)
        if not is_create and {str(item) for item in values} == initial:
            self.allow_submitted_values(values)
            return field_clean(value)

        forward_data = self.get_forward_data(request, name)
        queryset = self.filter_search_queryset(
            request, self.get_queryset(request), forward_data=forward_data
        )
        if is_create:
            return self.clean_created_value(
                field_clean, value, queryset, request, forward_data
            )
        if not isinstance(form_field, forms.ModelChoiceField):
            return field_clean(value)

        new_values = [item for item in values if str(item) not in initial]
        if new_values:
            self.validate_new_values(request, new_values, queryset)
        if len(new_values) < len(values):
            self.allow_submitted_values(values)
        elif not self.keeps_field_queryset():
            form_field.queryset = queryset
        return field_clean(value)

    def allow_submitted_values(self, values):
        """Let the field accept values that are already checked by the widget."""
        form_field = self.form_field
        if self.keeps_field_queryset() or not isinstance(
            form_field, forms.ModelChoiceField
        ):
            return
        key = form_field.to_field_name or "pk"
        form_field.queryset = self.model._default_manager.filter(
            **{f"{key}__in": values}
        )

    def validate_new_values(self, request, values, queryset):
        unreachable = self.find_unreachable_value(
            queryset, self.form_field.to_field_name or "pk", values
        )
        if unreachable is not None:
            raise self.get_invalid_choice_error(unreachable)

    def should_create_new_obj(self):
        return self.allow_add and self.create_value_field

    def clean_created_value(self, field_clean, value, queryset, request, forward_data):
        key = getattr(self.form_field, "to_field_name", None) or "pk"
        if not self.keeps_field_queryset():
            self.form_field.queryset = queryset
        # A form can be cleaned more than once, the object is created only once.
        if self.created_object is not None and self.created_from_value == value:
            return field_clean(getattr(self.created_object, key))

        new_obj = self.create_new_obj(value, queryset, request, forward_data)
        try:
            created_object = queryset.filter(pk=new_obj.pk).first()
            if created_object is None:
                raise self.get_invalid_choice_error(value)
            cleaned_value = field_clean(getattr(new_obj, key))
        except ValidationError:
            new_obj.delete()
            raise self.get_invalid_choice_error(value)
        self.created_object = created_object
        self.created_from_value = value
        return cleaned_value

    def create_new_obj(self, value, queryset, request, forward_data):
        self._check_create_permission(request, queryset.model)
        return queryset.model.objects.create(
            **{
                self.create_value_field: value,
                **self.default_create_data,
                **self.get_forward_data_to_create(request, forward_data),
            }
        )

    def _check_create_permission(self, request, model):
        # Route through the registered SBAdmin admin so SBAdminRoleConfiguration
        # .has_permission applies; fall back to Django model permission for
        # models without an SBAdmin admin registered.
        admin = sb_admin_site._registry.get(model)
        if admin is not None:
            if admin.has_add_permission(request):
                return
        else:
            user = getattr(request, "user", None)
            perm = f"{model._meta.app_label}.add_{model._meta.model_name}"
            if user is not None and user.has_perm(perm):
                return
        raise PermissionDenied

    @classmethod
    def apply_to_model_field(cls, model_field):
        return None


class SBAdminAutocompleteMultiselectWidget(SBAdminAutocompleteWidget):
    multiselect = True


class SBAdminFileWidget(SBAdminBaseWidget, forms.ClearableFileInput):
    template_name = "sb_admin/widgets/clearable_file_input.html"
    clear_checkbox_label = _("Clear")
    initial_text = _("Currently")
    input_text = _("Change file")


class SBAdminImageWidget(SBAdminBaseWidget, AdminImageWidget):
    def __init__(self, form_field=None, *args, **kwargs):
        self.form_field = form_field
        super(AdminImageWidget, self).__init__(
            form_field.rel,
            form_field.view.admin_site,
        )


class SBAdminFilerPickerWidget(SBAdminBaseWidget, FilerAdminFileWidget):
    picker_type = MEDIA_PICKER_TYPE_FILE

    class Media:
        extend = False
        js = [
            *FilerAdminFileWidget.Media.js,
            "sb_admin/dist/media_picker.js",
        ]

    def __init__(self, form_field=None, *args, **kwargs):
        self.form_field = form_field
        self.form = None
        self.field_name = None
        self.view = None
        self.request = None
        super(FilerAdminFileWidget, self).__init__(
            form_field.rel,
            form_field.view.admin_site,
            *args,
            **kwargs,
        )

    def init_widget_dynamic(self, form, form_field, field_name, view, request):
        super().init_widget_dynamic(form, form_field, field_name, view, request)
        self.form = form
        self.field_name = field_name
        self.view = view
        self.request = request

    def get_request(self):
        return self.request or SBAdminThreadLocalService.get_request()

    def get_selected_object(self, value):
        request = self.get_request()
        if request is None or not hasattr(request, "request_data"):
            return self.obj_for_value(value)
        value = getattr(value, "pk", value)
        try:
            return (
                FilerMediaPickerService.accessible_item_queryset(
                    request,
                    self.picker_type,
                )
                .filter(pk=value)
                .first()
            )
        except (TypeError, ValueError, ValidationError):
            return None

    def value_from_datadict(self, data, files, name):
        value = super().value_from_datadict(data, files, name)
        initial = getattr(self.form, "initial", {}).get(self.field_name)
        request = self.get_request()
        if (
            request is not None
            and hasattr(request, "request_data")
            and self.form_field.has_changed(initial, value)
        ):
            self.form_field.queryset = self.form_field.queryset & (
                FilerMediaPickerService.accessible_item_queryset(
                    request,
                    self.picker_type,
                )
            )
        return value

    def render(self, name, value, attrs=None, renderer=None):
        attrs = self.build_attrs(self.attrs, attrs)
        css_id = attrs.get("id", f"id_{name}")
        if "class" not in attrs:
            attrs["class"] = "vForeignKeyRawIdAdminField"
        hidden_input = forms.TextInput(attrs=attrs).render(name, value)
        selected_item = None
        obj = self.get_selected_object(value)
        if obj is not None:
            selected_item = FilerMediaPickerService.item_data(obj)

        context = {
            "hidden_input": hidden_input,
            "id": css_id,
            "selected_item_id": f"{css_id}-selected-item",
            "endpoint": (
                f"{reverse('sb_admin:media_picker')}?picker_type={self.picker_type}"
            ),
            "upload_url": FilerMediaPickerService.upload_url(None),
            "object": obj,
            "selected_item": selected_item,
            "picker_type": self.picker_type,
            "is_readonly": bool(attrs.get("readonly") or attrs.get("disabled")),
        }
        return mark_safe(
            render_to_string("sb_admin/widgets/filer_picker.html", context)
        )


class SBAdminFilerImagePickerWidget(SBAdminFilerPickerWidget):
    picker_type = MEDIA_PICKER_TYPE_IMAGE


class SBAdminReadOnlyPasswordHashWidget(SBAdminBaseWidget, ReadOnlyPasswordHashWidget):
    template_name = "sb_admin/widgets/read_only_password_hash.html"
    mcp_value_available = False


class SBAdminHiddenWidget(SBAdminBaseWidget, forms.HiddenInput):
    template_name = "sb_admin/widgets/hidden.html"


class SBAdminCodeWidget(SBAdminBaseWidget, forms.Widget):
    template_name = "sb_admin/widgets/code.html"
    input_type = "text"

    def __init__(self, form_field=None, *args, **kwargs):
        super().__init__(form_field, *args, **kwargs)
        self.attrs = {
            "code-mirror-options": json.dumps(
                {
                    "mode": "django",
                    "theme": "dracula",
                    "lineWrapping": "true",
                }
            ),
            "code-mirror-width": "100%",
            "code-mirror-height": "300",
        } | self.attrs

    class Media:
        css = {
            "all": [
                "sb_admin/css/codemirror/codemirror.min.css",
                "sb_admin/css/codemirror/dracula.min.css",
            ],
        }
        js = [
            "sb_admin/js/codemirror/codemirror.min.js",
            "sb_admin/js/codemirror/overlay.min.js",
            "sb_admin/js/codemirror/django.min.js",
            "sb_admin/js/code.js",
        ]


class SBAdminHTMLWidget(SBAdminBaseWidget, forms.Widget):
    template_name = "sb_admin/widgets/html_read_only.html"


class SBAdminColorWidget(SBAdminTextInputWidget):
    template_name = "sb_admin/widgets/color_field.html"
    color_swatches = getattr(
        settings,
        "SB_ADMIN_COLOR_SWATCHES",
        [
            "#ffbe76",
            "#f9ca24",
            "#f0932b",
            "#ff7979",
            "#eb4d4b",
            "#badc58",
            "#6ab04c",
            "#c7ecee",
            "#7ed6df",
            "#22a6b3",
            "#e056fd",
            "#be2edd",
            "#686de0",
            "#4834d4",
            "#30336b",
            "#130f40",
            "#95afc0",
            "#535c68",
        ],
    )

    class Media:
        css = {
            "all": [
                "sb_admin/css/coloris/coloris.min.css",
            ],
        }
        js = [
            "sb_admin/js/coloris/coloris.min.js",
        ]


class SBAdminTreeWidget(SBAdminTreeWidgetMixin, SBAdminAutocompleteWidget):
    template_name = "sb_admin/widgets/tree_select.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["widget"]["raw_value"] = value
        context["widget"]["relationship_pick_mode"] = self.relationship_pick_mode
        context["widget"]["value_dict"] = {
            item["value"]: item["label"]
            for item in context["widget"].get("value_list", [])
        }
        context["widget"]["additional_columns"] = self.additional_columns
        context["widget"]["tree_strings"] = self.tree_strings
        context["fancytree_filter_settings"] = {}
        return context

    @classmethod
    def get_descendants_from_tree_data(cls, tree_data, parent_id):
        parent_item = cls.find_parent_in_tree_data(tree_data, parent_id)
        descendants = cls.get_descendats_from_item(parent_item)
        return descendants

    @classmethod
    def get_descendats_from_item(cls, item):
        descendants = []
        if not item:
            return descendants
        for child in item.get("children", []):
            descendants.append(child)
            descendants.extend(cls.get_descendats_from_item(child))
        return descendants

    @classmethod
    def find_parent_in_tree_data(cls, tree_data, parent_id):
        str_parent_id = str(parent_id)
        for item in tree_data:
            if item["key"] == str_parent_id:
                return item
            parent = cls.find_parent_in_tree_data(
                item.get("children", []), str_parent_id
            )
            if parent:
                return parent
        return None

    def keeps_field_queryset(self):
        return True

    def validate_new_values(self, request, values, queryset):
        if self.relationship_pick_mode == self.RELATIONSHIP_PICK_MODE_PARENT:
            self.validate_parent(request, values)
        super().validate_new_values(request, values, queryset)

    def validate_parent(self, request, values):
        object_id = getattr(getattr(self.form, "instance", None), "pk", None)
        if object_id is None:
            return
        selected = {str(value) for value in values}
        if str(object_id) in selected:
            raise ValidationError(_("Cannot set parent to itself"))
        tree_data = self.format_tree_data(
            request, self.get_queryset(request).order_by(*self.order_by)
        )
        descendants = self.get_descendants_from_tree_data(tree_data, object_id)
        if selected & {child.get("key") for child in descendants}:
            raise ValidationError(_("Cannot set parent to it's own child"))


class SBAdminDateTimeRangeWidget(SBAdminBaseWidget, RangeWidget):
    template_name = "sb_admin/widgets/multiwidget.html"

    def __init__(self, form_field=None, attrs=None):
        super().__init__(
            form_field,
            base_widget=SBAdminDateTimeWidget(),
        )


try:
    from cms.forms.widgets import PageSelectWidget

    class SBAdminPageSelectWidget(SBAdminBaseWidget, PageSelectWidget):
        template_name = "sb_admin/widgets/pageselectwidget.html"

        def __init__(self, form_field=None, attrs=None):
            self.form_field = form_field
            if attrs is not None:
                self.attrs = attrs.copy()
            else:
                self.attrs = {}
            self.choices = []
            super(PageSelectWidget, self).__init__(
                (SBAdminSelectWidget, SBAdminSelectWidget, SBAdminSelectWidget),
                attrs={"class": "input", **(self.attrs or {})},
            )

except ImportError:
    pass


_PERMISSION_WIDGET_EXPORTS = {
    "PermissionGroup",
    "PermissionOption",
    "SBAdminPermissionWidget",
}


def __getattr__(name):
    if name in _PERMISSION_WIDGET_EXPORTS:
        from django_smartbase_admin.admin import permission_widget

        return getattr(permission_widget, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
