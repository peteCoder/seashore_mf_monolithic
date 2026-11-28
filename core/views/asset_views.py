"""
Asset Inventory Views
======================

Catalog CRUD, branch stock reporting, and the submit/approve flow for
outright Asset Sales and Asset Restocks (stock intake). Asset Loans are NOT
handled here — they ride the existing loan_create/loan_disburse flow in
core/views/loan_views.py, extended there for loan_product.loan_type == 'asset'.
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.utils import timezone
from decimal import Decimal

from core.models import AssetCatalogItem, AssetStock, AssetSale, AssetRestock
from core.forms.asset_forms import (
    AssetCatalogItemForm, AssetCatalogItemSearchForm,
    AssetSaleForm, AssetSaleApproveForm,
    AssetRestockForm, AssetRestockApproveForm,
)
from core.permissions import PermissionChecker
from core.services.notification_service import notify, notify_role


# =============================================================================
# ASSET CATALOG — LIST / DETAIL / CRUD
# =============================================================================

@login_required
def asset_catalog_list(request):
    checker = PermissionChecker(request.user)
    if not checker.can_view_asset_inventory():
        messages.error(request, 'You do not have permission to view the asset catalog.')
        raise PermissionDenied

    items = AssetCatalogItem.objects.all()
    search_form = AssetCatalogItemSearchForm(request.GET or None)

    if search_form.is_valid():
        search = search_form.cleaned_data.get('search')
        if search:
            items = items.filter(Q(name__icontains=search) | Q(code__icontains=search))
        status = search_form.cleaned_data.get('status')
        if status == 'active':
            items = items.filter(is_active=True)
        elif status == 'inactive':
            items = items.filter(is_active=False)

    items = items.order_by('name')
    paginator = Paginator(items, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'assets/catalog/list.html', {
        'page_title': 'Asset Catalog',
        'items': page_obj,
        'search_form': search_form,
        'total_count': items.count(),
        'checker': checker,
    })


@login_required
def asset_catalog_detail(request, item_id):
    checker = PermissionChecker(request.user)
    if not checker.can_view_asset_inventory():
        messages.error(request, 'You do not have permission to view the asset catalog.')
        raise PermissionDenied

    item = get_object_or_404(AssetCatalogItem, id=item_id)
    stock_levels = checker.filter_asset_stock(
        item.stock_levels.select_related('branch')
    ).order_by('branch__name')

    return render(request, 'assets/catalog/detail.html', {
        'page_title': f'Asset: {item.name}',
        'item': item,
        'stock_levels': stock_levels,
        'total_stock': item.total_stock(),
        'checker': checker,
    })


@login_required
def asset_catalog_create(request):
    checker = PermissionChecker(request.user)
    if not checker.can_manage_asset_catalog():
        messages.error(request, 'You do not have permission to create asset catalog items.')
        raise PermissionDenied

    if request.method == 'POST':
        form = AssetCatalogItemForm(request.POST)
        if form.is_valid():
            item = form.save(commit=False)
            item.is_active = True
            item.save()
            messages.success(request, f'Asset {item.name} ({item.code}) created successfully!')
            return redirect('core:asset_catalog_detail', item_id=item.id)
        messages.error(request, 'Please correct the errors below.')
    else:
        form = AssetCatalogItemForm()

    return render(request, 'assets/catalog/form.html', {
        'page_title': 'Add Asset to Catalog',
        'form': form,
        'is_create': True,
    })


@login_required
def asset_catalog_update(request, item_id):
    checker = PermissionChecker(request.user)
    if not checker.can_manage_asset_catalog():
        messages.error(request, 'You do not have permission to edit asset catalog items.')
        raise PermissionDenied

    item = get_object_or_404(AssetCatalogItem, id=item_id)

    if request.method == 'POST':
        form = AssetCatalogItemForm(request.POST, instance=item)
        if form.is_valid():
            item = form.save()
            messages.success(request, f'Asset {item.name} updated successfully!')
            return redirect('core:asset_catalog_detail', item_id=item.id)
        messages.error(request, 'Please correct the errors below.')
    else:
        form = AssetCatalogItemForm(instance=item)

    return render(request, 'assets/catalog/form.html', {
        'page_title': f'Edit Asset: {item.name}',
        'form': form,
        'item': item,
        'is_create': False,
    })


@login_required
def asset_catalog_activate(request, item_id):
    checker = PermissionChecker(request.user)
    if not checker.can_manage_asset_catalog():
        messages.error(request, 'You do not have permission to activate asset catalog items.')
        raise PermissionDenied

    item = get_object_or_404(AssetCatalogItem, id=item_id)
    if item.is_active:
        messages.warning(request, 'This asset is already active.')
        return redirect('core:asset_catalog_detail', item_id=item.id)

    if request.method == 'POST':
        item.is_active = True
        item.save()
        messages.success(request, f'Asset {item.name} activated successfully!')
        return redirect('core:asset_catalog_detail', item_id=item.id)

    return render(request, 'assets/catalog/activate_confirm.html', {
        'page_title': f'Activate Asset: {item.name}',
        'item': item,
    })


@login_required
def asset_catalog_deactivate(request, item_id):
    checker = PermissionChecker(request.user)
    if not checker.can_manage_asset_catalog():
        messages.error(request, 'You do not have permission to deactivate asset catalog items.')
        raise PermissionDenied

    item = get_object_or_404(AssetCatalogItem, id=item_id)
    if not item.is_active:
        messages.warning(request, 'This asset is already inactive.')
        return redirect('core:asset_catalog_detail', item_id=item.id)

    if request.method == 'POST':
        item.is_active = False
        item.save()
        messages.success(request, f'Asset {item.name} deactivated successfully.')
        return redirect('core:asset_catalog_detail', item_id=item.id)

    return render(request, 'assets/catalog/deactivate_confirm.html', {
        'page_title': f'Deactivate Asset: {item.name}',
        'item': item,
    })


# =============================================================================
# ASSET STOCK — BRANCH-SCOPED REPORT
# =============================================================================

@login_required
def asset_stock_list(request):
    checker = PermissionChecker(request.user)
    if not checker.can_view_asset_inventory():
        messages.error(request, 'You do not have permission to view asset stock.')
        raise PermissionDenied

    stock = checker.filter_asset_stock(
        AssetStock.objects.select_related('asset', 'branch')
    ).order_by('branch__name', 'asset__name')

    asset_id = request.GET.get('asset')
    if asset_id:
        stock = stock.filter(asset_id=asset_id)

    paginator = Paginator(stock, 50)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'assets/stock/list.html', {
        'page_title': 'Asset Stock',
        'stock': page_obj,
        'checker': checker,
        'assets': AssetCatalogItem.objects.filter(is_active=True).order_by('name'),
        'selected_asset': asset_id or '',
    })


# =============================================================================
# ASSET SALE — SUBMIT / LIST / APPROVE
# =============================================================================

@login_required
@transaction.atomic
def asset_sale_create(request):
    checker = PermissionChecker(request.user)
    if not checker.can_record_payment():
        messages.error(request, 'You do not have permission to submit an asset sale.')
        raise PermissionDenied

    if request.method == 'POST':
        form = AssetSaleForm(request.POST, user=request.user)
        if form.is_valid():
            sale = form.save(commit=False)
            sale.submitted_by = request.user
            sale.status = 'pending'
            sale.save()

            notify_role(
                roles='manager',
                branch=sale.branch,
                notification_type='asset_sale_posted',
                title='Asset Sale Posted — Awaiting Approval',
                message=(
                    f'{request.user.get_full_name()} submitted a sale of '
                    f'{sale.quantity} x {sale.asset.name} (₦{sale.total_amount:,.2f}). '
                    f'Awaiting your approval.'
                ),
                related_client=sale.client,
                exclude_user=request.user,
            )

            messages.success(
                request,
                f'Asset sale {sale.sale_ref} submitted successfully. Awaiting approval.'
            )
            return redirect('core:asset_sale_list')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = AssetSaleForm(user=request.user)

    return render(request, 'assets/sales/form.html', {
        'page_title': 'Record Asset Sale',
        'form': form,
        'checker': checker,
    })


@login_required
def asset_sale_list(request):
    checker = PermissionChecker(request.user)

    sales = AssetSale.objects.select_related('asset', 'branch', 'client', 'submitted_by', 'reviewed_by')

    if checker.is_staff():
        sales = sales.filter(Q(submitted_by=request.user) | Q(client__assigned_staff=request.user))
    elif checker.is_manager():
        sales = sales.filter(branch=request.user.branch)
    # Admin/Director/HR see all

    status_filter = request.GET.get('status', 'pending')
    if status_filter:
        sales = sales.filter(status=status_filter)

    sales = sales.order_by('-submitted_at')
    paginator = Paginator(sales, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    all_sales = AssetSale.objects.all()
    if checker.is_staff():
        all_sales = all_sales.filter(Q(submitted_by=request.user) | Q(client__assigned_staff=request.user))
    elif checker.is_manager():
        all_sales = all_sales.filter(branch=request.user.branch)

    summary = {
        'total_count': all_sales.count(),
        'pending_count': all_sales.filter(status='pending').count(),
        'approved_count': all_sales.filter(status='approved').count(),
        'pending_amount': all_sales.filter(status='pending').aggregate(Sum('total_amount'))['total_amount__sum'] or Decimal('0.00'),
        'approved_amount': all_sales.filter(status='approved').aggregate(Sum('total_amount'))['total_amount__sum'] or Decimal('0.00'),
    }

    return render(request, 'assets/sales/list.html', {
        'page_title': 'Asset Sales',
        'sales': page_obj,
        'status_filter': status_filter,
        'summary': summary,
        'checker': checker,
    })


@login_required
@transaction.atomic
def asset_sale_approve(request, sale_id):
    sale = get_object_or_404(
        AssetSale.objects.select_related('asset', 'branch', 'client', 'submitted_by'),
        id=sale_id,
    )
    checker = PermissionChecker(request.user)

    if not (checker.is_manager() or checker.is_admin_or_director()):
        raise PermissionDenied("You don't have permission to approve asset sales")
    if checker.is_manager() and sale.branch != request.user.branch:
        raise PermissionDenied("You can only approve sales for your branch")

    if sale.status != 'pending':
        messages.error(request, f"Cannot process sale with status: {sale.get_status_display()}")
        return redirect('core:asset_sale_list')

    if request.method == 'POST':
        form = AssetSaleApproveForm(request.POST, sale=sale)
        if form.is_valid():
            decision = form.cleaned_data['decision']
            notes = form.cleaned_data.get('notes', '')

            try:
                if decision == 'approve':
                    sale.approve(approved_by=request.user, transaction_date=form.cleaned_data.get('transaction_date'))
                    messages.success(request, f'Asset sale {sale.sale_ref} approved successfully.')
                    if sale.submitted_by:
                        notify(
                            user=sale.submitted_by,
                            notification_type='transaction_approved',
                            title='Asset Sale Approved',
                            message=f'Asset sale {sale.sale_ref} (₦{sale.total_amount:,.2f}) has been approved.',
                            related_client=sale.client,
                        )
                else:
                    sale.reject(rejected_by=request.user, reason=notes)
                    messages.success(request, f'Asset sale {sale.sale_ref} rejected.')
                    if sale.submitted_by:
                        notify(
                            user=sale.submitted_by,
                            notification_type='transaction_rejected',
                            title='Asset Sale Rejected',
                            message=f'Asset sale {sale.sale_ref} was rejected. Reason: {notes or "No reason given"}',
                            related_client=sale.client,
                            is_urgent=True,
                        )
                return redirect('core:asset_sale_list')
            except ValidationError as e:
                messages.error(request, str(e))
    else:
        form = AssetSaleApproveForm(sale=sale)

    return render(request, 'assets/sales/approve.html', {
        'page_title': f'Approve Sale — {sale.sale_ref}',
        'sale': sale,
        'form': form,
        'checker': checker,
    })


# =============================================================================
# ASSET RESTOCK — SUBMIT / LIST / APPROVE
# =============================================================================

@login_required
@transaction.atomic
def asset_restock_create(request):
    checker = PermissionChecker(request.user)
    if not checker.can_record_payment():
        messages.error(request, 'You do not have permission to submit an asset restock.')
        raise PermissionDenied

    if request.method == 'POST':
        form = AssetRestockForm(request.POST, user=request.user)
        if form.is_valid():
            restock = form.save(commit=False)
            restock.submitted_by = request.user
            restock.status = 'pending'
            restock.save()

            notify_role(
                roles='manager',
                branch=restock.branch,
                notification_type='asset_restock_posted',
                title='Asset Restock Posted — Awaiting Approval',
                message=(
                    f'{request.user.get_full_name()} submitted a restock of '
                    f'{restock.quantity} x {restock.asset.name} (₦{restock.total_cost:,.2f}). '
                    f'Awaiting your approval.'
                ),
                exclude_user=request.user,
            )

            messages.success(
                request,
                f'Asset restock {restock.restock_ref} submitted successfully. Awaiting approval.'
            )
            return redirect('core:asset_restock_list')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = AssetRestockForm(user=request.user)

    return render(request, 'assets/restock/form.html', {
        'page_title': 'Record Asset Restock',
        'form': form,
        'checker': checker,
    })


@login_required
def asset_restock_list(request):
    checker = PermissionChecker(request.user)

    restocks = AssetRestock.objects.select_related('asset', 'branch', 'submitted_by', 'reviewed_by')

    if checker.is_staff():
        restocks = restocks.filter(submitted_by=request.user)
    elif checker.is_manager():
        restocks = restocks.filter(branch=request.user.branch)
    # Admin/Director/HR see all

    status_filter = request.GET.get('status', 'pending')
    if status_filter:
        restocks = restocks.filter(status=status_filter)

    restocks = restocks.order_by('-submitted_at')
    paginator = Paginator(restocks, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    all_restocks = AssetRestock.objects.all()
    if checker.is_staff():
        all_restocks = all_restocks.filter(submitted_by=request.user)
    elif checker.is_manager():
        all_restocks = all_restocks.filter(branch=request.user.branch)

    summary = {
        'total_count': all_restocks.count(),
        'pending_count': all_restocks.filter(status='pending').count(),
        'approved_count': all_restocks.filter(status='approved').count(),
        'pending_amount': all_restocks.filter(status='pending').aggregate(Sum('total_cost'))['total_cost__sum'] or Decimal('0.00'),
        'approved_amount': all_restocks.filter(status='approved').aggregate(Sum('total_cost'))['total_cost__sum'] or Decimal('0.00'),
    }

    return render(request, 'assets/restock/list.html', {
        'page_title': 'Asset Restocks',
        'restocks': page_obj,
        'status_filter': status_filter,
        'summary': summary,
        'checker': checker,
    })


@login_required
@transaction.atomic
def asset_restock_approve(request, restock_id):
    restock = get_object_or_404(
        AssetRestock.objects.select_related('asset', 'branch', 'submitted_by'),
        id=restock_id,
    )
    checker = PermissionChecker(request.user)

    if not (checker.is_manager() or checker.is_admin_or_director()):
        raise PermissionDenied("You don't have permission to approve asset restocks")
    if checker.is_manager() and restock.branch != request.user.branch:
        raise PermissionDenied("You can only approve restocks for your branch")

    if restock.status != 'pending':
        messages.error(request, f"Cannot process restock with status: {restock.get_status_display()}")
        return redirect('core:asset_restock_list')

    if request.method == 'POST':
        form = AssetRestockApproveForm(request.POST, restock=restock)
        if form.is_valid():
            decision = form.cleaned_data['decision']
            notes = form.cleaned_data.get('notes', '')

            try:
                if decision == 'approve':
                    restock.approve(approved_by=request.user, transaction_date=form.cleaned_data.get('transaction_date'))
                    messages.success(request, f'Asset restock {restock.restock_ref} approved successfully.')
                    if restock.submitted_by:
                        notify(
                            user=restock.submitted_by,
                            notification_type='transaction_approved',
                            title='Asset Restock Approved',
                            message=f'Asset restock {restock.restock_ref} (₦{restock.total_cost:,.2f}) has been approved.',
                        )
                else:
                    restock.reject(rejected_by=request.user, reason=notes)
                    messages.success(request, f'Asset restock {restock.restock_ref} rejected.')
                    if restock.submitted_by:
                        notify(
                            user=restock.submitted_by,
                            notification_type='transaction_rejected',
                            title='Asset Restock Rejected',
                            message=f'Asset restock {restock.restock_ref} was rejected. Reason: {notes or "No reason given"}',
                            is_urgent=True,
                        )
                return redirect('core:asset_restock_list')
            except ValidationError as e:
                messages.error(request, str(e))
    else:
        form = AssetRestockApproveForm(restock=restock)

    return render(request, 'assets/restock/approve.html', {
        'page_title': f'Approve Restock — {restock.restock_ref}',
        'restock': restock,
        'form': form,
        'checker': checker,
    })
