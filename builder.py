#!/usr/bin/env python3
"""Coin Smith — PSBT transaction builder entry point."""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.fixture import load_fixture, FixtureError
from src.fee_calc import estimate_fee
from src.coin_select import select_coins
from src.psbt_builder import (
    build_psbt, get_nsequence, get_nlocktime, get_locktime_type
)
from src.warnings import compute_warnings

DUST_THRESHOLD = 546  # satoshis


def write_error(output_path, code, message):
    """Write structured error JSON to the output file."""
    os.makedirs('out', exist_ok=True)
    with open(output_path, 'w') as f:
        json.dump({'ok': False, 'error': {'code': code, 'message': message}}, f)


def build(fixture_path, output_path):
    """Main build function. Returns exit code (0=success, 1=error)."""

    # ── Step 1: Parse fixture ─────────────────────────────────────────────────
    try:
        fx = load_fixture(fixture_path)
    except FixtureError as e:
        write_error(output_path, e.code, e.message)
        print(f'Error: {e.message}', file=sys.stderr)
        return 1

    utxos          = fx['utxos']
    payments       = fx['payments']
    change_tmpl    = fx['change']
    fee_rate       = fx['fee_rate_sat_vb']
    max_inputs     = fx.get('policy', {}).get('max_inputs')
    rbf            = fx.get('rbf', False)
    locktime_val   = fx.get('locktime')       # None if absent
    current_height = fx.get('current_height') # None if absent
    network        = fx.get('network', 'mainnet')

    # ── Step 2: Coin selection (BnB → greedy fallback) ────────────────────────
    try:
        selected, strategy = select_coins(utxos, payments, fee_rate, max_inputs)
    except FixtureError as e:
        write_error(output_path, e.code, e.message)
        print(f'Error: {e.message}', file=sys.stderr)
        return 1

    # ── Step 3: RBF / Locktime ────────────────────────────────────────────────
    nsequence     = get_nsequence(rbf, locktime_val, current_height)
    nlocktime     = get_nlocktime(rbf, locktime_val, current_height)
    locktime_type = get_locktime_type(nlocktime)
    rbf_signaling = (nsequence <= 0xFFFFFFFD)

    # ── Step 4: Two-pass fee/change boundary ──────────────────────────────────
    input_sum   = sum(u['value_sats'] for u in selected)
    payment_sum = sum(p['value_sats'] for p in payments)

    # First pass: fee with NO change output
    fee_no_change, vbytes_no_change = estimate_fee(selected, payments, fee_rate)
    leftover = input_sum - payment_sum - fee_no_change

    change_output = None
    fee_sats      = input_sum - payment_sum   # default: all leftover → fee (SEND_ALL)
    vbytes        = vbytes_no_change

    if leftover >= DUST_THRESHOLD:
        # Second pass: fee WITH a change output
        fee_with_change, vbytes_with_change = estimate_fee(
            selected, payments, fee_rate, change_output=change_tmpl
        )
        change_value = input_sum - payment_sum - fee_with_change

        if change_value >= DUST_THRESHOLD:
            # Change is worth creating — use minimum fee
            change_output = {
                'script_pubkey_hex': change_tmpl['script_pubkey_hex'],
                'script_type':       change_tmpl.get('script_type', 'p2wpkh'),
                'address':           change_tmpl.get('address', ''),
                'value_sats':        change_value,
            }
            fee_sats = fee_with_change
            vbytes   = vbytes_with_change
        # else: change is dust — absorb all leftover into fee (SEND_ALL)

    # ── Step 5: Build outputs list ────────────────────────────────────────────
    outputs = []
    for p in payments:
        outputs.append({
            'n':                 len(outputs),
            'value_sats':        p['value_sats'],
            'script_pubkey_hex': p['script_pubkey_hex'],
            'script_type':       p.get('script_type', 'p2wpkh'),
            'address':           p.get('address', ''),
            'is_change':         False,
        })

    change_index = None
    if change_output:
        change_index = len(outputs)
        outputs.append({
            'n':                 change_index,
            'value_sats':        change_output['value_sats'],
            'script_pubkey_hex': change_output['script_pubkey_hex'],
            'script_type':       change_output['script_type'],
            'address':           change_output.get('address', ''),
            'is_change':         True,
        })

    # ── Step 6: Build PSBT ────────────────────────────────────────────────────
    psbt_b64 = build_psbt(selected, outputs, nsequence, nlocktime)

    # ── Step 7: Compute warnings (using ACTUAL computed fee rate) ─────────────
    actual_fee_rate = round(fee_sats / vbytes, 8)
    warnings = compute_warnings(fee_sats, actual_fee_rate, change_output, rbf_signaling)

    # ── Step 8: Write JSON report ─────────────────────────────────────────────
    report = {
        'ok':              True,
        'network':         network,
        'strategy':        strategy,
        'selected_inputs': selected,
        'outputs':         outputs,
        'change_index':    change_index,
        'fee_sats':        fee_sats,
        'fee_rate_sat_vb': actual_fee_rate,
        'vbytes':          vbytes,
        'rbf_signaling':   rbf_signaling,
        'locktime':        nlocktime,
        'locktime_type':   locktime_type,
        'psbt_base64':     psbt_b64,
        'warnings':        warnings,
    }

    os.makedirs('out', exist_ok=True)
    with open(output_path, 'w') as f:
        json.dump(report, f, indent=2)

    return 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage: builder.py <fixture.json>', file=sys.stderr)
        sys.exit(1)

    fixture_path = sys.argv[1]
    fixture_name = os.path.basename(fixture_path)
    output_path  = os.path.join('out', fixture_name)

    sys.exit(build(fixture_path, output_path))
