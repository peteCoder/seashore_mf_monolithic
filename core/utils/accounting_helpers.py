"""
Accounting Helper Functions for Seashore Microfinance

This module provides utility functions for automatic journal entry creation
following double-entry bookkeeping principles.

Every financial transaction MUST create a corresponding journal entry to ensure:
- Complete audit trail
- Accurate financial reporting
- Balance sheet integrity
"""

import datetime as _dt
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
import logging

logger = logging.getLogger(__name__)


def validate_journal_balance(lines):
    """
    Validate that total debits equal total credits

    Args:
        lines: List of dicts with 'debit' and 'credit' keys

    Raises:
        ValidationError: If debits != credits
    """
    total_debits = sum(Decimal(str(line.get('debit', 0))) for line in lines)
    total_credits = sum(Decimal(str(line.get('credit', 0))) for line in lines)

    if total_debits != total_credits:
        raise ValidationError(
            f"Journal entry not balanced: Debits ₦{total_debits:,.2f} != Credits ₦{total_credits:,.2f}"
        )


def get_cash_account_for_branch(branch):
    """
    Get the primary cash account for a branch

    Args:
        branch: Branch object

    Returns:
        ChartOfAccounts: Cash In Hand account (1010) or branch-specific cash account
    """
    from core.models import ChartOfAccounts

    # Try to get branch-specific cash account first
    cash_account = ChartOfAccounts.objects.filter(
        gl_code='1010',
        branch=branch,
        is_active=True
    ).first()

    # Fall back to system-wide cash account
    if not cash_account:
        cash_account = ChartOfAccounts.objects.filter(
            gl_code='1010',
            branch__isnull=True,
            is_active=True
        ).first()

    if not cash_account:
        raise ValidationError("Cash account (1010) not found. Please initialize Chart of Accounts.")

    return cash_account


def get_inventory_account_for_branch(branch):
    """
    Get the GL account for assets held in stock (loanable/saleable inventory),
    mirroring get_cash_account_for_branch()'s branch-row-first, then
    system-wide-fallback resolution.

    Args:
        branch: Branch object

    Returns:
        ChartOfAccounts: Inventory account (1960) or branch-specific equivalent
    """
    from core.models import ChartOfAccounts

    inventory_account = ChartOfAccounts.objects.filter(
        gl_code='1960',
        branch=branch,
        is_active=True
    ).first()

    if not inventory_account:
        inventory_account = ChartOfAccounts.objects.filter(
            gl_code='1960',
            branch__isnull=True,
            is_active=True
        ).first()

    if not inventory_account:
        raise ValidationError(
            "Asset inventory account (1960) not found. Run seed_asset_inventory_coa."
        )

    return inventory_account


def get_savings_liability_account(product_type):
    """
    Map savings product type to liability account

    Args:
        product_type: 'regular', 'fixed', 'target' (voluntary), or 'children'

    Returns:
        ChartOfAccounts: Appropriate savings liability account
    """
    from core.models import ChartOfAccounts

    account_mapping = {
        'regular': '2010',       # Savings Deposits - Regular
        'fixed': '2020',         # Savings Deposits - Fixed
        'target': '2030',        # Savings Deposits - Voluntary
        'children': '2040',      # Savings Deposits - Children
        'group_savings': '2010', # Group Savings — maps to Regular until a dedicated GL is added
    }

    gl_code = account_mapping.get(product_type, '2010')  # Default to regular

    account = ChartOfAccounts.objects.filter(
        gl_code=gl_code,
        is_active=True
    ).first()

    if not account:
        raise ValidationError(f"Savings liability account ({gl_code}) not found.")

    return account


