# Mission Lane QIF Importer

A small, offline Windows utility that converts Mission Lane credit card PDF statements into a single multi-account QIF file for Quicken Classic. No bank credentials, cloud processing, AI services, or automated clicks in Quicken are required.

Version: 1.1. Independently developed; not affiliated with Mission Lane, WebBank, or Quicken.

## Requirements

- Windows 11 (tested with Quicken Classic for Windows and Python 3.13).
- Python for Windows with Tkinter and the `.pyw` file association.
- `pdfplumber`: install once from PowerShell with `python -m pip install -r requirements.txt` (from the project folder).
- Original Mission Lane PDF statements containing selectable text. Image-only PDFs and unrecognized layouts are not supported.
- Two offline USD credit card accounts in Quicken named exactly `Mission Lane Gold` and `Mission Lane Silver`. Start with empty registers and zero-dollar opening balances. Supply the complete statement history from the first zero-opening-balance statement for each used card. A card with no statements can remain empty.

## First import

1. Back up the Quicken data file. Keep an independent backup of the source statements too.
2. Download statements from Mission Lane. If the browser proposes a text download, open the statement and use Print → Save as PDF. Ensure the PDF contains selectable text.
3. Put the PDFs in the project folder, next to `Update Quicken.pyw`. Do not put unrelated PDFs there.
4. Double-click `Update Quicken.pyw`. Confirm the initial setup and map each new masked card number to its Gold or Silver account. The utility validates transactions and statement continuity, creates `MissionLane_Import.qif`, moves validated PDFs into `Imported/Gold` or `Imported/Silver`, and displays expected closing balances and transaction counts.
5. **Open Quicken and load the correct data file first.** Double-click the generated QIF in Explorer. In Quicken's QIF Import dialog, leave the destination at `<All accounts>` and use the default options (Transactions and Special handling for transfers selected). Click Import once. The QIF includes the destination account names. Do not select an individual account for a multi-account batch.
6. Check the transaction counts and balances in both registers against the completion dialog, as of the indicated statement closing dates. The utility validates the statements, not the live Quicken registers.
7. Run `Update Quicken.pyw` again. Answer **Yes** only after verifying that the entire previous batch was imported correctly. The QIF is archived and the batch is recorded as confirmed.

If Quicken is closed when you double-click a QIF, it may launch into an unexpected restore/recovery flow rather than importing. Close that flow, open the intended Quicken data file normally, then open the QIF. Do not retry if the previous import might already have succeeded. Never delete an unexpected `.QDF` file without verifying which data file Quicken is using.

## Monthly workflow

Download new statement PDFs into the root folder, run `Update Quicken.pyw`, choose **Yes** for normal processing if prompted, and follow steps 5–7 above. If you prefer, defer the confirmation run until next month; the utility will resolve the outstanding batch before preparing another one.

- **Yes** at the pending-import prompt: confirm a fully verified import and archive the QIF.
- **No**: only when you are certain the previous batch was not imported at all; preserve or recover that QIF rather than generating another.
- **Cancel**: if the import was partial or its outcome is uncertain. Investigate the registers or restore a known-good backup before proceeding.

**Quicken does not deduplicate QIF imports in the tested configuration.** Import each QIF only once. The utility detects already-processed statements, but it cannot stop someone from opening an archived or pending QIF twice.

## Rebuild from Archive

Use this option only when both Mission Lane registers are empty except for zero-dollar opening balances. Back up Quicken first. Resolve any pending import and remove any new, unprocessed PDFs from the root temporarily. Run the launcher, choose **No** at the Choose operation dialog (Rebuild from Archive), and confirm the warning. The utility checks that the archived PDF contents match its confirmed history, then prepares a complete historical QIF for manual import and confirmation.

A rebuild requires the archive **and** `System/history.json` to agree. Keep both backed up. If history is lost, recover it from backup or use a fresh project folder with copies of all original PDFs and empty Quicken registers to start over. A rebuild reconstructs statement transactions, not manual edits, categories, linked transfers, or other Quicken data.

## Runtime folder layout

```text
MissionLane/
  Update Quicken.pyw
  README.md
  requirements.txt
  System/
    mission_lane_to_quicken.py
    quicken_statement_importer.py
    history.json          # generated; private
    importer.log          # generated; private
    instance.lock         # generated
  Imported/
    Gold/                 # archived PDF statements
    Silver/               # created when needed
    QIF/                  # confirmed import files
  MissionLane_Import.qif  # only while a batch awaits confirmation
  *.pdf                  # newly downloaded statements
```

The original parser also retains its standalone CSV export command, but the desktop workflow uses QIF. If the launcher association is missing, run `python .\System\quicken_statement_importer.py` from PowerShell as a fallback (a console may remain visible).

## Validation and recovery

- Decimal arithmetic checks opening balance, closing balance, credit/debit subtotals, fees, and interest against extracted activity.
- SHA-256 checks identify exact file duplicates and equivalent statement contents. The card suffix and statement closing date identify a billing cycle. Conflicting content for the same cycle stops the import.
- Billing periods must be contiguous; consecutive statement balances must agree. Repeated reference/date/amount fingerprints across statements for the same card are rejected when references exist. Reference-free rows are not deduplicated individually.
- A pending batch is journaled before publication. A missing pending QIF can be recovered when the operator confirms it was not previously imported. An unexpected or changed QIF stops processing.
- PDFs are archived after preparation, before the manual Quicken import. The pending state distinguishes prepared statements from confirmed imports. The completed QIF is archived after confirmation.
- `System/importer.log` records processing, warnings, errors, confirmation, and elapsed run time; it rotates automatically. The lock prevents concurrent instances of the utility on the same local filesystem.

## Privacy and limitations

The application processes files locally and makes no network calls. Installing Python dependencies requires a package download. A synced folder (OneDrive, Dropbox, etc.) may still upload your data through that separate application. PDFs, QIFs, logs, histories (including the pending QIF encoded in JSON), and Quicken backups contain sensitive information. Do not commit them to Git, attach them to public issues, or publish screenshots with real data. The provided `.gitignore` allows only the explicitly listed distribution files; review staged changes before every push. Use a separate clean clone for development and a separate private directory for actual imports.

Validated on real Gold statement history and synthetic Gold/Silver multi-account and incremental QIF tests. The Silver PDF layout has not yet been validated on a real Silver statement. Version 1.1's Windows launcher and historical import worked in user testing; the live archive rebuild test is still pending. Other issuers, operating systems, Quicken editions and regional settings are not certified. QIF import behavior may vary between Quicken releases. No automatic transfer matching or categorization is promised. Review totals and maintain backups; no warranty of accuracy is implied.

## License

License selection is pending before public release. Dependencies retain their respective licenses.
