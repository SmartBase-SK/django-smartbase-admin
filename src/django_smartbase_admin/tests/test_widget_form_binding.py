import json
from unittest.mock import patch

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db.models import Count, Q
from django.http import QueryDict
from django.test import RequestFactory, TestCase, override_settings
from filer.models import File, Folder

from django_smartbase_admin.admin.admin_base import (
    SBAdmin,
    SBAdminBaseForm,
    SBAdminBaseFormInit,
    SBAdminTableInline,
)
from django_smartbase_admin.admin.site import sb_admin_site
from django_smartbase_admin.admin.widgets import (
    SBAdminAutocompleteWidget,
    SBAdminHiddenWidget,
    SBAdminMultipleChoiceWidget,
    SBAdminTreeWidget,
)
from django_smartbase_admin.engine.request import SBAdminViewRequestData
from django_smartbase_admin.services.thread_local import SBAdminThreadLocalService
from tests.sbadmin_config import MCPToolTestConfig

User = get_user_model()


def selected(*objects):
    return json.dumps([{"value": obj.pk, "label": str(obj)} for obj in objects])


def created(name):
    return json.dumps([{"value": name, "label": name, "create": True}])


class FolderAdmin(SBAdmin):
    model = Folder
    fieldsets = ((None, {"fields": ("name", "parent")}),)


class AddFormWithoutParentAdmin(FolderAdmin):
    sbadmin_list_display = ("name",)

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["fields"] = ("name",)
        return super().get_form(request, obj, **kwargs)


class CreatingFolderAdmin(FolderAdmin):
    fieldsets = ((None, {"fields": ("name", "owner", "parent")}),)

    def get_autocomplete_widget(
        self, request, form_field, db_field, model, multiselect=False
    ):
        if db_field.name != "parent":
            return super().get_autocomplete_widget(
                request, form_field, db_field, model, multiselect
            )
        return SBAdminAutocompleteWidget(
            form_field,
            model=model,
            multiselect=False,
            allow_add=True,
            create_value_field="name",
            forward=["owner"],
            forward_to_create=["owner"],
        )


class CountingWidget(SBAdminAutocompleteWidget):
    def get_queryset(self, request=None):
        return super().get_queryset(request).annotate(child_count=Count("children"))


class ComputedLabelAdmin(FolderAdmin):
    def get_autocomplete_widget(
        self, request, form_field, db_field, model, multiselect=False
    ):
        return CountingWidget(
            form_field,
            model=model,
            multiselect=False,
            allow_add=True,
            create_value_field="name",
            label_lambda=lambda request, item: f"{item.name} ({item.child_count})",
        )


class CheckboxForwardForm(SBAdminBaseForm):
    names = forms.MultipleChoiceField(
        choices=[("visible", "visible"), ("hidden", "hidden")],
        widget=SBAdminMultipleChoiceWidget(),
    )

    class Meta:
        model = Folder
        fields = ("name", "parent")


class CheckboxForwardAdmin(FolderAdmin):
    form = CheckboxForwardForm
    fieldsets = ((None, {"fields": ("name", "names", "parent")}),)

    def get_autocomplete_widget(
        self, request, form_field, db_field, model, multiselect=False
    ):
        return SBAdminAutocompleteWidget(
            form_field,
            model=model,
            multiselect=False,
            forward=["names"],
            filter_search_lambda=lambda request, term, forward: Q(
                name__in=forward["names"]
            ),
        )


class GroupAdmin(SBAdmin):
    model = Group
    fieldsets = ((None, {"fields": ("name", "permissions")}),)


class TreeFolderAdmin(FolderAdmin):
    def get_autocomplete_widget(
        self, request, form_field, db_field, model, multiselect=False
    ):
        return SBAdminTreeWidget(
            form_field=form_field,
            model=model,
            multiselect=False,
            relationship_pick_mode="parent",
            order_by=("pk",),
        )


class DeclaredFieldForm(SBAdminBaseForm):
    extra_folder = forms.ModelChoiceField(
        Folder.objects.none(),
        required=False,
        widget=SBAdminAutocompleteWidget(model=Folder, multiselect=False),
    )

    class Meta:
        model = Folder
        fields = ("name", "parent")


class DeclaredFieldAdmin(FolderAdmin):
    form = DeclaredFieldForm
    fieldsets = ((None, {"fields": ("name", "parent", "extra_folder")}),)


class FileInline(SBAdminTableInline):
    model = File
    fk_name = "folder"
    fields = ("name", "owner")


