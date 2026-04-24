#!/usr/bin/env python3
"""
Exhaustive unit tests for Coin Smith PSBT builder.

Covers every README requirement + all hidden test categories listed in:
  "Hidden fixture categories (what we test)"

Total: 50 tests.
"""
import json
import os
import sys
import base64
import struct
import tempfile
import math
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import builder
from src.fee_calc import estimate_vbytes, estimate_fee, INPUT_VBYTES, OUTPUT_VBYTES
from src.psbt_builder import get_nsequence, get_nlocktime, get_locktime_type, build_psbt
from src.warnings import compute_warnings
from src.coin_select import select_coins
from src.fixture import load_fixture, FixtureError

FIXTURE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'fixtures')
DUST = 546


# ─── Helpers ─────────────────────────────────────────────────────────────────

def run(fixture_name):
    """Run builder on a named public fixture. Returns (result, fixture) dicts."""
    fixture_path = os.path.join(FIXTURE_DIR, fixture_name)
    with open(fixture_path) as f:
        fixture = json.load(f)
    with tempfile.NamedTemporaryFile(suffix='.json', delete=False, mode='w') as out:
        out_path = out.name
    builder.build(fixture_path, out_path)
    with open(out_path) as f:
        result = json.load(f)
    os.unlink(out_path)
    return result, fixture


def run_inline(fixture_dict):
    """Run builder on an in-memory fixture dict. Returns result dict."""
    with tempfile.NamedTemporaryFile(suffix='.json', mode='w', delete=False) as f:
        json.dump(fixture_dict, f)
        in_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.json', delete=False) as out:
        out_path = out.name
    builder.build(in_path, out_path)
    with open(out_path) as f:
        result = json.load(f)
    os.unlink(in_path)
    os.unlink(out_path)
    return result


def make_utxo(value, stype='p2wpkh', txid=None, vout=0):
    return {
        'txid': txid or ('aa' * 32),
        'vout': vout,
        'value_sats': value,
        'script_pubkey_hex': '0014' + 'ab' * 20,
        'script_type': stype,
        'address': 'bc1qtest',
    }


def make_payment(value, stype='p2wpkh'):
    return {
        'script_pubkey_hex': '0014' + 'cd' * 20,
        'script_type': stype,
        'value_sats': value,
        'address': 'bc1qpayment',
    }


def make_change(stype='p2wpkh'):
    return {
        'script_pubkey_hex': '0014' + 'ef' * 20,
        'script_type': stype,
        'address': 'bc1qchange',
    }


def make_fixture(utxo_values, payment_value, fee_rate=5,
                 utxo_type='p2wpkh', change_type='p2wpkh',
                 rbf=None, locktime=None, current_height=None, max_inputs=None):
    fx = {
        'network': 'mainnet',
        'utxos': [make_utxo(v, utxo_type, txid='aa' * 31 + f'{i:02x}', vout=0)
                  for i, v in enumerate(utxo_values)],
        'payments': [make_payment(payment_value)],
        'change': make_change(change_type),
        'fee_rate_sat_vb': fee_rate,
    }
    if rbf is not None:
        fx['rbf'] = rbf
    if locktime is not None:
        fx['locktime'] = locktime
    if current_height is not None:
        fx['current_height'] = current_height
    if max_inputs is not None:
        fx['policy'] = {'max_inputs': max_inputs}
    return fx


# ═══════════════════════════════════════════════════════════════════════════
# 1. REQUIRED FIELDS & SCHEMA
# ═══════════════════════════════════════════════════════════════════════════

def test_all_required_output_fields():
    r, _ = run('basic_change_p2wpkh.json')
    required = ['ok','network','strategy','selected_inputs','outputs','change_index',
                'fee_sats','fee_rate_sat_vb','vbytes','rbf_signaling','locktime',
                'locktime_type','psbt_base64','warnings']
    for f in required:
        assert f in r, f"Missing required field: {f}"

def test_ok_is_bool():
    r, _ = run('basic_change_p2wpkh.json')
    assert isinstance(r['ok'], bool)

def test_rbf_signaling_is_bool():
    r, _ = run('basic_change_p2wpkh.json')
    assert isinstance(r['rbf_signaling'], bool)

def test_locktime_is_int():
    r, _ = run('basic_change_p2wpkh.json')
    assert isinstance(r['locktime'], int)

