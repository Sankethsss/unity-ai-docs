# Benchmark: agent docs vs no docs (mlp-movie, 2026-12-10)

## Method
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

## Results: cost and speed

| Task | Tokens with | Tokens without | Δ | Tool calls with / without | Seconds with / without |
|---|---|---|---|---|---|
| T1 | 81,317 | 146,962 | **−45%** | 10 / 41 | 75 / 310 |
| T2 | 54,740 | 53,184 | +3% | 6 / 6 | 31 / 31 |
| T3 | 63,596 | 71,127 | −11% | 5 / 13 | 31 / 70 |
| T4 | 53,656 | 53,747 | 0% | 4 / 5 | 21 / 29 |
| T5 | 55,315 | 50,943 | +9% | 5 / 4 | 22 / 17 |
| **All** | **308,624** | **375,963** | **−18%** | **30 / 69** | **180 / 457** |

About 51k tokens of each run is fixed overhead (system prompt and tools; the smallest run used 50.9k). Above that baseline, the with-docs runs used **54k tokens vs 121k (−56%)**, made **57% fewer tool calls**, and finished **61% faster** overall.

## Results: answer quality (blind, rubric points)

| Task | With docs | Without docs | Why |
|---|---|---|---|
| T1 | **7**/7 | 6/7 | Without docs missed `StoryTimeController.nextSceneName` |
| T2 | **7**/7 | 6/7 | Without docs also edited the generated `Assembly-CSharp.csproj` |
| T3 | 4/5 | **5**/5 | With docs called the disabled `AndroidOBB` scene the start of the boot path, an error that came from the map |
| T4 | 5/5 | 5/5 | Tie |
| T5 | 2/3 | **3**/3 | With docs converted the whole file from CRLF to LF line endings (a tool side effect, not caused by the docs) |
| **Total** | **25/27** | **25/27** | |

## What this shows
1. **The docs make medium and large tasks much cheaper and faster, at the same quality.** On T1, the without-docs agent spent 41 tool calls reverse-engineering binary scenes to reach what the map gives directly. The savings grow with how much the agent needs to discover.
2. **Small, well-specified tasks don't benefit.** T2 and T5 cost 3–9% more with docs, because the agent also updates the changelog and map. That is the intended overhead of keeping the docs current, not wasted work.
3. **A wrong map spreads its errors.** The map said `AndroidOBB` was the first scene in the build. It is actually disabled, and the with-docs agent repeated that mistake (T3, −1). The without-docs agent read the build settings itself and got it right.
4. **Agents trust the map instead of checking it.** The without-docs agent on T1 found three things the map had missed or had wrong:
   - `Prototype.unity` is the real page 2.
   - `Carousel2` is disabled in the build.
   - Deleting a sequence before it is re-linked deletes the original page's timeline (`StoryTimeSequenceInspector.OnDestroy`).

   The with-docs agent took the map at its word on these points.
5. **Overall:** −18% total tokens (−56% above the fixed overhead), 2.5× faster, with equal quality. The quality is capped by how accurate the map is.

## Map corrections found by the benchmark (checked against the project)
- `Assets/Scenes/AndroidOBB.unity` and `Assets/Scenes/Carousel2.unity` are **disabled** in Build Settings, so the effective boot scene is `SplashScreen`.
- `Assets/Scenes/Prototype.unity` is **not dev-only**: it is the real page 2 (`CarouselInformation` prev = Carousel1, next = Carousel3).
- `StoryTimeSequenceInspector.OnDestroy` deletes the timeline assets a sequence is keyed to. In a duplicated scene, re-link every sequence **before** deleting any.
- Bug: `StoryTimeSequenceEditor.cs` lines 336/338 and `StoryTimePassiveFunctionality.cs` line 107 use the path `Assets/Resrouces/` (typo), so the prefab-instance copy path never runs.
- `BackButtonController` also doesn't stop the `music` channel when going back to Title.

## Limits of this benchmark
- **One run per task per condition.** Run-to-run variation isn't measured, so treat small differences (T2, T4, T5) as noise.
- **Subagents, not real Claude Code sessions.** The startup context was injected by hand, and the Stop hook didn't run.
- **The session summary gave some answers away.** Recent changelog entries mention the SplashScreen managers and `ClosedCaptioningHandler`. That is how the kit really behaves, but it made T3 and T4 easier for the with-docs runs.
- **Same model, same day, one project.** The tasks were written by the same person who wrote the map.
- **The grader got checked facts** to judge correctness, so it was blind to the condition but not independent of my checks.

## Next steps
1. ~~Fix the map errors above~~ (done: `mlp-movie` commit `90e3a03`), then re-run T1 and T3.
2. Run each task 3× per condition to measure variance.
3. Run in real Claude Code sessions (hooks active) on a machine with the macOS CLI, using `/cost` per session.
