"""Isolated container validation with a LOCAL SCRIPTED model; no external inference."""
from pathlib import Path
import argparse
import sys,os,subprocess,json,asyncio
ROOT=Path(__file__).resolve().parents[2]
REPO=ROOT
sys.path.insert(0,str(REPO))
from pagerpilot.setup_env import read_values
os.environ.update(read_values(REPO/'.env'))
os.environ.update(COMPOSE_FILE=str(REPO/'compose.yaml')+os.pathsep+str(ROOT/'compose.validation.yaml'),
    COMPOSE_PATH_SEPARATOR=os.pathsep,COMPOSE_PROJECT_NAME='pagerpilot-readiness',
    OBSERVER_PUBLIC_URL='http://127.0.0.1:19200',TRIAGE_PUBLIC_URL='http://127.0.0.1:19300',
    APPROVAL_UI_URL='http://127.0.0.1:18080',VERIFY_STABLE_S='3')
compose=['docker','compose','-f',str(REPO/'compose.yaml'),'-f',str(ROOT/'compose.validation.yaml'),'-p','pagerpilot-readiness']

async def recovery(faults=None):
    import httpx
    from evals.harness.backends import LiveBackend
    from evals.harness.systems import SYSTEMS
    be=LiveBackend(triage_url=os.environ['TRIAGE_PUBLIC_URL'],triage_token=os.environ['TRIAGE_API_TOKEN'],
        approval_url=os.environ['APPROVAL_UI_URL'],approver=tuple(os.environ['APPROVER_USERS'].split(':',1)),
        observer_url=os.environ['OBSERVER_PUBLIC_URL'],compose=compose,
        chaos=[sys.executable,'-m','evals.validation.chaos'],stable_s=3,poll_s=1)
    evidence=ROOT/'evals/results/readiness_local'
    evidence.mkdir(parents=True,exist_ok=True)
    base_chaos=be.chaos
    def isolated_chaos(*commands):
        result=base_chaos(*commands)
        if commands[0]=='reset':
            # A previous interrupted test can leave an approval open after the shop reset.
            # Reject it through the real UI; never mint a token or overwrite checkpoint state.
            import time
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                pending=[r for r in be.triage.get('/incidents').json()['incidents']
                         if r['status'] in ('investigating','awaiting_approval','remediating')]
                if not pending:
                    break
                for row in pending:
                    d=be.triage.get('/incidents/'+row['incident_id']).json()
                    if d.get('pending'):
                        response=be.approval.post('/incidents/'+row['incident_id']+'/decide',
                            data={'step_id':d['pending']['step']['step_id'],'decision':'reject',
                                  'reason':'Previous local validation episode superseded by a clean shop reset'})
                        if response.status_code!=303:
                            response.raise_for_status()
                time.sleep(0.5)
            else:
                raise RuntimeError('prior validation incident did not close after reset')
        return result
    be.chaos=isolated_chaos
    for fault in (faults or ('F01','F11','F12')):
        httpx.post('http://127.0.0.1:19400/scenario',json={'fault':fault,'force_retry':fault=='F01'}).raise_for_status()
        print('LOCAL FIXTURE',fault,flush=True)
        rec=await be.run(SYSTEMS['full'],fault,0,1,max_ttr_s=90)
        rec['validation_disclosure']='Real containers; local scripted answers; stable_s=3; not model performance evidence.'
        (evidence/f'{fault}.json').write_text(json.dumps(rec,indent=2,default=str),encoding='utf-8')
        print(json.dumps({'fault':fault,'outcome':rec['outcome'],'executed':rec['executed'],
                          'revision':rec['revision']}),flush=True)
        if rec['outcome']!='resolved':
            raise RuntimeError(f'{fault} did not recover; inspect saved trace')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['up','down','recovery'])
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--all',action='store_true')
    group.add_argument('--faults',help='comma-separated fault ids')
    args=parser.parse_args()
    mode=args.mode
    if mode in ('up','down'):
        args=['up','-d','--no-build','--wait'] if mode=='up' else ['down']
        raise SystemExit(subprocess.run([*compose,*args],cwd=REPO).returncode)
    if sys.platform=='win32':
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    faults=[f"F{i:02d}" for i in range(1,13)] if args.all else args.faults.split(',') if args.faults else None
    if faults and any(f not in {f'F{i:02d}' for i in range(1,13)} for f in faults):
        parser.error('faults must be F01 through F12')
    asyncio.run(recovery(faults))
