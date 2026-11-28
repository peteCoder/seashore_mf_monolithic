"""
Management command to seed the Chart of Accounts entries the Asset
Inventory module needs.

Safe to re-run (get_or_create throughout) — unlike init_chart_of_accounts.py,
this does NOT support --reset and never touches existing accounts, since this
runs against a chart that's already live in production.

Usage:
    python manage.py seed_asset_inventory_coa
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import AccountType, AccountCategory, ChartOfAccounts


class Command(BaseCommand):
    help = 'Seed the Chart of Accounts entries needed by the Asset Inventory module'

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('\n=== Seeding Asset Inventory Chart of Accounts ===\n'))

        asset_type = AccountType.objects.get(name=AccountType.ASSET)
        income_type = AccountType.objects.get(name=AccountType.INCOME)
        expense_type = AccountType.objects.get(name=AccountType.EXPENSE)

        loan_cat = AccountCategory.objects.get(code_prefix='18')
        asset_other_cat = AccountCategory.objects.get(code_prefix='19')
        other_income_cat = AccountCategory.objects.get(code_prefix='42')

        cogs_cat, created = AccountCategory.objects.get_or_create(
            code_prefix='56',
            defaults={
                'name': 'Cost of Goods Sold',
                'account_type': expense_type,
                'description': 'Cost basis of assets sold or loaned out, kept separate from operating expenses',
            }
        )
        self.stdout.write(f"  [{'+' if created else '*'}] Category: 56 - Cost of Goods Sold")

        accounts = [
            {
                'gl_code': '1860',
                'account_name': 'Loan Receivable - Asset Loans',
                'account_type': asset_type,
                'account_category': loan_cat,
                'description': 'Principal receivable for asset-in-kind loans, kept separate from cash-loan receivables (1810)',
                'is_control_account': False,
                'allows_manual_entries': False,
            },
            {
                'gl_code': '1960',
                'account_name': 'Asset Inventory',
                'account_type': asset_type,
                'account_category': asset_other_cat,
                'description': 'Loanable/saleable assets held in stock, at cost. Only ever moved by system-posted entries.',
                'is_control_account': False,
                'allows_manual_entries': False,
            },
            {
                'gl_code': '4240',
                'account_name': 'Asset Sales Revenue',
                'account_type': income_type,
                'account_category': other_income_cat,
                'description': 'Revenue from outright sales of assets (not financed as a loan)',
                'is_control_account': False,
                'allows_manual_entries': False,
            },
            {
                'gl_code': '5600',
                'account_name': 'Cost of Assets Sold/Loaned',
                'account_type': expense_type,
                'account_category': cogs_cat,
                'description': 'Cost basis of assets removed from inventory via a sale',
                'is_control_account': False,
                'allows_manual_entries': False,
            },
        ]

        for account_data in accounts:
            account, created = ChartOfAccounts.objects.get_or_create(
                gl_code=account_data['gl_code'],
                defaults={
                    'account_name': account_data['account_name'],
                    'account_type': account_data['account_type'],
                    'account_category': account_data['account_category'],
                    'description': account_data['description'],
                    'is_control_account': account_data['is_control_account'],
                    'allows_manual_entries': account_data['allows_manual_entries'],
                    'currency': 'NGN',
                    'is_active': True,
                }
            )
            if created:
                self.stdout.write(f'  [+] Created: {account.gl_code} - {account.account_name}')
            else:
                self.stdout.write(f'  [*] Exists: {account.gl_code} - {account.account_name}')

        self.stdout.write(self.style.SUCCESS('\n[SUCCESS] Asset Inventory Chart of Accounts seeded.\n'))
