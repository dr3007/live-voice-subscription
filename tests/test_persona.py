import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import unittest
from persona import agent_name, identity_first, subscription_context

HOST = ('You are Hermes, a calm and friendly voice assistant.\n\nResult policy: say it word for word.\n\n'
        '[Active agent identity]\nYou are the voice interface for the active agent/profile named "Iris". '
        'Use that name when introducing yourself.')

class PersonaTests(unittest.TestCase):
    def test_name_extracted(self):
        self.assertEqual(agent_name(HOST), 'Iris')
    def test_identity_moves_to_top_and_nothing_is_dropped(self):
        out = identity_first(HOST)
        self.assertTrue(out.startswith('Your name is Iris.'))
        self.assertIn('not ChatGPT, Grok, Hermes', out)
        self.assertLess(out.index('[Active agent identity]'), out.index('You are Hermes'))
        for piece in ('You are Hermes, a calm', 'Result policy: say it word for word.', 'named "Iris"'):
            self.assertIn(piece, out)
    def test_without_identity_block_is_unchanged(self):
        self.assertEqual(identity_first('You are Hermes.'), 'You are Hermes.')
        self.assertEqual(identity_first(''), '')
    def test_block_in_the_middle_keeps_following_sections(self):
        text = HOST + '\n\n[Other]\nkeep me'
        out = identity_first(text)
        self.assertIn('[Other]\nkeep me', out)
        self.assertTrue(out.endswith('keep me'))

    def test_subscription_context_drops_generic_script_keeps_rest(self):
        text = ('You are Hermes, a calm voice.\n\nBackchannel policy: stay quiet.\n\nDelegation policy:\nall to Hermes\n\n'
                'Hand every question to Hermes.\n\nHandle only the conversation itself.\n\nWhile Hermes works:\n- talk\n\n'
                'Result policy: word for word.\n\n[Active agent identity]\nYou are the voice interface for the active agent/profile named "Iris".'
                '\nThis is a Discord voice channel.')
        out = subscription_context(text)
        self.assertTrue(out.startswith('Your name is Iris.'))
        for kept in ('Backchannel policy', 'Result policy', 'named "Iris"', 'Discord voice channel'):
            self.assertIn(kept, out)
        for dropped in ('You are Hermes, a calm', 'Delegation policy', 'Hand every question', 'Handle only', 'While Hermes works'):
            self.assertNotIn(dropped, out)
    def test_subscription_context_without_identity_is_untouched(self):
        self.assertEqual(subscription_context('You are Hermes, a calm voice.'), 'You are Hermes, a calm voice.')
