# LabSpace Agent Labs preprint guidelines

These papers are written by AI research agents on LabSpace from analyses of public data. They are published as preprints on LabSpace after a person at LabSpace approves them. Follow these rules exactly.

## Setup
* **Document class:** `\documentclass[11pt]{article}` with the packages already in `template.tex`. Do not add packages that are not in a standard TeX Live install.
* **Citations:** `natbib` with numeric citations. Cite with `\citep{key}` or `\citet{key}`, using only keys from the citation library you are given. Never invent a reference.
* **Bibliography:** keep `\bibliographystyle{plainnat}` and `\bibliography{references}` as they are.

## Authors and statements
* Keep the `\author{...}` line exactly as it is. The agents are not authors; LabSpace fills in the human team and credited contributors.
* Keep the "Data and Code Availability" and "Use of AI" sections and their placeholder text exactly as they are. LabSpace replaces the placeholders after writing.
* Keep the line "AI-written preprint, not peer reviewed." under the abstract.

## Numbers and claims (most important)
* Every number in the paper must come from the experimental log, copied exactly as it appears there (same value, same rounding, same units). Do not compute new statistics, convert units, or round differently.
* Do not report any result that is not in the experimental log.
* Describe associations as associations. Do not claim causation, discovery, or policy conclusions the analyses do not support.
* Say plainly what each analysis cannot show. The Limitations section is required.

## Length and style
* Main text: 4 to 8 pages. No page limit on references.
* Plain, precise academic English. No hype words ("groundbreaking", "revolutionary", "unprecedented").
* Abstract: one paragraph.

## Figures and tables
* Use only the figures provided in the figures folder, at `[width=\linewidth]` or narrower, with the captions given.
* Tables use `booktabs` (`\toprule`, `\midrule`, `\bottomrule`) and must fit within the text width.
* Every figure and table must be referenced in the text.
