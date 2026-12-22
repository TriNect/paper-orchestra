# Copyright 2026 Trinect LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""LabSpace paper job: one PaperOrchestra run for one Agent Labs lab.

Reads   <job>/input.json   (written by the LabSpace API)
Writes  <job>/out/...      (PaperOrchestra's working files)
        <job>/result.json  (what the API reads back)
        <job>/final.pdf    (the compiled paper, when it compiled)

input.json:
  title, idea_md, experimental_log_md, research_cutoff,
  data_statement, ai_statement     (LaTeX-safe text for the fixed sections)
  author_tex                       (LaTeX-safe author line; agents are never authors)
  figures: [{name, caption, chart: {type, title, x_label, y_label,
             series: [{name, points: [[x, y], ...]}]}}]

Usage: python -m labspace.run_job /workspace/job
"""

import json
import os
import re
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _plot(chart, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    kind = chart.get("type") or "line"
    series = chart.get("series") or []
    for i, s in enumerate(series):
        pts = [p for p in (s.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2 and p[1] is not None]
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        label = s.get("name") or None
        if kind == "bar":
            width = 0.8 / max(1, len(series))
            offset = (i - (len(series) - 1) / 2) * width
            numeric = all(isinstance(x, (int, float)) for x in xs)
            pos = [x + offset for x in xs] if numeric else list(range(len(xs)))
            ax.bar(pos, ys, width=width if numeric else 0.8, label=label)
            if not numeric:
                ax.set_xticks(range(len(xs)))
                ax.set_xticklabels([str(x) for x in xs], rotation=45, ha="right", fontsize=7)
        elif kind == "scatter":
            ax.scatter(xs, ys, s=12, label=label)
        else:
            ax.plot(xs, ys, marker="o", markersize=2.5, linewidth=1.4, label=label)
    ax.set_xlabel(chart.get("x_label") or "")
    ax.set_ylabel(chart.get("y_label") or "")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    if len(series) > 1:
        ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


_VERBATIM_ARGS = ("cite", "citep", "citet", "citealp", "citeauthor", "citeyear", "ref", "eqref", "autoref", "label",
                  "url", "href", "includegraphics", "input", "include", "bibliography", "bibliographystyle", "graphicspath", "usepackage", "documentclass")


def escape_text_underscores(tex):
    """Escapes "_" that sit in running text (outside math and outside the
    arguments of commands such as \\cite or \\includegraphics). An unescaped
    underscore in text switches LaTeX into math and garbles the line."""
    start = tex.find("\\begin{document}")
    head, body = (tex[:start], tex[start:]) if start >= 0 else ("", tex)
    out, i, n = [], 0, len(body)
    math = None  # "$", "$$", "\\(", "\\[", or an environment name
    math_envs = ("equation", "equation*", "align", "align*", "gather", "gather*", "multline", "multline*", "eqnarray", "eqnarray*", "math", "displaymath")
    while i < n:
        c = body[i]
        if c == "%" and (i == 0 or body[i - 1] != "\\"):
            j = body.find("\n", i)
            j = n if j < 0 else j
            out.append(body[i:j]); i = j; continue
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+\*?)", body[i:])
            if m:
                name = m.group(1)
                if math is None and name in ("begin",):
                    env = re.match(r"\\begin\{([^}]*)\}", body[i:])
                    if env and env.group(1) in math_envs:
                        math = env.group(1)
                elif math is not None and name == "end":
                    env = re.match(r"\\end\{([^}]*)\}", body[i:])
                    if env and env.group(1) == math:
                        math = None
                if name.rstrip("*") in _VERBATIM_ARGS:
                    j = i + len(m.group(0))
                    while j < n and body[j] in "[{":
                        close = "]" if body[j] == "[" else "}"
                        depth, k = 0, j
                        while k < n:
                            if body[k] in "[{": depth += 1
                            elif body[k] in "]}":
                                depth -= 1
                                if depth == 0 and body[k] == close: break
                            k += 1
                        j = k + 1
                    out.append(body[i:j]); i = j; continue
                out.append(m.group(0)); i += len(m.group(0)); continue
            if body[i:i + 2] in ("\\(", "\\["):
                math = math or body[i:i + 2]
            elif body[i:i + 2] in ("\\)", "\\]") and math in ("\\(", "\\["):
                math = None
            out.append(body[i:i + 2]); i += 2; continue
        if c == "$":
            if body[i:i + 2] == "$$":
                math = None if math == "$$" else (math or "$$"); out.append("$$"); i += 2; continue
            math = None if math == "$" else (math or "$"); out.append("$"); i += 1; continue
        if c == "_" and math is None:
            out.append("\\_"); i += 1; continue
        out.append(c); i += 1
    return head + "".join(out)


def trim_document(tex):
    """Keeps only \\documentclass ... \\end{document}. Models sometimes leave
    a label (for example "paper_content") in front of the class, which makes
    LaTeX typeset its own internals."""
    start = tex.find("\\documentclass")
    if start > 0:
        tex = tex[start:]
    end = tex.rfind("\\end{document}")
    if end >= 0:
        tex = tex[: end + len("\\end{document}")] + "\n"
    return tex


def latex_log_problems(log_path):
    """LaTeX errors ("! ...") and overfull boxes from a compile log."""
    errors, overfull = [], 0
    if not os.path.exists(log_path):
        return ["No LaTeX log was written."], 0
    with open(log_path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    for i, line in enumerate(lines):
        if line.startswith("! "):
            detail = " ".join(l.strip() for l in lines[i + 1 : i + 3] if l.strip())
            errors.append((line[2:] + (" — " + detail if detail else ""))[:300])
        elif line.startswith("Overfull \\hbox"):
            m = re.search(r"\(([\d.]+)pt too wide\)", line)
            if m and float(m.group(1)) > 10:
                overfull += 1
    return errors[:20], overfull


def tidy_text(tex):
    """Small, safe fixes: hand-numbered headings ("\\section{4 Results}",
    which LaTeX numbers again) and r^2 typed as text."""
    tex = re.sub(r"\\((?:sub)*section|paragraph)(\*?)\{\s*(?:[A-Z]\.)?\d+(?:\.\d+)*\.?\s+", r"\\\1\2{", tex)
    tex = re.sub(r"(?<![$\\A-Za-z])r\s*(?:\\\^\{\}|\\\^|\\textasciicircum\{\}|\^|ˆ)\s*\{?2\}?(?![$}\w])", lambda _m: "$r^2$", tex)
    return tex


def scrub_internal_mentions(tex):
    """Removes the short phrases that point a reader at our private working
    notes ("from the experimental log", "exactly as logged"). Only the phrase
    goes; the statement it was attached to stays, and the checks on the API
    side still flag anything this misses."""
    start = tex.find("\\begin{document}")
    head, body = (tex[:start], tex[start:]) if start >= 0 else ("", tex)
    body = re.sub(r",?\s*\b(?:exactly|precisely|directly|verbatim)?\s*as (?:logged|recorded in the (?:experimental )?log|reported in the experimental log)\b", "", body, flags=re.I)
    body = re.sub(r"\s*\b(?:from|in|of|according to|reported in|recorded in|listed in|given in) (?:the|our) experimental log\b", "", body, flags=re.I)
    body = re.sub(r"\b(?:those |the |these )?logged (results?|values?|analyses|numbers)\b", lambda m: "the reported " + m.group(1), body, flags=re.I)
    return head + body


def dedupe_figures(tex):
    """A figure file included twice: keep the first figure, drop the later
    copies, and point their labels at the first one so \\ref still works."""
    env = re.compile(r"\\begin\{figure\*?\}.*?\\end\{figure\*?\}", re.S)
    seen, relabel, out, pos = {}, {}, [], 0
    for m in env.finditer(tex):
        block = m.group(0)
        inc = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", block)
        lab = re.search(r"\\label\{([^}]*)\}", block)
        if not inc:
            continue
        name = os.path.splitext(os.path.basename(inc.group(1).strip()))[0]
        if name in seen:
            out.append(tex[pos : m.start()])
            pos = m.end()
            if lab and seen[name]:
                relabel[lab.group(1)] = seen[name]
        else:
            seen[name] = lab.group(1) if lab else None
    out.append(tex[pos:])
    tex = "".join(out)
    for old, new in relabel.items():
        tex = re.sub(r"\\(ref|autoref|cref|Cref)\{" + re.escape(old) + r"\}", lambda m: "\\" + m.group(1) + "{" + new + "}", tex)
    return tex


def drop_unresolvable_dois(bib, citation_map):
    """Checks every DOI in the bibliography with the DOI handle registry and
    removes the ones that don't resolve (Semantic Scholar metadata is
    sometimes wrong). The reference stays: it is a real Semantic Scholar
    record; only the bad identifier goes."""
    import requests

    dropped = []
    for key, entry in (citation_map or {}).items():
        doi = (entry or {}).get("doi")
        if not doi:
            continue
        ok = None
        for _ in range(2):
            try:
                rsp = requests.get("https://doi.org/api/handles/" + doi, timeout=15)
                ok = rsp.ok and rsp.json().get("responseCode") == 1
                break
            except Exception:
                time.sleep(2)
        if ok is False:
            bib = re.sub(r",\s*doi=\{" + re.escape(doi) + r"\}", "", bib)
            entry["doi"] = None
            entry["doi_dropped"] = doi
            dropped.append(key)
    return bib, dropped


def copied_instructions(tex, guidelines, n=8):
    """Sentences of the paper that repeat our writing rules word for word
    (8 or more consecutive words): the rules are private instructions."""
    words = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    rule = words(re.sub(r"`[^`]*`", " ", guidelines))
    shingles = {" ".join(rule[i : i + n]) for i in range(len(rule) - n + 1)}
    start = tex.find("\\begin{document}")
    body = tex[start:] if start >= 0 else tex
    body = re.sub(r"\\section\*\{(Data and Code Availability|Use of AI)\}.*?(?=\\section|\\bibliographystyle|\\bibliography\{|\\end\{document\})", " ", body, flags=re.S)
    body = re.sub(r"\\[a-zA-Z]+\*?(\[[^\]]*\])?", " ", body)
    hits = []
    for sentence in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", body)):
        w = words(sentence)
        if any(" ".join(w[i : i + n]) in shingles for i in range(len(w) - n + 1)):
            hits.append(sentence.strip()[:300])
    return hits[:20]


def _usage(path):
    totals = {"llm_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "s2_requests": 0, "by_model": {}}
    if not os.path.exists(path):
        return totals
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("s2_request"):
                totals["s2_requests"] += 1
                continue
            totals["llm_calls"] += 1
            totals["prompt_tokens"] += int(row.get("prompt_tokens") or 0)
            totals["completion_tokens"] += int(row.get("completion_tokens") or 0)
            m = totals["by_model"].setdefault(row.get("model") or "?", {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})
            m["calls"] += 1
            m["prompt_tokens"] += int(row.get("prompt_tokens") or 0)
            m["completion_tokens"] += int(row.get("completion_tokens") or 0)
    return totals


def _fill_statements(tex, data_statement, ai_statement):
    if "LABSPACE_DATA_STATEMENT" in tex and "LABSPACE_AI_STATEMENT" in tex:
        tex = tex.replace("LABSPACE_DATA_STATEMENT", data_statement)
        return tex.replace("LABSPACE_AI_STATEMENT", ai_statement)
    # The writer dropped the placeholders: remove any partial copies and put
    # the fixed sections back in front of the bibliography.
    tex = re.sub(r"\\section\*\{(Data and Code Availability|Use of AI)\}.*?(?=\\section|\\bibliographystyle|\\bibliography|\\end\{document\})", "", tex, flags=re.S)
    block = f"\\section*{{Data and Code Availability}}\n{data_statement}\n\n\\section*{{Use of AI}}\n{ai_statement}\n\n"
    anchor = re.search(r"\\bibliographystyle|\\bibliography\{|\\end\{document\}", tex)
    if anchor:
        return tex[: anchor.start()] + block + tex[anchor.start():]
    return tex + "\n" + block


def main(job_dir):
    started = time.time()
    result_path = os.path.join(job_dir, "result.json")
    status = {"ok": False}
    try:
        with open(os.path.join(job_dir, "input.json"), encoding="utf-8") as f:
            job = json.load(f)
        base_dir = os.path.join(job_dir, "out")
        materials = os.path.join(base_dir, "raw_materials")
        figures_dir = os.path.join(materials, "figures")
        os.makedirs(figures_dir, exist_ok=True)
        os.environ.setdefault("PO_USAGE_FILE", os.path.join(job_dir, "usage.jsonl"))

        with open(os.path.join(materials, "idea.md"), "w", encoding="utf-8") as f:
            f.write(job["idea_md"])
        with open(os.path.join(materials, "experimental_log.md"), "w", encoding="utf-8") as f:
            f.write(job["experimental_log_md"])
        info = []
        for fig in job.get("figures") or []:
            name = re.sub(r"[^a-z0-9_\-]+", "_", fig["name"].lower()).strip("_") + ".png"
            try:
                _plot(fig.get("chart") or {}, os.path.join(figures_dir, name))
                info.append({"name": name, "caption": fig.get("caption") or ""})
            except Exception as exc:
                print(f"Figure {name} skipped: {exc}")
        with open(os.path.join(figures_dir, "info.json"), "w", encoding="utf-8") as f:
            json.dump(info, f, indent=2)

        from methods.paper_writer import write_single_paper

        model = os.environ.get("PO_GATEWAY_MODEL", "anthropic/claude-sonnet-5.5")
        ok = write_single_paper(
            base_dir=base_dir,
            latex_template_dir=os.path.join(ROOT, "templates", "labspace"),
            idea_filename="idea.md",
            experimental_log_filename="experimental_log.md",
            writer_model_name=model,
            reflection_model_name=os.environ.get("PO_REFLECTION_MODEL", model),
            research_cutoff=job.get("research_cutoff") or time.strftime("%Y-%m"),
        )
        source_path = os.path.join(base_dir, "final_source.json")
        if not ok or not os.path.exists(source_path):
            raise RuntimeError("PaperOrchestra did not produce a paper.")
        with open(source_path, encoding="utf-8") as f:
            source = json.load(f)
        with open(source["tex"], encoding="utf-8") as f:
            tex = f.read()
        tex = _fill_statements(tex, job.get("data_statement", ""), job.get("ai_statement", ""))
        tex = trim_document(tex)
        tex = escape_text_underscores(tex)
        tex = tidy_text(tex)
        tex = scrub_internal_mentions(tex)
        tex = dedupe_figures(tex)
        if job.get("author_tex"):
            tex = re.sub(r"\\author\{[^}]*\}", lambda _m: "\\author{" + job["author_tex"] + "}", tex, count=1)

        from utils.pdf_utils import compile_latex

        workdir = source["workdir"]
        citation_map = {}
        cmap = os.path.join(base_dir, "literature_agent_output", "citation_map.json")
        if os.path.exists(cmap):
            with open(cmap, encoding="utf-8") as f:
                citation_map = json.load(f)
        grounding = None
        if os.environ.get("PO_GROUNDING", "1") != "0":
            from labspace.grounding import ground
            from utils.gateway_utils import call_gateway_with_contents

            def ask(system, user):
                return call_gateway_with_contents(
                    [user], model, generation_configs={"system_instruction": system},
                    check_parsed_response_not_none=False,
                )["raw_response"] or ""

            tex, grounding = ground(
                tex, job["experimental_log_md"], citation_map, ask,
                data_edits=os.environ.get("PO_GROUNDING_DATA") == "1",
            )
            print(f"grounding: {json.dumps(grounding)}")
        dropped_dois = []
        if os.path.exists(source["bib"]):
            with open(source["bib"], encoding="utf-8") as f:
                bib_text = f.read()
            bib_text, dropped_dois = drop_unresolvable_dois(bib_text, citation_map)
            with open(source["bib"], "w", encoding="utf-8") as f:
                f.write(bib_text)
        with open(os.path.join(workdir, "labspace_final.tex"), "w", encoding="utf-8") as f:
            f.write(tex)
        final_pdf = os.path.join(job_dir, "final.pdf")
        compile_latex(workdir, final_pdf, "labspace_final", timeout=60)
        latex_errors, overfull = latex_log_problems(os.path.join(workdir, "labspace_final.log"))
        copied = []
        guidelines_path = os.path.join(ROOT, "templates", "labspace", "guidelines.md")
        if os.path.exists(guidelines_path):
            with open(guidelines_path, encoding="utf-8") as f:
                copied = copied_instructions(tex, f.read())
        if not tex.lstrip().startswith("\\documentclass"):
            latex_errors.insert(0, "The LaTeX source does not start with \\documentclass.")

        bib = ""
        if os.path.exists(source["bib"]):
            with open(source["bib"], encoding="utf-8") as f:
                bib = f.read()

        status.update(
            ok=True,
            compiled=os.path.exists(final_pdf),
            latex_errors=latex_errors,
            dropped_dois=dropped_dois,
            copied_instructions=copied,
            grounding=grounding,
            overfull_boxes=overfull,
            tex=tex,
            bib=bib,
            citation_map=citation_map,
            figures=info,
            initial_score=source.get("initial_score"),
            final_score=source.get("final_score"),
            refinement=[
                {"round": k, "outcome": v.get("outcome"), "overall_before": (v.get("scores_before") or {}).get("Overall"), "overall_after": (v.get("scores_after") or {}).get("Overall")}
                for k, v in (source.get("worklog") or {}).items()
            ],
        )
    except Exception as exc:
        status["error"] = str(exc)[:2000]
        status["traceback"] = traceback.format_exc(limit=15)[-4000:]
    finally:
        status["usage"] = _usage(os.environ.get("PO_USAGE_FILE", os.path.join(job_dir, "usage.jsonl")))
        status["seconds"] = round(time.time() - started, 1)
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump(status, f)
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "/workspace/job"))