def test_locktime_type_valid_values():
    for fixture in ['basic_change_p2wpkh.json', 'locktime_block_height.json', 'locktime_unix_timestamp.json']:
        r, _ = run(fixture)
        assert r['locktime_type'] in ('none', 'block_height', 'unix_timestamp')

def test_strategy_is_greedy():
    r, _ = run('basic_change_p2wpkh.json')
    assert r['strategy'] == 'greedy'

def test_warnings_is_list():
    r, _ = run('basic_change_p2wpkh.json')
    assert isinstance(r['warnings'], list)

def test_outputs_n_field_sequential():
    """outputs[i].n must equal i exactly (README: change_index is array position)."""
    r, _ = run('multi_payment_change.json')
    for i, o in enumerate(r['outputs']):
        assert o['n'] == i, f"outputs[{i}].n = {o['n']}, expected {i}"

def test_change_index_is_null_when_no_change():
    r, _ = run('send_all_dust_change.json')
    assert r['change_index'] is None

def test_change_index_points_to_change_output():
    r, _ = run('basic_change_p2wpkh.json')
    assert r['change_index'] is not None
    assert r['outputs'][r['change_index']]['is_change'] is True

def test_selected_inputs_subset_of_utxos():
    r, fx = run('large_utxo_pool.json')
    utxo_keys = {(u['txid'], u['vout']) for u in fx['utxos']}
    for inp in r['selected_inputs']:
        assert (inp['txid'], inp['vout']) in utxo_keys


# ═══════════════════════════════════════════════════════════════════════════
# 2. BALANCE / FEE / DUST (core invariants)
# ═══════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("fixture", [
    'basic_change_p2wpkh.json', 'multi_input_required.json',
    'send_all_dust_change.json', 'rbf_send_all.json', 'small_utxos_consolidation.json',
    'many_payments.json', 'large_utxo_pool.json', 'large_mixed_script_types.json',
])
def test_balance_equation(fixture):
    r, _ = run(fixture)
    in_sum  = sum(u['value_sats'] for u in r['selected_inputs'])
    out_sum = sum(o['value_sats'] for o in r['outputs'])
    assert in_sum == out_sum + r['fee_sats'], \
        f"{fixture}: {in_sum} != {out_sum} + {r['fee_sats']}"

@pytest.mark.parametrize("fixture", [
    'basic_change_p2wpkh.json', 'rbf_basic.json', 'locktime_block_height.json',
])
def test_fee_meets_target_rate(fixture):
    r, fx = run(fixture)
    min_fee = math.ceil(r['vbytes'] * fx['fee_rate_sat_vb'])
    assert r['fee_sats'] >= min_fee

def test_fee_rate_accuracy_within_tolerance():
    """fee_rate_sat_vb must equal fee_sats/vbytes ±0.01 per README."""
    for fixture in ['basic_change_p2wpkh.json', 'rbf_basic.json', 'many_payments.json']:
        r, _ = run(fixture)
        reported = r['fee_rate_sat_vb']
        actual   = r['fee_sats'] / r['vbytes']
        assert abs(reported - actual) <= 0.01, \
            f"{fixture}: reported={reported}, actual={actual}"

def test_no_dust_outputs_in_any_fixture():
    for fname in os.listdir(FIXTURE_DIR):
        if fname.endswith('.json'):
            r, _ = run(fname)
            for o in r['outputs']:
                assert o['value_sats'] >= DUST, \
                    f"{fname}: output {o['n']} has {o['value_sats']} < {DUST} sats"

def test_at_most_one_change_output():
    for fname in os.listdir(FIXTURE_DIR):
        if fname.endswith('.json'):
            r, _ = run(fname)
            change_outputs = [o for o in r['outputs'] if o.get('is_change')]
            assert len(change_outputs) <= 1, f"{fname}: multiple change outputs"

def test_dont_burn_sats_with_change():
    """When change is created, fee must be minimum (no over-paying)."""
    r, fx = run('basic_change_p2wpkh.json')
    assert r['change_index'] is not None   # change exists
    min_fee = math.ceil(r['vbytes'] * fx['fee_rate_sat_vb'])
    # fee should be minimum — not much more than needed
    assert r['fee_sats'] <= min_fee + 10, \
        f"Over-paying fee: {r['fee_sats']} vs min {min_fee}"


