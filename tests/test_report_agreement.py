"""Agreement uses only valid judge pairs and the requested attempt subset."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.report import summarize


class AuditAgreementTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        (self.path / 'manifest.json').write_text(json.dumps({'config_name': 'baseline'}))

    def summarize_rows(self, judgments, human, prefix=None):
        rows = [dict(case_id=case, repeat=1, category='rag',
                     case={'steps': [{'required_facts': ['one fact']}]},
                     steps=[], checks=[], retrieval=[], tool_checks=[], automatic_pass=True)
                for case in judgments]
        (self.path / 'attempts.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        (self.path / 'judge.jsonl').write_text(''.join(
            json.dumps(dict(case_id=case, repeat=1, **judge)) + '\n'
            for case, judge in judgments.items() if judge is not None))
        with (self.path / 'audit.tsv').open('w', newline='') as f:
            writer = csv.writer(f, delimiter='\t')
            writer.writerow(['case_id', 'repeat', 'human_pass_0_or_1',
                             'human_grounded_0_or_1', 'reason'])
            for case, (passed, grounded) in human.items():
                writer.writerow([case, 1, passed, grounded, 'reviewed synthetic fixture'])
        return summarize(self.path, prefix, write=False)

    def test_invalid_and_missing_judge_are_not_disagreements(self):
        result = self.summarize_rows({
            'eval-invalid': dict(valid=False, semantic_pass=None, grounded=None, facts=[]),
            'eval-missing': None,
        }, {'eval-invalid': ('1', '1'), 'eval-missing': ('0', '0')})
        self.assertEqual(result['audit_disagreements'], 0)
        self.assertEqual(result['audit_judge_invalid'], 1)
        self.assertEqual(result['audit_judge_missing'], 1)
        self.assertEqual(result['audit_joint_agreement'], [0, 0])
        self.assertEqual(result['facts_judged'], [0, 2])
        self.assertEqual(result['success'], [1, 2])  # Human override still applies.

    def test_agreement_counts_each_dimension_and_joint_pairs(self):
        judge = dict(valid=True, semantic_pass=True, grounded=False, facts=[True])
        result = self.summarize_rows({
            'eval-agree': judge, 'eval-pass': judge, 'eval-grounded': judge,
        }, {'eval-agree': ('1', '0'), 'eval-pass': ('0', '0'),
            'eval-grounded': ('1', '1')})
        self.assertEqual(result['audit_disagreements'], 2)
        self.assertEqual(result['audit_judge_valid'], 3)
        self.assertEqual(result['audit_pass_agreement'], [2, 3])
        self.assertEqual(result['audit_grounded_agreement'], [2, 3])
        self.assertEqual(result['audit_joint_agreement'], [1, 3])
        self.assertEqual(result['facts_judged'], [3, 3])

    def test_subset_excludes_other_cases_orphan_and_unfilled_audit(self):
        judge = dict(valid=True, semantic_pass=True, grounded=True, facts=[True])
        result = self.summarize_rows({
            'eval-01': judge, 'eval-pending': judge, 'own-01': judge,
        }, {'eval-01': ('1', '1'), 'eval-pending': ('', ''),
            'own-01': ('0', '0'), 'absent-case': ('0', '0')}, prefix='eval-')
        self.assertEqual(result['audit_completed'], 1)
        self.assertEqual(result['audit_disagreements'], 0)
        self.assertEqual(result['audit_joint_agreement'], [1, 1])


if __name__ == '__main__':
    unittest.main()
