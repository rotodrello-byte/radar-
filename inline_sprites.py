# -*- coding: utf-8 -*-
"""Вшиває WebP-спрайти (tools/blender_sprites.py) в index.html між /*SPR-BEGIN*/ і /*SPR-END*/.
python tools/inline_sprites.py <dir_with_webp> [index.html]"""
import sys, os, base64, re

d = sys.argv[1]
html = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "index.html")
names = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".webp"))
rows = []
for n in names:
    b = base64.b64encode(open(os.path.join(d, n + ".webp"), "rb").read()).decode()
    rows.append(f"  {n}: 'data:image/webp;base64,{b}'")
block = "/*SPR-BEGIN*/\nconst SPR = {\n" + ",\n".join(rows) + "\n};\n/*SPR-END*/"
src = open(html, encoding="utf-8").read()
new, k = re.subn(r"/\*SPR-BEGIN\*/.*?/\*SPR-END\*/", lambda m: block, src, flags=re.S)
assert k == 1, "маркерів SPR не знайдено"
open(html, "w", encoding="utf-8", newline="\n").write(new)
print(f"OK {len(names)} спрайтів, {sum(len(r) for r in rows) // 1024} КБ: {', '.join(names)}")
