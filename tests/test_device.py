import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import codex_runner  # noqa: E402
import server  # noqa: E402

REPORT = {k: ([] if v['type'] == 'array' else '') for k, v in server.CODEX_WORK_SCHEMA['properties'].items()}
REPORT.update(status='done', kind='APP', message='수정함', verification=['컴파일 성공'])
JOB = {'key': 'TEST-1', 'url': 'https://example.atlassian.net/browse/TEST-1', 'mode': 'work'}


class DeviceTests(unittest.TestCase):
    """작업 전 기기 재현 → 재현되면 작업 → 작업 후 같은 방법으로 검증. 재현 안 되면 코드를 바꾸지 않는다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.p = [patch.multiple(server, RUNS=d, WORKLOG=d, SUGGESTIONS=d + '/s.json', DEEPLINKS=d + '/links.json',
                                 SHOTS=d + '/shots', device_config=Mock(return_value={'avd': 'A', 'install': 'x', 'prefixes': ['app://']})),
                  patch.object(server.jf, 'load_config', return_value={**{k: '' for k in server.jf.ENV_KEYS}, 'JIRA_EMAIL': 'e', 'JIRA_API_TOKEN': 't', 'JIRA_BASE_URL': 'https://example.atlassian.net'}),
                  patch.object(server.jf, 'request', return_value={'fields': {'summary': 'ticket'}}),
                  patch.object(server.jf, 'render', return_value='재현: app://home?unit=1&x=2 에서 배너 안 보임'),
                  patch.object(server.jf, 'download_images', return_value=[]),
                  patch.object(server, 'git', return_value=Mock(stdout='main')),
                  patch.object(server, 'prepare_codex_branch', return_value='feature/TEST-1'),
                  patch.object(server, 'stash_leftovers'), patch.object(server, 'untracked', return_value=set())]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def record(self):
        return json.loads(Path(self.tmp.name, 'TEST-1.json').read_text())

    def test_not_reproduced_stops_without_work(self):
        rounds = Mock(return_value={'shots': ['before-1.png'], 'verdict': 'no', 'note': '배너 정상'})
        with patch.object(server, 'device_round', rounds), patch.object(codex_runner, 'run') as run:
            server.run_codex_job(JOB)
        run.assert_not_called()
        self.assertEqual(server.work_state['status'], 'blocked')
        self.assertEqual(rounds.call_args.args[2], 'app://home?unit=1&x=2')  # 티켓 본문의 딥링크
        rec = self.record()
        self.assertEqual(rec['status'], 'blocked')
        self.assertEqual(rec['device']['before']['verdict'], 'no')

    def test_reproduced_then_verified(self):
        rounds = Mock(side_effect=[{'shots': ['before-1.png'], 'verdict': 'yes', 'note': '배너 빈칸'},
                                   {'shots': ['after-1.png'], 'verdict': 'yes', 'note': '배너 보임'}])
        server.save_deeplink({'key': 'TEST-1', 'link': 'app://manual'})
        with patch.object(server, 'device_round', rounds), \
             patch.object(codex_runner, 'run', return_value={'data': dict(REPORT), 'message': '', 'usage': {}, 'threadId': 't'}) as run:
            server.run_codex_job(JOB)
        self.assertEqual(server.work_state['status'], 'done', server.work_state.get('error'))
        self.assertEqual(rounds.call_args.args[1:3], ('after', 'app://manual'))  # 대시보드 딥링크가 우선
        self.assertTrue(run.call_args.kwargs['images'][-1].endswith('before-1.png'))  # 재현 스크린샷을 작업 AI 에 보여줌
        rec = self.record()
        self.assertEqual(rec['device']['after']['verdict'], 'yes')
        self.assertIn('기기 검증(고쳐짐)', rec['verification'][-1])

    def test_no_deeplink_skips_device(self):
        with patch.object(server.jf, 'render', return_value='딥링크 없음'), patch.object(server, 'device_round') as rounds, \
             patch.object(codex_runner, 'run', return_value={'data': dict(REPORT), 'message': '', 'usage': {}, 'threadId': 't'}):
            server.run_codex_job(JOB)
        rounds.assert_not_called()
        self.assertIn('건너뛰', self.record()['device']['skipped'])

    def test_deeplink_validation_and_shell_quoting(self):
        self.assertEqual(server.save_deeplink({'key': 'TEST-1', 'link': 'not a link'})[0], 400)
        self.assertEqual(server.save_deeplink({'key': 'TEST-1', 'link': "app://x'; rm -rf /"})[0], 400)
        with patch.object(server, 'adb') as adb:
            server.adb_shell('am', 'start', '-d', 'app://a?x=1&y=2;z')
        self.assertEqual(adb.call_args.args, ('shell', "am start -d 'app://a?x=1&y=2;z'"))


if __name__ == '__main__':
    unittest.main()
