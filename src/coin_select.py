"""Coin selection: Branch and Bound (exact match) → greedy fallback.

Strategy (mirrors Bitcoin Core):
  1. BnB: try to find a subset that sums *exactly* to payments + fee
     (no change needed → saves ~31 vbytes and avoids change overhead)
  2. Greedy fallback: largest UTXOs first until covered
"""
from src.fixture import FixtureError
from src.fee_calc import estimate_fee

MAX_BNB_TRIES = 1000   # search limit — fast even for 1000+ UTXOs
DUST = 546


# ── Branch and Bound ──────────────────────────────────────────────────────────

def _bnb(candidates, target, tries):
    """Recursive DFS to find subset summing exactly to target.

    candidates: list of UTXOs sorted largest-first
    target:     exact satoshi amount to match
    tries:      mutable [count] to enforce search limit
    Returns list of selected UTXOs or None.
    """
    if tries[0] > MAX_BNB_TRIES:
        return None
    if target == 0:
        return []
    if target < 0 or not candidates:
        return None

    tries[0] += 1

    utxo = candidates[0]
    rest = candidates[1:]
    remaining = sum(u['value_sats'] for u in candidates)

    if remaining < target:
        return None  # prune: can't reach target

    # Branch: include this UTXO
    result = _bnb(rest, target - utxo['value_sats'], tries)
    if result is not None:
        return [utxo] + result

    # Branch: skip this UTXO (only if remaining without it can still reach target)
    if remaining - utxo['value_sats'] >= target:
        return _bnb(rest, target, tries)

    return None


def _try_bnb(utxos, payments, fee_rate):
    """Try BnB to find an exact-match solution (no change output).

    Returns (selected, 'bnb') or None.
    """
    payment_sum = sum(p['value_sats'] for p in payments)
    candidates  = sorted(utxos, key=lambda u: u['value_sats'], reverse=True)

    # Estimate fee for a no-change tx with minimum inputs (1 input as baseline)
    # We search for target = payment_sum + fee(no_change)
    # Note: fee changes with input count, so we scan a few likely counts
    for n in range(1, min(len(candidates) + 1, 8)):
        sample = candidates[:n]
        fee_est, _ = estimate_fee(sample, payments, fee_rate, change_output=None)
        target = payment_sum + fee_est

        tries = [0]
        result = _bnb(candidates, target, tries)

        if result is not None:
            # Verify: recalculate fee with actual selected inputs
            actual_fee, _ = estimate_fee(result, payments, fee_rate, change_output=None)
            actual_target  = payment_sum + actual_fee
            actual_sum     = sum(u['value_sats'] for u in result)

            if actual_sum >= actual_target:
                return result, 'bnb'

    return None


# ── Greedy fallback ────────────────────────────────────────────────────────────

def _greedy(utxos, payments, fee_rate, max_inputs):
    """Greedy: add largest UTXOs first until sum covers payments + fee."""
    payment_sum   = sum(p['value_sats'] for p in payments)
    sorted_utxos  = sorted(utxos, key=lambda u: u['value_sats'], reverse=True)
    selected      = []

    for utxo in sorted_utxos:
        selected.append(utxo)

        if max_inputs is not None and len(selected) > max_inputs:
            raise FixtureError(
                'MAX_INPUTS_EXCEEDED',
                f'Cannot fund transaction within max_inputs={max_inputs}'
            )

        fee, _ = estimate_fee(selected, payments, fee_rate, change_output=None)
        if sum(u['value_sats'] for u in selected) >= payment_sum + fee:
            return selected, 'greedy'

    raise FixtureError('INSUFFICIENT_FUNDS', 'Not enough UTXOs to fund payments and fees')


# ── Public API ────────────────────────────────────────────────────────────────

def select_coins(utxos, payments, fee_rate, max_inputs=None):
    """Select coins using BnB first, greedy as fallback.

    Returns (selected_utxos, strategy_name).
    BnB finds exact-match solutions (no change needed) when possible.
    Greedy is used when BnB cannot find an exact match or max_inputs is set.
    """
    payment_sum = sum(p['value_sats'] for p in payments)
    total_available = sum(u['value_sats'] for u in utxos)

    # Quick check: enough funds at all?
    min_fee, _ = estimate_fee(utxos[:1] if utxos else [], payments, fee_rate)
    if total_available < payment_sum + min_fee:
        raise FixtureError('INSUFFICIENT_FUNDS', 'Not enough UTXOs to fund payments and fees')

    # Try BnB (skip if max_inputs is set — BnB may exceed it)
    if max_inputs is None:
        bnb_result = _try_bnb(utxos, payments, fee_rate)
        if bnb_result is not None:
            return bnb_result

    # Greedy fallback
    return _greedy(utxos, payments, fee_rate, max_inputs)
