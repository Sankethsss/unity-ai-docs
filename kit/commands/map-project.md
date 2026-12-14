---
description: Build or refresh the project map (.ai/) from the code and the generated Unity facts
---
Build or refresh this Unity project's map for AI agents.

1. Run `bash .ai/bin/ai-log.sh unity-facts`, then read `.ai/generated/unity-facts.md`: the Build Settings scenes, what each scene and prefab uses, where every script is attached, scene links, and unattached scripts. These facts come from the actual files, so prefer them over anything you'd guess.
2. Run `bash .ai/bin/ai-log.sh coverage` (files the map doesn't mention) and `bash .ai/bin/ai-log.sh stale` (sections whose files changed since they were written).
3. Read `.ai/PROJECT_MAP.md` (and `.ai/features/` if the map is split) and the code of the features involved. To see how a scene or prefab is wired (binary ones too), run `bash .ai/bin/ai-log.sh scene <name>`; to see everything that uses a script or asset, `bash .ai/bin/ai-log.sh refs <name>`.
4. For each feature, write or update a section in the format of `.ai/templates/map-feature.md`: purpose, entry points, scripts, prefabs, scenes, data, how to extend it, and gotchas (things that break silently). Write every path in full from `Assets/`. Mark anything you couldn't verify as unverified rather than guessing.
5. Add the unmapped project files to the right feature (or a new one), and rewrite the sections reported as stale.
6. If the map is longer than about 200 lines, run `bash .ai/bin/ai-log.sh split-map` and fix the cross-references it lists.
7. Run `bash .ai/bin/ai-log.sh lint` and fix everything until it passes. Then log it: `bash .ai/bin/ai-log.sh log "Map the project" ".ai/PROJECT_MAP.md - <what you mapped>"`.

Finish with a summary: features mapped or updated, map coverage before and after, and anything you couldn't verify.
