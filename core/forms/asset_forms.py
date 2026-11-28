"""
Asset Inventory Forms
======================

Forms for the asset catalog, branch stock, outright sales, and stock intake
(restocking). Asset Loans do NOT get a form here — they ride the existing
LoanApplicationForm/loan_create flow (see core/forms/loan_forms.py), extended
there with an asset+quantity picker when loan_product.loan_type == 'asset'.
"""

from django import forms

from core.models import AssetCatalogItem, AssetSale, AssetRestock, Branch

TEXT_INPUT_CLASS = 'w-full px-4 py-3 rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-700 text-gray-900 dark:text-white focus:border-primary-500 dark:focus:border-primary-500 focus:ring-2 focus:ring-primary-200 dark:focus:ring-primary-900/30 transition-all'
SELECT_CLASS = TEXT_INPUT_CLASS
TEXTAREA_CLASS = TEXT_INPUT_CLASS
CHECKBOX_CLASS = 'w-4 h-4 text-primary-600 bg-white dark:bg-gray-700 border-gray-300 dark:border-gray-600 rounded focus:ring-primary-500'


# =============================================================================
# ASSET CATALOG
# =============================================================================

class AssetCatalogItemForm(forms.ModelForm):
    """Create/update an asset catalog item (the loanable/saleable asset types)."""

    class Meta:
        model = AssetCatalogItem
        fields = ['code', 'name', 'description', 'unit_cost', 'unit_price']
        widgets = {
            'code': forms.TextInput(attrs={'class': TEXT_INPUT_CLASS, 'placeholder': 'e.g. SWM-001'}),
            'name': forms.TextInput(attrs={'class': TEXT_INPUT_CLASS, 'placeholder': 'e.g. Sewing Machine - Model X'}),
            'description': forms.Textarea(attrs={'class': TEXTAREA_CLASS, 'rows': 3}),
            'unit_cost': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'step': '0.01', 'placeholder': '0.00'}),
            'unit_price': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'step': '0.01', 'placeholder': '0.00'}),
        }

    def clean_code(self):
        code = self.cleaned_data.get('code', '').strip().upper()
        qs = AssetCatalogItem.objects.filter(code=code)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("An asset with this code already exists.")
        return code

    def clean(self):
        cleaned = super().clean()
        unit_cost = cleaned.get('unit_cost')
        unit_price = cleaned.get('unit_price')
        if unit_cost is not None and unit_price is not None and unit_price < unit_cost:
            self.add_error('unit_price', "Unit price is below cost — this asset would sell at a loss.")
        return cleaned


class AssetCatalogItemSearchForm(forms.Form):
    """Search/filter form for the asset catalog list."""

    search = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': TEXT_INPUT_CLASS, 'placeholder': 'Search by code or name...'}),
    )
    status = forms.ChoiceField(
        choices=[('', 'All Statuses'), ('active', 'Active'), ('inactive', 'Inactive')],
        required=False,
        widget=forms.Select(attrs={'class': SELECT_CLASS}),
    )


# =============================================================================
# ASSET SALE (outright sale — no loan, no interest)
# =============================================================================

class AssetSaleForm(forms.ModelForm):
    """Submission form for an outright asset sale."""

    class Meta:
        model = AssetSale
        fields = [
            'asset', 'branch', 'quantity', 'unit_price', 'client', 'customer_name',
            'payment_method', 'payment_reference', 'payment_date', 'submission_notes',
        ]
        widgets = {
            'asset': forms.Select(attrs={'class': SELECT_CLASS}),
            'branch': forms.Select(attrs={'class': SELECT_CLASS}),
            'quantity': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'min': '1', 'step': '1'}),
            'unit_price': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'step': '0.01'}),
            'client': forms.Select(attrs={'class': SELECT_CLASS}),
            'customer_name': forms.TextInput(attrs={
                'class': TEXT_INPUT_CLASS,
                'placeholder': 'Walk-in buyer name (leave blank if a Client is selected)',
            }),
            'payment_method': forms.Select(attrs={'class': SELECT_CLASS}),
            'payment_reference': forms.TextInput(attrs={
                'class': TEXT_INPUT_CLASS, 'placeholder': 'Receipt number, transaction ID, etc.',
            }),
            'payment_date': forms.DateInput(attrs={'class': TEXT_INPUT_CLASS, 'type': 'date'}),
            'submission_notes': forms.Textarea(attrs={'class': TEXTAREA_CLASS, 'rows': 2}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

        from core.forms.validators import restrict_branch_field_by_role
        restrict_branch_field_by_role(self, user)

        if user is not None:
            from core.permissions import PermissionChecker
            from core.models import Client
            checker = PermissionChecker(user)
            if checker.is_staff():
                self.fields['client'].queryset = Client.objects.filter(
                    is_active=True, approval_status='approved', assigned_staff=user,
                )
            elif checker.is_manager() and user.branch_id:
                self.fields['client'].queryset = Client.objects.filter(
                    is_active=True, approval_status='approved', branch_id=user.branch_id,
                )
            else:
                self.fields['client'].queryset = Client.objects.filter(
                    is_active=True, approval_status='approved',
                )

        self.fields['asset'].queryset = AssetCatalogItem.objects.filter(is_active=True)
        self.fields['client'].required = False

        if not self.instance.pk:
            from django.utils import timezone
            self.fields['payment_date'].initial = timezone.now().date()

    def clean_payment_date(self):
        from core.forms.validators import enforce_no_backdating
        payment_date = self.cleaned_data.get('payment_date')
        enforce_no_backdating(self.user, payment_date, 'Payment Date')
        return payment_date

    def clean(self):
        cleaned = super().clean()
        asset = cleaned.get('asset')
        branch = cleaned.get('branch')
        quantity = cleaned.get('quantity')
        client = cleaned.get('client')
        customer_name = cleaned.get('customer_name', '').strip()

        if not client and not customer_name:
            self.add_error('customer_name', "Select a client or enter a walk-in buyer name.")

        if asset and branch and quantity:
            from core.models import AssetStock
            stock = AssetStock.objects.filter(asset=asset, branch=branch).first()
            available = stock.quantity_on_hand if stock else 0
            if available < quantity:
                self.add_error(
                    'quantity',
                    f"Only {available} unit(s) of {asset.name} available at {branch.name}."
                )

        return cleaned


class AssetSaleApproveForm(forms.Form):
    """Approve or reject a pending asset sale."""

    DECISION_CHOICES = [
        ('approve', 'Approve Sale'),
        ('reject', 'Reject Sale'),
    ]

    decision = forms.ChoiceField(choices=DECISION_CHOICES, widget=forms.RadioSelect(attrs={'class': CHECKBOX_CLASS}))
    transaction_date = forms.DateField(
        required=True,
        widget=forms.DateInput(attrs={'class': TEXT_INPUT_CLASS, 'type': 'date'}),
        label='Transaction Date',
        help_text='The date this sale will be recorded in the ledger',
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'class': TEXTAREA_CLASS, 'rows': 3, 'placeholder': 'Optional notes about this decision'}),
    )

    def __init__(self, *args, sale=None, **kwargs):
        self.sale = sale
        super().__init__(*args, **kwargs)
        if self.sale and not self.data:
            self.fields['transaction_date'].initial = self.sale.payment_date

    def clean(self):
        cleaned = super().clean()
        decision = cleaned.get('decision')

        if not self.sale:
            raise forms.ValidationError("Sale instance is required")
        if self.sale.status != 'pending':
            raise forms.ValidationError(f"Cannot process sale with status: {self.sale.get_status_display()}")
        if decision == 'reject':
            notes = cleaned.get('notes')
            if not notes or len(notes.strip()) < 10:
                self.add_error('notes', "Please provide a reason for rejection (minimum 10 characters)")

        return cleaned


