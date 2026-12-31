import re
import subprocess
import sys
from pathlib import Path

n = int(sys.argv[1])
slug, test_id = f"test-{n:02d}", f"TEST-{n:03d}"

pdfs = [p for p in Path("pdfs").glob("*.pdf") if re.search(rf"test\s*0*{n}(?!\d)", p.name, re.I)]
sols = [p for p in pdfs if "sol" in p.name.lower()]
ques = [p for p in pdfs if p not in sols]
if len(ques) != 1 or len(sols) != 1:
    sys.exit(f"Need 1 question PDF and 1 solution PDF for Test {n}, found: {[p.name for p in pdfs]}")

res = subprocess.run(
    [sys.executable, "build_test.py", str(ques[0]), str(sols[0]), test_id, slug],
    capture_output=True, text=True,
)
print(res.stdout + res.stderr)
if res.returncode or ": 25 Qs" not in res.stdout:
    sys.exit("Index not updated: expected 25 questions")

index = Path("index.html")
html = index.read_text(encoding="utf-8")
if f"tests/{slug}.html" not in html:
    link = f'      <li><a href="tests/{slug}.html">{test_id} (Test {n:02d})</a></li>\n'
    html = html.replace("    </ul>", link + "    </ul>", 1)
nums = [int(x) for x in re.findall(r'href="tests/test-(\d+)\.html"', html)]
html = re.sub(r"\d+ tests generated", f"{len(nums)} tests generated", html)
html = re.sub(r"\(01–\d+\)", f"(01–{max(nums):02d})", html)
index.write_text(html, encoding="utf-8")

# let build_all.py keep tests above 37 on a full rebuild
full = Path("build_all.py")
code = full.read_text(encoding="utf-8")
code = code.replace("num <= 37", "num <= 99").replace("01-37", "01-99")
code = code.replace("for num in range(1, 38):", "for num in sorted(groups):")
full.write_text(code, encoding="utf-8")
print(f"Added {test_id} to index.html")
