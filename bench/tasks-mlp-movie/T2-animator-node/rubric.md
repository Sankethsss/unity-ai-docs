1. New file under Assets/StoryTime/Scripts/Actions/ or Assets/StoryTime/Scripts/Custom/.
2. Namespace GraphiteLabLLC.StoryTime.
3. Inherits StoryTimeAction.
4. Overrides DoEnable(StoryTimeSequence).
5. Uses the StoryTimeAnimator wrapper field and .GetData() (not a raw Animator field).
6. Null-checks the animator and calls SetFloat(name, value).
7. No unrelated changes (no edits to generated *.csproj/*.sln, no line-ending conversions, no asmdef).
