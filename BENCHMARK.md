# Benchmarks: agent docs vs no docs

Both benchmarks ran on a real, mid-size mobile Unity project (37 scenes, about 110 scripts, binary scenes and prefabs),
on a test branch. The project, its task prompts and rubrics, and what the agents found in it are not published here;
the task format is shown in `bench/tasks-example/`.

Both are small (5 tasks, 1–2 runs each, one project) and used kit versions long before the current one: read them as
early evidence, not as a performance claim for the kit today.

- [Benchmark 2](#benchmark-2-kit-v082-haiku-2-runs-2026-12-11): kit v0.8.2, Haiku, 2 runs per task
- [Benchmark 1](#benchmark-1-kit-before-v04-opus-1-run-2026-12-10): early kit, Opus, 1 run per task

The five tasks:

| # | Task | Type |
|---|---|---|
| T1 | Add a new level between two existing ones | Plan, read-only, large |
| T2 | A new node type in the project's own scripting system | Code, small |
| T3 | Why ads don't show when starting a level | Diagnose, read-only |
| T4 | Why newly added captions never show | Diagnose, read-only |
| T5 | Level arrows should stop the music like the level menu does | One-line edit |

---

## Benchmark 2: kit v0.8.2, Haiku, 2 runs (2026-12-11)

### Method
- Same 5 tasks and rubrics as benchmark 1, with kit v0.8.2 (map split into feature files, generated Unity facts with scene links and scenes named in code, corrected map).
- 20 Claude Haiku subagents: 5 tasks x with/without docs x 2 runs, each in its own code-only copy of the project with its own git history. "With" copies have `.ai/`, `AGENTS.md` and the agent files; the agent starts with `AGENTS.md` and the session summary, as Claude Code would inject. The summary lists only changelog titles, so it gives no hints about the answers.
- Code tasks checked in the files (diffs, line endings, node pattern). Answers graded blind by a separate agent (A/B shuffled per pair, lines mentioning the docs removed), against the rubrics and verified facts.

### Cost and speed (mean ± spread of the 2 runs)

| Task | Tokens with | Tokens without | Δ | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 new level (plan) | 89,822 ± 5,347 | 94,111 ± 15,300 | **−5%** | 10 / 15 | **69 / 113** |
| T2 new node (code) | 71,254 ± 8,403 | 54,276 ± 1,087 | +31% | 11 / 6 | 42 / 27 |
| T3 ads diagnosis | 81,324 ± 4,931 | 90,140 ± 8,353 | **−10%** | 13 / 16 | **63 / 97** |
| T4 captions diagnosis | 59,613 ± 472 | 64,878 ± 1,340 | **−8%** | 6 / 6 | **26 / 37** |
| T5 one-line fix (code) | 62,086 ± 3,890 | 51,357 ± 1,718 | +21% | 8 / 6 | 35 / 21 |
| **All 10 runs** | **728,197** | **709,525** | **+3%** | **97 / 100** | **468 / 589 (−21%)** |

The code tasks cost more with the docs because those agents also did the documentation work the kit asks for: all four "with" code runs logged their change and updated the map. The "without" runs did no documentation at all.

### Answer quality (blind, rubric points)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 new level | **16/16** | 11/16 | Without docs: missed the field that links levels, vague on re-linking per-level timelines, suggested a rename that would orphan them, and called a disabled scene part of the build |
| T2 new node | 14/14 | 14/14 | All four nodes correct |
| T3 ads diagnosis | **10/10** | 8/10 | Without docs: one run gave a disabled scene as the start scene |
| T4 captions | 8/10 | 8/10 | Both conditions missed one step in some runs |
| T5 one-line fix | 6/6 | 6/6 | All one-line fixes, BOM + CRLF kept |
| **Total** | **54/56 (96%)** | **47/56 (84%)** | |

### What this shows
1. **With a small model, the docs mainly buy accuracy.** Haiku with docs lost 2 points out of 56; without docs it lost 9, every time on facts the map and generated facts get right (disabled scenes, timeline re-linking, the level-link field).
2. **Reasoning tasks are cheaper and much faster with docs**: 5-10% fewer tokens and 30-40% less time on T1, T3, T4.
3. **Code tasks cost 21-31% more with docs**, because the agent keeps the docs current. That is the kit working as intended.
4. **Overall cost is about even (+3% tokens), with 21% less time and 12 points higher quality.** With Opus (benchmark 1) the docs saved 18% of tokens; small models spend proportionally more of their budget following the documentation rules.

### Limits
- 2 runs per task per condition; small differences (T4) are within noise.
- Subagents, not real Claude Code sessions: the startup context was injected, and the hooks did not run.
- Haiku only; benchmark 1 used Opus, so the two benchmarks differ in model as well as kit version.
- **Rubric correction (found later by kit 0.9.0's scene-field facts):** a T1 criterion credited a field that turned out to be unused on every level. Re-scored, T1 is 14/16 with docs vs 11/16 without, and the totals are **52/56 vs 47/56** (93% vs 84%). The conclusion doesn't change.

---

## Benchmark 1: kit before v0.4, Opus, 1 run (2026-12-10)

### Method
- Each run used its own code-only copy of the project (33 MB: no Library, art, audio or git history).
- **Agents:** 10 Claude subagents (claude-opus-5-5), one per task per condition, all running at the same time.
  - **With docs:** the copy had `.ai/`, `AGENTS.md` and `CLAUDE.md`. The agent started with the same context Claude Code injects: the `AGENTS.md` rules and the SessionStart summary.
  - **Without docs:** those files were removed, and the agent got no extra context.
- **Measured:** tokens, tool calls and run time, as reported for each agent.
- **Quality:** a separate agent scored all 10 answers blind (A/B shuffled per task, lines naming the docs removed) against fixed rubrics written before the runs, with a list of checked facts about the project.

### Results: cost and speed

| Task | Tokens with | Tokens without | Δ | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 | 81,317 | 146,962 | **−45%** | 10 / 41 | 75 / 310 |
| T2 | 54,740 | 53,184 | +3% | 6 / 6 | 31 / 31 |
| T3 | 63,596 | 71,127 | −11% | 5 / 13 | 31 / 70 |
| T4 | 53,656 | 53,747 | 0% | 4 / 5 | 21 / 29 |
| T5 | 55,315 | 50,943 | +9% | 5 / 4 | 22 / 17 |
| **All** | **308,624** | **375,963** | **−18%** | **30 / 69** | **180 / 457** |

About 51k tokens of each run is fixed overhead (system prompt and tools). Above that baseline, the with-docs runs used **54k tokens vs 121k (−56%)**, made **57% fewer tool calls**, and finished **61% faster** overall.

### Results: answer quality (blind, rubric points)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 | **7**/7 | 6/7 | Without docs missed the field that links levels |
| T2 | **7**/7 | 6/7 | Without docs also edited a generated `.csproj` |
| T3 | 4/5 | **5**/5 | With docs called a disabled scene the start of the boot path, an error that came from the map |
| T4 | 5/5 | 5/5 | Tie |
| T5 | 2/3 | **3**/3 | With docs converted the whole file from CRLF to LF line endings (a tool side effect) |
| **Total** | **25/27** | **25/27** | |

### What this shows
1. **The docs make medium and large tasks much cheaper and faster, at the same quality.** On T1, the without-docs agent spent 41 tool calls reverse-engineering binary scenes to reach what the map gives directly.
2. **Small, well-specified tasks don't benefit.** T2 and T5 cost 3–9% more with docs, because the agent also updates the changelog and map.
3. **A wrong map spreads its errors.** The map named a disabled scene as the first scene in the build, and the with-docs agent repeated that mistake; the without-docs agent read the build settings itself. This led to the generated Unity facts (kit 0.5+), which read Build Settings from the project.
4. **Agents trust the map instead of checking it.** The without-docs agent found three things the map had missed or had wrong; the with-docs agent took the map at its word. The rules now say the map is a starting point, not proof.
5. **Overall:** −18% total tokens (−56% above the fixed overhead), 2.5× faster, with equal quality. The quality is capped by how accurate the map is.

### Limits of this benchmark
- **One run per task per condition.** Treat small differences (T2, T4, T5) as noise.
- **Subagents, not real Claude Code sessions.** The startup context was injected by hand, and the Stop hook didn't run.
- **The session summary gave some answers away** (recent changelog titles named two of the classes involved).
- **Same model, same day, one project.** The tasks were written by the same person who wrote the map.
