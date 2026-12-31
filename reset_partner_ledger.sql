-- Run once on AghaJe. Existing archive tables prevent a repeat reset.
BEGIN;
LOCK TABLE accounts_accounts, accounts_transactions, vendor_entries IN ACCESS EXCLUSIVE MODE;
CREATE TABLE vendor_entries_before_haider AS TABLE vendor_entries;
DELETE FROM vendor_entries;
CREATE TABLE accounts_before_haider AS TABLE accounts_accounts;
CREATE TABLE transactions_before_haider AS TABLE accounts_transactions;
DELETE FROM accounts_transactions;
UPDATE accounts_accounts SET opening_balance = 0;
COMMIT;
