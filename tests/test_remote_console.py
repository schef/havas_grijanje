import importlib.util
import json
from pathlib import Path
import time
import unittest


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'src/remote_console.py'
        spec = importlib.util.spec_from_file_location('remote_console', path)
        self.console = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.console)
        self.counter = 0

    def payload(self, op, code='', **overrides):
        self.counter += 1
        data = dict(id=str(self.counter), op=op, code=code, expires=int(time.time()) + 60)
        data.update(overrides)
        return json.dumps(data)

    def test_persistent_namespace_and_output(self):
        result = self.console.process(self.payload('exec', 'x = 21\nprint("hello")'))
        self.assertEqual(result['output'], 'hello\n')
        self.assertEqual(self.console.process(self.payload('eval', 'x * 2'))['result'], '42')

    def test_exception_does_not_break_console(self):
        self.assertFalse(self.console.process(self.payload('eval', '1 / 0'))['ok'])
        self.assertTrue(self.console.process(self.payload('eval', '1 + 1'))['ok'])

    def test_duplicate_failure_does_not_execute_twice(self):
        self.console.process(self.payload('exec', 'x = 0'))
        payload = self.payload('exec', 'x += 1\nraise ValueError("test")')
        self.console.process(payload)
        self.console.process(payload)
        self.assertEqual(self.console.process(self.payload('eval', 'x'))['result'], '1')

    def test_retained_and_expired(self):
        self.console.enqueue(self.payload('exec', 'x = 1'), retained=True)
        self.assertEqual(self.console._queue, [])
        self.assertFalse(self.console.process(self.payload('exec', 'x = 1', expires=0))['ok'])

    def test_bad_json_and_conflicting_id(self):
        self.assertFalse(self.console.process('{')['ok'])
        self.console.process(self.payload('eval', '1', id='same'))
        self.assertFalse(self.console.process(self.payload('eval', '2', id='same'))['ok'])

    def test_clear_and_limits(self):
        self.console.process(self.payload('exec', 'x = 1'))
        self.console.process(self.payload('clear'))
        self.assertFalse(self.console.process(self.payload('eval', 'x'))['ok'])
        reply = self.console.process(self.payload('exec', 'print("x" * 5000)'))
        self.assertEqual(len(reply['output']), self.console.MAX_OUTPUT)
        for _ in range(20):
            self.console.enqueue(self.payload('eval', '1'))
        self.assertEqual(len(self.console._queue), self.console.MAX_QUEUE)


if __name__ == '__main__':
    unittest.main()