class StandaloneForm(SBAdminBaseFormInit, forms.Form):
    folder = forms.ModelChoiceField(
        Folder.objects.none(),
        required=False,
        widget=SBAdminAutocompleteWidget(model=Folder, multiselect=False),
    )
    permissions = forms.ModelMultipleChoiceField(
        Permission.objects.none(),
        required=False,
        widget=SBAdminAutocompleteWidget(model=Permission, multiselect=True),
    )


class ForwardingForm(SBAdminBaseFormInit, forms.Form):
    owner = forms.ModelChoiceField(
        User.objects.all(),
        required=False,
        widget=SBAdminAutocompleteWidget(model=User, multiselect=False),
    )
    folder = forms.ModelChoiceField(
        Folder.objects.all(),
        required=False,
        widget=SBAdminAutocompleteWidget(
            model=Folder, multiselect=False, forward=["owner"]
        ),
    )


class HiddenParentForm(SBAdminBaseFormInit, forms.Form):
    parent = forms.IntegerField(required=False, widget=SBAdminHiddenWidget())
    folder = forms.ModelChoiceField(
        Folder.objects.all(),
        required=False,
        widget=SBAdminAutocompleteWidget(
            model=Folder,
            multiselect=False,
            allow_add=True,
            create_value_field="name",
            forward=["parent"],
            forward_to_create=["parent"],
        ),
    )


class HiddenParentModelForm(HiddenParentForm):
    model = Folder


@override_settings(
    SB_ADMIN_CONFIGURATION="tests.sbadmin_config.MCPSBAdminConfiguration"
)
class WidgetFormBindingTestCase(TestCase):
    def setUp(self):
        MCPToolTestConfig.view_permission_for = None
        MCPToolTestConfig.restrict_qs = None
        self.addCleanup(SBAdminThreadLocalService.clear_request)
        self.addCleanup(setattr, MCPToolTestConfig, "restrict_qs", None)
        self.user = User.objects.create(username="user", is_superuser=True)
        self.visible = Folder.objects.create(name="visible")
        self.hidden = Folder.objects.create(name="hidden")

    def hide(self, *objects):
        hidden = {(type(obj), obj.pk) for obj in objects}

        def restrict(qs, model):
            return qs.exclude(pk__in=[pk for cls, pk in hidden if cls is model])

        MCPToolTestConfig.restrict_qs = staticmethod(restrict)

    def request(self, data=None):
        request = RequestFactory().get("/")
        request.user = self.user
        request.session = {}
        request.LANGUAGE_CODE = "en"
        request.request_data = SBAdminViewRequestData(
            view=None,
            action=None,
            modifier=None,
            user=self.user,
            request_post=data,
            request_method="GET" if data is None else "POST",
        )
        request.request_data.configuration = MCPToolTestConfig()
        SBAdminThreadLocalService.set_request(request)
        return request

    def standalone_form(self, form_class, data, **kwargs):
        self.request(data)
        return form_class(data, view=FolderAdmin(Folder, sb_admin_site), **kwargs)

    def admin_form(self, admin_class, data=None, instance=None):
        request = self.request(data)
        admin = admin_class(admin_class.model, sb_admin_site)
        form_class = admin.get_form(request, instance, change=instance is not None)
        return form_class(data, instance=instance)

    def rendered_value(self, form, name):
        bound_field = form[name]
        with patch.object(
            MCPToolTestConfig, "autocomplete_show_related_buttons", return_value=False
        ):
            context = bound_field.field.widget.get_context(
                bound_field.html_name, bound_field.value(), {"id": f"id_{name}"}
            )
        return json.loads(context["widget"].get("value") or "[]")