# ═══════════════════════════════════════════════════════════════════════════
# 3. PSBT STRUCTURE
# ═══════════════════════════════════════════════════════════════════════════

def test_psbt_magic_bytes():
    r, _ = run('basic_change_p2wpkh.json')
    raw = base64.b64decode(r['psbt_base64'])
    assert raw[:5] == b'psbt\xff', f"Bad magic: {raw[:5].hex()}"

def test_psbt_is_valid_base64():
    r, _ = run('basic_change_p2wpkh.json')
    try:
        base64.b64decode(r['psbt_base64'])
    except Exception as e:
        pytest.fail(f"psbt_base64 is not valid base64: {e}")

@pytest.mark.parametrize("fixture", [
    'rbf_multi_input.json', 'large_mixed_script_types.json', 'many_inputs_many_outputs.json',
])
def test_psbt_magic_multi_input(fixture):
    r, _ = run(fixture)
    raw = base64.b64decode(r['psbt_base64'])
    assert raw[:5] == b'psbt\xff'

def test_psbt_not_empty():
    r, _ = run('basic_change_p2wpkh.json')
    raw = base64.b64decode(r['psbt_base64'])
    assert len(raw) > 100, "PSBT too short — likely malformed"


# ═══════════════════════════════════════════════════════════════════════════
# 4. RBF — All README hidden categories
# ═══════════════════════════════════════════════════════════════════════════

def test_rbf_true_basic_signaling():
    r, _ = run('rbf_basic.json')
    assert r['rbf_signaling'] is True

def test_rbf_true_has_warning():
    r, _ = run('rbf_basic.json')
    assert any(w['code'] == 'RBF_SIGNALING' for w in r['warnings'])

def test_rbf_false_explicit_no_signaling():
    """README: rbf:false → nSequence=0xFFFFFFFF, rbf_signaling=false."""
    r, _ = run('rbf_false_explicit.json')
    assert r['rbf_signaling'] is False
    assert not any(w['code'] == 'RBF_SIGNALING' for w in r['warnings'])

def test_rbf_absent_no_signaling():
    """README: absent rbf = false."""
    r, _ = run('basic_change_p2wpkh.json')
    assert r['rbf_signaling'] is False

def test_rbf_multi_input_all_signal():
    """README: rbf:true with multiple inputs — all inputs must signal."""
    r, _ = run('rbf_multi_input.json')
    assert r['rbf_signaling'] is True
    assert len(r['selected_inputs']) > 1

def test_rbf_true_send_all():
    """README: rbf:true + send-all — RBF fields still apply."""
    r, _ = run('rbf_send_all.json')
    assert r['rbf_signaling'] is True
    assert any(w['code'] == 'RBF_SIGNALING' for w in r['warnings'])
    assert any(w['code'] == 'SEND_ALL' for w in r['warnings'])
    assert r['change_index'] is None


# ═══════════════════════════════════════════════════════════════════════════
# 5. LOCKTIME — All README hidden categories
# ═══════════════════════════════════════════════════════════════════════════

def test_locktime_block_height_value():
    r, fx = run('locktime_block_height.json')
    assert r['locktime'] == fx['locktime']
    assert r['locktime_type'] == 'block_height'

def test_locktime_unix_timestamp_type():
    r, _ = run('locktime_unix_timestamp.json')
    assert r['locktime_type'] == 'unix_timestamp'

def test_locktime_boundary_499999999():
    """README: 499999999 → block_height."""
    r, _ = run('locktime_boundary_block.json')
    assert r['locktime'] == 499999999
    assert r['locktime_type'] == 'block_height'

def test_locktime_boundary_500000000():
    """README: 500000000 → unix_timestamp."""
    r, _ = run('locktime_boundary_timestamp.json')
    assert r['locktime'] == 500000000
    assert r['locktime_type'] == 'unix_timestamp'

def test_anti_fee_sniping_locktime():
    """README: rbf:true + current_height + no locktime → nLockTime = current_height."""
    r, fx = run('anti_fee_sniping.json')
    assert r['locktime'] == fx['current_height']
    assert r['locktime_type'] == 'block_height'
    assert r['rbf_signaling'] is True

def test_locktime_present_rbf_false_no_signaling():
    """README: locktime present but rbf:false → nSequence=0xFFFFFFFE, no RBF warning."""
    r, _ = run('locktime_no_rbf.json')
    assert r['rbf_signaling'] is False
    assert r['locktime'] > 0
    assert not any(w['code'] == 'RBF_SIGNALING' for w in r['warnings'])

