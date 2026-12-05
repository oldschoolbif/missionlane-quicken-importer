#!/usr/bin/env python3
"""Local Mission Lane PDF -> Quicken Classic Windows CSV converter.
No network access, credentials, telemetry or external AI calls in this script.
Install pdfplumber once: py -m pip install pdfplumber
Run: py mission_lane_to_quicken.py "C:\\Statements" --out "C:\\QuickenImports"
"""
import argparse
import csv
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pdfplumber

MONEY = r'[-+]?\s*\$?\s*\d[\d,]*\.\d{2}'
ROW = re.compile(r'^(\d{1,2}/\d{1,2})\s+(\d{1,2}/\d{1,2})\s+(.+?)\s+(' + MONEY + r')$')
REF = re.compile(r'^(\d{15,}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}(?:-[0-9a-fA-F]{12})?)\s+(.+)$')
PERIOD = re.compile(r'([A-Za-z]+\s+\d{1,2},\s*\d{4})\s*[-–]\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})')
HEADER = ('Date', 'Payee', 'FI Payee', 'Amount', 'Debit/Credit', 'Category', 'Account', 'Tag', 'Memo', 'Chknum')
LABELS = ('Previous Balance', 'Payments', 'Other Credits', 'Other Debits', 'Purchases', 'Cash Advances', 'Fees Charged', 'Interest Charged', 'NEW BALANCE')
ZERO = Decimal('0.00')


def money(value):
    return Decimal(re.sub(r'[\s$,]', '', value))


def short_date(value, latest):
    month, day = map(int, value.split('/'))
    for year in (latest.year, latest.year - 1):
        try:
            result = date(year, month, day)
        except ValueError:
            continue
        if result <= latest:
            return result
    raise ValueError(f'Cannot resolve date {value}')


@dataclass
class Transaction:
    trans: date
    post: date
    ref: str
    payee: str
    amount: Decimal  # statement convention: charges positive
    section: str
    foreign: str = ''


@dataclass
class Statement:
    card: str
    start: date
    end: date
    totals: dict
    rows: list


def parse(path):
    with pdfplumber.open(path) as pdf:
        pages = [p.extract_text(x_tolerance=0.6) or '' for p in pdf.pages]
    if not pages or not pages[0].strip():
        raise ValueError('No readable PDF text; OCR/image-only statements not supported')
    first = pages[0]
    acct = re.search(r'Account\s*Number:\s*(?:[#*Xx]\s*){4,}(\d{4})\b', first, re.I)
    period = PERIOD.search(first)
    if not acct or not period:
        raise ValueError('Masked account number or billing period not recognized')
    start, end = [datetime.strptime(x, '%B %d, %Y').date() for x in period.groups()]
    if not 0 <= (end - start).days <= 45:
        raise ValueError('Unexpected billing period')
    totals = {}
    for label in LABELS:
        match = re.search(r'^' + re.escape(label) + r'\s+(' + MONEY + r')(?=\s|$)', first, re.M)
        if not match:
            raise ValueError(f'Missing summary field: {label}')
        totals[label] = money(match.group(1))
    rows, section = [], None
    found_header = False
    for page in pages[1:]:
        active = False
        for line in page.splitlines():
            line = line.strip()
            if re.match(r'^Trans\s+Date\s+Post\s+Date\s+Reference\s+Number', line, re.I):
                active = found_header = True
                continue
            if not active:
                continue
            if re.search(r'Totals\s+Year-to-Date|Interest\s+Charge\s+Calculation', line, re.I):
                break
            if line in ('Payments, Adjustments and Other', 'Purchases', 'Cash Advances', 'Other Debits', 'Fees', 'Interest Charged'):
                section = line
                continue
            if line.startswith('TOTAL '):
                section = None
                continue
            if re.match(r'^(?:MX\s|[A-Z]{2}\s+[\d,]+\.\d{2}\s+[A-Z]{3}\s+@)', line):
                if not rows:
                    raise ValueError('Foreign currency detail has no preceding transaction')
                rows[-1].foreign = line
                continue
            if not re.match(r'^\d{1,2}/\d{1,2}\s+\d{1,2}/\d{1,2}\b', line):
                continue
            match = ROW.fullmatch(line)
            if not match or not section:
                raise ValueError('Unrecognized transaction row or section')
            trans_raw, post_raw, description, amount_raw = match.groups()
            post = short_date(post_raw, end)
            trans = short_date(trans_raw, post)
            if not start <= post <= end:
                raise ValueError('Posting date outside billing period')
            ref_match = REF.match(description)
            ref, payee = ref_match.groups() if ref_match else ('', description)
            if not ref and section not in ('Fees', 'Interest Charged'):
                raise ValueError('Missing or unrecognized transaction reference')
            rows.append(Transaction(trans, post, ref, payee, money(amount_raw), section))
    if not found_header:
        raise ValueError('Transaction table header not found')
    expected = totals['NEW BALANCE'] - totals['Previous Balance']
    activity = sum((totals[k] for k in LABELS[1:-1]), ZERO)
    actual = sum((r.amount for r in rows), ZERO)
    if actual != expected or activity != expected:
        raise ValueError(f'Balance reconciliation failed: extracted {actual:.2f}, expected {expected:.2f}')
    credits = sum((r.amount for r in rows if r.amount < 0), ZERO)
    debits = sum((r.amount for r in rows if r.amount > 0), ZERO)
    summary_credits = totals['Payments'] + totals['Other Credits']
    summary_debits = sum((totals[k] for k in ('Other Debits','Purchases','Cash Advances','Fees Charged','Interest Charged')), ZERO)
    if credits != summary_credits or debits != summary_debits:
        raise ValueError('Credit/debit subtotal reconciliation failed')
    for section, label in [('Fees','Fees Charged'), ('Interest Charged','Interest Charged')]:
        if sum((r.amount for r in rows if r.section == section), ZERO) != totals[label]:
            raise ValueError(f'{section} subtotal reconciliation failed')
    return Statement(acct.group(1), start, end, totals, rows)