@transaction.atomic
def create_journal_entry(
    entry_type,
    transaction_date,
    branch,
    description,
    created_by,
    lines,
    transaction_obj=None,
    loan=None,
    savings_account=None,
    reference_number='',
    auto_post=True
):
    """
    Master function for creating journal entries with validation

    Args:
        entry_type: Type of journal entry (e.g., 'loan_disbursement', 'savings_deposit')
        transaction_date: Date of the transaction
        branch: Branch where transaction occurred
        description: Journal entry description
        created_by: User creating the entry
        lines: List of dicts with format:
               [{'account_code': '1010', 'debit': 1000.00, 'credit': 0, 'description': '...', 'client': client_obj}]
        transaction_obj: Related Transaction object (optional)
        loan: Related Loan object (optional)
        savings_account: Related SavingsAccount object (optional)
        reference_number: External reference (optional)
        auto_post: Auto-post for system-generated entries (default: True)

    Returns:
        JournalEntry: Created journal entry object

    Raises:
        ValidationError: If validation fails
    """
    from core.models import ChartOfAccounts, JournalEntry, JournalEntryLine

    # Normalise transaction_date: always store a date (not a datetime) in DateFields.
    # timezone.localdate() converts aware datetimes using the configured TIME_ZONE,
    # so we always record the *local* date even if the server runs in UTC.
    if isinstance(transaction_date, _dt.datetime):
        transaction_date = timezone.localdate(transaction_date)
    elif not isinstance(transaction_date, _dt.date):
        transaction_date = timezone.localdate()

    # Validate minimum lines
    if len(lines) < 2:
        raise ValidationError("Journal entry must have at least 2 lines")

    # Validate balance
    validate_journal_balance(lines)

    # Create journal entry header
    journal = JournalEntry.objects.create(
        entry_type=entry_type,
        transaction_date=transaction_date,
        branch=branch,
        description=description,
        reference_number=reference_number,
        created_by=created_by,
        transaction=transaction_obj,
        loan=loan,
        savings_account=savings_account,
        status='draft' if not auto_post else 'posted',
        posted_by=created_by if auto_post else None,
        posted_at=timezone.now() if auto_post else None,
        posting_date=transaction_date if auto_post else None
    )

    # Create journal entry lines
    for line_data in lines:
        # Get account
        account = ChartOfAccounts.objects.filter(
            gl_code=line_data['account_code'],
            is_active=True
        ).first()

        if not account:
            raise ValidationError(f"Account {line_data['account_code']} not found or inactive")

        # Validate only debit OR credit
        debit = Decimal(str(line_data.get('debit', 0)))
        credit = Decimal(str(line_data.get('credit', 0)))

        if debit > 0 and credit > 0:
            raise ValidationError("Line cannot have both debit and credit amounts")

        if debit == 0 and credit == 0:
            raise ValidationError("Line must have either debit or credit amount")

        # Create line
        JournalEntryLine.objects.create(
            journal_entry=journal,
            account=account,
            debit_amount=debit,
            credit_amount=credit,
            description=line_data.get('description', description),
            client=line_data.get('client')
        )

    logger.info(
        f"Journal entry created: {journal.journal_number} | "
        f"Type: {entry_type} | Amount: ₦{journal.get_total_debits():,.2f}"
    )

    return journal


def post_loan_disbursement_journal(
    loan, disbursed_by, transaction_obj=None,
    debit_account_code=None, credit_account_code=None,
):
    """
    Create journal entry for loan disbursement

    Journal Entry (default, cash loans):
        Dr  1810 Loan Receivable - Principal     xxx
            Cr  1010 Cash In Hand                    xxx

    Args:
        loan: Loan object
        disbursed_by: User who disbursed the loan
        transaction_obj: Related Transaction object (optional)
        debit_account_code: override for the receivable side (default '1810').
            Used for asset-in-kind disbursement (e.g. '1860' Loan Receivable -
            Asset Loans) so asset-loan receivables are distinguishable from
            cash-loan receivables in reports.
        credit_account_code: override for the funding side (default: the
            branch's cash account via get_cash_account_for_branch). Used for
            asset-in-kind disbursement to credit Inventory instead of Cash.

    Returns:
        JournalEntry: Created journal entry
    """
    debit_code = debit_account_code or '1810'
    credit_code = credit_account_code or get_cash_account_for_branch(loan.branch).gl_code

    lines = [
        {
            'account_code': debit_code,  # Loan Receivable - Principal
            'debit': loan.principal_amount,
            'credit': 0,
            'description': f"Loan disbursement to {loan.client.get_full_name()}",
            'client': loan.client
        },
        {
            'account_code': credit_code,  # Cash In Hand (or Inventory for asset loans)
            'debit': 0,
            'credit': loan.principal_amount,
            'description': f"Funds/assets disbursed for loan {loan.loan_number}",
            'client': loan.client
        }
    ]

    # Prefer the Transaction's date (already set to the manually-entered disbursement
    # date); fall back to loan.disbursement_date then today.
    if transaction_obj is not None:
        entry_date = transaction_obj.transaction_date
    else:
        entry_date = loan.disbursement_date or timezone.now()

    return create_journal_entry(
        entry_type='loan_disbursement',
        transaction_date=entry_date,
        branch=loan.branch,
        description=f"Loan Disbursement: {loan.loan_number}",
        created_by=disbursed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        loan=loan,
        reference_number=loan.loan_number,
        auto_post=True
    )


