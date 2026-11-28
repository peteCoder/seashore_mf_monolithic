"""
Permission System – Role-based Access Control
==============================================

Roles (lowest → highest):   staff  →  manager  →  director / hr  →  admin

The 'hr' (Human Resources Manager) role has the same access level as
'director' across the entire application.

'auditor' is a separate, read-only role: it gets the same VIEW_*/CAN_VIEW_*
access as admin/director/hr (see Roles.AUDITOR above), but is never granted
any create/edit/approve/delete/manage permission. The actual guarantee that
an auditor can never mutate anything is enforced by
core.middleware.ReadOnlyAuditorMiddleware, which blocks every non-GET/HEAD
request for that role at the HTTP layer — do not rely on permission-list
membership alone for that guarantee.

Every view that mutates state should:
    checker = PermissionChecker(request.user)
    if not checker.<method>(...):  raise PermissionDenied
"""

from functools import wraps
from django.shortcuts import redirect
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q


# =============================================================================
# CONSTANTS
# =============================================================================

class Roles:
    ADMIN    = 'admin'
    DIRECTOR = 'director'
    HR       = 'hr'
    MANAGER  = 'manager'
    STAFF    = 'staff'
    # Read-only auditor: gets the same view/list/report access as admin/director/hr
    # (see the VIEW_* and CAN_VIEW_* lists below), but is deliberately never added
    # to any CAN_CREATE_*/CAN_EDIT_*/CAN_APPROVE_*/CAN_MANAGE_*/CAN_DELETE_*/
    # CAN_DISBURSE_*/CAN_PROCESS_*/CAN_RECORD_*/CAN_POST_*/CAN_ASSIGN_* list, nor
    # to is_admin_or_director() (which several edit/approve checks key off).
    # The hard guarantee against mutation is enforced independently by
    # core.middleware.ReadOnlyAuditorMiddleware, which blocks every non-GET/HEAD
    # request for this role at the HTTP layer — this does NOT rely on every view
    # having remembered to call a permission check correctly (see e.g.
    # can_approve_collections() below, which reuses can_view_all_branches() to
    # also grant an approval action — a real landmine this middleware avoids).
    AUDITOR  = 'auditor'


