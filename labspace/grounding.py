"""Grounding pass: after the paper is written, the writer model checks it
against its sources and the paper is edited in plain, checkable ways.

1. Citations. Each cited work is checked against the sentence that cites it,
   using the work's title and abstract. A citation the abstract does not
   support is removed from that sentence (a sentence whose subject was the
   unsupported work is dropped). Nothing is reworded here, so this step can
   only take claims of support away, never add them.
2. Data statements (off by default). The model compares the paper's statements about its own
   data with the experimental log and proposes minimal replacements. An edit
   is applied only if its old text occurs exactly once in the paper and every
   number in the new text already appears in the log or in the old text, so a
   fix cannot bring in a value from nowhere. That guard is not enough: on the
   2026-12-21 batch the model miscounted the log and rewrote correct totals
   (22 topics to 20, 16 cities to 15), and both numbers were in the log. Leave
   it off until counts are checked by code.

Both steps take an ``ask(system, user) -> str`` callable, so the job uses the
model it writes with and tests can use any endpoint. Set PO_GROUNDING=0 to
turn the pass off and PO_GROUNDING_DATA=1 to turn step 2 on.
"""

import json
import re

CITE_RE = re.compile(r"\\(cite[a-zA-Z]*\*?)((?:\[[^\]]*\])*)\{([^}]*)\}")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")

CITE_SYSTEM = """You check whether cited works support the sentences that cite them.

For each item you get a sentence from a research paper, one citation key used in it, and that work's title and abstract. Decide whether the work, as its title and abstract describe it, supports what the sentence uses it for.

Answer "no" when the work is about a different subject, a different place, population, technology or field than the sentence's claim, or when it is cited as evidence for something its abstract does not address or argues against. Answer "no" when a field's growth, a count or a trend is cited to a work that studies something else within that field.
Answer "yes" when the work's abstract is about the sentence's subject and is consistent with what the sentence says it shows. Short abstracts do not mention every detail: do not answer "no" only because a specific number or date is missing.

Reply with JSON only:
{"unsupported": [<the item ids whose answer is "no">]}"""

DATA_SYSTEM = """You correct a research paper's statements about its own data.

The EXPERIMENTAL LOG is the complete ground truth for the paper's analyses: every value, table and statistic it may rely on, the data sources and their descriptions, and the dates the data were retrieved.

Read the PAPER SECTION and find each statement about the paper's own data or results, or about its data sources, that the log contradicts or cannot support. Typical problems:
- a statement about "all" or "every" group that is false for at least one group (for example "all p < 0.001" when one group has p = 0.001);
- a correlation, trend or difference described with the wrong direction or strength;
- a wrong extreme, ranking, first or peak;
- a fact about a data source (resolution, coverage, provider, dates) that differs from the log or is not in it;
- a retrieval date or year that differs from the log.
Do not flag rounding of a log value, wording, style, citations of other work, or method descriptions that agree with the log.

For each problem give an edit: "old" is an exact, contiguous piece of the section's LaTeX (a whole sentence or clause, copied character for character), and "new" is the smallest rewrite that the log supports, in the same LaTeX style. Use only values that appear in the log. If no correct version exists, make "new" an empty string to delete the sentence.

Reply with JSON only:
{"edits": [{"old": "<exact LaTeX from the section>", "new": "<replacement>", "why": "<the log values>"}]}
Use an empty list when every statement is supported."""


def parse_json(text):
    raw = str(text or "")
    fenced = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
    for candidate in (fenced.group(1) if fenced else None, raw, raw[raw.find("{"): raw.rfind("}") + 1]):
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
    return None


def body_bounds(tex):
    """Start and end of the text the checks may touch: the document body
    before the bibliography and the fixed statements."""
    start = tex.find("\\begin{document}")
    start = start + len("\\begin{document}") if start >= 0 else 0
    end = len(tex)
    for marker in ("\\section*{Data and Code Availability}", "\\bibliographystyle", "\\bibliography{", "\\end{document}"):
        i = tex.find(marker, start)
        if 0 <= i < end:
            end = i
    return start, end


