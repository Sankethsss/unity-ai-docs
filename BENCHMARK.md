# Benchmark: agent docs vs no docs

Kit v0.25.1 and v0.21.0, measured on a real, mid-size mobile Unity project (37 scenes, about 110 scripts, binary scenes and
prefabs), on a test branch. The project, its task prompts and rubrics, and what the agents found in it are not published
here; the task format is shown in `bench/tasks-example/`.

Each run is small (5 tasks, 3 runs each, one project): read it as evidence from one project, not as a general performance
claim.

The five tasks:

| # | Task | Type |
|---|---|---|
| T1 | Add a new level between two existing ones | Plan, read-only, large |
| T2 | A new node type in the project's own scripting system | Code, small |
| T3 | Why ads don't show when starting a level | Diagnose, read-only |
| T4 | Why newly added captions never show | Diagnose, read-only |
| T5 | Level arrows should stop the music like the level menu does | One-line edit |

---

## Kit v0.25.1, Sonnet 5.6, 3 runs (2026-12-22)

### Method
The same project commit, tasks, prompts, rubrics and steps as the v0.21.0 run below: 30 Sonnet subagents in the Claude desktop app, graded blind by 15 Opus subagents.

**What differs from the v0.21.0 run, besides the kit:** the app's Sonnet is now 5.6 (it was 5.5), and the blinding also removes the session's folder path and mentions of the project's `verify` check. Compare "with" and "without" inside one run; a difference between the two runs can come from the model as much as from the kit.

### Cost and speed (mean ± spread of the 3 runs)

| Task | Final context with | Final context without | Cumulative with / without | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 new level (plan) | 138,792 ± 12,413 | 162,678 ± 26,950 | **924k / 1,904k (−51%)** | **15.3 / 20.3** | **99 / 162** |
| T2 new node (code) | 77,042 ± 2,553 | 79,807 ± 12,928 | 492k / 385k (+28%) | 7.0 / 6.3 | 37 / 28 |
| T3 ads diagnosis | 84,164 ± 6,374 | 76,684 ± 3,342 | 523k / 622k (−16%) | 8.7 / 10.7 | 44 / 49* |
| T4 captions diagnosis | 69,671 ± 223 | 70,484 ± 770 | 378k / 395k (−5%) | 5.3 / 5.7 | 43 / 45 |
| T5 one-line fix (code) | 74,385 ± 2,080 | 65,082 ± 2,304 | 486k / 538k (−10%) | 6.7 / 8.3 | 37 / 35 |
| **All 15 runs** | **−2%** | | **8.40M / 11.53M (−27%)** | **129 / 154 (−16%)** | **739 / 907 (−19%)*** |

\* Leaves out the time of T3's second run. The "without" agent there ran a command that waited for input and then slept, 502 s in all, which has nothing to do with the docs. The total leaves out both sides of that pair; counting it, the total is 783 / 1,409 s. Its tokens and tool calls are counted.

### Answer quality (blind, rubric points, 3 runs)
**84/84 with the docs and 84/84 without.** Every answer to every task got full marks, so these rubrics no longer tell the two apart with this model.

### What this shows
1. **Nearly all of the saving is on the large planning task**: half the tokens, a quarter fewer tool calls and 39% less time on T1. All three "with" runs of T1 used fewer tokens than any "without" run. The other four tasks together differ by 3%, which is within the noise.
2. **No quality difference was measured.** In the v0.21.0 run the "without" answers missed steps on T1; with Sonnet 5.6 they didn't. That is the model's improvement, and the tasks are now too easy to show whether the docs still prevent mistakes.
3. **Small tasks cost about the same with the docs**, except the new node (+28% tokens), where the "with" agents also logged the change and updated the map.
4. **The line-ending difference is gone**: all six T2 files, with and without docs, keep the project's BOM and CRLF.
5. **The run found a kit bug, and it counted against the kit.** While the test copies were being prepared, the kit listed the package folder before it was completely copied and kept that partial list. The generated facts in all 15 "with" copies therefore called Unity's own UI components missing scripts. The copies have no `Library/PackageCache`, so the first `brief` there rewrote the file without those entries (and without the real ones). In 7 of the 15 runs the agent noticed the change and spent one or two tool calls on it, usually putting the wrong file back. Every answer still got full marks. Fixed in v0.25.2; the runs were not repeated.

### Limits
- 3 runs per task per condition, one project, five tasks. T1's "without" runs range from 1.2M to 2.4M tokens.
- Full marks on both sides mean the quality result says little; harder tasks are needed.
- Cumulative tokens are mostly cached context, which is billed at a lower rate, so the saving in cost is smaller than the saving in tokens.
- Subagents run no hooks, so this measures the docs and commands. It doesn't measure the guard or the Stop hook, where most of the v0.22 to v0.25 changes are.
- The grader is a model too, blind but not checked by a person.