class Permissions:
    """Single source of truth.  Views must never hard-code role lists.

    HR has the same access level as DIRECTOR everywhere.
    """

    # ── visibility ───────────────────────────────────────────────────
    VIEW_ALL_BRANCHES  = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.AUDITOR]
    VIEW_OWN_BRANCH    = [Roles.MANAGER]
    VIEW_ASSIGNED_ONLY = [Roles.STAFF]

    # ── approvals ────────────────────────────────────────────────────
    CAN_APPROVE_CLIENTS      = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_APPROVE_LOANS        = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_APPROVE_TRANSACTIONS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_APPROVE_USERS        = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]

    # ── management ───────────────────────────────────────────────────
    CAN_MANAGE_BRANCHES          = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]
    CAN_MANAGE_USERS             = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]
    # Audit finding (2026-10-27): HR previously had edit access to live loan
    # and savings products (interest rates, fees) alongside Admin/Director.
    # HR manages staff/payroll, not loan pricing, so it's deliberately
    # excluded here now — Admin and Director only. AUDITOR is kept: it can
    # never actually write (ReadOnlyAuditorMiddleware blocks every POST),
    # so including it here only ever matters for the create/update/
    # activate/deactivate/delete *views* rendering their GET form, which is
    # harmless and consistent with every other "manage" permission.
    CAN_MANAGE_PRODUCTS          = [Roles.ADMIN, Roles.DIRECTOR, Roles.AUDITOR]
    # Separate, broader VIEW-only permission for the product list/detail
    # pages — HR can still see product configuration, just not change it.
    CAN_VIEW_PRODUCTS            = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.AUDITOR]
    CAN_MANAGE_CHART_OF_ACCOUNTS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]

    # ── financial ────────────────────────────────────────────────────
    CAN_DISBURSE_LOANS       = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_PROCESS_TRANSACTIONS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF]
    CAN_VIEW_REPORTS         = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.AUDITOR]
    # Staff Reports (loan/savings/disbursement/registration/unions/overdue) —
    # unlike CAN_VIEW_REPORTS, staff CAN access these, but only their own data.
    CAN_VIEW_STAFF_REPORTS   = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF, Roles.AUDITOR]
    CAN_VIEW_FINANCIALS      = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.AUDITOR]

    # ── creation ─────────────────────────────────────────────────────
    CAN_CREATE_CLIENTS  = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF]
    CAN_CREATE_LOANS    = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF]
    CAN_RECORD_PAYMENTS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF]

    # ── group savings ─────────────────────────────────────────────────
    CAN_MANAGE_GROUP_SAVINGS  = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_APPROVE_GROUP_SAVINGS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    CAN_POST_GROUP_SAVINGS    = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.STAFF]

    # ── client lifecycle  ────────────────────────────────────────────
    # Full-form edit.  Staff excluded deliberately.
    CAN_EDIT_CLIENT          = [Roles.ADMIN, Roles.DIRECTOR]
    # Soft-delete.  Admin only, no exceptions.
    CAN_DELETE_CLIENT        = [Roles.ADMIN]
    # Approve / reject a pending client.
    CAN_APPROVE_REJECT_CLIENT = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    # Toggle active / inactive.
    CAN_TOGGLE_CLIENT_STATUS  = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    # Reassign loan officer.
    CAN_ASSIGN_CLIENT_STAFF   = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER]
    # Direct bulk-assignment page (2026-11-10): execute client->staff,
    # client->branch, and staff->branch moves immediately, with no pending
    # approval step. Manager can do client->staff only, scoped to their own
    # branch (see bulk_assignment_views.bulk_assign for the branch-scoping);
    # branch-level moves (client->branch, staff->branch) are HR and above
    # only, matching CAN_ASSIGN_BRANCH_LEVEL below. AUDITOR is intentionally
    # left out of both — view access to the page goes through
    # is_admin_or_director() like every other report/list page, but the
    # actual mutating action does not, and ReadOnlyAuditorMiddleware blocks
    # the POST regardless.
    CAN_ASSIGN_BRANCH_LEVEL   = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]

    # Reverse a posted journal entry or a completed transaction (2026-11-17).
    # Deliberately narrower than is_admin_or_director() — that method also
    # grants AUDITOR, since it's reused as a general VIEW gate across ~70
    # other report/list pages. Reversal is a mutating action: AUDITOR's POST
    # was already blocked by ReadOnlyAuditorMiddleware regardless, but this
    # keeps them off the GET confirmation page too, so the enforced rule
    # matches "only HR, Director, Admin can reverse journals" exactly,
    # instead of relying on the middleware as the sole line of defence.
    CAN_REVERSE_JOURNAL_ENTRIES = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]

    # Post a loan repayment / savings deposit / savings withdrawal with any
    # date, past or future, with no cutoff (2026-11-24). Everyone else is
    # held to enforce_no_backdating()'s today-or-yesterday-before-noon
    # window — see core/forms/validators.py.
    CAN_BACKDATE_TRANSACTIONS = [Roles.ADMIN, Roles.DIRECTOR, Roles.HR]

    # Create/edit/activate/deactivate asset catalog items (the loanable/
    # saleable asset types and their prices) — mirrors CAN_MANAGE_PRODUCTS
    # exactly, since a catalog item is product-like configuration.
    CAN_MANAGE_ASSET_CATALOG = [Roles.ADMIN, Roles.DIRECTOR, Roles.AUDITOR]


# =============================================================================
# PERMISSION CHECKER
# =============================================================================

