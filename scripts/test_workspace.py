"""Изоляция, зафиксированные спецификации и сохранность незавершённых задач."""

import sys
import json
from unittest.mock import patch

from common import ConfigurationError, task_lock
from test_project import ProjectFixture
import workspace


class WorkspaceTests(ProjectFixture):
    def create(self, name='change', **kwargs):
        with task_lock(self.home, name):
            return workspace.create(self.config, name, ['ledger'], ['RULE-A'], **kwargs)

    def test_arbitrary_repositories_isolation_and_pinned_renamed_requirement(self):
        self.git(self.specs, 'mv', 'knowledge/old.yaml', 'knowledge/new.yaml')
        self.commit(self.specs, 'Rename')
        result = self.create(spec_ref=self.spec_commit)
        target = self.home / '.workspaces/change'
        self.assertEqual(set(result['repositories']), {'ledger', 'handbook'})
        self.assertEqual(result['specifications']['commit'], self.spec_commit)
        self.assertEqual(result['specifications']['documents'], {'RULE-A': 'knowledge/old.yaml'})
        self.assertTrue((target / 'handbook/knowledge/old.yaml').exists())
        self.assertEqual(self.git(self.code, 'branch', '--show-current'), 'trunk')
        self.assertEqual(self.git(target / 'handbook', 'rev-parse', 'HEAD'), self.spec_commit)
        self.assertEqual(self.git(target / 'ledger', 'branch', '--show-current'), 'work/change')

    def test_configuration_changes_do_not_rebind_existing_task(self):
        result = self.create()
        (self.specs / 'knowledge/old.yaml').write_text('id: RULE-A\ntitle: После\n')
        self.commit(self.specs, 'Change requirement')
        self.project['repositories']['ledger']['check'] = [['missing-program']]
        self.write_config()
        current = workspace.status(self.config, 'change')
        self.assertEqual(current['specifications'], result['specifications'])
        self.assertTrue(workspace.check_task(self.config, 'change')['ok'])

    def test_missing_requirement_creates_no_task_or_branch(self):
        with task_lock(self.home, 'missing'), self.assertRaises(ConfigurationError):
            workspace.create(self.config, 'missing', ['ledger'], ['MISSING'])
        self.assertFalse((self.home / '.workspaces/missing').exists())
        self.assertFalse(self.git(self.code, 'branch', '--list', 'work/missing'))

    def test_dirty_source_is_not_silently_excluded(self):
        (self.specs / 'knowledge/old.yaml').write_text('id: RULE-A\ntitle: Unsaved\n')
        with self.assertRaises(ConfigurationError):
            self.create()
        self.assertTrue(self.create(spec_ref=self.spec_commit)['ok'])

    def test_prepare_failure_can_resume_and_check_failure_is_reported(self):
        self.project['repositories']['ledger']['prepare'] = [[sys.executable, '-c',
            "from pathlib import Path; p=Path('prepared'); ok=p.exists(); p.write_text('ready'); raise SystemExit(0 if ok else 1)"]]
        self.project['repositories']['ledger']['check'] = [[sys.executable, '-c', 'raise SystemExit(3)']]
        self.write_config()
        with self.assertRaises(ConfigurationError):
            self.create()
        self.assertFalse(workspace.status(self.config, 'change')['prepared'])
        self.assertTrue(workspace.prepare_task(self.config, 'change')['prepared'])
        with self.assertRaises(ConfigurationError):
            workspace.check_task(self.config, 'change')

    def test_modified_pinned_specification_is_detected(self):
        self.create()
        path = self.home / '.workspaces/change/handbook/knowledge/old.yaml'
        path.write_text('id: RULE-A\ntitle: Wrong revision\n')
        with self.assertRaises(ConfigurationError):
            workspace.status(self.config, 'change')
        with self.assertRaises(ConfigurationError):
            workspace.remove(self.config, 'change')

    def test_remove_preserves_dirty_and_unmerged_work_then_removes_merged_copy(self):
        self.create()
        target = self.home / '.workspaces/change/ledger'
        (target / 'README.md').write_text('Work\n')
        with self.assertRaises(ConfigurationError):
            workspace.remove(self.config, 'change')
        self.commit(target, 'Implementation')
        with self.assertRaises(ConfigurationError):
            workspace.remove(self.config, 'change')
        self.git(self.code, 'merge', '--ff-only', 'work/change')
        self.assertTrue(workspace.remove(self.config, 'change')['ok'])
        self.assertFalse(target.parent.exists())
        self.assertTrue(self.git(self.code, 'branch', '--list', 'work/change'))

    def test_partial_create_can_be_cleaned_without_touching_sources(self):
        original = workspace.git
        def failing(path, *args, **kwargs):
            if str(path) == str(self.specs) and args[:2] == ('worktree', 'add'):
                raise ConfigurationError('Injected worktree failure')
            return original(path, *args, **kwargs)
        with patch.object(workspace, 'git', side_effect=failing), self.assertRaises(ConfigurationError):
            self.create()
        self.assertFalse(workspace.status(self.config, 'change')['created'])
        self.assertTrue(workspace.remove(self.config, 'change')['ok'])
        self.assertTrue(self.code.exists())
        self.assertTrue(self.specs.exists())

    def test_task_lock_and_symlink_block_operations(self):
        with task_lock(self.home, 'change'), self.assertRaises(ConfigurationError):
            with task_lock(self.home, 'change'):
                pass
        path = self.home / '.workspaces/change'
        path.symlink_to(self.code, target_is_directory=True)
        with self.assertRaises(ConfigurationError):
            workspace.status(self.config, 'change')

    def test_additional_task_files_are_not_deleted(self):
        self.create()
        target = self.home / '.workspaces/change'
        (target / 'notes.txt').write_text('Unfinished notes')
        with self.assertRaises(ConfigurationError):
            workspace.remove(self.config, 'change')
        self.assertEqual((target / 'notes.txt').read_text(), 'Unfinished notes')

    def test_changed_branch_is_detected(self):
        self.create()
        path = self.home / '.workspaces/change/ledger'
        self.git(path, 'switch', '-c', 'unexpected')
        with self.assertRaises(ConfigurationError):
            workspace.status(self.config, 'change')

    def test_partial_removal_can_be_retried(self):
        self.create()
        original = workspace.git
        def failing(path, *args, **kwargs):
            if str(path) == str(self.specs) and args[:2] == ('worktree', 'remove'):
                raise ConfigurationError('Injected cleanup failure')
            return original(path, *args, **kwargs)
        with patch.object(workspace, 'git', side_effect=failing), self.assertRaises(ConfigurationError):
            workspace.remove(self.config, 'change')
        self.assertTrue((self.home / '.workspaces/change/task.json').exists())
        self.assertTrue(workspace.remove(self.config, 'change')['ok'])

    def test_check_detects_mutation_of_pinned_specs_by_check_command(self):
        self.project['repositories']['handbook']['check'] = [[sys.executable, '-c',
            "from pathlib import Path; Path('knowledge/old.yaml').write_text('id: RULE-A')"]]
        self.write_config()
        self.create()
        with self.assertRaises(ConfigurationError):
            workspace.check_task(self.config, 'change')

    def test_conventions_are_pinned_read_only_and_not_copied_into_code(self):
        standards = self.new_repo('style-source')
        (standards / 'CONTRIBUTING.md').write_text('Original conventions\n')
        self.commit(standards)
        expected = self.git(standards, 'rev-parse', 'HEAD')
        self.project['repositories']['standards'] = {'path': str(standards),
            'prepare': [[sys.executable, '-c', "open('prepared','w').write('not expected')"]]}
        self.project['conventions'] = 'standards'
        self.write_config()
        state = self.create()
        target = self.home / '.workspaces/change'
        self.assertEqual(state['conventions'], {'repository': 'standards', 'commit': expected})
        self.assertIsNone(state['repositories']['standards']['branch'])
        self.assertFalse((target / 'standards/prepared').exists())
        self.assertFalse((target / 'ledger/CONTRIBUTING.md').exists())
        (standards / 'CONTRIBUTING.md').write_text('New conventions\n')
        self.commit(standards)
        self.assertEqual(workspace.status(self.config, 'change')['conventions']['commit'], expected)
        self.assertEqual((target / 'standards/CONTRIBUTING.md').read_text(), 'Original conventions\n')
        self.assertTrue(workspace.remove(self.config, 'change')['ok'])

    def test_old_task_state_without_conventions_remains_usable(self):
        self.create()
        marker = self.home / '.workspaces/change/task.json'
        state = json.loads(marker.read_text())
        state.pop('conventions')
        marker.write_text(json.dumps(state))
        self.assertTrue(workspace.status(self.config, 'change')['ok'])
        self.assertTrue(workspace.remove(self.config, 'change')['ok'])
