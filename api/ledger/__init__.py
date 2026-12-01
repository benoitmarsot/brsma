# Author: benoitmarsot

from accounts import ACCOUNTS_PATH


ACCOUNT_LEDGER_PATH = f"{ACCOUNTS_PATH}/{{account_id}}"
TRANSACTIONS_PATH = f"{ACCOUNT_LEDGER_PATH}/transactions"