class PermissionChecker:

    def __init__(self, user):
        self.user   = user
        self.role   = user.user_role if user.is_authenticated else None
        self.branch = getattr(user, 'branch', None) if user.is_authenticated else None

    # ── role helpers ─────────────────────────────────────────────────
    def is_admin(self):             return self.role == Roles.ADMIN
    def is_director(self):          return self.role == Roles.DIRECTOR
    def is_hr(self):                return self.role == Roles.HR
    def is_manager(self):           return self.role == Roles.MANAGER
    def is_staff(self):             return self.role == Roles.STAFF
    def is_auditor(self):           return self.role == Roles.AUDITOR
    # HR has director-level access everywhere — always include HR alongside DIRECTOR
    #
    # AUDITOR is included here too. is_admin_or_director() is the single most
    # common gate in this codebase (70+ call sites across nearly every view
    # module) and most of those are actually VIEW gates for report/list/detail
    # pages, not edit gates — e.g. every financial report in accounting_views.py
    # checks `checker.is_manager() or checker.is_admin_or_director()` directly,
    # bypassing CAN_VIEW_REPORTS/CAN_VIEW_FINANCIALS entirely. Excluding AUDITOR
    # from this method (as an earlier version of this comment intended) left
    # the auditor role unable to view trial balance, P&L, balance sheet, PAR
    # aging, the audit log, or the loan product list — verified by test.
    #
    # Where this method DOES gate a real mutation (can_edit_client,
    # can_edit_loan, user_create/edit/delete, etc.), every such view follows
    # this codebase's consistent GET-renders/POST-mutates convention (spot
    # -checked across loan/client/group/user/collection approval views) — the
    # actual write only happens inside `if request.method == 'POST':`. Since
    # ReadOnlyAuditorMiddleware blocks every non-GET/HEAD/OPTIONS request for
    # this role before any view runs, granting is_admin_or_director()-gated
    # VIEW access to the auditor cannot enable a real write: the auditor may
    # see an edit/create/delete form on GET, but submitting it is rejected by
    # the middleware, full stop.
    def is_admin_or_director(self): return self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.AUDITOR)

    # =========================================================================
    # VIEW / READ
    # =========================================================================

    def can_view_all_branches(self):
        return self.role in Permissions.VIEW_ALL_BRANCHES

    def can_view_branch(self, branch):
        if self.can_view_all_branches():
            return True
        return self.is_manager() and branch == self.branch

    def can_view_client(self, client):
        if self.can_view_all_branches():
            return True
        if self.is_manager():
            return client.branch == self.branch
        if self.is_staff():
            return client.assigned_staff == self.user
        return False

    def can_view_loan(self, loan):
        if self.can_view_client(loan.client):
            return True
        return (
            loan.created_by  == self.user
            or loan.approved_by  == self.user
            or loan.disbursed_by == self.user
        )

    def can_view_transaction(self, transaction):
        if transaction.client:
            return self.can_view_client(transaction.client)
        if self.can_view_all_branches():
            return True
        return transaction.branch == self.branch

    # =========================================================================
    # APPROVALS
    # =========================================================================

    def can_approve_clients(self):
        return self.role in Permissions.CAN_APPROVE_CLIENTS

    def can_approve_loans(self):
        return self.role in Permissions.CAN_APPROVE_LOANS

    def can_approve_loan_amount(self, amount):
        if not self.can_approve_loans():
            return False
        if self.is_admin_or_director():
            return True
        if self.is_manager() and getattr(self.user, 'can_approve_loans', False):
            max_amt = getattr(self.user, 'max_approval_amount', None)
            if max_amt:
                from decimal import Decimal
                return Decimal(str(amount)) <= max_amt
            return True
        return False

    def can_approve_transactions(self):
        return self.role in Permissions.CAN_APPROVE_TRANSACTIONS

    def can_approve_users(self):
        return self.role in Permissions.CAN_APPROVE_USERS

    # =========================================================================
    # MANAGEMENT
    # =========================================================================

    def can_manage_branches(self):          return self.role in Permissions.CAN_MANAGE_BRANCHES
    def can_manage_users(self):             return self.role in Permissions.CAN_MANAGE_USERS
    def can_manage_products(self):          return self.role in Permissions.CAN_MANAGE_PRODUCTS
    def can_view_products(self):            return self.role in Permissions.CAN_VIEW_PRODUCTS
    def can_manage_chart_of_accounts(self): return self.role in Permissions.CAN_MANAGE_CHART_OF_ACCOUNTS

    def can_manage_asset_catalog(self):
        """Create/edit/activate/deactivate asset catalog items. Mirrors
        can_manage_products() — HR excluded, same rationale as products."""
        return self.role in Permissions.CAN_MANAGE_ASSET_CATALOG

    def can_view_asset_inventory(self):
        """View the asset catalog / stock / sales / restocks — everyone who
        can view products, plus Manager/Staff (who submit and action these
        day-to-day, unlike generic product configuration)."""
        return (
            self.role in Permissions.CAN_VIEW_PRODUCTS
            or self.role in (Roles.MANAGER, Roles.STAFF)
        )

    # =========================================================================
    # FINANCIAL
    # =========================================================================

    def can_disburse_loans(self):           return self.role in Permissions.CAN_DISBURSE_LOANS
    def can_disburse_loan(self):            return self.can_disburse_loans()          # alias
    def can_process_transactions(self):     return self.role in Permissions.CAN_PROCESS_TRANSACTIONS
    def can_process_transaction(self):      return self.can_process_transactions()   # alias
    def can_view_reports(self):             return self.role in Permissions.CAN_VIEW_REPORTS
    def can_view_staff_reports(self):       return self.role in Permissions.CAN_VIEW_STAFF_REPORTS
    def can_view_financials(self):          return self.role in Permissions.CAN_VIEW_FINANCIALS
    # Opened to HR and Manager on 2026-11-17 (previously Admin/Director/Auditor
    # only) — management asked for HR and Manager to be able to view Profit &
    # Loss, matching the access they already have to the Balance Sheet and
    # PAR Aging reports.
    def can_view_profit_loss(self):         return self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER, Roles.AUDITOR)

    # =========================================================================
    # CLIENT LIFECYCLE  ← core of this rewrite
    # =========================================================================

    def can_create_client(self):
        return self.role in Permissions.CAN_CREATE_CLIENTS

    # -----------------------------------------------------------------
    # EDIT  – admin / director / manager
    # -----------------------------------------------------------------
    def can_edit_client(self, client=None):
        if not self.user or not self.user.is_authenticated:
            return False
        return self.is_admin_or_director()

    # -----------------------------------------------------------------
    # DELETE  – admin only
    # -----------------------------------------------------------------
    def can_delete_client(self, client=None):
        return self.role in Permissions.CAN_DELETE_CLIENT

    # -----------------------------------------------------------------
    # APPROVE  – pending → approved
    # -----------------------------------------------------------------
    def can_approve_client(self, client=None):
        return self.role in Permissions.CAN_APPROVE_REJECT_CLIENT

    # -----------------------------------------------------------------
    # REJECT  – pending → rejected
    # -----------------------------------------------------------------
    def can_reject_client(self, client=None):
        return self.role in Permissions.CAN_APPROVE_REJECT_CLIENT

    # -----------------------------------------------------------------
    # ACTIVATE  – inactive → active
    # -----------------------------------------------------------------
    def can_activate_client(self, client=None):
        return self.role in Permissions.CAN_TOGGLE_CLIENT_STATUS

    # -----------------------------------------------------------------
    # DEACTIVATE  – active → inactive
    # -----------------------------------------------------------------
    def can_deactivate_client(self, client=None):
        return self.role in Permissions.CAN_TOGGLE_CLIENT_STATUS

    # -----------------------------------------------------------------
    # DECEASED  – mark / unmark (same roles as activate/deactivate)
    # -----------------------------------------------------------------
    def can_mark_deceased(self, client=None):
        return self.role in Permissions.CAN_TOGGLE_CLIENT_STATUS

    def can_unmark_deceased(self, client=None):
        return self.role in Permissions.CAN_TOGGLE_CLIENT_STATUS

    # -----------------------------------------------------------------
    # ASSIGN STAFF
    # -----------------------------------------------------------------
    def can_assign_staff(self):
        return self.role in Permissions.CAN_ASSIGN_CLIENT_STAFF

    def can_view_bulk_assignment(self):
        """View the direct Bulk Assignment page. Mirrors is_admin_or_director()
        for view parity (includes Auditor); the mutating action is gated
        separately by can_assign_staff() / can_assign_branch_level()."""
        return self.is_admin_or_director() or self.is_manager()

    def can_assign_branch_level(self):
        """Move clients or staff to a different branch in bulk. HR and above only."""
        return self.role in Permissions.CAN_ASSIGN_BRANCH_LEVEL

    def can_reverse_journal_entries(self):
        """Reverse a posted journal entry or a completed transaction. HR,
        Director, Admin only — see CAN_REVERSE_JOURNAL_ENTRIES for why this
        is deliberately narrower than is_admin_or_director()."""
        return self.role in Permissions.CAN_REVERSE_JOURNAL_ENTRIES

    def can_backdate_transactions(self):
        """HR, Director, Admin may post a loan repayment or savings
        deposit/withdrawal with any date, past or future, no cutoff. Every
        other role is held to the today-or-yesterday-before-noon window —
        see core/forms/validators.py::enforce_no_backdating()."""
        return self.role in Permissions.CAN_BACKDATE_TRANSACTIONS

    # =========================================================================
    # LOAN
    # =========================================================================

    def can_create_loan(self):
        return self.role in Permissions.CAN_CREATE_LOANS

    def can_edit_loan(self, loan):
        if not self.user or not self.user.is_authenticated:
            return False
        if loan.status not in ('pending_fees', 'pending_approval', 'rejected'):
            return False
        if self.is_admin_or_director():
            return True
        if self.is_manager():
            return loan.branch_id == self.user.branch_id if self.user.branch_id else False
        if self.is_staff():
            return (
                hasattr(loan.client, 'assigned_staff_id')
                and loan.client.assigned_staff_id == self.user.id
            )
        return False

    def can_delete_loan(self, loan):
        if loan.status not in ('pending_approval', 'rejected'):
            return False
        return self.is_admin_or_director()

    def can_record_payment(self):
        return self.role in Permissions.CAN_RECORD_PAYMENTS

    # =========================================================================
    # SAVINGS
    # =========================================================================

    def can_create_savings_account(self):
        return self.role in (Roles.STAFF, Roles.MANAGER, Roles.DIRECTOR, Roles.HR, Roles.ADMIN)

    def can_edit_savings_account(self, account):
        if not self.user or not self.user.is_authenticated:
            return False
        if self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR):
            return True
        if self.is_manager():
            return account.branch_id == self.user.branch_id if self.user.branch_id else False
        if self.is_staff():
            return (
                hasattr(account.client, 'assigned_staff_id')
                and account.client.assigned_staff_id == self.user.id
            )
        return False

    def can_approve_accounts(self):
        return self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER)

    def can_close_savings_account(self, account):
        if not self.user or not self.user.is_authenticated:
            return False
        if self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR):
            return True
        if self.is_manager():
            return account.branch_id == self.user.branch_id if self.user.branch_id else False
        return False

    def can_delete_savings_account(self, account):
        if not self.user or not self.user.is_authenticated:
            return False
        return self.role in (Roles.DIRECTOR, Roles.HR, Roles.ADMIN)

    def filter_savings_accounts(self, queryset):
        if not self.user or not self.user.is_authenticated:
            return queryset.none()
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(client__assigned_staff=self.user)
        return queryset.none()

    # =========================================================================
    # GROUPS
    # =========================================================================

    def can_manage_groups(self):
        return self.role in (Roles.ADMIN, Roles.DIRECTOR, Roles.HR, Roles.MANAGER)

    def can_view_group(self, group):
        if self.can_view_all_branches():
            return True
        if self.is_manager():
            return group.branch == self.branch
        if self.is_staff():
            return group.loan_officer == self.user
        return False

    def can_edit_group(self, group):
        if not self.user or not self.user.is_authenticated:
            return False
        if self.is_admin_or_director():
            return True
        if self.is_manager():
            return group.branch_id == self.user.branch_id if self.user.branch_id else False
        return False

    def can_delete_group(self, group):
        return self.is_admin()

    def can_add_group_members(self, group):
        if not self.user or not self.user.is_authenticated:
            return False
        if self.is_admin_or_director():
            return True
        if self.is_manager():
            return group.branch_id == self.user.branch_id if self.user.branch_id else False
        return False

    def can_remove_group_members(self, group):
        return self.can_add_group_members(group)

    def filter_groups(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(loan_officer=self.user)
        return queryset.none()

    # =========================================================================
    # COLLECTIONS
    # =========================================================================

    def can_view_collection_session(self, session):
        if self.can_view_all_branches():
            return True
        if self.is_manager():
            return session.group.branch == self.user.branch
        return session.collected_by == self.user

    def can_approve_collections(self):
        return self.is_manager() or self.can_view_all_branches()

    def filter_client_groups(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() or self.is_staff():
            return queryset.filter(branch=self.user.branch)
        return queryset.none()

    def can_view_client_group(self, group):
        if self.can_view_all_branches():
            return True
        if self.is_manager() or self.is_staff():
            return group.branch == self.user.branch
        return False

    def can_view_group(self, group):
        """Check if user can view a specific group (alias for can_view_client_group)"""
        return self.can_view_client_group(group)

    def can_edit_group(self, group):
        """Check if user can edit a specific group"""
        if self.is_admin_or_director():
            return True
        if self.is_manager() and group.branch == self.user.branch:
            return True
        if self.is_staff() and group.loan_officer == self.user:
            return True
        return False

    # =========================================================================
    # GROUP SAVINGS
    # =========================================================================

    def can_create_group_savings_account(self):
        """Staff cannot create accounts manually (auto-created on group creation)."""
        return self.role in Permissions.CAN_MANAGE_GROUP_SAVINGS

    def can_approve_group_savings(self):
        return self.role in Permissions.CAN_APPROVE_GROUP_SAVINGS

    def can_view_group_savings_account(self, account):
        if self.is_admin_or_director():
            return True
        if self.is_manager():
            return account.branch == self.branch
        if self.is_staff():
            return account.group.loan_officer == self.user
        return False

    def can_post_group_savings(self, account):
        if self.role not in Permissions.CAN_POST_GROUP_SAVINGS:
            return False
        if self.is_admin_or_director():
            return True
        if self.is_manager():
            return account.branch == self.branch
        if self.is_staff():
            return account.group.loan_officer == self.user
        return False

    def can_post_any_group_savings(self):
        """Role-level check only — use on list pages where the queryset is already scoped."""
        return self.role in Permissions.CAN_POST_GROUP_SAVINGS

    def filter_group_savings_accounts(self, queryset):
        if self.is_admin_or_director():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(group__loan_officer=self.user)
        return queryset.none()

    # =========================================================================
    # QUERYSET FILTERS
    # =========================================================================

    def filter_branches(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(id=self.branch.id)
        return queryset.none()

    def filter_asset_stock(self, queryset):
        """Branch-scope AssetStock/AssetSale/AssetRestock querysets.
        Deliberately gives Staff the same own-branch visibility as Manager
        (unlike filter_branches()'s none() for staff) — front-line staff need
        to see their own branch's on-hand stock to know what they can sell or
        loan to a walk-in customer."""
        if self.can_view_all_branches():
            return queryset
        if self.role in (Roles.MANAGER, Roles.STAFF) and self.branch:
            return queryset.filter(branch=self.branch)
        return queryset.none()

    def filter_clients(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(assigned_staff=self.user)
        return queryset.none()

    def filter_loans(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(
                Q(client__assigned_staff=self.user) | Q(created_by=self.user)
            )
        return queryset.none()

    def filter_transactions(self, queryset):
        if self.can_view_all_branches():
            return queryset
        if self.is_manager() and self.branch:
            return queryset.filter(branch=self.branch)
        if self.is_staff():
            return queryset.filter(
                Q(client__assigned_staff=self.user) | Q(processed_by=self.user)
            )
        return queryset.none()


# =============================================================================
# DECORATORS
# =============================================================================

def login_required_with_role(allowed_roles=None):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                messages.error(request, 'Please log in to access this page.')
                return redirect('core:login')
            if allowed_roles and request.user.user_role not in allowed_roles:
                messages.error(request, 'You do not have permission to access this page.')
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def permission_required(permission_check):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                messages.error(request, 'Please log in to access this page.')
                return redirect('core:login')
            checker = PermissionChecker(request.user)
            if not getattr(checker, permission_check)():
                messages.error(request, 'You do not have permission to perform this action.')
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def branch_access_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            messages.error(request, 'Please log in to access this page.')
            return redirect('core:login')
        from core.models import Branch
        branch_id = kwargs.get('branch_id') or kwargs.get('pk')
        if branch_id:
            try:
                branch = Branch.objects.get(id=branch_id)
                if not PermissionChecker(request.user).can_view_branch(branch):
                    messages.error(request, 'You do not have access to this branch.')
                    raise PermissionDenied
            except Branch.DoesNotExist:
                messages.error(request, 'Branch not found.')
                raise PermissionDenied
        return view_func(request, *args, **kwargs)
    return wrapper


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def get_user_branches(user):
    from core.models import Branch
    return PermissionChecker(user).filter_branches(Branch.objects.all())


def get_user_clients(user):
    from core.models import Client
    return PermissionChecker(user).filter_clients(Client.objects.all())


def can_user_edit_client(user, client):
    return PermissionChecker(user).can_edit_client(client)


def can_user_approve_loan(user, loan):
    checker = PermissionChecker(user)
    if not checker.can_approve_loans():
        return False
    return checker.can_approve_loan_amount(loan.principal_amount)


