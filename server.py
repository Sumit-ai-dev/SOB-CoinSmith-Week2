#!/usr/bin/env python3
"""Coin Smith — minimal Flask web server."""
import os
import sys
import json
import tempfile

from flask import Flask, request, jsonify, send_from_directory

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import builder

app = Flask(__name__, static_folder='static')


@app.route('/api/health')
def health():
    return jsonify({'ok': True})


@app.route('/api/build', methods=['POST'])
def build():
    data = request.get_json(force=True, silent=True)
    if data is None:
        return jsonify({'ok': False, 'error': {'code': 'INVALID_JSON', 'message': 'Request body must be JSON'}}), 400

    with tempfile.NamedTemporaryFile(suffix='.json', mode='w', delete=False) as f:
        json.dump(data, f)
        in_path = f.name

    out_path = in_path + '.out.json'
    builder.build(in_path, out_path)

    with open(out_path) as f:
        result = json.load(f)

    os.unlink(in_path)
    os.unlink(out_path)

    status = 200 if result.get('ok') else 400
    return jsonify(result), status


@app.route('/')
def index():
    return send_from_directory('static', 'index.html')


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 3000))
    app.run(host='0.0.0.0', port=port, debug=False)
