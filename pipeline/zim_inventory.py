#!/usr/bin/env python3
"""zim_inventory.py <dir> <out.tsv> <budget_s> -- per-ZIM capabilities via libzim (resumable).
Columns: file, title, language, articles, entries, has_fulltext_index, has_title_index, has_main_entry, uuid, error"""
import sys,os,time,glob
from libzim.reader import Archive
d,out,budget=sys.argv[1],sys.argv[2],float(sys.argv[3]); t0=time.time()
done=set()
if os.path.exists(out): done={l.split('\t')[0] for l in open(out)}
files=sorted(glob.glob(os.path.join(d,'*.zim'))+glob.glob(os.path.join(d,'maps','*.zim')))
left=0
for f in files:
    n=os.path.basename(f)
    if n in done: continue
    if time.time()-t0>budget: left+=1; continue
    try:
        a=Archive(f)
        def md(k):
            try: return a.get_metadata(k).decode('utf-8','replace').replace('\t',' ').replace('\n',' ')[:80]
            except Exception: return ''
        row=[n,md('Title'),md('Language'),str(a.article_count),str(a.entry_count),str(a.has_fulltext_index),str(a.has_title_index),str(a.has_main_entry),str(a.uuid),'']
    except Exception as e:
        row=[n,'','','','','','','','',repr(e)[:120]]
    open(out,'a').write('\t'.join(row)+'\n')
print('inventoried',len(files)-left,'of',len(files),'left',left)