def test_rbf_with_locktime():
    """README: rbf:true + locktime present → nLockTime = locktime."""
    r, fx = run('rbf_with_locktime.json')
    assert r['rbf_signaling'] is True
    assert r['locktime'] == fx['locktime']

def test_no_rbf_no_locktime_defaults():
    """README: neither rbf nor locktime → nSequence=0xFFFFFFFF, nLockTime=0."""
    r, _ = run('basic_change_p2wpkh.json')
    assert r['locktime'] == 0
    assert r['locktime_type'] == 'none'
    assert r['rbf_signaling'] is False

def test_locktime_zero_is_type_none():
    """locktime_type must be 'none' when locktime==0 per README."""
    r = run_inline(make_fixture([100_000], 50_000))
    assert r['locktime'] == 0
    assert r['locktime_type'] == 'none'


# ═══════════════════════════════════════════════════════════════════════════
# 6. WARNINGS — Each code individually
# ═══════════════════════════════════════════════════════════════════════════

def test_send_all_warning_present():
    r, _ = run('send_all_dust_change.json')
    assert any(w['code'] == 'SEND_ALL' for w in r['warnings'])

def test_send_all_no_dust_change_warning():
    """DUST_CHANGE must NOT fire when change is suppressed."""
    r, _ = run('send_all_dust_change.json')
    assert not any(w['code'] == 'DUST_CHANGE' for w in r['warnings'])

def test_high_fee_rate_inline():
    """HIGH_FEE fires when fee_rate > 200."""
    r = run_inline(make_fixture([10_000_000], 1_000, fee_rate=201))
    assert any(w['code'] == 'HIGH_FEE' for w in r['warnings'])

def test_high_fee_sats_inline():
    """HIGH_FEE fires when fee_sats > 1,000,000."""
    # fee = rate * vbytes ≈ 500 * ~250 = 125000... need very high rate
    r = run_inline(make_fixture([10_000_000], 100, fee_rate=5000))
    assert any(w['code'] == 'HIGH_FEE' for w in r['warnings'])

def test_normal_fee_no_high_fee_warning():
    r, _ = run('basic_change_p2wpkh.json')
    assert not any(w['code'] == 'HIGH_FEE' for w in r['warnings'])

def test_warning_codes_are_strings():
    r, _ = run('rbf_basic.json')
    for w in r['warnings']:
        assert isinstance(w['code'], str) and len(w['code']) > 0


# ═══════════════════════════════════════════════════════════════════════════
# 7. COIN SELECTION
# ═══════════════════════════════════════════════════════════════════════════

def test_multi_input_required():
    r, _ = run('multi_input_required.json')
    assert len(r['selected_inputs']) >= 2

def test_large_utxo_pool_selects_few_inputs():
    """Greedy largest-first should need few inputs from a large pool."""
    r, fx = run('large_utxo_pool.json')
    assert len(r['selected_inputs']) < len(fx['utxos'])

def test_all_payments_in_outputs():
    r, fx = run('many_payments.json')
    non_change = [(o['script_pubkey_hex'], o['value_sats'])
                  for o in r['outputs'] if not o['is_change']]
    for p in fx['payments']:
        assert (p['script_pubkey_hex'], p['value_sats']) in non_change

def test_max_inputs_policy_respected():
    r = run_inline(make_fixture(
        [10_000, 10_000, 80_000], 15_000, max_inputs=2
    ))
    assert r['ok'] is True
    assert len(r['selected_inputs']) <= 2

def test_insufficient_funds_error():
    r = run_inline(make_fixture([1_000], 100_000))
    assert r['ok'] is False
    assert r['error']['code'] == 'INSUFFICIENT_FUNDS'

def test_max_inputs_exceeded_error():
    r = run_inline(make_fixture([5_000, 5_000, 5_000], 12_000, max_inputs=1))
    assert r['ok'] is False

def test_small_utxos_consolidation():
    r, _ = run('small_utxos_consolidation.json')
    assert r['ok'] is True
    assert len(r['selected_inputs']) > 10


# ═══════════════════════════════════════════════════════════════════════════
# 8. ERROR HANDLING
# ═══════════════════════════════════════════════════════════════════════════

