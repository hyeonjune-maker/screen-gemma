import unittest
from screen_gemma.config import AppConfig
from screen_gemma.translator import EchoTranslator, OllamaTranslator, TranslationError

class LocalTests(unittest.TestCase):
    def test_echo(self):
        out = EchoTranslator(AppConfig()).translate_text('Hello', 'en', 'ko')
        self.assertEqual(out.translated_text, '[en->ko] Hello')

    def test_loopback(self):
        client = OllamaTranslator(AppConfig())
        self.assertFalse(client.session.trust_env)
        for url in ['http://example.org', 'http://localhost@example.org', 'http://localhost/path']:
            with self.assertRaises(TranslationError):
                OllamaTranslator(AppConfig(ollama_url=url))