def post_loan_repayment_journal(
    loan,
    amount,
    principal_portion,
    interest_portion,
    processed_by,
    transaction_obj,
    accrued_interest_to_clear=Decimal('0.00'),
    principal_account_code=None,
    income_account_code=None,
):
    """
    Create journal entry for loan repayment.

    When interest has been previously accrued (Dr 1820 / Cr 4010), the
    incoming cash first clears that receivable (Cr 1820) rather than posting
    income again (Cr 4010).  Any interest above the accrued amount is new
    cash-basis income posted to 4010.

    Journal Entry (no prior accrual):
        Dr  1010 Cash In Hand                    [amount]
            Cr  1810 Loan Receivable - Principal     [principal]
            Cr  4010 Interest Income - Loans         [interest]

    Journal Entry (with prior accrual):
        Dr  1010 Cash In Hand                    [amount]
            Cr  1810 Loan Receivable - Principal     [principal]
            Cr  1820 Interest Receivable - Loans     [min(interest, accrued)]
            Cr  4010 Interest Income - Loans         [max(0, interest - accrued)]

    Args:
        loan: Loan object
        amount: Total repayment amount
        principal_portion: Principal component
        interest_portion: Interest component
        processed_by: User processing the repayment
        transaction_obj: Transaction object
        accrued_interest_to_clear: How much of interest_portion clears 1820
                                   (from loan.accrued_interest_balance)
        principal_account_code: override for the receivable side (default
            '1810'). Asset loans use '1860' (Loan Receivable - Asset Loans).
        income_account_code: override for the new-income side (default
            '4010'). Asset loans use '4030' (Interest Income - Asset Finance
            Loans) — an account already present in the seeded chart.

    Returns:
        JournalEntry: Created journal entry
    """
    cash_account = get_cash_account_for_branch(loan.branch)
    principal_code = principal_account_code or '1810'
    income_code = income_account_code or '4010'

    # Split the interest between clearing the receivable and new income
    clear_receivable = min(
        Decimal(str(interest_portion)),
        Decimal(str(accrued_interest_to_clear))
    )
    new_income = Decimal(str(interest_portion)) - clear_receivable

    lines = [
        {
            'account_code': cash_account.gl_code,
            'debit': amount,
            'credit': 0,
            'description': f"Loan repayment from {loan.client.get_full_name()}",
            'client': loan.client,
        }
    ]

    if principal_portion > 0:
        lines.append({
            'account_code': principal_code,   # Loan Receivable - Principal
            'debit': 0,
            'credit': principal_portion,
            'description': f"Principal repayment for loan {loan.loan_number}",
            'client': loan.client,
        })

    # Clear previously-accrued interest (avoids double-counting in 4010)
    if clear_receivable > 0:
        lines.append({
            'account_code': '1820',   # Interest Receivable - Loans
            'debit': 0,
            'credit': clear_receivable,
            'description': (
                f"Clearing accrued interest receivable for loan {loan.loan_number}"
            ),
            'client': loan.client,
        })

    # Any remaining interest is new cash-basis income
    if new_income > 0:
        lines.append({
            'account_code': income_code,   # Interest Income - Loans
            'debit': 0,
            'credit': new_income,
            'description': f"Interest income from loan {loan.loan_number}",
            'client': loan.client,
        })

    return create_journal_entry(
        entry_type='loan_repayment',
        transaction_date=transaction_obj.transaction_date,
        branch=loan.branch,
        description=f"Loan Repayment: {loan.loan_number}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        loan=loan,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True,
    )


