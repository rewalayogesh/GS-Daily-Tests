import html
import json
import re
import sys
from pathlib import Path
import pymupdf

SHEETS_WEBHOOK_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbxIYc2Xb1LItHfuSTMvQ6zaCRujdYmTNVY4qiQiU4rZi61IN8I_hkjRzrlkC6OJLCnnCg/exec"
)

DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
PAGE_NOISE_RE = re.compile(
    r"(?im)^(?:Prelims Navigator Program.*|Shared Freely By.*|https?://t\.me/\S*"
    r"|Test ?- ?\d+ ?\(.*\).*(?:\n\d{1,3}$)?)(?:\n|$)"
)


def strip_hindi_content(text: str) -> str:
    """Drop Hindi lines regardless of how many Devanagari characters are on the page."""
    kept: list[str] = []
    for line in text.splitlines():
        dev = len(DEVANAGARI_RE.findall(line))
        eng = len(ASCII_LETTER_RE.findall(line))
        if dev > 0 and dev >= eng:
            continue
        cleaned_line = DEVANAGARI_RE.sub("", line)
        cleaned_line = re.sub(r"[ \t]+", " ", cleaned_line).strip()
        if cleaned_line:
            kept.append(cleaned_line)
    return "\n".join(kept)


def clean_text(raw: str) -> str:
    text = raw.replace("\u200b", "").replace("\ufeff", "").replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"(?m)^(\d)[ \t\n](\d)[ \t\n]*\.", r"\1\2.", text)
    text = re.sub(
        r"(?m)^(\d)[ \t\n](\d)[ \t\n](\d)[ \t\n]*\.",
        r"\1\2\3.",
        text,
    )
    return text


def read_pdf_pages(pdf_path: Path) -> list[str]:
    """Never drop a page based on Hindi count; strip Hindi content on every page."""
    doc = pymupdf.open(pdf_path)
    pages: list[str] = []
    for page in doc:
        raw = clean_text(page.get_text("text"))
        cleaned = clean_text(strip_hindi_content(raw))
        if cleaned.strip():
            pages.append(cleaned)
    return pages


def detect_pdf_metadata(text: str, question_count: int) -> tuple[float, int]:
    header = text[:3000]
    marks_match = re.search(
        r"(?:Max(?:imum)?\.?\s*Marks|Total\s*Marks)\s*[:\-]?\s*(\d+(?:\.\d+)?)",
        header,
        re.I,
    )
    max_marks = float(marks_match.group(1)) if marks_match else float(question_count * 2)

    mins_match = re.search(
        r"(?:Time(?:\s*Allowed)?|Duration)\s*[:\-]?\s*(\d+)\s*(?:min(?:ute)?s?)",
        header,
        re.I,
    )
    hrs_match = re.search(
        r"(?:Time(?:\s*Allowed)?|Duration)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(?:hour|hr)s?",
        header,
        re.I,
    )
    if mins_match:
        minutes = int(mins_match.group(1))
    elif hrs_match:
        minutes = int(round(float(hrs_match.group(1)) * 60))
    else:
        minutes = max(1, int(round(question_count * 1.2)))
    return max_marks, minutes


def english_score(candidate: dict) -> int:
    combined = candidate["q"] + " " + " ".join(candidate["options"].values())
    return len(ASCII_LETTER_RE.findall(combined))


