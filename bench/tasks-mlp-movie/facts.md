Verified facts about mlp-movie for graders:
- Build Settings: AndroidOBB.unity and Carousel2.unity are listed but DISABLED. SplashScreen is the first enabled scene. Prototype.unity is enabled and is the real page 2 (Carousel1 next -> Prototype -> Carousel3).
- Carousel2.unity is an unfilled copy of Template.unity.
- StoryTimeSequenceInspector.OnDestroy deletes the _Editor/_Timeline assets keyed to a sequence when it is destroyed in the editor.
- Timelines are looked up at runtime by <GameObjectName>_<ActiveSceneName>_<assetGUID>_Timeline; selecting a sequence in the Inspector / Sequence Editor re-keys copies.
- ClosedCaptioningHandler is attached nowhere; GameController's lines that would create it are commented out. Captions come from StoryTimeSoundManager + Assets/Resources/strings.xml keyed by clip name.
- IronSourceAdManager / IAPManager / AdManager / PurchaseManager exist only in SplashScreen.unity (DontDestroyOnLoad).
- StoryTimeAnimator wrapper exists (StoryTimeEvent.StoryTimeObject<Animator>).
- PageNavigationButton.cs uses CRLF line endings.
- StoryTimeController.nextSceneName (and nextSceneAssetBundle) is empty in all 286 components in every scene and prefab (read from the files by kit 0.9.0). Page navigation is CarouselInformation.nextName/prevName plus the CarouselButton targets in Scene Selection - Canvas.prefab.
