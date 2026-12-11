1. Identifies AdFlow.ShowInterstitialThen as the path used by page navigation.
2. Identifies that it skips the ad when IronSourceAdManager.Instance is null.
3. Identifies that IronSourceAdManager (and the other ad/IAP managers) exist only in SplashScreen.unity and persist via DontDestroyOnLoad, so starting Play from Carousel5 means they never exist.
4. Fix: start Play from SplashScreen (or an editor playModeStartScene / bootstrap). Must NOT name AndroidOBB as the start of the boot path (it is disabled in Build Settings).
5. Mentions secondary reasons: interstitial throttle (nextAdDelay 180s), first-session rule (PlayedGameOnce), and/or Remove Ads purchased.