# =============================================================================
# ASSET RESTOCK (stock intake / purchase)
# =============================================================================

class AssetRestockForm(forms.ModelForm):
    """Submission form for asset stock intake."""

    class Meta:
        model = AssetRestock
        fields = [
            'asset', 'branch', 'quantity', 'unit_cost', 'supplier_name',
            'payment_method', 'payment_reference', 'purchase_date', 'submission_notes',
        ]
        widgets = {
            'asset': forms.Select(attrs={'class': SELECT_CLASS}),
            'branch': forms.Select(attrs={'class': SELECT_CLASS}),
            'quantity': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'min': '1', 'step': '1'}),
            'unit_cost': forms.NumberInput(attrs={'class': TEXT_INPUT_CLASS, 'step': '0.01'}),
            'supplier_name': forms.TextInput(attrs={'class': TEXT_INPUT_CLASS, 'placeholder': 'Supplier / vendor name'}),
            'payment_method': forms.Select(attrs={'class': SELECT_CLASS}),
            'payment_reference': forms.TextInput(attrs={'class': TEXT_INPUT_CLASS}),
            'purchase_date': forms.DateInput(attrs={'class': TEXT_INPUT_CLASS, 'type': 'date'}),
            'submission_notes': forms.Textarea(attrs={'class': TEXTAREA_CLASS, 'rows': 2}),
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

        from core.forms.validators import restrict_branch_field_by_role
        restrict_branch_field_by_role(self, user)

        self.fields['asset'].queryset = AssetCatalogItem.objects.filter(is_active=True)

        if not self.instance.pk:
            from django.utils import timezone
            self.fields['purchase_date'].initial = timezone.now().date()
            self.fields['unit_cost'].widget.attrs['placeholder'] = 'Cost for this purchase batch'

    def clean_purchase_date(self):
        from core.forms.validators import enforce_no_backdating
        purchase_date = self.cleaned_data.get('purchase_date')
        enforce_no_backdating(self.user, purchase_date, 'Purchase Date')
        return purchase_date


class AssetRestockApproveForm(forms.Form):
    """Approve or reject a pending asset restock."""

    DECISION_CHOICES = [
        ('approve', 'Approve Restock'),
        ('reject', 'Reject Restock'),
    ]

    decision = forms.ChoiceField(choices=DECISION_CHOICES, widget=forms.RadioSelect(attrs={'class': CHECKBOX_CLASS}))
    transaction_date = forms.DateField(
        required=True,
        widget=forms.DateInput(attrs={'class': TEXT_INPUT_CLASS, 'type': 'date'}),
        label='Transaction Date',
        help_text='The date this restock will be recorded in the ledger',
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'class': TEXTAREA_CLASS, 'rows': 3, 'placeholder': 'Optional notes about this decision'}),
    )

    def __init__(self, *args, restock=None, **kwargs):
        self.restock = restock
        super().__init__(*args, **kwargs)
        if self.restock and not self.data:
            self.fields['transaction_date'].initial = self.restock.purchase_date

    def clean(self):
        cleaned = super().clean()
        decision = cleaned.get('decision')

        if not self.restock:
            raise forms.ValidationError("Restock instance is required")
        if self.restock.status != 'pending':
            raise forms.ValidationError(f"Cannot process restock with status: {self.restock.get_status_display()}")
        if decision == 'reject':
            notes = cleaned.get('notes')
            if not notes or len(notes.strip()) < 10:
                self.add_error('notes', "Please provide a reason for rejection (minimum 10 characters)")

        return cleaned