---

## Kit v0.21.0, Sonnet 5.5, 3 runs (2026-12-17)

### Method
- Kit v0.21.0 installed fresh on a copy of the project (generated facts with `Library/PackageCache`; an existing project map, passing `lint`). Each task has a rubric of numbered, checkable criteria and a file of verified facts for the grader.
- 30 Claude Sonnet subagents in the Claude desktop app: 5 tasks x with/without docs x 3 runs, each in its own code-only copy of the project with its own git history (`bench.py`'s copy rules). "With" agents were told to read `AGENTS.md` first, as Claude Code would load it; subagents run no hooks, so they followed its section for tools without hooks (`brief`, `verify`). "Without" copies have **no kit files at all**: no docs, no rules for other tools, no Unity bridge.
- Answers and diffs graded blind by Claude Opus, one grader per task and run, A/B shuffled with a fixed seed, against the rubrics and verified facts. Sentences that mention the docs are removed before grading, so the grader can't tell the conditions apart.

### Cost and speed (mean ± spread of the 3 runs)

Two token measures: **final context** (the session's context at its last turn) and **cumulative** (every turn's context added up, closer to what a session costs).

| Task | Final context with | Final context without | Cumulative with / without | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 new level (plan) | 74,825 ± 6,999 | 72,785 ± 9,855 | **434k / 801k (−46%)** | **7.3 / 12.7** | **46 / 72** |
| T2 new node (code) | 55,164 ± 1,509 | 51,495 ± 2,141 | 466k / 253k (+84%) | 8.3 / 5.0 | 32 / 14 |
| T3 ads diagnosis | 64,263 ± 1,438 | 63,985 ± 1,499 | **462k / 820k (−44%)** | **8.0 / 13.7** | **30 / 52** |
| T4 captions diagnosis | 52,462 ± 675 | 51,631 ± 840 | 270k / 250k (+8%) | 4.7 / 4.3 | 17 / 16 |
| T5 one-line fix (code) | 53,223 ± 1,982 | 48,160 ± 487 | 388k / 305k (+27%) | 7.3 / 5.7 | 22 / 14 |
| **All 15 runs** | **+4%** | | **6.06M / 7.28M (−17%)** | **107 / 124 (−14%)** | **445 / 506 (−12%)** |

The "with" agents start from a larger context (they read `AGENTS.md`, the map and the facts), so their final context is about the same; they need fewer turns, so their sessions cost less overall. On the two code tasks the "with" agents also logged the change and, for T2, updated the map (all three runs); the "without" agents did no documentation work, which is where the extra cost there goes.

### Answer quality (blind, rubric points, 3 runs)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 new level | **24/24** | 18/24 | Without docs: suggested the empty template scene as a base, missed re-linking the per-level timelines, or appended the level's index instead of renumbering the later ones |
| T2 new node | 21/21 | 21/21 | All six nodes correct. Not scored by the rubric: the three "with" files match their neighbours' UTF-8 BOM and CRLF line endings, the three "without" files have neither |
| T3 ads diagnosis | 13/15 | **14/15** | Both found the cause every time. With docs, one run named a secondary gate as the main cause (−1); one run per condition gave a wrong detail about the play-mode start scene (−1) |
| T4 captions | 15/15 | 15/15 | |
| T5 one-line fix | 9/9 | 9/9 | All the same one-line fix |
| **Total** | **82/84 (98%)** | **77/84 (92%)** | |

### What this shows
1. **On the large planning and diagnosis tasks the docs save a lot**: about 45% fewer cumulative tokens, 40% fewer tool calls and 35-40% less time on T1 and T3.
2. **They prevent the errors that matter on the planning task**: all three "with" answers to T1 were complete; the "without" answers each missed one to three steps that would break a level silently.
3. **The docs also carry house rules the rubric doesn't score**: every "with" T2 file kept the project's BOM and CRLF line endings; every "without" file was written with LF and no BOM.
4. **Small, local tasks cost more with the docs** (+8% to +84% cumulative on T2, T4, T5), mostly the documentation upkeep on code changes and the cost of reading the docs on a task that needs one file.
5. **Overall: 17% fewer tokens, 12% less time, 14% fewer tool calls and 5 more rubric points (98% vs 92%)** with Sonnet. How much is saved depends on how much of the work is large, cross-file tasks.

### Limits
- 3 runs per task per condition, one project, five tasks. T3 and T4 differences are within noise.
- Subagents in the desktop app, not `claude -p` sessions: the startup context came from the prompt, and no hooks ran (so the Stop hook's checks were done by the agent running `verify`).
- The grader is a model too (Opus), blind but not checked by a person for this run.
- One model (Sonnet). Other models may spend a different share of their budget on reading and keeping the docs.