def parse_questions(pages: list[str]) -> dict[int, dict]:
    body_pages = [
        p
        for p in pages
        if re.search(r"(?m)^\s*\([aA]\)", p) and re.search(r"(?m)^\s*\([bB]\)", p)
    ]
    if not body_pages:
        body_pages = [
            p for p in pages if re.search(r"\([aA]\)", p) and re.search(r"\([bB]\)", p)
        ]
    full_text = "\n" + "\n".join(body_pages if body_pages else pages)
    # Remove footer and watermark lines only, never the text around them
    full_text = PAGE_NOISE_RE.sub("", full_text)
    full_text = re.sub(r"(?m)^\d{1,3} ?\.\n(?=\d{1,3} ?\.)", "", full_text)

    q_header_re = re.compile(r"(?m)^\s*(?:Q\.?\s*)?(\d{1,3})\s*\.\s*")
    opt_line_re = re.compile(r"(?m)^\s*\(([a-dA-D])\)\s*")
    opt_any_re = re.compile(r"(?:^|[\n\s])\(([a-dA-D])\)\s*")

    def pick_abcd(block: str, pattern: re.Pattern[str]) -> dict[str, tuple[int, int]]:
        chosen: dict[str, tuple[int, int]] = {}
        for om in pattern.finditer(block):
            key = om.group(1).lower()
            if key == "a":
                chosen = {"a": (om.start(), om.end())}
            elif key == "b" and "a" in chosen:
                chosen["b"] = (om.start(), om.end())
            elif key == "c" and "b" in chosen:
                chosen["c"] = (om.start(), om.end())
            elif key == "d" and "c" in chosen:
                chosen["d"] = (om.start(), om.end())
        return chosen

    def clean_opt(chunk: str) -> str:
        return re.sub(r"\s+", " ", chunk).strip()

    # Collect every question header occurrence (including bilingual duplicates)
    headers = [
        (int(m.group(1)), m.start(), m.end())
        for m in q_header_re.finditer(full_text)
        if 1 <= int(m.group(1)) <= 150
    ]

    # Filter out inner numbered list items (1., 2., 3.) that sit before the parent's (a)-(d)
    real_headers: list[tuple[int, int, int]] = []
    min_next_pos = 0
    for q_num, start_idx, end_idx in headers:
        if start_idx < min_next_pos:
            continue
        # Find the (d) option ending this question block if one follows before the next header
        opt_d = re.search(r"(?m)^\s*\([dD]\)\s*", full_text[end_idx:])
        if not opt_d:
            opt_d = re.search(r"\([dD]\)\s*", full_text[end_idx:])
        real_headers.append((q_num, start_idx, end_idx))
        if opt_d:
            min_next_pos = end_idx + opt_d.end()
        else:
            min_next_pos = end_idx + 1

    parsed: dict[int, dict] = {}
    seen_fingerprints: set[str] = set()

    for i, (q_num, _, body_start) in enumerate(real_headers):
        block_end = (
            real_headers[i + 1][1] if i + 1 < len(real_headers) else len(full_text)
        )
        block = full_text[body_start:block_end]

        chosen_opts = pick_abcd(block, opt_line_re)
        if set(chosen_opts.keys()) != {"a", "b", "c", "d"}:
            chosen_opts = pick_abcd(block, opt_any_re)
        if set(chosen_opts.keys()) != {"a", "b", "c", "d"}:
            continue

        a_s, a_e = chosen_opts["a"]
        b_s, b_e = chosen_opts["b"]
        c_s, c_e = chosen_opts["c"]
        d_s, d_e = chosen_opts["d"]

        stem = block[:a_s].strip()
        stem = re.sub(
            r"\n(?!\s*(?:\d+\.|[IVX]+\.|Statement|Select|Which|How|Consider))",
            " ",
            stem,
        )
        stem = re.sub(r"[ \t]+", " ", stem).strip()

        candidate = {
            "q": stem,
            "options": {
                "a": clean_opt(block[a_e:b_s]),
                "b": clean_opt(block[b_e:c_s]),
                "c": clean_opt(block[c_e:d_s]),
                "d": clean_opt(block[d_e:]),
            },
        }

        # Require real English content so stripped Hindi skeletons never win
        eng_count = english_score(candidate)
        if eng_count < 12 or len(stem) < 10:
            continue

        # Deduplicate by question number (keeping the richest English version) and text fingerprint
        fingerprint = re.sub(r"[^a-z0-9]+", "", stem.lower())[:120]
        if q_num in parsed:
            if eng_count > english_score(parsed[q_num]):
                parsed[q_num] = candidate
            continue
        if fingerprint in seen_fingerprints:
            continue

        seen_fingerprints.add(fingerprint)
        parsed[q_num] = candidate

    return parsed