def _plain(s):
    s = CITE_RE.sub(lambda m: "[" + "; ".join(k.strip() for k in m.group(3).split(",")) + "]", s)
    s = re.sub(r"\\(?:textbf|textit|emph|texttt|mathrm|text)\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", s).replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", s).strip()


def _sentence_span(tex, pos, lo, hi):
    """The sentence around position ``pos``, kept within [lo, hi) and within
    its paragraph."""
    a = pos
    while a > lo:
        if tex[a - 1] in ".!?" and a < len(tex) and tex[a].isspace() and not re.search(r"(?:e\.g|i\.e|et al|vs|Fig|cf)\.$", tex[max(lo, a - 7): a]):
            break
        if tex[a - 2: a] == "\n\n":
            break
        if tex[a - 1] == "\n" and tex[tex.rfind("\n", lo, a - 1) + 1: a].lstrip().startswith("\\"):
            break  # the line before is a command (\section{...}, \begin{...})
        a -= 1
    b = pos
    while b < hi:
        if tex[b] in ".!?" and (b + 1 >= len(tex) or tex[b + 1].isspace()) and not re.search(r"(?:e\.g|i\.e|et al|vs|Fig|cf)$", tex[max(lo, b - 6): b]):
            b += 1
            break
        if tex[b: b + 2] == "\n\n":
            break
        b += 1
    while a < b and tex[a].isspace():
        a += 1
    return a, b


def citation_items(tex, citation_map):
    """One item per (cite command, key) with a known abstract."""
    lo, hi = body_bounds(tex)
    items = []
    for m in CITE_RE.finditer(tex, lo, hi):
        keys = [k.strip() for k in m.group(3).split(",") if k.strip()]
        s, e = _sentence_span(tex, m.start(), lo, hi)
        for key in keys:
            work = (citation_map or {}).get(key)
            if not work:
                continue
            items.append({
                "id": len(items), "cite_start": m.start(), "key": key, "sentence": _plain(tex[s:e])[:1200],
                "title": str(work.get("title") or ""), "abstract": str(work.get("abstract") or "")[:1500],
            })
    return items


def remove_citations(tex, removals):
    """``removals`` maps a cite command's start offset to the keys to drop.
    Empty \\citep commands go; a \\citet whose every key goes takes its
    sentence with it (the work was the sentence's subject)."""
    lo, hi = body_bounds(tex)
    cuts = []  # (start, end, replacement)
    for m in CITE_RE.finditer(tex, lo, hi):
        drop = removals.get(m.start())
        if not drop:
            continue
        keys = [k.strip() for k in m.group(3).split(",") if k.strip()]
        kept = [k for k in keys if k not in drop]
        if kept:
            cuts.append((m.start(), m.end(), "\\" + m.group(1) + m.group(2) + "{" + ",".join(kept) + "}"))
        elif m.group(1).startswith("citet") or m.group(1) == "citeauthor":
            s, e = _sentence_span(tex, m.start(), lo, hi)
            cuts.append((s, e, ""))
        else:
            s = m.start()
            while s > lo and tex[s - 1] in " ~\t":
                s -= 1
            cuts.append((s, m.end(), ""))
    # Apply from the end; skip a cut that overlaps one already applied.
    out, last = tex, len(tex) + 1
    for s, e, rep in sorted(cuts, key=lambda c: c[0], reverse=True):
        if e > last:
            continue
        out = out[:s] + rep + out[e:]
        last = s
    return re.sub(r"[ \t]{2,}", " ", out)