def post_savings_deposit_journal(
    savings_account,
    amount,
    processed_by,
    transaction_obj
):
    """
    Create journal entry for savings deposit

    Journal Entry:
        Dr  1010 Cash In Hand                    xxx
            Cr  20xx Savings Deposits - [Type]      xxx

    Args:
        savings_account: SavingsAccount object
        amount: Deposit amount
        processed_by: User processing the deposit
        transaction_obj: Transaction object

    Returns:
        JournalEntry: Created journal entry
    """
    cash_account = get_cash_account_for_branch(savings_account.branch)
    savings_liability = get_savings_liability_account(
        savings_account.savings_product.product_type
    )

    lines = [
        {
            'account_code': cash_account.gl_code,  # Cash In Hand
            'debit': amount,
            'credit': 0,
            'description': f"Savings deposit from {savings_account.client.get_full_name()}",
            'client': savings_account.client
        },
        {
            'account_code': savings_liability.gl_code,  # Savings Deposits - [Type]
            'debit': 0,
            'credit': amount,
            'description': f"Deposit to account {savings_account.account_number}",
            'client': savings_account.client
        }
    ]

    return create_journal_entry(
        entry_type='savings_deposit',
        transaction_date=transaction_obj.transaction_date,
        branch=savings_account.branch,
        description=f"Savings Deposit: {savings_account.account_number}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        savings_account=savings_account,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True
    )


def post_savings_withdrawal_journal(
    savings_account,
    amount,
    processed_by,
    transaction_obj
):
    """
    Create journal entry for savings withdrawal

    Journal Entry:
        Dr  20xx Savings Deposits - [Type]      xxx
            Cr  1010 Cash In Hand                   xxx

    Args:
        savings_account: SavingsAccount object
        amount: Withdrawal amount
        processed_by: User processing the withdrawal
        transaction_obj: Transaction object

    Returns:
        JournalEntry: Created journal entry
    """
    cash_account = get_cash_account_for_branch(savings_account.branch)
    savings_liability = get_savings_liability_account(
        savings_account.savings_product.product_type
    )

    lines = [
        {
            'account_code': savings_liability.gl_code,  # Savings Deposits - [Type]
            'debit': amount,
            'credit': 0,
            'description': f"Withdrawal from account {savings_account.account_number}",
            'client': savings_account.client
        },
        {
            'account_code': cash_account.gl_code,  # Cash In Hand
            'debit': 0,
            'credit': amount,
            'description': f"Cash paid to {savings_account.client.get_full_name()}",
            'client': savings_account.client
        }
    ]

    return create_journal_entry(
        entry_type='savings_withdrawal',
        transaction_date=transaction_obj.transaction_date,
        branch=savings_account.branch,
        description=f"Savings Withdrawal: {savings_account.account_number}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        savings_account=savings_account,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True
    )


