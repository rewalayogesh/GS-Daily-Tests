import re
import subprocess
import sys
from pathlib import Path

PDF_DIR = Path("pdfs")
OUT_DIR = Path("tests")
SOLUTION_WORDS = ("sol", "ans", "key", "exp")


def extract_test_number(filename: str) -> int | None:
    match = re.search(r"(?:test|t)?[\s_\-]*0*(\d{1,2})(?!\d)", filename, re.I)
    if not match:
        return None
    num = int(match.group(1))
    return num if 1 <= num <= 99 else None


def is_solution(filename: str) -> bool:
    stem = Path(filename).stem.lower()
    return any(word in stem for word in SOLUTION_WORDS)


def main():
    groups: dict[int, dict[str, list[Path]]] = {}
    for pdf in sorted(PDF_DIR.glob("*.pdf")):
        num = extract_test_number(pdf.name)
        if num is None:
            print(f"SKIP (no test number 01-99): {pdf.name}")
            continue
        bucket = groups.setdefault(num, {"q": [], "s": []})
        if is_solution(pdf.name):
            bucket["s"].append(pdf)
        else:
            bucket["q"].append(pdf)

    built = []
    for num in sorted(groups):
        bucket = groups.get(num)
        if not bucket or not bucket["q"] or not bucket["s"]:
            print(f"MISSING PAIR for Test {num:02d}: {bucket or 'no files'}")
            continue

        q_pdf = bucket["q"][0]
        s_pdf = bucket["s"][0]
        test_id = f"TEST-{num:03d}"
        slug = f"test-{num:02d}"

        res = subprocess.run(
            [sys.executable, "build_test.py", str(q_pdf), str(s_pdf), test_id, slug],
            capture_output=True,
            text=True,
        )
        output = (res.stdout + res.stderr).strip()
        print(f"[{num:02d}] {output}")
        if res.returncode == 0:
            built.append((num, test_id, f"tests/{slug}.html"))

    links = "\n".join(
        f'      <li><a href="{href}">{test_id} (Test {num:02d})</a></li>'
        for num, test_id, href in built
    )
    index_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>GS Daily Tests (01–37)</title>
  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #f4f6f9; color: #1e293b; }}
    main {{ max-width: 760px; margin: 32px auto; padding: 24px; background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; }}
    ul {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 10px; padding: 0; list-style: none; }}
    a {{ display: block; padding: 10px 12px; border: 1px solid #e2e8f0; border-radius: 8px; color: #1d4ed8; text-decoration: none; font-weight: 600; }}
    a:hover {{ background: #eff6ff; }}
  </style>
</head>
<body>
  <main>
    <h1 style="margin-top:0;">GS Daily Tests</h1>
    <p>{len(built)} tests generated from <code>pdfs/</code>.</p>
    <ul>
{links}
    </ul>
  </main>
</body>
</html>
"""
    Path("index.html").write_text(index_html, encoding="utf-8")
    print(f"\nDone: built {len(built)} tests and updated index.html.")


if __name__ == "__main__":
    main()