"""Fixture parsing and validation for Coin Smith."""
import json


class FixtureError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message


def load_fixture(path):
    """Load and validate a fixture JSON file. Returns the fixture dict."""
    try:
        with open(path, 'r') as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise FixtureError('INVALID_FIXTURE', f'Invalid JSON: {e}')
    except OSError as e:
        raise FixtureError('FILE_NOT_FOUND', f'Cannot read file: {e}')

    # Required top-level fields
    for field in ('utxos', 'payments', 'change', 'fee_rate_sat_vb'):
        if field not in data:
            raise FixtureError('INVALID_FIXTURE', f'Missing required field: {field}')

    # Validate UTXOs
    if not isinstance(data['utxos'], list) or not data['utxos']:
        raise FixtureError('INVALID_FIXTURE', 'utxos must be a non-empty list')
    for u in data['utxos']:
        for f in ('txid', 'vout', 'value_sats', 'script_pubkey_hex', 'script_type'):
            if f not in u:
                raise FixtureError('INVALID_FIXTURE', f'UTXO missing field: {f}')
        if not isinstance(u['value_sats'], (int, float)) or u['value_sats'] < 0:
            raise FixtureError('INVALID_FIXTURE', 'UTXO value_sats must be non-negative')
        u['value_sats'] = int(u['value_sats'])  # coerce float (50000.0 → 50000)

    # Validate payments
    if not isinstance(data['payments'], list) or not data['payments']:
        raise FixtureError('INVALID_FIXTURE', 'payments must be a non-empty list')
    for p in data['payments']:
        for f in ('script_pubkey_hex', 'value_sats'):
            if f not in p:
                raise FixtureError('INVALID_FIXTURE', f'Payment missing field: {f}')
        if not isinstance(p['value_sats'], (int, float)) or p['value_sats'] <= 0:
            raise FixtureError('INVALID_FIXTURE', 'Payment value_sats must be positive')
        p['value_sats'] = int(p['value_sats'])  # coerce float

    # Validate change template
    if 'script_pubkey_hex' not in data['change']:
        raise FixtureError('INVALID_FIXTURE', 'change missing script_pubkey_hex')

    # Validate fee rate
    if not isinstance(data['fee_rate_sat_vb'], (int, float)) or data['fee_rate_sat_vb'] <= 0:
        raise FixtureError('INVALID_FIXTURE', 'fee_rate_sat_vb must be a positive number')

    return data