class WidgetFormTest(WidgetFormBindingTestCase):
    def test_widget_gets_the_form_instance_and_its_field(self):
        for admin_class in (FolderAdmin, DeclaredFieldAdmin):
            with self.subTest(admin_class=admin_class.__name__):
                form = self.admin_form(admin_class)
                widget = form.fields["parent"].widget
                self.assertIs(widget.form, form)
                self.assertIs(widget.form_field, form.fields["parent"])

    def test_inline_rows_and_empty_form_are_bound(self):
        request = self.request()
        inline = FileInline(Folder, sb_admin_site)
        inline.init_inline_dynamic(request, self.visible)
        formset = inline.get_formset(request, self.visible)(instance=self.visible)
        for form in (*formset.forms, formset.empty_form):
            self.assertIs(form.fields["owner"].widget.form, form)

    def test_widget_ids_keep_the_admin_or_the_form_class(self):
        form = self.admin_form(DeclaredFieldAdmin)
        self.assertEqual(
            form.fields["parent"].widget.get_id(),
            "filer_folder_parent_SBAdminAutocompleteWidget_DeclaredFieldAdmin",
        )
        self.assertEqual(
            form.fields["extra_folder"].widget.get_id(),
            f"filer_folder_extra_folder_SBAdminAutocompleteWidget_{type(form).__name__}",
        )

    def test_field_missing_in_the_add_form_keeps_its_autocomplete(self):
        request = self.request({"__search_term__": "", "__requestedPage__": "1"})
        admin = AddFormWithoutParentAdmin(Folder, sb_admin_site)
        self.assertNotIn("parent", admin.get_form(request)().fields)
        request.request_data.autocomplete_map.clear()
        response = admin.action_autocomplete(
            request,
            "filer_folder_parent_SBAdminAutocompleteWidget_AddFormWithoutParentAdmin",
        )
        self.assertEqual(
            {item["value"] for item in json.loads(response.content)["data"]},
            {self.visible.pk, self.hidden.pk},
        )

    def test_second_initialisation_for_the_same_form_changes_nothing(self):
        form = self.admin_form(FolderAdmin)
        field = form.fields["parent"]
        view = field.widget.view
        field.widget.default_create_data = {"name": "kept"}
        field.widget.init_widget_dynamic(form, field, "parent", None, None)
        self.assertEqual(field.widget.default_create_data, {"name": "kept"})
        self.assertIs(field.widget.view, view)


class RestrictedValueTest(WidgetFormBindingTestCase):
    def test_new_hidden_value_is_rejected(self):
        self.hide(self.hidden)
        for admin_class in (FolderAdmin, DeclaredFieldAdmin):
            with self.subTest(admin_class=admin_class.__name__):
                form = self.admin_form(
                    admin_class, {"name": "x", "parent": selected(self.hidden)}
                )
                self.assertFalse(form.is_valid())
                self.assertEqual(
                    form.errors.as_data()["parent"][0].code, "invalid_choice"
                )

    def test_unchanged_hidden_value_passes(self):
        self.hide(self.hidden)
        child = Folder.objects.create(name="child", parent=self.hidden)
        form = self.admin_form(
            FolderAdmin, {"name": "child", "parent": selected(self.hidden)}, child
        )
        self.assertEqual(form.errors, {})
        self.assertEqual(form.cleaned_data["parent"], self.hidden)

    def test_disabled_field_ignores_the_submitted_value(self):
        self.hide(self.hidden)
        child = Folder.objects.create(name="child", parent=self.visible)
        form = self.admin_form(
            FolderAdmin, {"name": "child", "parent": selected(self.hidden)}, child
        )
        form.fields["parent"].disabled = True
        self.assertEqual(form.errors, {})
        self.assertEqual(form.cleaned_data["parent"], self.visible)

    def test_admin_field_keeps_its_own_queryset(self):
        form = self.admin_form(
            FolderAdmin, {"name": "x", "parent": selected(self.visible)}
        )
        form.fields["parent"].queryset = Folder.objects.exclude(pk=self.visible.pk)
        self.assertIn("parent", form.errors)

    def test_plain_model_choice_field_in_a_standalone_form(self):
        self.hide(self.hidden)
        for folder, is_valid in ((self.visible, True), (self.hidden, False)):
            with self.subTest(folder=folder.name):
                form = self.standalone_form(
                    StandaloneForm, {"folder": selected(folder)}
                )
                self.assertEqual(form.is_valid(), is_valid)

    def test_unchanged_value_of_a_field_without_own_choices(self):
        permission = Permission.objects.first()
        form = self.standalone_form(
            StandaloneForm,
            {
                "folder": selected(self.visible),
                "permissions": selected(permission),
            },
            initial={
                "folder": self.visible.pk,
                "permissions": selected(permission),
            },
        )
        self.assertEqual(form.errors, {})
        self.assertEqual(form.cleaned_data["folder"], self.visible)
        self.assertEqual(list(form.cleaned_data["permissions"]), [permission])

    def test_hidden_item_of_a_multiselect(self):
        kept, allowed, forbidden = Permission.objects.all()[:3]
        self.hide(kept, forbidden)
        group = Group.objects.create(name="group")
        group.permissions.set([kept])
        for added, is_valid in ((allowed, True), (forbidden, False)):
            with self.subTest(form="admin", added=added.pk):
                form = self.admin_form(
                    GroupAdmin,
                    {"name": "group", "permissions": selected(kept, added)},
                    group,
                )
                self.assertEqual(form.is_valid(), is_valid)
            with self.subTest(form="standalone, JSON initial", added=added.pk):
                form = self.standalone_form(
                    StandaloneForm,
                    {"permissions": selected(kept, added)},
                    initial={"permissions": selected(kept)},
                )
                self.assertEqual(form.is_valid(), is_valid)


