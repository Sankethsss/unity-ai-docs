<!-- Easiest: bash .ai/bin/ai-log.sh log "<title>" "<path> - <what changed and why>" ... [--why "<why>"] writes this for you.
     No commit line needed: the commit that added an entry is looked up from git automatically. -->
## YYYY-MM-DD HH:MM - <short task title>
- **Agent:** <e.g. Claude Code (claude-opus-5-5)>
- **Requested by:** <person or ticket>
- **Feature(s):** <feature names from PROJECT_MAP.md>
- **Changes:**
  - `Assets/Scripts/Path/File.cs` - <what changed>
  - `Assets/Prefabs/Thing.prefab` › `Root/Child` › `Component.field` - <what changed>
- **Why:** <why>
- **Map updated:** <yes: which feature / no: why not needed>
- **Follow-ups / risks:** <risks or "none">

<!-- Short form, for small changes (1–2 files, map unaffected):

## YYYY-MM-DD HH:MM - <short task title>
- `Assets/Scripts/Path/File.cs` - <what changed and why>
-->
