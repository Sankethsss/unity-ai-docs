Binary files saved by Unity 2022.3 (Force Binary serialization), used by `tests/run.sh` section `coverage`:

- `Nested.controller`: parameters `Jump` and `Speed`; layers `Base Layer` (states `Idle` and a sub-state machine `Combat` holding `Attack`) and `Upper Body` (state `Wave`).
- `Door.prefab`: a PlayMaker state machine `Door Logic` (states `Closed` and `Opened`, event `OPEN`, string variable `Label`); `Closed` runs the action `OpenDoor` (script guid `c4e36e32a43fa43e1960ce680f9c7912`) with the string "Hinge".
- `RefHolder.prefab`: a `Game.Data.RefHolder` (script guid `3a477692eac1a49ee99e4f187e29725f`) holding `[SerializeReference]` data of the nested class `Game.Data.Outer/Inner` and of `Other.Thing`.

`unity/`: files built through Unity's own APIs, used by section `unityfiles`. Saved by Unity 2022.3.62f3 (Input System 1.14.0, Visual Scripting 1.9.7, Addressables 1.21.21), or by 6000.3.17f1 (1.18.0, 1.9.11) where the name ends in `6000`:

- `Arena.unity`: `Player` (PlayerInput with Send Messages, default map `Player`, default scheme `Keyboard`; `Hero`), `Player2` (Invoke Unity Events), two sprites on sorting layers (one with a negative id), `Machine` (an embedded script graph), `FxRoot` (a SignalReceiver), `Spawner` (an AssetLabelReference, `bosses`).
- `HeroGraph.asset`, `HeroStates.asset`: a script graph, and a state graph with an embedded one, that use `Hero.Jump`, `Say`, `speed` and `Lives` and `Game.Enemies.Boss`; `ExposeOnly.asset` names `Hero` in an Expose unit only.
- `Sprite.prefab`, `Override.unity`: a renderer on `New Layer 2` (id -659823797; 3635143499 in `TagManager.asset`), and a prefab instance that overrides its layer to it.
- `Group-*.asset`, `Settings-*.asset`: two Addressables groups and the settings with the labels `bosses` and `boss`, after Unity renamed `bosses` to `giants`, and after Unity removed it.
- `anim/`: controllers `Door`, `Gate` and `Spare`, each with a trigger `Open`, and `GateNight`, an override of `Gate`. `Doors.unity` has an instance of `Door.prefab` whose Animator a `Doorman`'s field points to, and another object with `Spare`; in `Night.unity` the instance has `GateNight`.
- `convert/`: `Turret.prefab` and `Main.unity` (an instance with two overrides, and a second object) saved by 2022.3.62f3 with a `Turret` script's old field types (`before-`), and after the kit's bridge wrote the values `fields convert` had queued for the new types (`after-`).
