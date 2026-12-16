"""Generate Simplified Chinese UI and pairing guide from public English source.

Uses machine translation; security-sensitive wording must be reviewed by a human.
No runtime/user data is sent. Preserve format placeholders and HTML code blocks.
"""
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from html import escape, unescape
from pathlib import Path
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from check_strings import translated, unescape

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = re.compile(r'\{\d+\}')

def translate(text):
    # The translation API sometimes inserts spaces inside format items.
    if not text.strip() or not re.search(r'[A-Za-z]{2}', text):
        return text
    url = 'https://translate.googleapis.com/translate_a/single?' + urlencode({
        'client': 'gtx', 'sl': 'en', 'tl': 'zh-CN', 'dt': 't', 'q': text,
    })
    for attempt in range(5):
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urlopen(req, timeout=45) as response:
                result = ''.join(part[0] or '' for part in json.load(response)[0])
            result = re.sub(r'\{\s*(\d+)\s*\}', r'{\1}', result)
            if sorted(PLACEHOLDER.findall(text)) != sorted(PLACEHOLDER.findall(result)):
                raise ValueError('Format placeholders changed')
            return result
        except Exception:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)

class Guide(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts = []
        self.skip = 0
    def handle_starttag(self, tag, attrs):
        self.parts.append(('raw', self.get_starttag_text()))
        if tag in {'script', 'style', 'pre', 'code'}:
            self.skip += 1
    def handle_startendtag(self, tag, attrs):
        self.parts.append(('raw', self.get_starttag_text()))
    def handle_endtag(self, tag):
        self.parts.append(('raw', f'</{tag}>'))
        if tag in {'script', 'style', 'pre', 'code'}:
            self.skip -= 1
    def handle_data(self, data):
        self.parts.append(('text' if not self.skip and re.search(r'[A-Za-z]{2}', data) else 'raw', data))
    def handle_entityref(self, name): self.parts.append(('raw', f'&{name};'))
    def handle_charref(self, name): self.parts.append(('raw', f'&#{name};'))
    def handle_decl(self, decl): self.parts.append(('raw', f'<!{decl}>'))
    def handle_comment(self, data): self.parts.append(('raw', f'<!--{data}-->'))

english = translated()
# Keep the reviewed/manual translations already in the repository.
existing_source = (ROOT / 'app/ChineseStrings.cs').read_text(encoding='utf-8')
existing = {unescape(k): unescape(v) for k, v in re.findall(
    r'\["((?:[^"\\]|\\.)*)"\]\s*=\s*"((?:[^"\\]|\\.)*)"', existing_source)}
guide = Guide()
guide.feed((ROOT / 'docs/pairing.html').read_text(encoding='utf-8'))
texts = list(dict.fromkeys([v for k, v in english.items() if k not in existing] + [p for kind, p in guide.parts if kind == 'text']))
print(f'Translating {len(texts)} unique public UI and guide strings', flush=True)
with ThreadPoolExecutor(max_workers=8) as pool:
    results = list(pool.map(translate, texts))
translations = dict(zip(texts, results))

def cs(text): return json.dumps(text, ensure_ascii=False)
lines = ['namespace MuseWindows;', '', '// Machine-translated; review safety-sensitive wording before relying on it.',
         'internal static class ChineseStrings', '{', '    public static readonly Dictionary<string, string> Values = new()', '    {']
for key, value in english.items():
    result = existing[key] if key in existing else translations[value]
    if sorted(PLACEHOLDER.findall(key)) != sorted(PLACEHOLDER.findall(result)):
        raise ValueError(f'Placeholder mismatch: {key}')
    lines.append(f'        [{cs(key)}] = {cs(result)},')
lines += ['    };', '}', '']
(ROOT / 'app/ChineseStrings.cs').write_text('\n'.join(lines), encoding='utf-8')
html = ''.join(escape(translations[value], quote=False) if kind == 'text' else value for kind, value in guide.parts)
(ROOT / 'docs/pairing.zh-CN.html').write_text(html.replace('<html lang="en">', '<html lang="zh-CN">'), encoding='utf-8')
print(f'Generated {len(english)} UI translations and Chinese pairing guide', flush=True)