def parse_solutions(pages: list[str]) -> dict[int, dict]:
    full_text = "\n".join(pages)
    answers: dict[int, str] = {}

    for m in re.finditer(
        r"\bQ\.?\s*(\d{1,3})\s*[\.\):\-]\s*\(?([a-dA-D])\)?\b", full_text
    ):
        num = int(m.group(1))
        if num not in answers:
            answers[num] = m.group(2).lower()

    key_idx = full_text.upper().find("ANSWER KEY")
    exp_text = full_text[key_idx + len("ANSWER KEY") :] if key_idx != -1 else full_text
    exp_start_match = re.search(
        r"(?:Explanation|Solution|Q\.?\s*1\s*[\.\):].{25,})",
        exp_text,
        re.I | re.S,
    )
    exp_body = "\n" + (exp_text[exp_start_match.start() :] if exp_start_match else exp_text)

    explanations: dict[int, str] = {}
    markers = list(
        re.finditer(
            r"\n\s*(?:Q\.?\s*|Question\s+)(\d{1,3})\s*[\.\):\-]\s*",
            exp_body,
            re.I,
        )
    )
    for i, m in enumerate(markers):
        num = int(m.group(1))
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(exp_body)
        chunk = exp_body[start:end]
        chunk = re.sub(
            r"Prelims Navigator Program.*?(?:\n\d+)?", " ", chunk, flags=re.I | re.S
        )
        chunk = re.sub(r"Test\s*-\s*\d+\s*\([^)]*\)", " ", chunk, flags=re.I)
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if len(chunk) > 20 and (num not in explanations or len(chunk) > len(explanations[num])):
            explanations[num] = chunk

    solutions: dict[int, dict] = {}
    for num, ans in sorted(answers.items()):
        solutions[num] = {
            "answer": ans,
            "explanation": explanations.get(
                num, "Refer to the solution booklet for detailed explanation."
            ),
        }
    return solutions


