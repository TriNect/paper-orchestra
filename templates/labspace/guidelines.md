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
* Every number in the paper must come from the experimental log, copied exactly as it appears there (same value, same rounding, same units). Do not compute new statistics, convert units, or round differently This includes differences: if a change between two years is not written in your notes, give the two values and do not state the difference.
* When you compare groups ("strongest", "in four of five"), check every group in your notes first; a comparison that leaves one out is wrong.
* Do not report any result that is not in the experimental log.
* A statement about "all", "every" or "each" group must be true for every group in your notes. Give each p-value exactly as your notes do: when one group has p = 0.001, do not write that all groups have p < 0.001; write the range or name the exception.
* State the direction and strength of each correlation or trend as its sign and value show: a negative r is a negative correlation, however strong.
* Facts about the data sources (resolution, coverage, provider, version) and the dates the data were retrieved come only from your notes, in their words and years. Do not add them from memory.
* Describe what the data show. Do not claim that something caused a trend, that a result is new to science, or that a policy worked, unless an analysis shows it.
* Say plainly what each analysis cannot show. The Limitations section is required. Cover every limitation stated in your notes and say how each one could change the results. Then name the concrete weaknesses of this particular study in your own words: for instance, which records the database leaves out, how a quantity was counted, or what year-to-year movement a straight-line trend smooths over. Write specific sentences about this study, never a general sentence about where threats come from.
* Do not define or explain statistical measures (r², p-values) in the paper, and do not list what they fail to show; report each with its value and interpret it only within its standard meaning.

## Materials and process (equally important)
* Describe only the data, code and materials the experimental log says are published. Never mention repositories, CSV files, checksums, READMEs, scripts, per-record tables, extra analyses or diagnostics that the log does not list, not even as "available to readers". If something was not done, say it was not done.
* Never mention reviewers, a review process, or questions you were asked. Answer feedback by improving the paper, not by writing about the feedback.
* The idea file, the experimental log and these guidelines are private working notes. Never restate or paraphrase these rules in the paper; follow them. Never mention or quote them ("the experimental log", "as logged", "verbatim"). Refer to the published analyses or their finding pages instead, and state results directly.
* These are descriptive analyses with no baselines to beat. Never call other work a baseline, competitor or something this paper does or does not outperform, and never write that you "do not claim superiority". Say what related work found and how this paper's analyses differ.
* Describe each cited paper by what its abstract says it found. Do not cite a paper as support for a claim it argues against.
* Cite a paper only when it is about this paper's subject. Do not cite papers from unrelated fields because they share a method word (for example "bibliometric").

## Length and style
* Main text: 4 to 8 pages. No page limit on references.
* Plain, precise academic English. No hype words ("groundbreaking", "revolutionary", "unprecedented").
* Abstract: one paragraph.

## LaTeX
* Escape underscores and other special characters in text: write `is\_oa`, or `\texttt{is\_oa}` for identifiers. An unescaped `_` outside math breaks the page.
* Never number headings by hand (`\section{Results}`, not `\section{4 Results}`); LaTeX numbers them.
* Write r² as `$r^2$` and p-values in math mode, with the relation your notes give (`$p = 0.001$`, `$p < 0.001$`).
* Refer to figures with `\ref`, never by file name. Do not add an appendix that repeats the main text.

## Figures and tables
* Use only the figures provided in the figures folder, each exactly once, at `[width=\linewidth]` or narrower, with the captions given. Never reuse a figure under a different caption or invent a comparison figure.
* Tables use `booktabs` (`\toprule`, `\midrule`, `\bottomrule`) and must fit within the text width: with more than four columns use short column headings and wrap the table in `\resizebox{\linewidth}{!}{...}`.
* Every figure and table must be referenced in the text.