def post_loan_upfront_fees_journal(loan, processed_by, transaction_obj):
    """
    Create a compound journal entry for all loan upfront fees collected at once.

    Journal Entry:
        Dr  1010 Cash In Hand                    [total_upfront_fees]
            Cr  4150 Risk Premium Income          [risk_premium_fee]
            Cr  4150 RP Income                    [rp_income_fee]
            Cr  4160 Tech Fee Income              [tech_fee]
            Cr  4120 Loan Form Fee Income         [loan_form_fee]
            Cr  4165 Loan Maintenance Fee Income  [loan_maintenance_fee]
            Cr  4190 Admin Fee Income             [admin_fee]

    Args:
        loan: Loan object (must have fee breakdown fields populated)
        processed_by: User who collected the fees
        transaction_obj: The Transaction object created in pay_fees()

    Returns:
        JournalEntry: Created journal entry
    """
    if loan.total_upfront_fees <= Decimal('0.00'):
        return None

    cash_account = get_cash_account_for_branch(loan.branch)

    lines = [
        {
            'account_code': cash_account.gl_code,
            'debit': loan.total_upfront_fees,
            'credit': 0,
            'description': f"Upfront fees collected for loan {loan.loan_number}",
            'client': loan.client,
        }
    ]

    maintenance_fee = getattr(loan, 'loan_maintenance_fee', Decimal('0.00')) or Decimal('0.00')
    admin_fee = getattr(loan, 'admin_fee', Decimal('0.00')) or Decimal('0.00')
    fee_credit_lines = [
        ('4150', loan.risk_premium_fee, 'Risk premium fee'),
        ('4150', loan.rp_income_fee,    'RP income fee'),
        ('4160', loan.tech_fee,         'Technology fee'),
        ('4120', loan.loan_form_fee,    'Loan form fee'),
        ('4165', maintenance_fee,       'Loan maintenance fee'),
        ('4190', admin_fee,             'Admin fee'),
    ]

    for account_code, amount, description in fee_credit_lines:
        if amount and amount > Decimal('0.00'):
            lines.append({
                'account_code': account_code,
                'debit': 0,
                'credit': amount,
                'description': f"{description} for loan {loan.loan_number}",
                'client': loan.client,
            })

    # Guard: only proceed if we have at least one credit line
    if len(lines) < 2:
        return None

    return create_journal_entry(
        entry_type='fee_collection',
        transaction_date=transaction_obj.transaction_date,
        branch=loan.branch,
        description=f"Upfront Fees: {loan.loan_number}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        loan=loan,
        reference_number=loan.loan_number,
        auto_post=True,
    )


def post_fee_collection_journal(
    fee_type,
    amount,
    client,
    branch,
    processed_by,
    transaction_obj
):
    """
    Create journal entry for fee collection

    Journal Entry:
        Dr  1010 Cash In Hand                    xxx
            Cr  41xx Fee Income (varies by type)    xxx

    Args:
        fee_type: Type of fee (e.g., 'registration_fee', 'loan_insurance_fee')
        amount: Fee amount
        client: Client object
        branch: Branch object
        processed_by: User processing the fee
        transaction_obj: Transaction object

    Returns:
        JournalEntry: Created journal entry
    """
    # Map fee types to income accounts
    fee_account_mapping = {
        'registration_fee':    '4110',
        'id_card_fee':         '4112',
        'membership_card_fee': '4114',
        'loan_form_fee':       '4120',
        'loan_insurance_fee':  '4130',
        'processing_fee':      '4140',
        'risk_premium':        '4150',
        'tech_fee':            '4160',
        'late_payment_fee':    '4170',
    }

    income_account_code = fee_account_mapping.get(fee_type, '4110')  # Default to registration
    cash_account = get_cash_account_for_branch(branch)

    lines = [
        {
            'account_code': cash_account.gl_code,  # Cash In Hand
            'debit': amount,
            'credit': 0,
            'description': f"{fee_type.replace('_', ' ').title()} from {client.get_full_name()}",
            'client': client
        },
        {
            'account_code': income_account_code,  # Fee Income
            'debit': 0,
            'credit': amount,
            'description': f"{fee_type.replace('_', ' ').title()} income",
            'client': client
        }
    ]

    return create_journal_entry(
        entry_type='fee_collection',
        transaction_date=transaction_obj.transaction_date,
        branch=branch,
        description=f"Fee Collection: {fee_type.replace('_', ' ').title()}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True
    )


def post_savings_interest_journal(
    savings_account,
    interest_amount,
    processed_by,
    transaction_obj,
    posting_date=None,
):
    """
    Create journal entry when savings interest is credited to an account.

    Journal Entry:
        Dr  5010 Interest Expense - Savings     [interest_amount]
            Cr  20xx Savings Deposits - [Type]   [interest_amount]

    Args:
        savings_account: SavingsAccount object
        interest_amount: Interest being credited (Decimal)
        processed_by: User who ran the job
        transaction_obj: Transaction created by post_interest()
        posting_date: Override date (default: today)

    Returns:
        JournalEntry
    """
    from django.utils import timezone as tz

    savings_liability = get_savings_liability_account(
        savings_account.savings_product.product_type
    )

    date = posting_date or tz.now().date()

    lines = [
        {
            'account_code': '5010',            # Interest Expense - Savings
            'debit': interest_amount,
            'credit': 0,
            'description': (
                f"Interest expense for savings account {savings_account.account_number}"
            ),
            'client': savings_account.client,
        },
        {
            'account_code': savings_liability.gl_code,  # Savings Deposits - [Type]
            'debit': 0,
            'credit': interest_amount,
            'description': (
                f"Interest credited to {savings_account.account_number}"
            ),
            'client': savings_account.client,
        },
    ]

    return create_journal_entry(
        entry_type='interest_credit',
        transaction_date=date,
        branch=savings_account.branch,
        description=f"Savings Interest: {savings_account.account_number}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        savings_account=savings_account,
        reference_number=transaction_obj.transaction_ref if transaction_obj else '',
        auto_post=True,
    )