def build_html(
    test_id: str, test_name: str, items: list[dict], max_marks: float, minutes: int
) -> str:
    total_q = len(items)
    mark_per_q = max_marks / total_q if total_q else 2.0
    penalty_per_wrong = mark_per_q / 3.0
    max_label = int(max_marks) if max_marks.is_integer() else round(max_marks, 2)
    mark_label = int(mark_per_q) if mark_per_q.is_integer() else round(mark_per_q, 2)
    items_json = json.dumps(items, ensure_ascii=False)

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n'
        '  <meta charset="UTF-8" />\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f"  <title>{html.escape(test_name)} | Online Test Portal</title>\n"
        "  <style>\n"
        "    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #f4f6f9; color: #1e293b; line-height: 1.55; }\n"
        "    header { position: sticky; top: 0; background: #fff; border-bottom: 1px solid #e2e8f0; padding: 12px 20px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; }\n"
        "    .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }\n"
        "    .timer { font-variant-numeric: tabular-nums; font-weight: 700; padding: 6px 12px; border-radius: 8px; background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; }\n"
        "    button { border: none; border-radius: 8px; padding: 8px 14px; font-weight: 600; cursor: pointer; }\n"
        "    button:disabled { opacity: 0.5; cursor: not-allowed; }\n"
        "    main { max-width: 900px; margin: 20px auto 48px; padding: 0 16px; }\n"
        "    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 18px; margin-bottom: 14px; }\n"
        "    .hidden { display: none; }\n"
        "    .q-text { white-space: pre-line; font-weight: 500; margin: 0 0 10px; }\n"
        "    label.opt { display: flex; gap: 8px; padding: 8px 10px; border: 1px solid #e2e8f0; border-radius: 8px; margin-bottom: 6px; cursor: pointer; }\n"
        "    .exp { margin-top: 10px; padding: 10px 12px; background: #f8fafc; border-left: 4px solid #1d4ed8; border-radius: 6px; }\n"
        "  </style>\n</head>\n<body>\n"
        "  <header>\n"
        f'    <div><strong>{html.escape(test_name)}</strong>'
        f'<div style="font-size:0.82rem;color:#64748b;">{total_q} Questions &bull; Max Marks: {max_label} &bull; +{mark_label} Correct, -{penalty_per_wrong:.2f} Wrong</div></div>\n'
        '    <div class="controls">\n'
        f'      <span id="timer" class="timer">{minutes:02d}:00</span>\n'
        '      <button id="startBtn" style="background:#15803d;color:#fff;" type="button">Start Timer</button>\n'
        '      <button id="stopBtn" style="background:#e2e8f0;color:#1e293b;" type="button">Stop Timer</button>\n'
        '      <button id="submitBtn" style="background:#1d4ed8;color:#fff;" type="button">Submit Test</button>\n'
        "    </div>\n  </header>\n  <main>\n"
        '    <section id="result" class="card hidden"></section>\n'
        '    <section id="explanations" class="hidden"></section>\n'
        '    <form id="quiz"></form>\n'
        "  </main>\n  <script>\n"
        f"    const TEST_ID = {json.dumps(test_id)};\n"
        f"    const TEST_NAME = {json.dumps(test_name)};\n"
        f"    const SHEETS_WEBHOOK_URL = {json.dumps(SHEETS_WEBHOOK_URL)};\n"
        f"    const questions = {items_json};\n"
        "    const totalQuestions = questions.length;\n"
        f"    const maxMarks = {max_marks};\n"
        f"    const markPerQ = {mark_per_q};\n"
        f"    const penaltyPerWrong = {penalty_per_wrong};\n"
        f"    const totalSeconds = {minutes * 60};\n"
        "    let remaining = totalSeconds, timerId = null, started = false, submitted = false;\n"
        '    const timerEl = document.getElementById("timer");\n'
        '    const startBtn = document.getElementById("startBtn");\n'
        '    const stopBtn = document.getElementById("stopBtn");\n'
        '    const submitBtn = document.getElementById("submitBtn");\n'
        '    const quizEl = document.getElementById("quiz");\n'
        '    const resultEl = document.getElementById("result");\n'
        '    const expEl = document.getElementById("explanations");\n'
        "    questions.forEach((item, idx) => {\n"
        "      const card = document.createElement('div'); card.className = 'card';\n"
        "      const head = document.createElement('div'); head.style.cssText = 'color:#1d4ed8;font-weight:700;margin-bottom:6px;';\n"
        "      head.textContent = 'Question ' + (idx + 1) + ' of ' + totalQuestions;\n"
        "      const qt = document.createElement('p'); qt.className = 'q-text'; qt.textContent = item.q;\n"
        "      card.appendChild(head); card.appendChild(qt);\n"
        "      Object.entries(item.options).forEach(([k, v]) => {\n"
        "        const lbl = document.createElement('label'); lbl.className = 'opt';\n"
        "        const inp = document.createElement('input'); inp.type = 'radio'; inp.name = 'q' + idx; inp.value = k;\n"
        "        const sp = document.createElement('span'); sp.textContent = '(' + k + ') ' + v;\n"
        "        lbl.appendChild(inp); lbl.appendChild(sp); card.appendChild(lbl);\n"
        "      });\n"
        "      quizEl.appendChild(card);\n"
        "    });\n"
        "    function renderTimer() {\n"
        "      const m = Math.floor(remaining / 60), s = remaining % 60;\n"
        "      timerEl.textContent = String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');\n"
        "    }\n"
        "    startBtn.onclick = () => {\n"
        "      if (started || submitted) return;\n"
        "      started = true; startBtn.disabled = true; startBtn.textContent = 'Running'; stopBtn.disabled = true;\n"
        "      timerId = setInterval(() => { remaining -= 1; renderTimer(); if (remaining <= 0) submitTest(); }, 1000);\n"
        "    };\n"
        "    stopBtn.onclick = () => { if (!started && !submitted) { remaining = totalSeconds; renderTimer(); } };\n"
        "    function submitTest() {\n"
        "      if (submitted) return;\n"
        "      submitted = true; clearInterval(timerId);\n"
        "      let correct = 0, wrong = 0, unattempted = 0;\n"
        "      expEl.innerHTML = '<h2>Answer Key &amp; Explanations</h2>';\n"
        "      questions.forEach((item, idx) => {\n"
        "        const pick = document.querySelector('input[name=\"q' + idx + '\"]:checked');\n"
        "        const chosen = pick ? pick.value : null;\n"
        "        if (!chosen) unattempted += 1;\n"
        "        else if (chosen === item.answer) correct += 1;\n"
        "        else wrong += 1;\n"
        "        const ec = document.createElement('div'); ec.className = 'card';\n"
        "        const meta = document.createElement('div');\n"
        "        meta.textContent = 'Q' + (idx + 1) + '. Your answer: ' + (chosen ? '(' + chosen + ')' : 'Unattempted') + ' | Correct: (' + item.answer + ')';\n"
        "        meta.style.fontWeight = '700';\n"
        "        const ex = document.createElement('div'); ex.className = 'exp'; ex.textContent = item.explanation;\n"
        "        ec.appendChild(meta); ec.appendChild(ex); expEl.appendChild(ec);\n"
        "      });\n"
        "      const scoreRaw = correct * markPerQ - wrong * penaltyPerWrong;\n"
        "      const score100 = maxMarks ? (scoreRaw / maxMarks) * 100 : 0;\n"
        "      resultEl.innerHTML = '<h2 style=\"margin-top:0;\">Score: ' + scoreRaw.toFixed(2) + ' / ' + maxMarks + ' (' + score100.toFixed(2) + ' / 100)</h2>' +\n"
        "        '<p>Total Questions: ' + totalQuestions + ' &bull; Correct: ' + correct + ' &bull; Wrong: ' + wrong + ' &bull; Unattempted: ' + unattempted + '</p>';\n"
        "      quizEl.classList.add('hidden'); resultEl.classList.remove('hidden'); expEl.classList.remove('hidden');\n"
        "      startBtn.disabled = true; stopBtn.disabled = true; submitBtn.disabled = true;\n"
        "      if (SHEETS_WEBHOOK_URL.startsWith('http')) {\n"
        "        fetch(SHEETS_WEBHOOK_URL, {\n"
        "          method: 'POST', mode: 'no-cors', headers: { 'Content-Type': 'application/json' },\n"
        "          body: JSON.stringify({\n"
        "            testId: TEST_ID, testName: TEST_NAME, submittedAt: new Date().toISOString(),\n"
        "            totalQuestions, maxMarks, scoreRaw: Number(scoreRaw.toFixed(2)),\n"
        "            scoreOutOf100: Number(score100.toFixed(2)), correct, wrong, unattempted,\n"
        "            timeTakenSeconds: totalSeconds - remaining, status: 'Completed'\n"
        "          })\n"
        "        });\n"
        "      }\n"
        "    }\n"
        "    submitBtn.onclick = submitTest;\n"
        "  </script>\n</body>\n</html>\n"
    )


