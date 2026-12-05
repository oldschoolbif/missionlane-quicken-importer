#!/usr/bin/env python3
"""Offline Mission Lane PDF -> multi-account QIF. No Quicken UI automation."""
import hashlib, json, logging, os, sys, tempfile, uuid, time
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from logging.handlers import RotatingFileHandler
from mission_lane_to_quicken import parse

ROOT = Path(__file__).resolve().parent.parent
NAMES = ('Mission Lane Gold', 'Mission Lane Silver')
OUTPUT = 'MissionLane_Import.qif'

def sha(data): return hashlib.sha256(data).hexdigest()
def filehash(p): return sha(p.read_bytes())
def atomic(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix='.write-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def record(s):
    rows = sorted([[r.trans.isoformat(), r.post.isoformat(), r.ref, r.payee, str(r.amount), r.section, r.foreign] for r in s.rows])
    r = dict(card=s.card, start=s.start.isoformat(), end=s.end.isoformat(), opening=str(s.totals['Previous Balance']), closing=str(s.totals['NEW BALANCE']), count=len(rows))
    r['fingerprint'] = sha(json.dumps([r,rows], sort_keys=True, ensure_ascii=False).encode())
    r['refs'] = [sha(json.dumps([x.ref,x.trans.isoformat(),str(x.amount)]).encode()) for x in s.rows if x.ref]
    return r

def check_refs(records):
    seen=set()
    for r in records:
        for ref in r['refs']:
            ident=(r['card'],ref)
            if ident in seen: raise ValueError('Repeated transaction reference across statements; review before import.')
            seen.add(ident)

def key(r): return r['card']+':'+r['end']
def validate(records):
    groups = defaultdict(list)
    for r in records: groups[r['card']].append(r)
    for card, group in groups.items():
        group.sort(key=lambda r:r['start'])
        if Decimal(group[0]['opening']) != 0:
            raise ValueError(f'Card {card}: first statement has a nonzero opening balance. Complete history starting at zero is required.')
        for a,b in zip(group,group[1:]):
            if (date.fromisoformat(b['start'])-date.fromisoformat(a['end'])).days != 1:
                raise ValueError(f'Card {card}: missing or overlapping billing period between {a["end"]} and {b["start"]}.')
            if Decimal(a['closing']) != Decimal(b['opening']):
                raise ValueError(f'Card {card}: adjacent balances disagree.')

def clean(s): return ' '.join(s.split())
def make_qif(entries, accounts):
    groups = defaultdict(list)
    for r,s in entries:
        groups[accounts[r['card']]].extend(s.rows)
    lines = []
    for name, rows in sorted(groups.items()):
        if not rows: continue
        lines += ['!Account','N'+name,'TCCard','^','!Type:CCard']
        for r in sorted(rows,key=lambda r:(r.trans,r.post)):
            memo = f'Posted {r.post:%m/%d/%Y}'
            if r.ref: memo += ' | Ref '+r.ref
            if r.foreign: memo += ' | '+r.foreign
            lines += ['D'+r.trans.strftime('%m/%d/%Y'),f'T{-r.amount:.2f}','P'+clean(r.payee),'M'+clean(memo),'^']
    return ('\r\n'.join(lines)+'\r\n').encode('cp1252') if lines else b''

class Engine:
    def __init__(self, root):
        self.root = Path(root); self.system=self.root/'System'; self.archive=self.root/'Imported'; self.output=self.root/OUTPUT
        self.system.mkdir(parents=True,exist_ok=True); self.statefile=self.system/'history.json'
        self.log = logging.getLogger('missionlane.'+str(self.root)); self.log.setLevel(logging.INFO); self.log.propagate=False
        if not self.log.handlers:
            h=RotatingFileHandler(self.system/'importer.log',maxBytes=500000,backupCount=3,encoding='utf-8'); h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s')); self.log.addHandler(h)
        if self.statefile.exists():
            self.state=json.loads(self.statefile.read_text(encoding='utf-8'))
            if self.state.get('version')!=3 or not all(k in self.state for k in ('accounts','imported','pending')): raise ValueError('Unrecognized history. Restore the correct history before proceeding.')
        else:
            if self.output.exists() or (self.archive.exists() and any(p.is_file() for p in self.archive.rglob('*'))): raise ValueError('Existing output or archive but no history. Restore history or move old files to a separate backup before starting fresh.')
            self.state=dict(version=3,accounts={},imported={},pending=None)
        if any(n not in NAMES for n in self.state['accounts'].values()) or len(set(self.state['accounts'].values()))!=len(self.state['accounts']): raise ValueError('Invalid account mappings in history.')
        self.started=time.monotonic(); self.log.info('Run started | version 1.1')
    def save(self): atomic(self.statefile, json.dumps(self.state,indent=2,ensure_ascii=True).encode())
    def archive_pdf(self, item):
        src=self.root/item['source']; dst=self.archive/item['target']
        existed=dst.exists()
        if existed:
            if filehash(dst)!=item['hash']: raise ValueError('Archive file hash mismatch; no source removed.')
        else:
            if not src.exists() or filehash(src)!=item['hash']: raise ValueError('Source PDF missing or changed; recover original PDF.')
            atomic(dst,src.read_bytes())
            if filehash(dst)!=item['hash']: raise ValueError('Archive verification failed.')
        if src.exists():
            if filehash(src)==item['hash']: src.unlink()
            else: self.log.info('Preserved newer PDF at original source name')
        self.log.info('%s PDF %s', 'Verified archive' if existed else 'Archived', item['target'])
    def archive_item(self,p,r):
        h=filehash(p); label=self.state['accounts'][r['card']].split()[-1]
        return dict(source=p.name,target=f'{label}/{r["end"]}_{h[:16]}.pdf',hash=h)
    def ensure_published(self, recover=False):
        p=self.state['pending']; data=bytes.fromhex(p['qif'])
        if self.output.exists():
            if filehash(self.output)!=sha(data): raise ValueError('Pending QIF was modified. Do not import; restore original file before proceeding.')
        elif recover:
            atomic(self.output,data); self.log.info('Published/recovered pending QIF')
        else: return False
        for item in p['pdfs']: self.archive_pdf(item)
        return True
    def confirm(self):
        p=self.state['pending']; data=bytes.fromhex(p['qif'])
        if self.output.exists() and filehash(self.output)!=sha(data): raise ValueError('Pending QIF changed. Resolve before confirming.')
        for item in p['pdfs']: self.archive_pdf(item)
        dst=self.archive/'QIF'/f'MissionLane_{p["id"]}.qif'
        if dst.exists() and filehash(dst)!=sha(data): raise ValueError('QIF archive conflict.')
        if not dst.exists(): atomic(dst,data)
        # Commit only after archive is durable. On interruption, the pending confirmation is repeated, not the import.
        self.state['imported'].update({key(r):r for r in p['records']})
        self.state['pending']=None
        # Remove root file before committing; if interrupted, pending state remains and requires explicit confirmation.
        if self.output.exists(): self.output.unlink()
        self.save(); self.log.info('Confirmed and archived batch %s',p['id'])
    def prepare(self, progress, choose):
        if self.state['pending'] or self.output.exists(): raise ValueError('Unresolved QIF. No new batch allowed.')
        paths=sorted(p for p in self.root.iterdir() if p.is_file() and p.suffix.lower()=='.pdf')
        entries={}; archives=[]; known=self.state['imported']; n=len(paths)
        for i,p in enumerate(paths,1):
            progress(i-1,max(1,n),f'Reading statement {i} of {n}...')
            try: s=parse(p)
            except Exception as e: raise ValueError(f'PDF {p.name}: {e}') from e
            r=record(s); k=key(r)
            if s.card not in self.state['accounts']:
                name=choose(s.card, [x for x in NAMES if x not in self.state['accounts'].values()])
                if not name: raise InterruptedError('Account mapping cancelled; nothing imported.')
                if name not in NAMES or name in self.state['accounts'].values(): raise ValueError('Invalid account mapping.')
                self.state['accounts'][s.card]=name; self.save()
            if k in known:
                if known[k]['fingerprint']!=r['fingerprint']: raise ValueError('Changed statement conflicts with imported history: '+k)
                self.log.info('Duplicate statement skipped: %s',k)
            elif k in entries:
                if entries[k][0]['fingerprint']!=r['fingerprint']: raise ValueError('Conflicting duplicate statements: '+k)
                self.log.info('Duplicate statement skipped: %s',k)
            else: entries[k]=(r,s)
            archives.append(self.archive_item(p,r)); self.log.info('Validated card %s ending %s: %d rows',s.card,r['end'],r['count'])
        progress(n,max(1,n),'Checking billing continuity and balances...')
        records=[v[0] for v in entries.values()]; validate(list(known.values())+records)
        # A repeated PDF is safe to archive only if its canonical statement was already confirmed.
        if not records:
            for item in archives: self.archive_pdf(item)
            self.log.info('No new statements'); return None
        # Do not add older statements to a confirmed chain or allow duplicate transaction references across cycles.
        for r in records:
            prior=[x for x in known.values() if x['card']==r['card']]
            if prior and r['start']<=max(x['end'] for x in prior): raise ValueError('New statement predates confirmed history.')
        if any('refs' not in r for r in known.values()):
            raise ValueError('Legacy history has no reference index. Restore all PDFs to root and start with empty Quicken registers, or retain version 1.0.')
        check_refs(list(known.values())+records)
        data=make_qif(list(entries.values()),self.state['accounts'])
        if not data:
            # Zero-activity statements need no Quicken import; validate and archive, then record them.
            self.state['imported'].update({key(r):r for r in records}); self.save()
            for item in archives: self.archive_pdf(item)
            self.log.info('Archived zero-activity statements'); return None
        p=dict(id=datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8],records=records,pdfs=archives,qif=data.hex())
        self.state['pending']=p; self.save() # Journal BEFORE making file available
        progress(n,max(1,n),'Writing QIF and archiving validated PDFs...')
        self.ensure_published(recover=True); self.log.info('Prepared batch %s, %d transactions',p['id'],sum(r['count'] for r in records)); return p
    def rebuild(self, progress):
        if self.state['pending'] or self.output.exists(): raise ValueError('Resolve the pending import before rebuilding.')
        if any(p.is_file() and p.suffix.lower()=='.pdf' for p in self.root.iterdir()):
            raise ValueError('New PDFs are in the root. Move them temporarily outside this folder or finish the normal import first.')
        paths=sorted(p for p in self.archive.rglob('*') if p.is_file() and p.suffix.lower()=='.pdf')
        entries={}
        for i,p in enumerate(paths,1):
            progress(i-1,max(1,len(paths)),f'Rebuilding: statement {i} of {len(paths)}...')
            s=parse(p); r=record(s); k=key(r)
            if s.card not in self.state['accounts']: raise ValueError('Unknown archived card; review archive.')
            if k in entries and entries[k][0]['fingerprint']!=r['fingerprint']: raise ValueError('Conflicting archived statements: '+k)
            entries[k]=(r,s)
        known=self.state['imported']
        if not entries: raise ValueError('No archived PDFs to rebuild.')
        if set(entries)!=set(known) or any(r['fingerprint']!=known[k]['fingerprint'] for k,(r,s) in entries.items()):
            raise ValueError('Archive does not exactly match confirmed history. Restore missing or changed statements before rebuilding.')
        records=[r for r,s in entries.values()]; validate(records); check_refs(records)
        data=make_qif(list(entries.values()),self.state['accounts'])
        if not data: self.log.info('Rebuild contains no transactions'); return None
        p=dict(id='REBUILD_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8],records=records,pdfs=[],qif=data.hex(),mode='rebuild')
        self.state['pending']=p; self.save()
        progress(len(paths),max(1,len(paths)),'Publishing rebuild QIF...')
        self.ensure_published(recover=True); self.log.info('Prepared rebuild %s, %d transactions',p['id'],sum(r['count'] for r in records)); return p
    def summary(self,p):
        groups=defaultdict(list)
        for r in p['records']: groups[r['card']].append(r)
        lines=[]
        for card,rs in sorted(groups.items()):
            last=max(rs,key=lambda r:r['end']); lines.append(f'{self.state["accounts"][card]}: {len(rs)} statement(s), {sum(r["count"] for r in rs)} transactions\nExpected register balance at {last["end"]}: ${-Decimal(last["closing"]):,.2f}')
        return '\n\n'.join(lines)

class App:
    def __init__(self,root,engine):
        self.win=root; self.e=engine; root.title('Update Quicken | Mission Lane'); root.geometry('520x170'); root.resizable(False,False); root.protocol('WM_DELETE_WINDOW',lambda:None)
        f=ttk.Frame(root,padding=18); f.pack(fill='both',expand=True)
        ttk.Label(f,text='Mission Lane statement importer',font=('Segoe UI',15,'bold')).pack(anchor='w')
        self.status=tk.StringVar(value='Starting...'); ttk.Label(f,textvariable=self.status,wraplength=480).pack(anchor='w',pady=12)
        self.bar=ttk.Progressbar(f,mode='determinate'); self.bar.pack(fill='x'); root.after(100,self.run)
    def progress(self,i,n,msg):
        self.status.set(msg); self.bar.configure(maximum=max(n,1),value=i); self.win.update_idletasks()
    def choose(self,card,available):
        if not available: raise ValueError('Unexpected third card suffix '+card)
        if len(available)==1:
            return available[0] if messagebox.askokcancel('Confirm account',f'Card ending {card}: map to {available[0]}?',parent=self.win) else None
        ans=messagebox.askyesnocancel('Identify card',f'Which card ends in {card}?\n\nYes = Gold\nNo = Silver\nCancel = stop',parent=self.win)
        return None if ans is None else NAMES[0 if ans else 1]
    def run(self):
        status='cancelled or pending'
        try:
            e=self.e
            if e.state['pending']:
                p=e.state['pending']; answer=messagebox.askyesnocancel('Previous QIF import', 'Did you successfully import the previous QIF into BOTH intended accounts (where applicable), and verify these balances?\n\n'+e.summary(p)+'\n\nYes: confirm and archive.\nNo: definitely NOT imported; retain/recover file.\nCancel: uncertain or partial import; stop and investigate.',parent=self.win)
                if answer is None: return
                if answer is False:
                    e.ensure_published(recover=True)
                    messagebox.showinfo('Pending import','No new batch created. Import MissionLane_Import.qif once, then run again.',parent=self.win); return
                e.confirm()
                # Confirmation run is deliberately normal, not a new rebuild.
                p=e.prepare(self.progress,self.choose)
                self.finish(p); status='success'; return
            if not e.state['imported'] and not e.state['accounts']:
                if not messagebox.askokcancel('Initial setup','Confirm both Quicken accounts exist with zero balances and NO previously imported transactions. Make a Quicken backup before importing. This fresh history assumes you are starting from zero.',parent=self.win): return
            rebuild=False
            if e.state['imported']:
                mode=messagebox.askyesnocancel('Choose operation','Yes = Process new statements (normal)\nNo = Rebuild from Archive (only after clearing both Quicken registers)\nCancel = Exit',parent=self.win)
                if mode is None: return
                rebuild=not mode
                if rebuild and not messagebox.askokcancel('Rebuild from Archive','WARNING: This will regenerate ALL confirmed transactions. Both Mission Lane registers must be empty except zero opening balances. Back up Quicken first. Importing into populated registers will duplicate transactions. Continue?',parent=self.win): return
            p=e.rebuild(self.progress) if rebuild else e.prepare(self.progress,self.choose)
            self.finish(p); status='success'
        except InterruptedError as ex: self.e.log.info('%s',ex)
        except Exception as ex:
            status='failed'; self.e.log.exception('Stopped safely'); messagebox.showerror('Stopped safely',str(ex)+'\n\nSee System/importer.log. Do not manually retry an uncertain Quicken import.',parent=self.win)
        finally:
            self.e.log.info('Run finished | %s | elapsed %.2fs (including dialogs)',status,time.monotonic()-self.e.started)
            self.win.destroy()
    def finish(self,p):
        self.progress(1,1,'Done!')
        if p: messagebox.showinfo('Done!',self.e.summary(p)+'\n\nAll statement balances reconciled.\nDouble-click MissionLane_Import.qif and click Import (All accounts, defaults). Import once only. Run this utility again after verifying the import.',parent=self.win)
        else: messagebox.showinfo('Done!','No new transactions to import. All available statements have been checked.',parent=self.win)

def main():
    # OS releases lock on exit, including abnormal termination.
    lockpath=ROOT/'System'/'instance.lock'; lockpath.parent.mkdir(exist_ok=True)
    with lockpath.open('a+b') as lock:
        lock.seek(0,2)
        if lock.tell()==0: lock.write(b'0'); lock.flush()
        lock.seek(0)
        win=tk.Tk(); win.withdraw()
        try:
            if os.name=='nt':
                import msvcrt; msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl; fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            messagebox.showerror('Already running','Another importer instance is running.',parent=win); win.destroy(); return 1
        try: engine=Engine(ROOT)
        except Exception as ex:
            messagebox.showerror('Cannot start',str(ex),parent=win); win.destroy(); return 1
        win.deiconify(); App(win,engine); win.mainloop()
    return 0

if __name__=='__main__': sys.exit(main())
