import unittest
from unittest.mock import patch, Mock
import activity_status as activity


class ActivityStatusTests(unittest.TestCase):
    def run_case(self, action, states):
        cdp = Mock()
        with patch.object(activity, 'CDP', return_value=cdp), \
             patch.object(activity, 'create_own_tab', return_value=('target', 'session')), \
             patch.object(activity, 'read_state', side_effect=states), \
             patch.object(activity, 'evaluate') as evaluate, \
             patch.object(activity.time, 'sleep'):
            result = activity.run(action)
        return result, cdp, evaluate

    def test_status_and_noop(self):
        for action in ('status', 'on'):
            result, cdp, evaluate = self.run_case(action, [True])
            self.assertEqual(result, {'activity_status': 'on', 'changed': False})
            evaluate.assert_not_called()
            cdp.send.assert_any_call('Target.closeTarget', {'targetId': 'target'})

    def test_change_and_verify(self):
        for action, states in [('on', [False, True]), ('off', [True, False])]:
            result, cdp, evaluate = self.run_case(action, states)
            self.assertEqual(result, {'activity_status': action, 'changed': True})
            evaluate.assert_called_once()
            self.assertEqual(sum(call.args[0] == 'Page.navigate' for call in cdp.send.call_args_list), 2)

    def test_failed_persistence_is_error_and_closes_tab(self):
        cdp = Mock()
        with patch.object(activity, 'CDP', return_value=cdp), patch.object(activity, 'create_own_tab', return_value=('target', 'session')), patch.object(activity, 'read_state', side_effect=[True, True]), patch.object(activity, 'evaluate'), patch.object(activity.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'did not persist'):
                activity.run('off')
        cdp.send.assert_any_call('Target.closeTarget', {'targetId': 'target'})
        cdp.close.assert_called_once()

    def test_ambiguous_control_fails_closed(self):
        with patch.object(activity, 'evaluate', return_value={'url': activity.URL, 'count': 2, 'label': True, 'checked': True}):
            with self.assertRaisesRegex(RuntimeError, 'ambiguous'):
                activity.read_state(Mock(), 'session', timeout=0)


if __name__ == '__main__':
    unittest.main()
