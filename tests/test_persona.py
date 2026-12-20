import unittest
from persona import agent_name, identity_first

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
