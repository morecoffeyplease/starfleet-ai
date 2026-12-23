import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / 'docs/fleet-coordinator/skills/fleet-vercel-queue/scripts'))
from queue_plan import classify, snapshot, read_queue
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
    def test_cancel_queued_unassigned_branch_alias(self):
        candidate = row("approved", 1)
        queued = {"id": candidate["id"], "name": candidate["project"], "readyState": "QUEUED",
                  "target": None, "aliasAssigned": False, "alias": ["generated-preview"],
                  "gitSource": {"ref": candidate["ref"], "sha": candidate["sha"]}}
        canceled = dict(queued, readyState="CANCELED")
        with patch.object(queue_apply, "deployment_api", side_effect=[queued, canceled, canceled]) as api:
            self.assertTrue(queue_apply.cancel_queued(candidate, CONFIG, "synthetic"))
            self.assertEqual(api.call_count, 3)
            self.assertTrue(api.call_args_list[1].kwargs["cancel"])
        for changes in ({"readyState": "BUILDING"}, {"aliasAssigned": True}, {"target": "production"},
                        {"userAliases": ["custom"]}, {"gitSource": {"ref": "different", "sha": "old"}}):
            with self.subTest(changes=changes), patch.object(queue_apply, "deployment_api", return_value=dict(queued, **changes)) as api:
                self.assertFalse(queue_apply.cancel_queued(candidate, CONFIG, "synthetic"))
                api.assert_called_once()
        with patch.object(queue_apply, "deployment_api", side_effect=[queued, canceled, queued]):
            self.assertFalse(queue_apply.cancel_queued(candidate, CONFIG, "synthetic"))

    def test_exact_id_cancel_and_receipt(self):
        self.exercise_apply(queued=True, cancel=True)

    def test_exact_id_removal_and_receipt(self):
        self.exercise_apply(queued=True)

    def test_building_after_plan_is_not_removed(self):
        self.exercise_apply(queued=False)

    def test_removal_result_preserved_if_readback_fails(self):
        self.exercise_apply(queued=True, readback_fails=True)

    def test_no_substitution_when_explicit_id_no_longer_eligible(self):
        first = dict(row("approved", 1, ref="done", pr="2"), reason="B")
        second = dict(row("unapproved", 2, ref="done", pr="2"), reason="B")
        plan = {"config": CONFIG, "merged_pr": 2, "candidates": [first, second], "rows": [first, second]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "config.json"
            plan_path = root / "plan.json"
            config_path.write_text(json.dumps(CONFIG))
            plan_path.write_text(json.dumps(plan))
            args = ["apply.py", "--config", str(config_path), "--plan", str(plan_path), "--apply",
                    "--id", first["id"], "--approval-ref", "synthetic", "--log", str(root / "log")]
            with patch.object(sys, "argv", args), \
                 patch.object(queue_apply, "snapshot", return_value={"candidates": [second]}), \
                 patch.object(queue_apply.subprocess, "run") as execute, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(queue_apply.main(), 1)
            execute.assert_not_called()

    def test_merged_pr_must_really_be_merged_even_if_queue_empty(self):
        with patch("queue_plan.read_queue", return_value=[]), \
             patch("queue_plan.read_pr", return_value=pr(2, "OPEN")):
            with self.assertRaisesRegex(ValueError, "not merged"):
                snapshot(CONFIG, "/synthetic", 2)

    def test_custom_environment_not_treated_as_preview(self):
        raw = {"name": "api", "id": "dpl_custom", "state": "QUEUED", "target": None, "createdAt": 1,
               "customEnvironment": {"id": "env_test"}, "meta": {"githubCommitRef": "feature",
               "githubCommitSha": "old", "githubPrId": "1", "githubCommitOrg": "owner", "githubCommitRepo": "repo"}}
        config = dict(CONFIG, projects=["api"])
        with patch("queue_plan.command_json", return_value={"contextName": "team", "deployments": [raw], "pagination": {"next": None}}):
            self.assertEqual(read_queue(config, "/synthetic")[0]["target"], "custom")

    def exercise_apply(self, queued, readback_fails=False, cancel=False):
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
                    "--apply", "--id", "dpl_approved", "--approval-ref", "synthetic grant", "--log", str(log_path)]
            if cancel:
                args.append("--cancel")
            with patch.object(sys, "argv", args), \
                 patch.dict(os.environ, {"VERCEL_TOKEN": "synthetic"}), \
                 patch.object(queue_apply, "cancel_queued", return_value=True) as cancel_execute, \
                 patch.object(queue_apply, "snapshot", side_effect=[before, before, ValueError("synthetic") if readback_fails else after]), \
                 patch.object(queue_apply, "still_queued", return_value=queued), \
                 patch.object(queue_apply.subprocess, "run", return_value=subprocess.CompletedProcess(
                     [], 0, "Removed 1 deployment", "")) as execute, \
                 contextlib.redirect_stdout(io.StringIO()):
                result = queue_apply.main()
            self.assertEqual(result, 0 if queued and not readback_fails else 1)
            if queued:
                if cancel:
                    cancel_execute.assert_called_once_with(candidate, CONFIG, "synthetic")
                    execute.assert_not_called()
                else:
                    self.assertEqual(execute.call_args.args[0],
                                 ["vercel", "rm", "dpl_approved", "--scope", "team", "--safe", "--yes"])
                receipts = [json.loads(line) for line in log_path.read_text().splitlines()]
                self.assertEqual([r["step"] for r in receipts], ["intent", "result"])
                self.assertTrue(receipts[1]["reported_canceled" if cancel else "reported_removed"])
                if readback_fails:
                    self.assertTrue(receipts[1]["readback_uncertain"])
                else:
                    self.assertTrue(receipts[1]["absent_from_queue"])
            else:
                execute.assert_not_called()
                self.assertEqual(log_path.read_text(), "")


if __name__ == "__main__":
    unittest.main()