def main() -> None:
    if len(sys.argv) != 5:
        print("Usage: python3 build_test.py <questions.pdf> <solutions.pdf> <TEST-ID> <output-slug>")
        sys.exit(1)

    q_pdf = Path(sys.argv[1])
    s_pdf = Path(sys.argv[2])
    test_id = sys.argv[3]
    slug = sys.argv[4]

    q_pages = read_pdf_pages(q_pdf)
    s_pages = read_pdf_pages(s_pdf)
    questions = parse_questions(q_pages)
    solutions = parse_solutions(s_pages)

    items: list[dict] = []
    for num in sorted(questions):
        if num in solutions:
            items.append(
                {
                    "q": questions[num]["q"],
                    "options": questions[num]["options"],
                    "answer": solutions[num]["answer"],
                    "explanation": solutions[num]["explanation"],
                }
            )

    if not items:
        print(f"Error: 0 matching questions (parsed Q={len(questions)}, SOL={len(solutions)}).")
        sys.exit(1)

    max_marks, minutes = detect_pdf_metadata("\n".join(q_pages[:2]), len(items))
    out_path = Path("tests") / f"{slug}.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_html(test_id, test_id, items, max_marks, minutes), encoding="utf-8")
    missing_q = sorted(set(solutions) - set(questions))
    extra = f" | missing Q: {missing_q}" if missing_q else ""
    print(f"Built {out_path}: {len(items)} Qs, Max Marks {max_marks:g}, Timer {minutes} min.{extra}")


if __name__ == "__main__":
    main()