from django import forms

from .models import RequestType, ServiceRequest


class RequestForm(forms.ModelForm):
    class Meta:
        model = ServiceRequest
        fields = ['request_type', 'subject', 'details', 'priority']
        widgets = {
            'request_type': forms.Select(attrs={'class': 'select'}),
            'subject': forms.TextInput(attrs={'class': 'input', 'placeholder': 'اكتب موضوعًا مختصرًا للطلب'}),
            'details': forms.Textarea(attrs={'class': 'input textarea', 'rows': 6, 'placeholder': 'اشرح تفاصيل الطلب والمرفقات المطلوبة'}),
            'priority': forms.Select(attrs={'class': 'select'}),
        }
        labels = {
            'request_type': 'نوع الطلب',
            'subject': 'الموضوع',
            'details': 'التفاصيل',
            'priority': 'الأولوية',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['request_type'].queryset = RequestType.objects.filter(is_active=True)
        self.fields['request_type'].empty_label = 'اختر نوع الطلب'

    def clean_details(self):
        value = self.cleaned_data['details'].strip()
        if len(value) < 10:
            raise forms.ValidationError('يرجى كتابة تفاصيل واضحة للطلب (10 أحرف على الأقل).')
        return value


class RequestTypeForm(forms.ModelForm):
    class Meta:
        model = RequestType
        fields = ['code', 'name', 'description', 'icon', 'approver_role', 'sla_days', 'is_active']
        widgets = {
            'code': forms.TextInput(attrs={'class': 'input', 'placeholder': 'مثال: LEAVE'}),
            'name': forms.TextInput(attrs={'class': 'input'}),
            'description': forms.TextInput(attrs={'class': 'input'}),
            'icon': forms.TextInput(attrs={'class': 'input'}),
            'approver_role': forms.TextInput(attrs={'class': 'input'}),
            'sla_days': forms.NumberInput(attrs={'class': 'input', 'min': 1}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                continue
            field.widget.attrs.setdefault('class', 'input')
        self.fields['icon'].help_text = 'اسم أيقونة من أيقونات النظام مثل file أو calendar أو wallet.'