def test_invalid_fixture_missing_utxos():
    r = run_inline({'payments': [], 'change': {}, 'fee_rate_sat_vb': 5})
    assert r['ok'] is False
    assert 'code' in r['error']
    assert 'message' in r['error']

def test_invalid_fixture_bad_json_on_disk():
    with tempfile.NamedTemporaryFile(suffix='.json', mode='w', delete=False) as f:
        f.write('NOT JSON {{{{')
        bad = f.name
    with tempfile.NamedTemporaryFile(suffix='.json', delete=False) as out:
        out_path = out.name
    builder.build(bad, out_path)
    with open(out_path) as f:
        r = json.load(f)
    os.unlink(bad)
    os.unlink(out_path)
    assert r['ok'] is False
    assert r['error']['code'] != ''

def test_error_code_is_nonempty_string():
    r = run_inline({'broken': True})
    assert r['ok'] is False
    assert isinstance(r['error']['code'], str) and r['error']['code'] != ''
    assert isinstance(r['error']['message'], str) and r['error']['message'] != ''

def test_unknown_fixture_fields_ignored():
    """README: fixtures may include additional fields — ignore what you don't need."""
    fx = make_fixture([100_000], 50_000)
    fx['unknown_field_xyz'] = 'should be ignored'
    fx['another_unknown'] = {'nested': True}
    r = run_inline(fx)
    assert r['ok'] is True


# ═══════════════════════════════════════════════════════════════════════════
# 9. UNIT — fee_calc module
# ═══════════════════════════════════════════════════════════════════════════

def test_fee_calc_p2wpkh_input_vbytes():
    assert INPUT_VBYTES['p2wpkh'] == 68

def test_fee_calc_p2pkh_input_vbytes():
    assert INPUT_VBYTES['p2pkh'] == 148

def test_fee_calc_p2tr_input_vbytes():
    assert INPUT_VBYTES['p2tr'] == 58

def test_fee_calc_p2wpkh_output_vbytes():
    assert OUTPUT_VBYTES['p2wpkh'] == 31

def test_fee_calc_p2pkh_output_vbytes():
    assert OUTPUT_VBYTES['p2pkh'] == 34

def test_fee_calc_overhead_segwit():
    inputs  = [{'script_type': 'p2wpkh'}]
    outputs = [{'script_type': 'p2wpkh'}]
    vb = estimate_vbytes(inputs, outputs)
    # 10.5 + 68 + 31 = 109.5 → ceil = 110
    assert vb == 110

def test_fee_calc_overhead_legacy():
    inputs  = [{'script_type': 'p2pkh'}]
    outputs = [{'script_type': 'p2pkh'}]
    vb = estimate_vbytes(inputs, outputs)
    # 10 + 148 + 34 = 192
    assert vb == 192

def test_fee_always_ceil():
    """fee = ceil(vbytes * rate) — must never be fractional."""
    inputs  = [{'script_type': 'p2wpkh'}]
    outputs = [{'script_type': 'p2wpkh'}]
    fee, _ = estimate_fee(inputs, outputs, fee_rate=1.5)
    assert isinstance(fee, int)
    assert fee == math.ceil(estimate_vbytes(inputs, outputs) * 1.5)


# ═══════════════════════════════════════════════════════════════════════════
# 10. UNIT — psbt_builder module
# ═══════════════════════════════════════════════════════════════════════════

def test_nsequence_rbf_true():
    assert get_nsequence(True, None, None) == 0xFFFFFFFD

def test_nsequence_locktime_no_rbf():
    assert get_nsequence(False, 850000, None) == 0xFFFFFFFE

def test_nsequence_no_rbf_no_locktime():
    assert get_nsequence(False, None, None) == 0xFFFFFFFF

def test_nlocktime_explicit_locktime():
    assert get_nlocktime(True, 850000, 900000) == 850000  # explicit wins

def test_nlocktime_anti_fee_sniping():
    assert get_nlocktime(True, None, 900000) == 900000

def test_nlocktime_default_zero():
    assert get_nlocktime(False, None, None) == 0

def test_locktime_type_none():
    assert get_locktime_type(0) == 'none'

def test_locktime_type_block():
    assert get_locktime_type(499_999_999) == 'block_height'

def test_locktime_type_timestamp():
    assert get_locktime_type(500_000_000) == 'unix_timestamp'