def write_csv(path, statement, name):
    with path.open('x', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for row in sorted(statement.rows, key=lambda r: (r.trans, r.post)):
            memo = f'Posted {row.post:%m/%d/%Y}'
            if row.ref:
                memo += f'; Ref {row.ref}'
            if row.foreign:
                memo += f'; {row.foreign}'
            writer.writerow([row.trans.strftime('%m/%d/%Y'), row.payee, '', f'{-row.amount:.2f}', '', '', name, '', memo, ''])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source', type=Path, help='A PDF or folder of Mission Lane PDFs (non-recursive)')
    ap.add_argument('--out', type=Path, help='CSV output directory; defaults to quicken_csv beside inputs')
    ap.add_argument('--account', action='append', default=[], metavar='LAST4=QUICKEN NAME', help='Optional exact Quicken account name; repeat for each card')
    args = ap.parse_args()
    names = {}
    for item in args.account:
        key, sep, value = item.partition('=')
        if not sep or not re.fullmatch(r'\d{4}', key) or not value.strip():
            ap.error('--account must be LAST4=QUICKEN NAME')
        names[key] = value.strip()
    source = args.source
    paths = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() == '.pdf') if source.is_dir() else [source]
    if not paths:
        ap.error('No PDF files found')
    out = args.out or (source if source.is_dir() else source.parent) / 'quicken_csv'
    statements = []
    for path in paths:
        try:
            statements.append((path, parse(path)))
        except Exception as exc:
            print(f'ERROR: {path.name}: {exc}', file=sys.stderr)
            return 1
    by_card = defaultdict(list)
    for _, stmt in statements:
        by_card[stmt.card].append(stmt)
    if len({names.get(card, f'Mission Lane {card}') for card in by_card}) != len(by_card):
        ap.error('Different card suffixes must map to distinct Quicken accounts')
    for card, group in by_card.items():
        group.sort(key=lambda s: s.start)
        for prev, cur in zip(group, group[1:]):
            if cur.start <= prev.end:
                print(f'ERROR: overlapping/duplicate statements for card {card}; no output written', file=sys.stderr)
                return 1
            if (cur.start - prev.end).days == 1 and cur.totals['Previous Balance'] != prev.totals['NEW BALANCE']:
                print(f'ERROR: adjacent balances do not match for card {card}', file=sys.stderr)
                return 1
            if (cur.start - prev.end).days > 1:
                print(f'WARNING: billing period gap for card {card}; check for missing statements')
    targets = [(out / f'mission_lane_{s.card}_{s.end.isoformat()}.csv', s) for _, s in statements]
    if any(p.exists() for p, _ in targets):
        print('ERROR: output already exists. No files overwritten; do not reimport prior CSVs.', file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for path, stmt in targets:
        write_csv(path, stmt, names.get(stmt.card, f'Mission Lane {stmt.card}'))
        print(f'PASS: {path.name}: {len(stmt.rows)} transactions; balance reconciliation exact')
    for card, group in by_card.items():
        print(f'Card {card}: earliest statement opening balance owed {group[0].totals["Previous Balance"]:.2f} as of the start of {group[0].start.isoformat()}')
    print('Import each CSV only once. Quicken CSV imports do not detect duplicates.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
