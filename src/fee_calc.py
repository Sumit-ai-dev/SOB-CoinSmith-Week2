"""vbytes estimator for Bitcoin transactions (Bitcoin Optech values)."""
import math

# Per-input vbytes (worst-case, assumes DER signature max size)
# Source: https://bitcoinops.org/en/tools/calc-size
INPUT_VBYTES = {
    'p2wpkh':      68,
    'p2pkh':       148,
    'p2sh-p2wpkh': 91,
    'p2wsh':       105,
    'p2tr':        58,
}

# Per-output vbytes
OUTPUT_VBYTES = {
    'p2wpkh':      31,
    'p2pkh':       34,
    'p2sh-p2wpkh': 32,
    'p2wsh':       43,
    'p2tr':        43,
}

SEGWIT_TYPES = {'p2wpkh', 'p2sh-p2wpkh', 'p2wsh', 'p2tr'}


def estimate_vbytes(inputs, payment_outputs, change_output=None):
    """Estimate transaction size in vbytes.

    overhead: 10 vbytes base + 0.5 if any segwit input (marker/flag bytes)
    """
    has_segwit = any(i.get('script_type', 'p2wpkh') in SEGWIT_TYPES for i in inputs)
    overhead = 10.5 if has_segwit else 10.0

    in_vb = sum(INPUT_VBYTES.get(i.get('script_type', 'p2pkh'), 148) for i in inputs)
    out_vb = sum(OUTPUT_VBYTES.get(o.get('script_type', 'p2wpkh'), 34) for o in payment_outputs)

    if change_output:
        out_vb += OUTPUT_VBYTES.get(change_output.get('script_type', 'p2wpkh'), 34)

    return math.ceil(overhead + in_vb + out_vb)


def estimate_fee(inputs, payment_outputs, fee_rate, change_output=None):
    """Return (fee_sats, vbytes)."""
    vbytes = estimate_vbytes(inputs, payment_outputs, change_output)
    fee = math.ceil(vbytes * fee_rate)
    return fee, vbytes
