"""Floating panel themes: folders with theme.json, built in or added by the user.

theme.json: {"name": "...", "scripts": [...], "styles": [...],
             "options": [{"key": "...", "label": "...", "default": "...", "choices": [["value", "label"], ...]}]}
Themes are plain HTML, CSS and JavaScript drawn by web/host.html, so any platform panel that can
host a web view can use them. Each platform adds its own user folder after BUILTIN_THEMES; a later
folder replaces a theme with the same id. Importing this module never touches a desktop.
"""
import json
from pathlib import Path

BUILTIN_THEMES = Path(__file__).with_name('themes')
HOST_PAGE = Path(__file__).with_name('web') / 'host.html'
DEFAULT_THEME = 'classic'


def discover_themes(directories):
    """Theme specs by folder name, with the folder and its file:// base for the panel page."""
    themes = {}
    for directory in directories:
        for manifest in sorted(Path(directory).glob('*/theme.json')):
            try:
                spec = json.loads(manifest.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(spec, dict) and isinstance(spec.get('name'), str):
                themes[manifest.parent.name] = dict(spec, id=manifest.parent.name, folder=manifest.parent,
                                                    base=manifest.parent.as_uri() + '/')
    return themes


def theme_options(spec, chosen):
    """Every option of the theme with the user's choice, or the theme's default."""
    options = {}
    for option in spec.get('options', []):
        keys = [key for key, _ in option['choices']]
        value = chosen.get(option['key'])
        options[option['key']] = value if value in keys else option.get('default', keys[0])
    return options
