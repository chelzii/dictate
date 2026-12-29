import json
import tempfile
import unittest
from pathlib import Path

from dictate import theming
from dictate.config import setting_value


class ThemeTests(unittest.TestCase):
    def test_built_in_themes_are_complete(self):
        themes = theming.discover_themes([theming.BUILTIN_THEMES])
        self.assertLessEqual({'classic', 'glow', 'pet'}, set(themes))
        self.assertTrue(theming.HOST_PAGE.is_file())
        for theme in themes.values():
            folder = Path(theme['base'][len('file://'):])
            for name in theme.get('scripts', []) + theme.get('styles', []):
                self.assertTrue((folder / name).is_file(), (theme['id'], name))
            for option in theme.get('options', []):
                self.assertIn(option['default'], [key for key, _ in option['choices']])

    def test_user_theme_replaces_built_in_and_bad_manifest_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            user = Path(directory)
            (user / 'glow').mkdir()
            (user / 'glow/theme.json').write_text(json.dumps({'name': '我的浮光', 'scripts': ['a.js']}))
            (user / 'broken').mkdir()
            (user / 'broken/theme.json').write_text('{not json')
            themes = theming.discover_themes([theming.BUILTIN_THEMES, user])
        self.assertEqual(themes['glow']['name'], '我的浮光')
        self.assertTrue(themes['glow']['base'].endswith('/glow/'))
        self.assertNotIn('broken', themes)
        self.assertIn('classic', themes)

    def test_options_fall_back_to_defaults(self):
        spec = theming.discover_themes([theming.BUILTIN_THEMES])['glow']
        self.assertEqual(theming.theme_options(spec, {}), {'tone': 'violet'})
        self.assertEqual(theming.theme_options(spec, {'tone': 'mint'}), {'tone': 'mint'})
        self.assertEqual(theming.theme_options(spec, {'tone': 'neon'}), {'tone': 'violet'})

    def test_only_valid_theme_settings_are_kept(self):
        self.assertEqual(setting_value('theme', 'pet'), 'pet')
        self.assertIsNone(setting_value('theme', 3))
        self.assertEqual(setting_value('themeOptions', {'pet': {'pet': 'frog'}}), {'pet': {'pet': 'frog'}})
        self.assertIsNone(setting_value('themeOptions', {'pet': 'frog'}))
