"""
Seashore Microfinance - Complete Models Package
================================================

This file imports and exposes all models for Django.
"""

# First, import base classes and utilities
from .base import (
    BaseModel,
    AuditedModel, 
    ApprovalWorkflowMixin,
    StatusTrackingMixin
)

# Import all models from the consolidated models module
from .all_models import (

    # Constants
    LOAN_TYPE_CHOICES,
    REPAYMENT_FREQUENCY_MAP,
    MONTHLY_INTEREST_RATE,
    LOAN_FORM_FEE,
    CLIENT_REGISTRATION_FEE,
    CLIENT_REGISTRATION_FEE_BREAKDOWN,


    # Core Models
    Branch,
    User,
    UserManager,
    ClientGroup,
    GroupMembershipRequest,
    Client,

    # Product Models
    LoanProduct,
    SavingsProduct,
    
    # Account Models
    SavingsAccount,
    Loan,
    LoanRepaymentPosting,

    # Transaction & Accounting
    Transaction,
    AccountType,
    AccountCategory,
    ChartOfAccounts,
    JournalEntry,
    JournalEntryLine,
    
    # Supporting Models
    Notification,
    Guarantor,
    NextOfKin,
    Collateral,
    AssignmentRequest,
    LoanRepaymentSchedule,
    LoanPenalty,


    FollowUpTask,
    PaymentPromise,
    LoanRestructureRequest,

    GroupCollectionSession,
    GroupCollectionItem,
    GroupSavingsCollectionItem,
    GroupSavingsCollectionSession,

    GroupCombinedSession,
    GroupCombinedLoanItem,
    GroupCombinedSavingsItem,

    GroupSavingsAccount,
    GroupSavingsPosting,
    GroupSavingsPostingItem,
    GroupSavingsWithdrawal,

    SavingsDepositPosting,
    SavingsWithdrawalPosting,

    # Financial Operations
    BankReconciliation,
    BankStatementLine,
    LoanInsuranceClaim,
    InterBranchTransfer,

    # Configuration
    PublicHoliday,

    # Communications
    VoiceCallLog,

    # Asset Inventory
    AssetCatalogItem,
    AssetStock,
    AssetLoanItem,
    AssetSale,
    AssetRestock,
)

__all__ = [
    # Base Classes
    'BaseModel',
    'AuditedModel',
    'ApprovalWorkflowMixin',
    'StatusTrackingMixin',
    
    # Core Models
    'Branch',
    'User',
    'UserManager',
    'ClientGroup',
    'GroupMembershipRequest',
    'Client',

    # Product Models
    'LoanProduct',
    'SavingsProduct',
    
    # Account Models
    'SavingsAccount',
    'Loan',
    'LoanRepaymentPosting',

    # Transaction & Accounting
    'Transaction',
    'AccountType',
    'AccountCategory',
    'ChartOfAccounts',
    'JournalEntry',
    'JournalEntryLine',
    
    # Supporting Models
    'Notification',
    'Guarantor',
    'NextOfKin',
    'Collateral',
    'AssignmentRequest',
    'LoanRepaymentSchedule',
    'LoanPenalty',

    'SavingsDepositPosting',
    'SavingsWithdrawalPosting',
    
    # Constants
    'LOAN_TYPE_CHOICES',
    'REPAYMENT_FREQUENCY_MAP',
    'MONTHLY_INTEREST_RATE',
    'LOAN_FORM_FEE',
    'CLIENT_REGISTRATION_FEE',
    'CLIENT_REGISTRATION_FEE_BREAKDOWN',


    'FollowUpTask',
    'PaymentPromise',
    'LoanRestructureRequest',


    'GroupCollectionSession',
    'GroupCollectionItem',
    'GroupSavingsCollectionItem',
    'GroupSavingsCollectionSession',

    'GroupCombinedSession',
    'GroupCombinedLoanItem',
    'GroupCombinedSavingsItem',

    'GroupSavingsAccount',
    'GroupSavingsPosting',
    'GroupSavingsPostingItem',
    'GroupSavingsWithdrawal',

    # Financial Operations
    'BankReconciliation',
    'BankStatementLine',
    'LoanInsuranceClaim',
    'InterBranchTransfer',

    # Configuration
    'PublicHoliday',

    # Communications
    'VoiceCallLog',

    # Asset Inventory
    'AssetCatalogItem',
    'AssetStock',
    'AssetLoanItem',
    'AssetSale',
    'AssetRestock',
]













