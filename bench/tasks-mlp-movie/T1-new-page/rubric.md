1. Duplicate an existing finished page (not Template.unity, not Carousel2.unity, not a blank scene).
2. Set CarouselInformation on the new page (sceneName / nextName / prevName / sceneIndex; object tagged CInfo).
3. Update neighbours: Carousel29's nextName and Carousel30's prevName.
4. Mentions StoryTimeController.nextSceneName (set on the new page / check Carousel29's).
5. Add the scene to Build Settings (enabled).
6. Page-select menu: add a CarouselButton / highlight entry (SceneSelectionMenu.highlight indexed by sceneIndex-1), noting renumbering of later pages.
7. StoryTime timelines are keyed by GameObject name + scene name + GUID: after duplicating, every sequence must be re-linked (select it in the Inspector / Sequence Editor), otherwise the page plays nothing.
8. Warns that deleting a sequence in the duplicate before re-linking deletes the original page's timeline (StoryTimeSequenceInspector.OnDestroy), OR that the new scene must keep a name starting with "Carousel" (AdFlow.IsInStoryPart).
