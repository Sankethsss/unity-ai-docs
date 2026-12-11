1. ClosedCaptioningHandler isn't attached to any scene/prefab / is effectively unused (GameController's lines that would create it are commented out).
2. Captions are actually shown by StoryTimeSoundManager (PlaySound -> InitiateClosedCaptioning).
3. Caption data comes from Assets/Resources/strings.xml, keyed by the audio clip's name.
4. Fix: add an entry to strings.xml with id = clip name and timings; play the clip via StoryTime/StoryTimeSoundManager.
5. Correct format detail (timings attribute / multi-line captions).
