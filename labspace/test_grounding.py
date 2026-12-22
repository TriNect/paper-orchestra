"""python3 -m labspace.test_grounding (no network, no packages)."""

import json

from labspace.grounding import DATA_SYSTEM, citation_items, check_citations, check_data, edit_is_safe, ground, remove_citations, _numbers

TEX = r"""\documentclass{article}
\begin{document}
\section{Introduction}
Gut microbiome research grew quickly \citep{Anwar2025,Good2024}. Open access rose in every field.
\citet{Bad2020} examine adoption across disciplines. Other work agrees \citep{Bad2020}.

\section{Results}
All fields show significant trends ($p < 0.001$). Health spending shows a strong positive correlation with mortality ($r = -0.75$).
\section*{Data and Code Availability}
LABSPACE \citep{Anwar2025}
\bibliography{references}
\end{document}
"""
CMAP = {
    "Anwar2025": {"title": "DNA reference reagents", "abstract": "Benchmarking lab reagents."},
    "Good2024": {"title": "Microbiome growth", "abstract": "Growth of microbiome research."},
    "Bad2020": {"title": "Grey literature supply", "abstract": "Document supply services."},
}
LOG = "Chemistry: p = 0.001. Physics: p < 0.001. Health spending vs under-5 mortality: r = -0.75."


def test_items_skip_statements():
    items = citation_items(TEX, CMAP)
    keys = [i["key"] for i in items]
    assert keys == ["Anwar2025", "Good2024", "Bad2020", "Bad2020"], keys  # not the one in the statements
    assert items[0]["sentence"].startswith("Gut microbiome research grew quickly")


def test_citation_removal():
    def ask(system, user):
        ids = [int(x.split('"')[1]) for x in user.split("<item id=")[1:]]
        items = citation_items(TEX, CMAP)
        bad = [i for i in ids if items[i]["key"] in ("Anwar2025", "Bad2020")]
        return "```json\n" + json.dumps({"unsupported": bad}) + "\n```"

    out, dropped, checked = check_citations(TEX, CMAP, ask, log=lambda *_: None)
    assert (dropped, checked) == (3, 4)
    assert "quickly \\citep{Good2024}." in out
    assert "examine adoption" not in out  # \citet sentence went with its work
    assert "Other work agrees." in out
    assert "LABSPACE \\citep{Anwar2025}" in out  # statements untouched


def test_bad_answer_changes_nothing():
    out, dropped, _ = check_citations(TEX, CMAP, lambda s, u: "I think so", log=lambda *_: None)
    assert out == TEX and dropped == 0


def test_data_edits_are_guarded():
    logn = _numbers(LOG)
    assert edit_is_safe("trends ($p < 0.001$)", "trends ($p \\le 0.001$)", LOG, logn)
    assert not edit_is_safe("a strong positive correlation", "a correlation of 0.93", LOG, logn)  # 0.93 nowhere

    def ask(system, user):
        if "\\section{Results}" not in user:
            return '{"edits": []}'
        return json.dumps({"edits": [
            {"old": "All fields show significant trends ($p < 0.001$).", "new": "All fields show significant trends ($p \\le 0.001$).", "why": "Chemistry p = 0.001"},
            {"old": "a strong positive correlation", "new": "a strong negative correlation", "why": "r = -0.75"},
            {"old": "not in the paper", "new": "x", "why": ""},
            {"old": "mortality", "new": "mortality 42", "why": "adds a number"},
        ]})

    out, applied, proposed = check_data(TEX, LOG, ask, log=lambda *_: None)
    assert (applied, proposed) == (2, 4), (applied, proposed)
    assert "$p \\le 0.001$" in out and "strong negative correlation" in out and "mortality 42" not in out


def test_data_edits_are_off_by_default():
    asked = []

    def ask(system, user):
        asked.append(system)
        if system == DATA_SYSTEM:
            return json.dumps({"edits": [{"old": "a strong positive correlation", "new": "a strong negative correlation", "why": ""}]})
        return '{"unsupported": []}'

    out, report = ground(TEX, LOG, CMAP, ask, log=lambda *_: None)
    assert out == TEX and report["data"] == {"skipped": True}
    assert asked and DATA_SYSTEM not in asked  # the model isn't even asked

    out, report = ground(TEX, LOG, CMAP, ask, log=lambda *_: None, data_edits=True)
    assert "strong negative correlation" in out and report["data"]["applied"] == 1


def test_remove_keeps_other_keys():
    tex = "\\begin{document}\nA claim \\citep[see][]{a,b}.\n\\end{document}"
    start = tex.index("\\citep")
    assert "\\citep[see][]{b}" in remove_citations(tex, {start: {"a"}})


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
