import contextlib
import io
import json
import subprocess
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / 'docs/fleet-coordinator/skills/fleet-vercel-queue/scripts'))
from queue_plan import classify
import apply as queue_apply

CONFIG={'scope':'team','repository':'owner/repo','projects':['api','web'],'protected_refs':['special'],'skip_preview_projects':['web']}
def row(id,created,**kw):
    return dict({'id':f'dpl_{id}','project':'api','state':'QUEUED','target':'preview','created':created,'ref':'feature','sha':'old','pr':'1','repository':'owner/repo'},**kw)
def pr(number,state,ref='feature'):
    return {'number':number,'state':state,'headRefName':ref,'headRefOid':'current','headRepository':{'nameWithOwner':'owner/repo'},'isCrossRepository':False}
class Classification(unittest.TestCase):
    def test_only_correct_previews(self):
        rows=[row('old',1),row('head',2,sha='current'),row('building',0,state='BUILDING'),row('prod',0,target='production'),row('protected',0,ref='special'),row('missing',0,pr=None),row('fork',0,repository='other/repo'),row('webskip',3,project='web',sha='current'),row('closed',4,pr='2',ref='done'),row('unknown',0,pr='3')]
        prs={'1':pr(1,'OPEN'),'2':pr(2,'MERGED','done')}
        chosen=classify(rows,prs,CONFIG)
        self.assertEqual({r['id']:r['reason'] for r in chosen},{'dpl_old':'A','dpl_webskip':'C','dpl_closed':'B'})
        self.assertEqual([r['id'] for r in classify(rows,prs,CONFIG,2)],['dpl_closed'])
    def test_never_remove_current_or_newest_api_preview(self):
        rows=[row('exact',1,sha='current'),row('newer',2,sha='unknown')]
        self.assertFalse(classify(rows,{'1':pr(1,'OPEN')},CONFIG))
    def test_branch_identity_changed(self):
        self.assertFalse(classify([row('wrong',1)],{'1':pr(1,'MERGED','different')},CONFIG))
class ApplyChecks(unittest.TestCase):
    def test_exact_id_removal_and_receipt(self):
        self.exercise_apply(queued=True)

    def test_building_after_plan_is_not_removed(self):
        self.exercise_apply(queued=False)

    def exercise_apply(self, queued):
        candidate = dict(row("approved", 1, ref="done", pr="2"), reason="B")
        production = row("prod", 1, target="production")
        before = {"config": CONFIG, "merged_pr": 2, "candidates": [candidate],
                  "rows": [candidate, production]}
        after = {"candidates": [], "rows": [production]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            plan_path = root / "plan.json"
            log_path = root / "receipt.jsonl"
            config_path.write_text(json.dumps(CONFIG))
            plan_path.write_text(json.dumps(before))
            args = ["apply.py", "--config", str(config_path), "--plan", str(plan_path),
                    "--apply", "--approval-ref", "synthetic grant", "--log", str(log_path)]
            with patch.object(sys, "argv", args), \
                 patch.object(queue_apply, "snapshot", side_effect=[before, before, after]), \
                 patch.object(queue_apply, "still_queued", return_value=queued), \
                 patch.object(queue_apply.subprocess, "run", return_value=subprocess.CompletedProcess(
                     [], 0, "Removed 1 deployment", "")) as execute, \
                 contextlib.redirect_stdout(io.StringIO()):
                queue_apply.main()
            if queued:
                self.assertEqual(execute.call_args.args[0],
                                 ["vercel", "rm", "dpl_approved", "--scope", "team", "--safe", "--yes"])
                receipts = [json.loads(line) for line in log_path.read_text().splitlines()]
                self.assertEqual([r["step"] for r in receipts], ["intent", "result"])
                self.assertTrue(receipts[1]["reported_removed"])
                self.assertTrue(receipts[1]["absent_from_queue"])
            else:
                execute.assert_not_called()
                self.assertEqual(log_path.read_text(), "")


if __name__ == "__main__":
    unittest.main()
