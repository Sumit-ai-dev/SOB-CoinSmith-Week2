"""Warning code logic for Coin Smith."""

DUST_THRESHOLD = 546  # satoshis


def compute_warnings(fee_sats, fee_rate_sat_vb, change_output, rbf_signaling):
    """Return list of warning dicts based on transaction properties.

    Rules (from README):
    - HIGH_FEE: fee_sats > 1,000,000 OR fee_rate > 200
    - SEND_ALL: no change output created
    - DUST_CHANGE: change output EXISTS but value < 546 sats
    - RBF_SIGNALING: rbf_signaling is true
    """
    warnings = []

    if fee_sats > 1_000_000 or fee_rate_sat_vb > 200:
        warnings.append({'code': 'HIGH_FEE'})

    if change_output is None:
        warnings.append({'code': 'SEND_ALL'})
    elif change_output.get('value_sats', 0) < DUST_THRESHOLD:
        # Change output exists but is dust (edge case — shouldn't happen with two-pass logic)
        warnings.append({'code': 'DUST_CHANGE'})

    if rbf_signaling:
        warnings.append({'code': 'RBF_SIGNALING'})

    return warnings
