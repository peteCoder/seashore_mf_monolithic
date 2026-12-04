"""
Dashboard View - CORRECTED VERSION
===================================

CRITICAL CHANGES:
- All references to account.account_type changed to account.savings_product.product_type
- Uses aggregation with proper filtering on savings_product__product_type
- No more direct account_type field access

Role-based dashboard with statistics and quick actions
"""

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Sum, Count, Q, Avg
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta
from decimal import Decimal

from core.models import (
    Client, Loan, SavingsAccount, Transaction,
    Branch, ClientGroup, User, PublicHoliday, LOAN_TYPE_CHOICES,
)
from core.permissions import PermissionChecker
from core.views.tracker_views import _base_schedule_qs


@login_required
def dashboard_view(request):
    """
    Main dashboard view - shows role-based statistics
    
    - Admin/Director: System-wide stats
    - Manager: Branch-level stats
    - Staff: Personal stats (assigned clients)
    """
    user = request.user
    checker = PermissionChecker(user)
    
    # Get date ranges
    today = timezone.now().date()
    this_month_start = today.replace(day=1)
    last_month_start = (this_month_start - timedelta(days=1)).replace(day=1)
    
    # =========================================================================
    # BASE QUERYSETS (FILTERED BY ROLE)
    # =========================================================================
    
    clients = checker.filter_clients(Client.objects.all())
    loans = checker.filter_loans(Loan.objects.all())
    savings_accounts = checker.filter_savings_accounts(SavingsAccount.objects.all())
    transactions = checker.filter_transactions(Transaction.objects.all())
    
    # =========================================================================
    # CLIENT STATISTICS
    # =========================================================================
    
    client_stats = {
        'total': clients.count(),
        'active': clients.filter(is_active=True).count(),
        'pending_approval': clients.filter(approval_status='pending').count(),
        'new_this_month': clients.filter(created_at__gte=this_month_start).count(),
    }
    
    # =========================================================================
    # LOAN STATISTICS
    # =========================================================================
    
    loan_aggregates = loans.aggregate(
        total_disbursed=Sum('amount_disbursed'),
        total_outstanding=Sum('outstanding_balance'),
        total_collected=Sum('amount_paid')
    )

    # Overdue loans (schedule-based, always fresh). Reuses the same
    # tracker_views._base_schedule_qs logic the alerts banner below uses.
    #
    # Dashboard bug (2026-11-09): this used to filter on Loan.status ==
    # 'overdue', a field that is never actually set anywhere in the codebase
    # (it's a stale DB cache, only ever written by Loan.save(), and nothing
    # calls save() to transition a loan into it) — so both the "Overdue"
    # stat tile and Portfolio at Risk % always showed 0 / 0.0% regardless of
    # how many instalments were actually overdue.
    today_date = timezone.localdate()
    tracker_base = _base_schedule_qs(user)
    overdue_rows_qs = tracker_base.filter(due_date__lt=today_date)
    overdue_loan_ids = overdue_rows_qs.values_list('loan_id', flat=True).distinct()

    loan_stats = {
        'total': loans.count(),
        'active': loans.filter(status__in=['active', 'disbursed']).count(),
        'overdue': overdue_loan_ids.count(),
        'pending_approval': loans.filter(status='pending_approval').count(),
        'pending_fees': loans.filter(status='pending_fees').count(),
        'completed': loans.filter(status='completed').count(),
        'disbursed_this_month': loans.filter(
            disbursement_date__gte=this_month_start
        ).count(),
        'total_disbursed': loan_aggregates['total_disbursed'] or Decimal('0.00'),
        'total_outstanding': loan_aggregates['total_outstanding'] or Decimal('0.00'),
        'total_collected': loan_aggregates['total_collected'] or Decimal('0.00'),
    }

    # Portfolio at risk: outstanding balance of loans with at least one
    # overdue instalment, divided by total outstanding portfolio.
    if loan_stats['total_outstanding'] > 0:
        overdue_balance = loans.filter(id__in=overdue_loan_ids).aggregate(
            total=Sum('outstanding_balance')
        )['total'] or Decimal('0.00')

        loan_stats['portfolio_at_risk_pct'] = float(
            (overdue_balance / loan_stats['total_outstanding']) * 100
        )
    else:
        loan_stats['portfolio_at_risk_pct'] = 0.0
    
    # =========================================================================
    # LOAN PORTFOLIO BY PRODUCT + TOTAL CONTRACTED INTEREST
    # =========================================================================
    # One card per actual LoanProduct (not per loan_type — a loan_type can
    # have more than one product, e.g. 'regular' covers both "Regular Loan"
    # and "Bet Regular Loan", and each card must link to one specific
    # product's detail page). Portfolio/interest/collected/loan_count are
    # all scoped to that product's active/disbursed loans only — the live
    # portfolio, matching loan_stats above, not an all-time/lifetime figure.
    #
    # The separate total_interest_all_disbursed figure below is deliberately
    # broader (every loan ever disbursed, any status) — a distinct, already-
    # established "lifetime" metric shown once in the section header.

    portfolio_qs = loans.filter(status__in=['active', 'disbursed'])
    portfolio_by_product = list(
        portfolio_qs.values(
            'loan_product_id', 'loan_product__name', 'loan_product__code', 'loan_product__loan_type',
        ).annotate(
            outstanding=Sum('outstanding_balance'),
            loan_count=Count('id'),
            total_interest=Sum('total_interest'),
            total_collected=Sum('amount_paid'),
        ).order_by('-outstanding')
    )
    loan_type_labels = dict(LOAN_TYPE_CHOICES)
    for row in portfolio_by_product:
        row['product_id'] = row.pop('loan_product_id')
        row['name'] = row.pop('loan_product__name')
        row['code'] = row.pop('loan_product__code')
        row['loan_type_label'] = loan_type_labels.get(row.pop('loan_product__loan_type'), '')
        row['outstanding'] = row['outstanding'] or Decimal('0.00')
        row['total_interest'] = row['total_interest'] or Decimal('0.00')
        row['total_collected'] = row['total_collected'] or Decimal('0.00')

    total_interest_all_disbursed = loans.filter(
        disbursement_date__isnull=False
    ).aggregate(total=Sum('total_interest'))['total'] or Decimal('0.00')

    # =========================================================================
    # SAVINGS STATISTICS - CORRECTED (uses savings_product__product_type)
    # =========================================================================
    
    savings_aggregates = savings_accounts.aggregate(
        total_balance=Sum('balance'),
        total_interest=Sum('interest_earned')
    )
    
    savings_stats = {
        'total_accounts': savings_accounts.count(),
        'active_accounts': savings_accounts.filter(status='active').count(),
        'total_balance': savings_aggregates['total_balance'] or Decimal('0.00'),
        'total_interest_paid': savings_aggregates['total_interest'] or Decimal('0.00'),
        # CORRECTED: Filter by savings_product__product_type instead of account_type
        'by_type': {
            'regular': savings_accounts.filter(
                savings_product__product_type='regular'
            ).count(),
            'fixed': savings_accounts.filter(
                savings_product__product_type='fixed'
            ).count(),
            'target': savings_accounts.filter(
                savings_product__product_type='target'
            ).count(),
            'children': savings_accounts.filter(
                savings_product__product_type='children'
            ).count(),
        }
    }
    
    # =========================================================================
    # TRANSACTION STATISTICS
    # =========================================================================
    
    transactions_today = transactions.filter(transaction_date__date=today)
    transactions_this_month = transactions.filter(transaction_date__gte=this_month_start)
    
    today_aggregates = transactions_today.aggregate(
        deposits=Sum('amount', filter=Q(transaction_type='deposit')),
        withdrawals=Sum('amount', filter=Q(transaction_type='withdrawal')),
        loan_repayments=Sum('amount', filter=Q(transaction_type='loan_repayment')),
    )
    
    month_aggregates = transactions_this_month.aggregate(
        total_income=Sum('amount', filter=Q(is_income=True)),
        deposits=Sum('amount', filter=Q(transaction_type='deposit')),
        withdrawals=Sum('amount', filter=Q(transaction_type='withdrawal')),
        loan_disbursements=Sum('amount', filter=Q(transaction_type='loan_disbursement')),
        loan_repayments=Sum('amount', filter=Q(transaction_type='loan_repayment')),
    )
    
    transaction_stats = {
        'today_count': transactions_today.count(),
        'today_deposits': today_aggregates['deposits'] or Decimal('0.00'),
        'today_withdrawals': today_aggregates['withdrawals'] or Decimal('0.00'),
        'today_repayments': today_aggregates['loan_repayments'] or Decimal('0.00'),
        'month_count': transactions_this_month.count(),
        'month_income': month_aggregates['total_income'] or Decimal('0.00'),
        'month_deposits': month_aggregates['deposits'] or Decimal('0.00'),
        'month_withdrawals': month_aggregates['withdrawals'] or Decimal('0.00'),
        'month_disbursements': month_aggregates['loan_disbursements'] or Decimal('0.00'),
        'month_repayments': month_aggregates['loan_repayments'] or Decimal('0.00'),
    }
    
    # =========================================================================
    # BRANCH STATISTICS (FOR ADMIN/DIRECTOR)
    # =========================================================================
    
    branch_stats = None
    if checker.can_view_all_branches():
        branches = Branch.objects.filter(is_active=True)
        branch_stats = []
        
        for branch in branches[:5]:  # Top 5 branches
            branch_loans = Loan.objects.filter(branch=branch, status__in=['active', 'disbursed'])
            branch_clients = Client.objects.filter(branch=branch, is_active=True)
            
            branch_stats.append({
                'branch': branch,
                'client_count': branch_clients.count(),
                'loan_count': branch_loans.count(),
                'portfolio': branch_loans.aggregate(
                    total=Sum('outstanding_balance')
                )['total'] or Decimal('0.00')
            })
    
    # =========================================================================
    # CLIENT OVERVIEW CHART (Manager+ — portfolio-wide, same audience as
    # branch_stats above; staff's dashboard is personal/assigned-client
    # scoped, so a branch/system overview chart doesn't apply to them)
    # =========================================================================

    client_overview = None
    if checker.can_view_reports():
        # 'draft' counts as pending here too — it's what client_approve()
        # already treats as approvable (draft or pending -> approved/rejected).
        client_overview = {
            'registered':       client_stats['total'],
            'closed':           clients.filter(is_active=False).count(),
            'pending_approval': clients.filter(approval_status__in=['draft', 'pending']).count(),
            'deleted':          checker.filter_clients(Client.all_objects.all())
                                        .filter(deleted_at__isnull=False).count(),
        }

    # =========================================================================
    # RECENT ACTIVITIES
    # =========================================================================

    recent_clients = clients.order_by('-created_at')[:5]
    recent_loans = loans.order_by('-created_at')[:5]
    recent_transactions = transactions.order_by('-transaction_date')[:10]
    
    # Pending approvals (for managers and above)
    pending_items = {}
    if checker.can_approve_clients():
        pending_items['clients'] = clients.filter(approval_status='pending').count()
    
    if checker.can_approve_loans():
        pending_items['loans'] = loans.filter(status='pending_approval').count()
    
    if checker.can_approve_transactions():
        pending_items['transactions'] = transactions.filter(status='pending').count()
    
    # =========================================================================
    # ALERTS & NOTIFICATIONS
    # =========================================================================
    
    alerts = []

    # Repayment tracker counts (schedule-based, always fresh).
    # tracker_base / overdue_rows_qs / overdue_loan_ids were already computed
    # above alongside loan_stats, so the dashboard's numbers can never drift
    # from what the Repayment Tracker page itself shows — it scopes staff to
    # their assigned clients and managers to their branch, rather than a flat
    # branch-only filter that showed staff their whole branch's overdue
    # count instead of just their own clients'.
    overdue_installments = overdue_rows_qs.count()
    due_today_installments = tracker_base.filter(due_date=today_date).count()

    if overdue_installments > 0:
        overdue_loan_count = overdue_loan_ids.count()
        alerts.append({
            'type': 'warning',
            'icon': '⚠️',
            'message': f"{overdue_installments} overdue instalment(s) across {overdue_loan_count} loan(s)",
            'action_url': reverse('core:loan_repayment_tracker') + '?tab=overdue',
            'action_text': 'View Repayment Tracker',
        })

    if due_today_installments > 0:
        alerts.append({
            'type': 'info',
            'icon': '📅',
            'message': f"{due_today_installments} repayment(s) due today",
            'action_url': reverse('core:loan_repayment_tracker') + '?tab=today',
            'action_text': 'View Due Today',
        })

    # Groups meeting today (repayment collection day), scoped by role.
    # NOTE: deliberately not using checker.can_view_all_branches() — for this
    # feature HR is branch-scoped like a manager, not system-wide like admin/director.
    # On a public holiday there's no collection to make, so the alert is
    # suppressed entirely rather than listing groups that won't actually meet.
    is_public_holiday_today = PublicHoliday.objects.filter(date=today_date).exists()

    if is_public_holiday_today:
        groups_meeting_today = ClientGroup.objects.none()
    else:
        groups_meeting_today = ClientGroup.objects.filter(
            meeting_day=today_date.strftime('%A').lower(),
            status='active',
        )
        if checker.is_admin() or checker.is_director() or checker.is_auditor():
            pass  # all branches
        elif checker.is_hr() or checker.is_manager():
            groups_meeting_today = groups_meeting_today.filter(branch=checker.branch)
        elif checker.is_staff():
            groups_meeting_today = groups_meeting_today.filter(branch=checker.branch, loan_officer=user)
        else:
            groups_meeting_today = groups_meeting_today.none()

    groups_meeting_today_count = groups_meeting_today.count()
    if groups_meeting_today_count > 0:
        alerts.append({
            'type': 'info',
            'icon': '👥',
            'message': f"{groups_meeting_today_count} group(s) meeting today",
            'action_url': reverse('core:group_repayment_tracker'),
            'action_text': 'View Group Repayment Tracker',
        })

    # Pending approvals alert
    if pending_items.get('clients', 0) > 0:
        alerts.append({
            'type': 'info',
            'icon': '👥',
            'message': f"{pending_items['clients']} client(s) pending approval",
            'action_url': reverse('core:client_list') + '?approval_status=pending',
            'action_text': 'Review Clients'
        })

    if pending_items.get('loans', 0) > 0:
        alerts.append({
            'type': 'info',
            'icon': '💰',
            'message': f"{pending_items['loans']} loan(s) pending approval",
            'action_url': reverse('core:loan_list') + '?status=pending_approval',
            'action_text': 'Review Loans'
        })

    # Low portfolio performance alert
    if loan_stats['portfolio_at_risk_pct'] > 10:
        alerts.append({
            'type': 'error',
            'icon': '📉',
            'message': f"Portfolio at risk: {loan_stats['portfolio_at_risk_pct']:.1f}%",
            'action_url': reverse('core:report_par_aging'),
            'action_text': 'View PAR Report'
        })
    
    # =========================================================================
    # CONTEXT
    # =========================================================================
    
    context = {
        'page_title': 'Dashboard',
        'user_role': user.get_user_role_display(),
        'can_view_all_branches': checker.can_view_all_branches(),
        
        # Statistics
        'client_stats': client_stats,
        'loan_stats': loan_stats,
        'savings_stats': savings_stats,
        'transaction_stats': transaction_stats,
        'branch_stats': branch_stats,
        'client_overview': client_overview,
        'portfolio_by_product': portfolio_by_product,
        'total_interest_all_disbursed': total_interest_all_disbursed,

        # Repayment tracker quick stats
        'overdue_installments': overdue_installments,
        'due_today_installments': due_today_installments,
        'groups_meeting_today_count': groups_meeting_today_count,
        
        # Recent activities
        'recent_clients': recent_clients,
        'recent_loans': recent_loans,
        'recent_transactions': recent_transactions,
        
        # Pending items
        'pending_items': pending_items,
        
        # Alerts
        'alerts': alerts,
        
        # Quick stats for cards
        'quick_stats': [
            {
                'title': 'Total Clients',
                'value': client_stats['total'],
                'change': f"+{client_stats['new_this_month']} this month",
                'icon': '👥',
                'color': 'blue',
                'url': reverse('core:client_list'),
            },
            {
                'title': 'Active Loans',
                'value': loan_stats['active'],
                'change': f"₦{loan_stats['total_outstanding']:,.0f} outstanding",
                'icon': '💰',
                'color': 'green',
                'url': reverse('core:loan_list'),
            },
            {
                'title': 'Savings Balance',
                'value': f"₦{savings_stats['total_balance']:,.0f}",
                'change': f"{savings_stats['active_accounts']} accounts",
                'icon': '🏦',
                'color': 'purple',
                'url': reverse('core:savings_account_list'),
            },
            {
                'title': "Today's Transactions",
                'value': transaction_stats['today_count'],
                'change': f"₦{transaction_stats['today_deposits']:,.0f} deposits",
                'icon': '📊',
                'color': 'yellow',
                'url': reverse('core:savings_transaction_list'),
            },
        ]
    }
    
    return render(request, 'dashboard/dashboard.html', context)