def post_loan_interest_accrual_journal(
    loan,
    accrued_interest,
    processed_by,
    accrual_reference,
    accrual_date=None,
):
    """
    Post month-end interest accrual for a loan.

    Records interest that has been earned but not yet received (accrual basis).

    Journal Entry:
        Dr  1820 Interest Receivable - Loans    [accrued_interest]
            Cr  4010 Interest Income - Loans     [accrued_interest]

    Args:
        loan: Loan object
        accrued_interest: Amount accrued this period (Decimal)
        processed_by: User who ran the job
        accrual_reference: Unique ref to prevent duplicate postings (e.g. 'ACCRUAL-2026-02')
        accrual_date: Date of accrual (default: today)

    Returns:
        JournalEntry
    """
    from django.utils import timezone as tz

    date = accrual_date or tz.now().date()

    lines = [
        {
            'account_code': '1820',   # Interest Receivable - Loans
            'debit': accrued_interest,
            'credit': 0,
            'description': f"Accrued interest on loan {loan.loan_number}",
            'client': loan.client,
        },
        {
            'account_code': '4010',   # Interest Income - Loans
            'debit': 0,
            'credit': accrued_interest,
            'description': f"Interest income accrual for loan {loan.loan_number}",
            'client': loan.client,
        },
    ]

    return create_journal_entry(
        entry_type='interest_accrual',
        transaction_date=date,
        branch=loan.branch,
        description=f"Interest Accrual: {loan.loan_number} [{accrual_reference}]",
        created_by=processed_by,
        lines=lines,
        loan=loan,
        reference_number=f"{accrual_reference}-{loan.loan_number}",
        auto_post=True,
    )


def post_group_savings_withdrawal_journal(
    group_savings_account,
    amount,
    processed_by,
    transaction_obj,
):
    """
    Create journal entry for a group savings withdrawal.

    Journal Entry:
        Dr  20xx  Savings Deposits - [Type]     xxx   (reduce liability)
            Cr  1010  Cash In Hand              xxx   (money leaves)
    """
    cash_account = get_cash_account_for_branch(group_savings_account.branch)
    savings_liability = get_savings_liability_account(
        group_savings_account.savings_product.product_type
    )

    group_name = group_savings_account.group.name

    lines = [
        {
            'account_code': savings_liability.gl_code,
            'debit': amount,
            'credit': 0,
            'description': f"Group savings withdrawal — {group_savings_account.account_number}",
        },
        {
            'account_code': cash_account.gl_code,
            'debit': 0,
            'credit': amount,
            'description': f"Cash paid out for group savings withdrawal — {group_name}",
        },
    ]

    return create_journal_entry(
        entry_type='savings_withdrawal',
        transaction_date=transaction_obj.transaction_date,
        branch=group_savings_account.branch,
        description=f"Group Savings Withdrawal: {group_savings_account.account_number} — {group_name}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True,
    )


