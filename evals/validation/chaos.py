from pathlib import Path
import sys,json,time
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
import chaos.faults as faults
faults.PROJECT='pagerpilot-readiness'
faults.SHOP_NET='pagerpilot-readiness_shop'
faults.CHAOS_LABEL='pagerpilot.readiness.chaos=1'
import chaos.__main__ as cli
cli.CHAOS_LABEL=faults.CHAOS_LABEL
if __name__=='__main__':
    # The accelerated full matrix would otherwise put three worker restarts inside
    # the production 10-minute storm window. Wait for the real window; never disable
    # or reset either agent's safety policy just to make the validation pass.
    prior=ROOT/'evals/results/readiness_local/F03.json'
    if sys.argv[1:3]==['inject','F11'] and prior.exists():
        deadline=json.loads(prior.read_text(encoding='utf-8')).get('finished_at',0)+605
        while time.time()<deadline:
            print('Local validation: honoring restart-storm cooldown',file=sys.stderr,flush=True)
            time.sleep(max(0,min(10,deadline-time.time())))
    raise SystemExit(cli.main())