class ForwardedValueTest(WidgetFormBindingTestCase):
    def setUp(self):
        super().setUp()
        self.secret = User.objects.create(username="secret")
        self.hide(self.secret)

    def test_admin_form_checks_the_forwarded_foreign_key(self):
        for owner, is_valid in ((self.user, True), (self.secret, False)):
            with self.subTest(owner=owner.username):
                form = self.admin_form(
                    CreatingFolderAdmin,
                    {
                        "name": "x",
                        "owner": selected(owner),
                        "parent": selected(self.visible),
                    },
                )
                self.assertEqual("parent" not in form.errors, is_valid)

    def test_form_without_model_checks_the_forwarded_model_choice(self):
        form = self.standalone_form(
            ForwardingForm,
            {"owner": selected(self.secret), "folder": selected(self.visible)},
        )
        self.assertIn("folder", form.errors)

    def test_forwarded_parent_without_a_model_choice_field(self):
        self.hide(self.hidden)
        for form_class in (HiddenParentForm, HiddenParentModelForm):
            with self.subTest(form_class=form_class.__name__):
                form = self.standalone_form(
                    form_class,
                    {"parent": str(self.hidden.pk), "folder": created("new")},
                )
                self.assertIn("folder", form.errors)
                self.assertFalse(Folder.objects.filter(name="new").exists())

    def test_all_checked_values_are_forwarded(self):
        data = QueryDict(mutable=True)
        data.update({"name": "x", "parent": selected(self.visible)})
        data.setlist("names", ["visible", "hidden"])
        self.assertEqual(self.admin_form(CheckboxForwardAdmin, data).errors, {})


class CreateValueTest(WidgetFormBindingTestCase):
    def data(self, **kwargs):
        return {
            "name": "child",
            "owner": selected(self.user),
            "parent": created("new"),
            **kwargs,
        }

    def test_object_is_created_once_with_the_forwarded_value(self):
        form = self.admin_form(CreatingFolderAdmin, self.data())
        self.assertTrue(form.has_changed())
        self.assertFalse(Folder.objects.filter(name="new").exists())
        self.assertEqual(form.errors, {})
        form.full_clean()
        self.assertEqual(form.errors, {})
        parent = Folder.objects.get(name="new")
        self.assertEqual(parent.owner, self.user)
        self.assertEqual(form.cleaned_data["parent"], parent)

    def test_created_object_stays_selected_after_another_error(self):
        form = self.admin_form(CreatingFolderAdmin, self.data(name=""))
        self.assertEqual(list(form.errors), ["name"])
        parent = Folder.objects.get(name="new")
        self.assertEqual(
            self.rendered_value(form, "parent"),
            [{"value": parent.pk, "label": str(parent)}],
        )

    def test_created_object_is_rendered_with_a_computed_label(self):
        form = self.admin_form(
            ComputedLabelAdmin, {"name": "", "parent": created("new")}
        )
        self.assertEqual(list(form.errors), ["name"])
        self.assertEqual(
            [item["label"] for item in self.rendered_value(form, "parent")],
            ["new (0)"],
        )


class TreeParentTest(WidgetFormBindingTestCase):
    def form(self, parent):
        return self.admin_form(
            TreeFolderAdmin,
            {"name": "visible", "parent": selected(parent)},
            self.visible,
        )

    def test_parent_of_itself_is_a_field_error(self):
        form = self.form(self.visible)
        self.assertEqual(form.changed_data, ["parent"])
        self.assertEqual(form.errors["parent"], ["Cannot set parent to itself"])
        self.assertEqual(form["parent"].value(), self.visible.pk)

    def test_own_descendant_is_a_field_error(self):
        child = Folder.objects.create(name="child", parent=self.visible)
        tree = [
            {"key": str(self.visible.pk), "children": [{"key": str(child.pk)}]},
        ]
        with patch.object(SBAdminTreeWidget, "format_tree_data", return_value=tree):
            form = self.form(child)
            self.assertEqual(
                form.errors["parent"], ["Cannot set parent to it's own child"]
            )
