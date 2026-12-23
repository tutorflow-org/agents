"""Конфигурация и setup проверяются на собственных временных Git-репозиториях."""

import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from common import ConfigurationError, load_project
from setup import setup


class ProjectFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.code = self.new_repo('code-source')
        self.specs = self.new_repo('spec-source')
        (self.specs / 'knowledge').mkdir()
        (self.specs / 'knowledge/old.yaml').write_text('id: RULE-A\nstatus: согласовано\ntitle: До\n')
        self.commit(self.specs, 'Specification')
        self.spec_commit = self.git(self.specs, 'rev-parse', 'HEAD')
        self.config = self.home / 'project.yaml'
        self.project = {'name': 'Проверка', 'repositories': {
            'ledger': {'path': str(self.code), 'prepare': [], 'check': []},
            'handbook': {'path': str(self.specs), 'prepare': [], 'check': []}},
            'specifications': {'repository': 'handbook', 'directory': 'knowledge'}}
        self.write_config()

    def git(self, root, *args):
        return subprocess.run(['git', '-C', str(root), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def new_repo(self, name):
        path = self.root / name
        self.git(self.root, 'init', '-q', '-b', 'trunk', str(path))
        self.git(path, 'config', 'user.name', 'Fixture')
        self.git(path, 'config', 'user.email', 'fixture@example.invalid')
        (path / 'README.md').write_text('Initial\n')
        (path / '.gitignore').write_text('prepared\n')
        self.commit(path)
        return path

    def commit(self, path, title='Fixture'):
        self.git(path, 'add', '.')
        self.git(path, 'commit', '-qm', title)

    def write_config(self):
        self.config.write_text(yaml.safe_dump(self.project, allow_unicode=True, sort_keys=False))


class ProjectTests(ProjectFixture):
    def test_empty_template_is_valid_but_setup_requires_configuration(self):
        self.config.write_text('name: null\nrepositories: {}\nspecifications: null\n')
        self.assertEqual(load_project(self.config)[1]['repositories'], {})
        with self.assertRaises(ConfigurationError):
            setup(self.config, check=True)

    def test_duplicate_keys_unknown_fields_and_shell_strings_are_rejected(self):
        original = copy.deepcopy(self.project)
        for change in ('unknown', 'commands', 'overlap', 'directory', 'repository'):
            self.project = copy.deepcopy(original)
            if change == 'unknown':
                self.project['unknown'] = 1
            elif change == 'commands':
                self.project['repositories']['ledger']['prepare'] = ['echo bad']
            elif change == 'overlap':
                self.project['repositories']['handbook']['path'] = str(self.code / 'nested')
            elif change == 'directory':
                self.project['specifications']['directory'] = ['not', 'a', 'path']
            else:
                self.project['specifications']['repository'] = []
            self.write_config()
            with self.subTest(change=change), self.assertRaises(ConfigurationError):
                load_project(self.config)
        self.config.write_text('repositories: {}\nrepositories: {}\n')
        with self.assertRaises(ConfigurationError):
            load_project(self.config)

    def test_setup_check_does_not_run_prepare(self):
        self.project['repositories']['ledger']['prepare'] = [[sys.executable, '-c', "open('prepared','w').write('ready')"]]
        self.write_config()
        self.assertTrue(setup(self.config, check=True)['ok'])
        self.assertFalse((self.code / 'prepared').exists())
        self.assertTrue(setup(self.config)['ok'])
        self.assertTrue((self.code / 'prepared').exists())

    def test_setup_clones_missing_repository_at_requested_commit(self):
        target = self.root / 'clone'
        commit = self.git(self.code, 'rev-parse', 'HEAD')
        self.project['repositories']['ledger'].update(path='../clone', url=str(self.code), ref=commit)
        self.write_config()
        self.assertFalse(setup(self.config, check=True)['ok'])
        self.assertFalse(target.exists())
        self.assertTrue(setup(self.config)['ok'])
        self.assertEqual(self.git(target, 'rev-parse', 'HEAD'), commit)

    def test_setup_does_not_switch_existing_copy_or_overwrite_dirty_files(self):
        old = self.git(self.code, 'rev-parse', 'HEAD')
        (self.code / 'README.md').write_text('New\n')
        self.commit(self.code)
        current = self.git(self.code, 'rev-parse', 'HEAD')
        self.project['repositories']['ledger']['ref'] = old
        self.write_config()
        self.assertFalse(setup(self.config)['ok'])
        self.assertEqual(self.git(self.code, 'rev-parse', 'HEAD'), current)
        self.project['repositories']['ledger']['ref'] = None
        self.write_config()
        (self.code / 'README.md').write_text('My unfinished work\n')
        self.assertFalse(setup(self.config)['ok'])
        self.assertEqual((self.code / 'README.md').read_text(), 'My unfinished work\n')

    def test_setup_does_not_replace_an_unrelated_directory(self):
        self.project['repositories']['ledger']['path'] = str(self.home)
        self.write_config()
        self.assertFalse(setup(self.config)['ok'])
        self.assertTrue(self.config.exists())

    def test_setup_clones_all_repositories_before_prepare(self):
        target = self.root / 'later-clone'
        self.project['repositories']['handbook'].update(path=str(target), url=str(self.specs))
        self.project['repositories']['ledger']['prepare'] = [[sys.executable, '-c',
            'from pathlib import Path; import sys; assert Path(sys.argv[1]).is_dir()', str(target)]]
        self.write_config()
        self.assertTrue(setup(self.config)['ok'])

    def test_nondefault_remote_branch_can_be_prepared_and_used(self):
        from common import task_lock
        import workspace
        old = self.git(self.code, 'rev-parse', 'HEAD')
        self.git(self.code, 'branch', 'release', old)
        (self.code / 'README.md').write_text('New default branch\n')
        self.commit(self.code)
        target = self.root / 'release-copy'
        self.project['repositories']['ledger'].update(path=str(target), url=str(self.code), ref='release')
        self.write_config()
        self.assertTrue(setup(self.config)['ok'])
        self.assertEqual(self.git(target, 'rev-parse', 'HEAD'), old)
        with task_lock(self.home, 'release-work'):
            state = workspace.create(self.config, 'release-work', ['ledger'], ['RULE-A'])
        self.assertEqual(state['repositories']['ledger']['base_ref'], 'refs/remotes/origin/release')
        self.assertTrue(workspace.remove(self.config, 'release-work')['ok'])

    def test_publication_templates_and_links_are_checked(self):
        from check import check
        skill = self.home / '.agents/skills/workflow/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: workflow\ndescription: Test\n---\nBody\n')
        template = self.home / '.github/ISSUE_TEMPLATE/task.md'
        template.parent.mkdir(parents=True)
        valid = '---\nname: Task\nabout: Test change\n---\nBody\n'
        template.write_text(valid)
        contributing = self.home / '.github/CONTRIBUTING.md'
        contributing.write_text('[Task](ISSUE_TEMPLATE/task.md)\n')
        self.assertTrue(check(self.home)['ok'])
        template.write_text('---\nname: Task\n---\nBody\n')
        result = check(self.home)
        self.assertFalse(result['ok'])
        self.assertTrue(any('ISSUE_TEMPLATE/task.md' in value for value in result['errors']))
        template.write_text(valid)
        contributing.write_text('[Missing](missing.md)\n')
        result = check(self.home)
        self.assertFalse(result['ok'])
        self.assertTrue(any('missing.md' in value for value in result['errors']))

    def test_external_conventions_are_selected_by_configuration(self):
        from check import check
        standards = self.new_repo('style-source')
        (standards / 'CONTRIBUTING.md').write_text('[Missing](missing.md)\n')
        self.commit(standards)
        self.project['repositories']['standards'] = {'path': str(standards)}
        self.project['conventions'] = 'standards'
        self.write_config()
        skill = self.home / '.agents/skills/workflow/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('---\nname: workflow\ndescription: Test\n---\nBody\n')
        result = check(self.home)
        self.assertTrue(result['conventions_checked'])
        self.assertFalse(result['ok'])
        self.assertTrue(any('conventions(standards)' in value for value in result['errors']))
        self.project['conventions'] = 'unknown'
        self.write_config()
        with self.assertRaises(ConfigurationError):
            load_project(self.config)


if __name__ == '__main__':
    unittest.main()