def post_group_savings_deposit_journal(
    group_savings_account,
    amount,
    processed_by,
    transaction_obj,
):
    """
    Create journal entry for a group savings deposit.

    Journal Entry:
        Dr  1010  Cash In Hand                  xxx
            Cr  20xx  Savings Deposits - [Type]     xxx
    """
    cash_account = get_cash_account_for_branch(group_savings_account.branch)
    savings_liability = get_savings_liability_account(
        group_savings_account.savings_product.product_type
    )

    group_name = group_savings_account.group.name

    lines = [
        {
            'account_code': cash_account.gl_code,
            'debit': amount,
            'credit': 0,
            'description': f"Group savings deposit — {group_name}",
        },
        {
            'account_code': savings_liability.gl_code,
            'debit': 0,
            'credit': amount,
            'description': f"Credit to group savings account {group_savings_account.account_number}",
        },
    ]

    return create_journal_entry(
        entry_type='savings_deposit',
        transaction_date=transaction_obj.transaction_date,
        branch=group_savings_account.branch,
        description=f"Group Savings Deposit: {group_savings_account.account_number} — {group_name}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        reference_number=transaction_obj.transaction_ref,
        auto_post=True,
    )


def post_asset_sale_journal(sale, processed_by, transaction_obj):
    """
    Create journal entry for an outright asset sale (no loan, no interest).

    Two linked entries in one journal (revenue side + cost side):
        Dr  1010  Cash In Hand                xxx  (sale price)
            Cr  4240  Asset Sales Revenue          xxx
        Dr  5600  Cost of Assets Sold/Loaned  yyy  (cost basis)
            Cr  1960  Asset Inventory             yyy
    """
    cash_account = get_cash_account_for_branch(sale.branch)
    inventory_account = get_inventory_account_for_branch(sale.branch)
    cost_basis = sale.asset.unit_cost * sale.quantity

    lines = [
        {
            'account_code': cash_account.gl_code,
            'debit': sale.total_amount,
            'credit': 0,
            'description': f"Cash received for asset sale {sale.sale_ref}",
            'client': sale.client,
        },
        {
            'account_code': '4240',  # Asset Sales Revenue
            'debit': 0,
            'credit': sale.total_amount,
            'description': f"Asset sale — {sale.asset.name} x{sale.quantity}",
            'client': sale.client,
        },
        {
            'account_code': '5600',  # Cost of Assets Sold/Loaned
            'debit': cost_basis,
            'credit': 0,
            'description': f"Cost of assets sold — {sale.asset.name} x{sale.quantity}",
            'client': sale.client,
        },
        {
            'account_code': inventory_account.gl_code,
            'debit': 0,
            'credit': cost_basis,
            'description': f"Inventory reduced — {sale.asset.name} x{sale.quantity}",
            'client': sale.client,
        },
    ]

    return create_journal_entry(
        entry_type='asset_sale',
        transaction_date=transaction_obj.transaction_date,
        branch=sale.branch,
        description=f"Asset Sale: {sale.sale_ref} — {sale.asset.name} x{sale.quantity}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        reference_number=sale.sale_ref,
        auto_post=True,
    )


def post_asset_restock_journal(restock, processed_by, transaction_obj):
    """
    Create journal entry for asset stock intake (purchase).

    Journal Entry:
        Dr  1960  Asset Inventory              xxx
            Cr  1010  Cash In Hand                 xxx   (payment_method != on_credit)
            Cr  2910  Accounts Payable              xxx   (payment_method == on_credit)
    """
    inventory_account = get_inventory_account_for_branch(restock.branch)

    if restock.payment_method == 'on_credit':
        funding_code = '2910'  # Accounts Payable
        funding_desc = f"Accounts payable for asset restock {restock.restock_ref}"
    else:
        funding_code = get_cash_account_for_branch(restock.branch).gl_code
        funding_desc = f"Cash paid for asset restock {restock.restock_ref}"

    lines = [
        {
            'account_code': inventory_account.gl_code,
            'debit': restock.total_cost,
            'credit': 0,
            'description': f"Asset restock — {restock.asset.name} x{restock.quantity}",
        },
        {
            'account_code': funding_code,
            'debit': 0,
            'credit': restock.total_cost,
            'description': funding_desc,
        },
    ]

    return create_journal_entry(
        entry_type='asset_restock',
        transaction_date=transaction_obj.transaction_date,
        branch=restock.branch,
        description=f"Asset Restock: {restock.restock_ref} — {restock.asset.name} x{restock.quantity}",
        created_by=processed_by,
        lines=lines,
        transaction_obj=transaction_obj,
        reference_number=restock.restock_ref,
        auto_post=True,
    )
