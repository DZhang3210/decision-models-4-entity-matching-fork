"""Small test: can PPLX v1.2 answer several questions in one Decisions request, and is it cheaper?

Three ways of asking about the same k record pairs (default k=5, Abt-Buy test set):

  pairwise  one request per pair, exactly as in the paper (protocol.state + protocol.prompt, one 'noul' question)
  batched   one request holding k unrelated pairs, one 'noul' question per pair
  select    one request holding one anchor record and k of its candidates, one 'noul' question per candidate

For select, the pairwise baseline is run on the same anchor/candidate pairs, so each multi-question
request is compared with pairwise on exactly the pairs it covers.

Reported per request: usage.input_tokens and usage.cost (OpenRouter credits), and the match probability
per pair. Nothing is sent without --run; the default is a dry run that prints the request bodies.

    python runners/pplx_batching_cost_test.py                # dry run, no API call, no cost
    python runners/pplx_batching_cost_test.py --run          # about 2k+2 requests, well under one cent
    python runners/pplx_batching_cost_test.py --run --k 8 --benchmark walmart-amazon

The key is read from OPENROUTER_API_KEY, or from .env or .secrets/source.env in the repo root.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/'src'))
from protocol import prompt, state  # noqa: E402  same record text and instruction as the paper

ENDPOINT = 'https://openrouter.ai/api/alpha/decisions'  # as in src/run.py
MODEL = 'perplexity/pplx-decider-v1.2'                    # the paper's PPLX; protocol.MODELS['pplx'] is still v1.1
ROUTING = {'only': ['perplexity'], 'allow_fallbacks': False}
CRITERIA = {'true': 'The records describe the same real-world entity.',
            'false': 'The records describe different real-world entities.'}


def key():
    for name in ['OPENROUTER_API_KEY', 'OPEN_ROUTER_API_KEY']:
        if os.environ.get(name):
            return os.environ[name]
    for path in [PROJECT/'.env', PROJECT/'.secrets/source.env']:
        if not path.exists():
            continue
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if line.startswith('export '):
                line = line[len('export '):]
            if '=' in line and not line.startswith('#'):
                name, value = line.split('=', 1)
                if name.strip() in ['OPENROUTER_API_KEY', 'OPEN_ROUTER_API_KEY']:
                    return value.strip().strip('"\'')
    raise SystemExit('No OPENROUTER_API_KEY found in the environment, .env or .secrets/source.env.')


def record_text(record):
    return '\n'.join(k + ': ' + json.dumps(v, ensure_ascii=False) for k, v in record.items())


def pick(cases, k):
    """k unrelated pairs (different left and right records, some matches) and one anchor with k candidates."""
    by_left = {}
    for c in cases:
        by_left.setdefault(c['entity_ids']['left'], []).append(c)
    # Anchor: the first left record (in file order) with at least k candidates including a match.
    anchor_cases = next(v[:k] for v in by_left.values()
                        if len(v) >= k and any(c['label'] for c in v[:k]))
    used = {c['entity_ids']['left'] for c in anchor_cases}
    unrelated, seen_right = [], set()
    want_matches = max(1, k // 3)
    for want_label in [1, 0]:
        for c in cases:
            n = sum(x['label'] == want_label for x in unrelated)
            if n >= (want_matches if want_label else k - want_matches):
                break
            ids = c['entity_ids']
            if c['label'] == want_label and ids['left'] not in used and ids['right'] not in seen_right:
                unrelated.append(c)
                used.add(ids['left'])
                seen_right.add(ids['right'])
    return unrelated, anchor_cases


def pairwise_body(case):
    return {'model': MODEL, 'provider': ROUTING, 'state': state(case, 'B0'),
            'questions': {'match': {'type': 'noul', 'instructions': prompt(case['benchmark'], 'B0'),
                                    'criteria': CRITERIA}}}


def batched_body(cases):
    text = '\n\n'.join(f'Pair {i}:\n' + state(c, 'B0') for i, c in enumerate(cases, 1))
    instruction = prompt(cases[0]['benchmark'], 'B0')
    return {'model': MODEL, 'provider': ROUTING, 'state': text,
            'questions': {f'pair{i}': {'type': 'noul', 'criteria': CRITERIA,
                                       'instructions': f'Consider only Pair {i}: Record A and Record B of Pair {i}. ' + instruction}
                          for i in range(1, len(cases)+1)}}


def select_body(cases):
    anchor = cases[0]['records']['left']
    text = 'Record A:\n' + record_text(anchor) + '\n\n' + '\n\n'.join(
        f'Candidate {i}:\n' + record_text(c['records']['right']) for i, c in enumerate(cases, 1))
    instruction = prompt(cases[0]['benchmark'], 'B0')
    return {'model': MODEL, 'provider': ROUTING, 'state': text,
            'questions': {f'cand{i}': {'type': 'noul', 'criteria': CRITERIA,
                                       'instructions': f'Compare Record A with Candidate {i} only (as Record B). ' + instruction}
                          for i in range(1, len(cases)+1)}}


def send(body, credential):
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), headers={
        'Authorization': 'Bearer ' + credential, 'Content-Type': 'application/json',
        'X-OpenRouter-Title': 'PPLX batching cost test'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f'HTTP {e.code}: {e.read().decode(errors="replace")[:1000]}')


def answers(data, names):
    """Probability per question name; None when a question was not answered (refusal, missing key)."""
    out = {}
    for n in names:
        a = data.get('answers', {}).get(n)
        out[n] = a.get('noul') if isinstance(a, dict) and a.get('type') == 'noul' else None
    return out


def usage(data):
    u = data.get('usage', {})
    return {'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'), 'cost': u.get('cost'),
            'model': data.get('model'), 'provider': data.get('provider')}


def total(rows, field):
    vals = [r[field] for r in rows]
    return None if any(v is None for v in vals) else sum(vals)


def compare(name, cases, multi_body, credential):
    print(f'\n=== {name}: {len(cases)} pairs ===')
    pair_rows = []
    for c in cases:
        data = send(pairwise_body(c), credential)
        p = answers(data, ['match'])['match']
        pair_rows.append({'pair_id': c['pair_id'], 'label': c['label'], 'p': p, **usage(data)})
    data = send(multi_body, credential)
    names = list(multi_body['questions'])
    probs = answers(data, names)
    multi = usage(data)
    print(f"{'pair':<24}{'label':>6}{'p pairwise':>12}{'p one call':>12}")
    for c, r, n in zip(cases, pair_rows, names):
        fmt = lambda v: f'{v:.3f}' if isinstance(v, (int, float)) else str(v)
        print(f"{c['pair_id'][:23]:<24}{c['label']:>6}{fmt(r['p']):>12}{fmt(probs[n]):>12}")
    pt, pc = total(pair_rows, 'input_tokens'), total(pair_rows, 'cost')
    print(f"\n{'':<24}{'input tokens':>14}{'cost':>14}")
    print(f"{'pairwise (' + str(len(cases)) + ' calls)':<24}{str(pt):>14}{str(pc):>14}")
    print(f"{'one call':<24}{str(multi['input_tokens']):>14}{str(multi['cost']):>14}")
    if pt and multi['input_tokens']:
        print(f"one call / pairwise: tokens {multi['input_tokens']/pt:.2f}"
              + (f", cost {multi['cost']/pc:.2f}" if pc and multi['cost'] is not None else ''))
    print('model/provider of the one call:', multi['model'], '/', multi['provider'])
    return {'pairwise': pair_rows, 'one_call': {**multi, 'answers': probs, 'pair_ids': [c['pair_id'] for c in cases]}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run', action='store_true', help='send the requests (otherwise dry run)')
    ap.add_argument('--k', type=int, default=5)
    ap.add_argument('--benchmark', default='abt-buy')
    args = ap.parse_args()

    cases = json.loads((PROJECT/'data'/args.benchmark/'test.json').read_text(encoding='utf-8'))
    unrelated, group = pick(cases, args.k)
    bodies = {'batched': batched_body(unrelated), 'select': select_body(group)}

    if not args.run:
        print('Dry run, nothing sent. Unrelated pairs:', [c['pair_id'] for c in unrelated])
        print('Anchor group:', [c['pair_id'] for c in group])
        for name, body in bodies.items():
            print(f'\n--- {name} request body ---\n' + json.dumps(body, indent=1, ensure_ascii=False)[:3000])
        print(f'\nWith --run: {len(unrelated)+len(group)} pairwise requests + 2 multi-question requests.')
        return

    credential = key()
    result = {'model': MODEL, 'benchmark': args.benchmark, 'k': args.k,
              'created_at': datetime.now(timezone.utc).isoformat(),
              'batched': compare('Batched unrelated pairs', unrelated, bodies['batched'], credential),
              'select': compare('Select: one anchor, k candidates', group, bodies['select'], credential)}
    out = PROJECT/'artifacts'/f'pplx_batching_cost_test_{datetime.now():%Y%m%d_%H%M%S}.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding='utf-8')
    print('\nSaved', out.relative_to(PROJECT))


if __name__ == '__main__':
    main()
