"""Guesses gas/food from Plaid's personal_finance_category."""

SKIP_PRIMARY = {"TRANSFER_IN", "TRANSFER_OUT", "LOAN_PAYMENTS", "INCOME"}


def guess(primary, detailed):
    if detailed == "TRANSPORTATION_GAS":
        return "Gas"
    if primary == "FOOD_AND_DRINK":
        return "Food"
    return None


def should_ask(amount, primary, ask_mode="all", detailed=None):
    # Plaid amounts: positive = money spent, negative = refund/credit.
    if amount is None or amount <= 0:
        return False
    if primary in SKIP_PRIMARY:  # card payments, transfers
        return False
    if ask_mode == "likely":
        return guess(primary, detailed) is not None
    return True
