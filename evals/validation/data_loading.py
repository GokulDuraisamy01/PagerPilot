"""Live recording probe for the production runbook loader and persistent retriever.

Run only in the isolated recording stack. This uses the same validated YAML loader
and sync method as Triage startup, with local hash embeddings and no model calls.
The fixture is added to the complete baseline corpus; incident memory is untouched.
"""
from __future__ import annotations
import argparse,json,os
from pathlib import Path

from pagerpilot.memory.store import HashEmbedder,OpsDB,PgRunbookRetriever
from pagerpilot.triage.runbooks import RunbookChunk,load_runbooks
import yaml

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['status','load','restore'])
    p.add_argument('--extra',type=Path,required=True)
    args=p.parse_args()
    if os.environ.get('PAGERPILOT_RECORDING_PROBE')!='isolated-demo':
        raise SystemExit('This corpus-sync probe requires PAGERPILOT_RECORDING_PROBE=isolated-demo')
    extras=[RunbookChunk.model_validate(row) for row in yaml.safe_load(args.extra.read_text(encoding='utf-8'))]
    assert len(extras)==1 and extras[0].id.startswith('rb-demo-'),'Use one dedicated demo record'
    chunk=extras[0];base=load_runbooks()
    assert chunk.id not in {c.id for c in base},'The demo record must be new to the baseline corpus'
    query='Piazza recording verification checklist'
    db=OpsDB(os.environ['OPSDB_DSN'],bootstrap=False)
    try:
        def readback():
            # A new instance forces a real database read, not the sync method's cache.
            fresh=PgRunbookRetriever(db,embedder=HashEmbedder())
            hits=fresh.search(query,k=20)
            found=next((h.chunk for h in hits if h.chunk.id==chunk.id),None)
            return found.model_dump(mode='json') if found else None
        before=readback()
        if args.action=='load':
            loaded=load_runbooks(extra_files=[args.extra])
            PgRunbookRetriever(db,embedder=HashEmbedder()).sync(loaded)
        elif args.action=='restore':
            PgRunbookRetriever(db,embedder=HashEmbedder()).sync(base)
        after=readback()
        if args.action=='load':assert after and after['text']==chunk.text
        print(json.dumps({'action':args.action,'application_tool':'load_runbooks + PgRunbookRetriever.sync',
            'new_record_id':chunk.id,'before_exists':before is not None,'after_exists':after is not None,
            'baseline_chunks':len(base),'readback':after,'retrieval':'fresh retriever, Postgres hybrid search',
            'embedding':'local HashEmbedder','model_calls':0},indent=2))
    finally:db.pool.close()

if __name__=='__main__':main()
