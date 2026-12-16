from django import forms
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Role, User
from .permissions import CAPABILITY_CHOICES, CAPABILITY_MODULES, MODULE_CHOICES, MODULES


class LoginForm(forms.Form):
    username = forms.CharField(
        label='اسم المستخدم',
        widget=forms.TextInput(attrs={
            'class': 'lp-input', 'placeholder': 'أدخل اسم المستخدم',
            'autocomplete': 'username', 'autofocus': True,
        }),
    )
    password = forms.CharField(
        label='كلمة المرور',
        widget=forms.PasswordInput(attrs={
            'class': 'lp-input', 'placeholder': 'أدخل كلمة المرور',
            'autocomplete': 'current-password',
        }),
    )


class PortalPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = {
            'old_password': 'كلمة المرور الحالية',
            'new_password1': 'كلمة المرور الجديدة',
            'new_password2': 'تأكيد كلمة المرور الجديدة',
        }
        for name, field in self.fields.items():
            field.label = labels.get(name, field.label)
            field.widget.attrs.update({'class': 'input', 'autocomplete': 'new-password'})
        self.fields['old_password'].widget.attrs['autocomplete'] = 'current-password'


class UserForm(forms.ModelForm):
    password1 = forms.CharField(
        label='كلمة المرور', required=False,
        widget=forms.PasswordInput(attrs={'class': 'input', 'autocomplete': 'new-password'}),
    )
    password2 = forms.CharField(
        label='تأكيد كلمة المرور', required=False,
        widget=forms.PasswordInput(attrs={'class': 'input', 'autocomplete': 'new-password'}),
    )

    class Meta:
        model = User
        fields = ['username', 'full_name', 'employee_file_number', 'org_unit', 'roles', 'is_active']
        labels = {
            'username': 'اسم المستخدم',
            'full_name': 'الاسم الكامل',
            'employee_file_number': 'الرقم الوظيفي',
            'org_unit': 'الوحدة التنظيمية',
            'roles': 'الأدوار',
            'is_active': 'الحساب نشط',
        }
        widgets = {
            'username': forms.TextInput(attrs={'class': 'input', 'autocomplete': 'off'}),
            'full_name': forms.TextInput(attrs={'class': 'input'}),
            'employee_file_number': forms.TextInput(attrs={'class': 'input'}),
            'org_unit': forms.Select(attrs={'class': 'select'}),
            'roles': forms.SelectMultiple(attrs={'class': 'select', 'size': 6}),
            'is_active': forms.CheckboxInput(attrs={'class': 'checkbox'}),
        }

    def __init__(self, *args, create: bool = False, **kwargs):
        self.create = create
        super().__init__(*args, **kwargs)
        if create:
            self.fields['password1'].required = True
            self.fields['password2'].required = True
            self.fields['password1'].help_text = '8 أحرف على الأقل، ولا تكون رقمية بالكامل.'
        else:
            self.fields['password1'].help_text = 'اتركها فارغة إذا لم ترغب في تغيير كلمة المرور.'

    def clean(self):
        data = super().clean()
        first, second = data.get('password1'), data.get('password2')
        if first or second:
            if first != second:
                self.add_error('password2', 'كلمتا المرور غير متطابقتين.')
            elif first:
                try:
                    validate_password(first, User(username=data.get('username', '')))
                except ValidationError as error:
                    self.add_error('password1', error)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get('password1')
        if password:
            user.set_password(password)
        if commit:
            user.save()
            self.save_m2m()
        return user


class RoleForm(forms.ModelForm):
    capabilities = forms.MultipleChoiceField(
        label='القدرات', choices=CAPABILITY_CHOICES, required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    modules = forms.MultipleChoiceField(
        label='الوحدات', choices=MODULE_CHOICES, required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = Role
        fields = ['code', 'name', 'description', 'scope']
        widgets = {
            'code': forms.TextInput(attrs={'class': 'input', 'dir': 'ltr'}),
            'name': forms.TextInput(attrs={'class': 'input'}),
            'description': forms.TextInput(attrs={'class': 'input'}),
            'scope': forms.Select(attrs={'class': 'select'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['capabilities'].initial = self.instance.capabilities or []
            self.fields['modules'].initial = self.instance.modules or []

    def clean(self):
        data = super().clean()
        capabilities = set(data.get('capabilities') or [])
        modules = set(data.get('modules') or [])
        missing = {
            CAPABILITY_MODULES[capability]
            for capability in capabilities
            if capability in CAPABILITY_MODULES
        } - modules
        if missing:
            names = '، '.join(MODULES[module] for module in sorted(missing))
            self.add_error('modules', f'يجب تحديد الوحدة التالية لتفعيل القدرات المختارة: {names}.')
        return data

    def save(self, commit=True):
        role = super().save(commit=False)
        role.capabilities = self.cleaned_data.get('capabilities', [])
        role.modules = self.cleaned_data.get('modules', [])
        if commit:
            role.save()
            self.save_m2m()
        return role
