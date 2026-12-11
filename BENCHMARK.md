# Benchmarks: agent docs vs no docs (mlp-movie)

- [Benchmark 2](#benchmark-2-kit-v082-haiku-2-runs-2026-12-11): kit v0.8.2, Haiku, 2 runs per task
- [Benchmark 1](#benchmark-1-kit-before-v04-opus-1-run-2026-12-10): early kit, Opus, 1 run per task

---

## Benchmark 2: kit v0.8.2, Haiku, 2 runs (2026-12-11)

### Method
- Same 5 tasks and rubrics as benchmark 1 (`bench/tasks-mlp-movie/`), on `mlp-movie` at branch `test/agentic-docs-setup` with kit v0.8.2 (map split into feature files, generated Unity facts with scene links and scenes named in code, corrected map).
- 20 Claude Haiku subagents: 5 tasks x with/without docs x 2 runs, each in its own code-only copy of the project with its own git history. "With" copies have `.ai/`, `AGENTS.md` and the agent files; the agent starts with `AGENTS.md` and the session summary, as Claude Code would inject. The summary now lists only changelog titles, so unlike benchmark 1 it gives no hints about the answers.
- Code tasks checked in the files (diffs, line endings, node pattern). Answers graded blind by a separate agent (A/B shuffled per pair, lines mentioning the docs removed), against the rubrics and verified facts.

### Cost and speed (mean ± spread of the 2 runs)

| Task | Tokens with | Tokens without | Δ | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 new page (plan) | 89,822 ± 5,347 | 94,111 ± 15,300 | **−5%** | 10 / 15 | **69 / 113** |
| T2 animator node (code) | 71,254 ± 8,403 | 54,276 ± 1,087 | +31% | 11 / 6 | 42 / 27 |
| T3 ads diagnosis | 81,324 ± 4,931 | 90,140 ± 8,353 | **−10%** | 13 / 16 | **63 / 97** |
| T4 captions diagnosis | 59,613 ± 472 | 64,878 ± 1,340 | **−8%** | 6 / 6 | **26 / 37** |
| T5 one-line fix (code) | 62,086 ± 3,890 | 51,357 ± 1,718 | +21% | 8 / 6 | 35 / 21 |
| **All 10 runs** | **728,197** | **709,525** | **+3%** | **97 / 100** | **468 / 589 (−21%)** |

The code tasks cost more with the docs because those agents also did the documentation work the kit asks for: all four "with" code runs logged their change in the changelog and updated the map (the T5 runs corrected the map's now-wrong note about the arrows). The "without" runs did no documentation at all.

### Answer quality (blind, rubric points)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 new page | **16/16** | 11/16 | Without docs: one run never mentions `nextSceneName`, both are vague on re-linking StoryTime timelines; one recommends renaming Carousel30 (orphans its timelines), one says Carousel2 is in the build (it's disabled) |
| T2 animator node | 14/14 | 14/14 | All four nodes correct |
| T3 ads diagnosis | **10/10** | 8/10 | Without docs: one run gives the disabled `AndroidOBB` as a start scene |
| T4 captions | 8/10 | 8/10 | Both conditions miss "play the clip through StoryTimeSoundManager" in some runs |
| T5 one-line fix | 6/6 | 6/6 | All one-line fixes, BOM + CRLF kept |
| **Total** | **54/56 (96%)** | **47/56 (84%)** | |

### What this shows
1. **With a small model, the docs mainly buy accuracy.** Haiku with docs lost 2 points out of 56; without docs it lost 9, every time on facts the map and generated facts now get right (`AndroidOBB` and `Carousel2` disabled, timeline re-linking, `nextSceneName`). In benchmark 1 (Opus, early kit), quality tied at 25/27; this time the corrected map and the generated facts made a 12-point difference.
2. **Reasoning tasks are cheaper and much faster with docs**: 5-10% fewer tokens and 30-40% less time on T1, T3, T4.
3. **Code tasks cost 21-31% more with docs**, because the agent keeps the docs current. That is the kit working as intended (every change is logged and the map stays right), and it's where the overhead lives.
4. **Overall cost is about even (+3% tokens), with 21% less time and 12 points higher quality.** With Opus (benchmark 1) the docs saved 18% of tokens; small models spend proportionally more of their budget following the documentation rules.

### Findings the agents made about the project (unverified, worth checking)
- `StoryTimeSoundManager` loads captions with `Resources.Load("Strings")` while the file is `strings.xml` (raised by 4 of 4 T4 runs). If Resources lookups are case-sensitive on a device, no captions would load in builds.
- `BackButtonController`'s back-to-Title path still doesn't stop the `music` channel (already in the map).

### Limits
- 2 runs per task per condition; small differences (T4) are within noise.
- Subagents, not real Claude Code sessions: the startup context was injected, and the hooks did not run (so the Stop hook's extra round is not counted). The live tests confirmed the hooks work in real sessions.
- Haiku only; benchmark 1 used Opus, so the two benchmarks differ in model as well as kit version.
- The grader required both halves of T4's criterion 4; treating the second half as implied raises T4 to 10/10 with docs and 9/10 without.
- **Rubric correction (found later by kit 0.9.0's scene-field facts):** T1 criterion 4 credited mentioning `StoryTimeController.nextSceneName`, but that field is empty on every page; navigation uses `CarouselInformation`. Both "with" answers and one "without" answer said to set it on the new page, which would add an auto-advance no other page has. Re-scored with the corrected criterion, T1 is 14/16 with docs vs 11/16 without, and the totals are **52/56 vs 47/56** (93% vs 84%). The conclusion doesn't change.


---

## Benchmark 1: kit before v0.4, Opus, 1 run (2026-12-10)

### Method
- **Project:** `mlp-movie` (test branch `test/agentic-docs-setup`, commit `f775b04`). Each run used its own code-only copy (33 MB: no Library, art, audio or git history).
- **Agents:** 10 Claude subagents (claude-opus-5-5), one per task per condition, all running at the same time.
  - **With docs:** the copy had `.ai/`, `AGENTS.md` and `CLAUDE.md`. The agent started with the same context Claude Code injects: the `AGENTS.md` rules and the SessionStart summary.
  - **Without docs:** those files were removed, and the agent got no extra context.
  - **Prompts:** identical wording otherwise.
- **Measured:** tokens, tool calls and run time, as reported for each agent.
- **Quality:** a separate agent scored all 10 answers blind (A/B shuffled per task, lines naming the docs removed) against fixed rubrics written before the runs. It was also given a list of facts I had checked about the project.

| # | Task | Type |
|---|---|---|
| T1 | Add a new story page between pages 29 and 30 | Plan, read-only, large |
| T2 | New StoryTime action node `SetAnimatorFloat` | Code, small |
| T3 | Why no interstitial ads when pressing Play on Carousel5 | Diagnose, read-only |
| T4 | Captions added in `ClosedCaptioningHandler` never show | Diagnose, read-only |
| T5 | Next/prev arrows should stop the `music` channel | One-line edit |

### Results: cost and speed

| Task | Tokens with | Tokens without | Δ | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 | 81,317 | 146,962 | **−45%** | 10 / 41 | 75 / 310 |
| T2 | 54,740 | 53,184 | +3% | 6 / 6 | 31 / 31 |
| T3 | 63,596 | 71,127 | −11% | 5 / 13 | 31 / 70 |
| T4 | 53,656 | 53,747 | 0% | 4 / 5 | 21 / 29 |
| T5 | 55,315 | 50,943 | +9% | 5 / 4 | 22 / 17 |
| **All** | **308,624** | **375,963** | **−18%** | **30 / 69** | **180 / 457** |

About 51k tokens of each run is fixed overhead (system prompt and tools; the smallest run used 50.9k). Above that baseline, the with-docs runs used **54k tokens vs 121k (−56%)**, made **57% fewer tool calls**, and finished **61% faster** overall.

### Results: answer quality (blind, rubric points)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 | **7**/7 | 6/7 | Without docs missed `StoryTimeController.nextSceneName` |
| T2 | **7**/7 | 6/7 | Without docs also edited the generated `Assembly-CSharp.csproj` |
| T3 | 4/5 | **5**/5 | With docs called the disabled `AndroidOBB` scene the start of the boot path, an error that came from the map |
| T4 | 5/5 | 5/5 | Tie |
| T5 | 2/3 | **3**/3 | With docs converted the whole file from CRLF to LF line endings (a tool side effect, not caused by the docs) |
| **Total** | **25/27** | **25/27** | |

### What this shows
1. **The docs make medium and large tasks much cheaper and faster, at the same quality.** On T1, the without-docs agent spent 41 tool calls reverse-engineering binary scenes to reach what the map gives directly. The savings grow with how much the agent needs to discover.
2. **Small, well-specified tasks don't benefit.** T2 and T5 cost 3–9% more with docs, because the agent also updates the changelog and map. That is the intended overhead of keeping the docs current, not wasted work.
3. **A wrong map spreads its errors.** The map said `AndroidOBB` was the first scene in the build. It is actually disabled, and the with-docs agent repeated that mistake (T3, −1). The without-docs agent read the build settings itself and got it right.
4. **Agents trust the map instead of checking it.** The without-docs agent on T1 found three things the map had missed or had wrong:
   - `Prototype.unity` is the real page 2.
   - `Carousel2` is disabled in the build.
   - Deleting a sequence before it is re-linked deletes the original page's timeline (`StoryTimeSequenceInspector.OnDestroy`).

   The with-docs agent took the map at its word on these points.
5. **Overall:** −18% total tokens (−56% above the fixed overhead), 2.5× faster, with equal quality. The quality is capped by how accurate the map is.

### Map corrections found by the benchmark (checked against the project)
- `Assets/Scenes/AndroidOBB.unity` and `Assets/Scenes/Carousel2.unity` are **disabled** in Build Settings, so the effective boot scene is `SplashScreen`.
- `Assets/Scenes/Prototype.unity` is **not dev-only**: it is the real page 2 (`CarouselInformation` prev = Carousel1, next = Carousel3).
- `StoryTimeSequenceInspector.OnDestroy` deletes the timeline assets a sequence is keyed to. In a duplicated scene, re-link every sequence **before** deleting any.
- Bug: `StoryTimeSequenceEditor.cs` lines 336/338 and `StoryTimePassiveFunctionality.cs` line 107 use the path `Assets/Resrouces/` (typo), so the prefab-instance copy path never runs.
- `BackButtonController` also doesn't stop the `music` channel when going back to Title.

### Limits of this benchmark
- **One run per task per condition.** Run-to-run variation isn't measured, so treat small differences (T2, T4, T5) as noise.
- **Subagents, not real Claude Code sessions.** The startup context was injected by hand, and the Stop hook didn't run.
- **The session summary gave some answers away.** Recent changelog entries mention the SplashScreen managers and `ClosedCaptioningHandler`. That is how the kit really behaves, but it made T3 and T4 easier for the with-docs runs.
- **Same model, same day, one project.** The tasks were written by the same person who wrote the map.
- **The grader got checked facts** to judge correctness, so it was blind to the condition but not independent of my checks.

### Next steps
1. ~~Fix the map errors above~~ (done: `mlp-movie` commit `90e3a03`), then re-run T1 and T3.
2. Run each task 3× per condition to measure variance.
3. Run in real Claude Code sessions (hooks active) on a machine with the macOS CLI, using `/cost` per session.
