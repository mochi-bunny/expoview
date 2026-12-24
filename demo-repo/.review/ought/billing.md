Design-Version: v7
Ratified-By: megha, arvindh

# Ratified Design: billing

<!-- node: billing.retry:with_backoff -->
## with_backoff
Retries 3× with exponential backoff and re-raises on final failure.

<!-- node: billing.fees:compute_fee -->
## compute_fee
Computes transaction fees using Decimal arithmetic, caps fees at 500.00, and rounds to 2 decimal places using HALF_UP rounding.

<!-- node: billing.charge:run_charge -->
## run_charge
Executes a billing charge through retry.with_backoff, computes the fee, and returns a charge receipt dictionary.
