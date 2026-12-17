Binary files saved by Unity 2022.3 (Force Binary serialization), used by `tests/run.sh` section `binary`:

- `Nested.controller`: parameters `Jump` and `Speed`; layers `Base Layer` (states `Idle` and a sub-state machine `Combat` holding `Attack`) and `Upper Body` (state `Wave`).
- `Door.prefab`: a PlayMaker state machine `Door Logic` (states `Closed` and `Opened`, event `OPEN`, string variable `Label`); `Closed` runs the action `OpenDoor` (script guid `c4e36e32a43fa43e1960ce680f9c7912`) with the string "Hinge".
- `RefHolder.prefab`: a `Game.Data.RefHolder` (script guid `3a477692eac1a49ee99e4f187e29725f`) holding `[SerializeReference]` data of the nested class `Game.Data.Outer/Inner` and of `Other.Thing`.