def check_citations(tex, citation_map, ask, batch=12, log=print):
    items = citation_items(tex, citation_map)
    unsupported = set()
    for i in range(0, len(items), batch):
        chunk = items[i: i + batch]
        user = "\n\n".join(
            f'<item id="{it["id"]}">\n<sentence>{it["sentence"]}</sentence>\n<key>{it["key"]}</key>\n<title>{it["title"]}</title>\n<abstract>{it["abstract"] or "(no abstract)"}</abstract>\n</item>'
            for it in chunk
        )
        data = parse_json(ask(CITE_SYSTEM, user))
        if not isinstance(data, dict) or not isinstance(data.get("unsupported"), list):
            log(f"grounding: citation batch {i // batch + 1} gave no usable answer; left as is")
            continue
        ids = {it["id"] for it in chunk}
        unsupported |= {int(x) for x in data["unsupported"] if str(x).lstrip("-").isdigit() and int(x) in ids}
    removals = {}
    for it in items:
        if it["id"] in unsupported:
            removals.setdefault(it["cite_start"], set()).add(it["key"])
            log(f'grounding: dropped [{it["key"]}] from: {it["sentence"][:140]}')
    return remove_citations(tex, removals), len(unsupported), len(items)


def sections(tex):
    """(start, end) spans of the body split at \\section headings."""
    lo, hi = body_bounds(tex)
    marks = [m.start() for m in re.finditer(r"\\section\*?\{", tex[lo:hi])]
    cuts = [lo] + [lo + x for x in marks if x > 0] + [hi]
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if tex[a:b].strip()]


def _numbers(s):
    return {n.replace(",", "") for n in NUM_RE.findall(s)}


def edit_is_safe(old, new, log_text, log_numbers):
    if not old or old == new:
        return False
    return _numbers(new) <= (_numbers(old) | log_numbers)


def check_data(tex, log_text, ask, log=print):
    log_numbers = _numbers(log_text)
    applied = 0
    proposed = 0
    for a, b in reversed(sections(tex)):  # from the end, so earlier offsets stay valid
        part = tex[a:b]
        user = f"<experimental_log>\n{log_text[:60000]}\n</experimental_log>\n\n<paper_section>\n{part}\n</paper_section>"
        data = parse_json(ask(DATA_SYSTEM, user))
        if not isinstance(data, dict) or not isinstance(data.get("edits"), list):
            log("grounding: a data check gave no usable answer; section left as is")
            continue
        for ed in data["edits"]:
            if not isinstance(ed, dict):
                continue
            old, new = str(ed.get("old") or ""), str(ed.get("new") or "")
            proposed += 1
            if part.count(old) != 1:
                log(f"grounding: skipped an edit whose text isn't in the section exactly once: {old[:100]}")
                continue
            if not edit_is_safe(old, new, log_text, log_numbers):
                log(f"grounding: skipped an edit that adds numbers not in the log: {new[:100]}")
                continue
            part = part.replace(old, new)
            applied += 1
            log(f'grounding: "{old[:120]}" -> "{new[:120]}" ({str(ed.get("why") or "")[:120]})')
        tex = tex[:a] + part + tex[b:]
    return re.sub(r"[ \t]{2,}", " ", tex), applied, proposed


def ground(tex, log_text, citation_map, ask, log=print, data_edits=False):
    """The citation step, then the data step if asked for. Returns (tex, report)."""
    report = {}
    try:
        tex, dropped, checked = check_citations(tex, citation_map, ask, log=log)
        report["citations"] = {"checked": checked, "dropped": dropped}
    except Exception as exc:  # the paper still goes to LabSpace's own checks
        log(f"grounding: citation step failed: {exc}")
        report["citations"] = {"error": str(exc)[:300]}
    if not data_edits:
        report["data"] = {"skipped": True}
        return tex, report
    try:
        tex, applied, proposed = check_data(tex, log_text, ask, log=log)
        report["data"] = {"proposed": proposed, "applied": applied}
    except Exception as exc:
        log(f"grounding: data step failed: {exc}")
        report["data"] = {"error": str(exc)[:300]}
    return tex, report
