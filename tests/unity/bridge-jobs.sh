#!/usr/bin/env bash
# Runs the Unity bridge's job queue in a real Unity Editor (batch mode), in a throwaway project:
#   UNITY=/path/to/Unity bash tests/unity/bridge-jobs.sh [folder for the project]
# Not part of tests/run.sh: it needs an Editor with a license and takes a few minutes. Run it after changing Jobs.cs, Migrations.cs,
# Edits.cs or the repository checks in Bridge.cs. macOS and Linux (it stops Unity at a chosen point with a named pipe).
set -u
[ -n "${UNITY:-}" ] || { echo "Set UNITY to the Unity executable (on macOS: .../Unity.app/Contents/MacOS/Unity)"; exit 1; }
KIT="$(cd "$(dirname "$0")/../../kit" && pwd)"
P="$(mktemp -d "${1:-${TMPDIR:-/tmp}}/ai-docs-bridge.XXXXXX")" || exit 1
Q="$P/.ai/.state/migrations"; E="$P/.ai/.state/edits"; PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "  ok    $1"; }; bad() { FAIL=$((FAIL + 1)); echo "  FAIL  $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | head -8 | sed 's/^/          /'; }
has() { case "$2" in *"$3"*) ok "$1" ;; *) bad "$1" "expected: $3
got: $2" ;; esac; }
is() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "expected: $3
got: $2"; fi; }
sum() { cksum < "$P/$1"; }
unity() { "$UNITY" -batchmode -nographics -quit -projectPath "$P" -executeMethod "$1" -logFile "$P/$2.log"; grep -hE 'error CS' "$P/$2.log" | sort -u | head -5; }
history() { cut -f2,3 "$P/.ai/.state/jobs.log" 2>/dev/null; }
cli() { ( cd "$P" && bash .ai/bin/ai-log.sh "$@" 2>&1 ); }
stopped() {  # $1 = file the job changes: start Unity, wait until it saved the file and hangs on the pipe, then kill it as a crash would
  local h; h="$(sum "$1")"; "$UNITY" -batchmode -nographics -quit -projectPath "$P" -executeMethod AiDocs.Bridge.Bridge.RunOnce -logFile "$P/stopped.log" & local pid=$!
  for _ in $(seq 1 360); do [ "$(sum "$1")" != "$h" ] && break; kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done; sleep 2
  [ "$(sum "$1")" != "$h" ] && echo changed; kill -9 "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; rm -f "${P:?}/Temp/UnityLockfile"
}

# ---- a project with two classes named Enemy, in binary files
mkdir -p "$P/Assets/Editor" "$P/Assets/Game" "$P/Assets/Other" "$P/Packages" "$P/ProjectSettings" "$Q" "$E" "$P/.ai/bin"
printf '{"dependencies":{"com.unity.modules.physics":"1.0.0","com.unity.modules.animation":"1.0.0"}}\n' > "$P/Packages/manifest.json"
cp -R "$KIT/unity/com.ai-docs.bridge" "$P/Packages/"; cp "$KIT"/.ai/bin/* "$P/.ai/bin/"; cp "$KIT/.ai/AI_CHANGELOG.md" "$KIT/.ai/config" "$P/.ai/"
printf 'namespace Game { public class Enemy : UnityEngine.MonoBehaviour { public int armor; public UnityEngine.AnimationCurve curve; } }\n' > "$P/Assets/Game/Enemy.cs"
printf 'namespace Other { public class Enemy : UnityEngine.MonoBehaviour { public int stamina; } }\n' > "$P/Assets/Other/Enemy.cs"
for x in "Game 1" "Other 2"; do set -- $x; printf 'fileFormatVersion: 2\nguid: aaaa000000000000000000000000000%s\n' "$2" > "$P/Assets/$1/Enemy.cs.meta"; done
cat > "$P/Assets/Editor/T.cs" <<'CS'
using UnityEngine; using UnityEditor; using System.IO; using System.Linq; using UnityEditor.SceneManagement;
public static class T {
  static void P<C>(string n) where C : MonoBehaviour { var g = new GameObject(n); g.AddComponent<C>(); PrefabUtility.SaveAsPrefabAsset(g, "Assets/" + n + ".prefab"); Object.DestroyImmediate(g); }
  public static void Make() { EditorSettings.serializationMode = SerializationMode.ForceBinary; P<Game.Enemy>("G"); P<Game.Enemy>("H"); foreach (var n in "ABCDEF") P<Other.Enemy>(n.ToString());
    var s = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene); new GameObject("Root"); EditorSceneManager.SaveScene(s, "Assets/S.unity"); AssetDatabase.SaveAssets();
    File.WriteAllLines("ids.txt", Directory.GetFiles("Assets", "*.prefab").Select(p => { var c = AssetDatabase.LoadAssetAtPath<GameObject>(p).GetComponents<MonoBehaviour>()[0]; string g; long id; AssetDatabase.TryGetGUIDAndLocalFileIdentifier(c, out g, out id); return Path.GetFileNameWithoutExtension(p) + " " + id; }).ToArray()); }
  static T1 C<T1>(string n) { return AssetDatabase.LoadAssetAtPath<GameObject>("Assets/" + n + ".prefab").GetComponent<T1>(); }
  public static void Dump() { var o = "ABCDEF".Select(n => n + "=" + C<Other.Enemy>(n.ToString()).stamina).ToList(); o.Add("G=" + C<Game.Enemy>("G").armor); var k = C<Game.Enemy>("H").curve; o.Add("H=" + (k == null ? "" : string.Join(",", k.keys.Select(x => x.time + ":" + x.value + ":" + x.outTangent).ToArray())));
    o.Add("S=" + EditorSceneManager.OpenScene("Assets/S.unity").GetRootGameObjects()[0].transform.childCount); File.WriteAllLines("values.txt", o.ToArray()); }
}
CS
cat > "$P/job.py" <<'PY'
# job.py <name> <field> <Game|Other|?> [branch=..] [head=..] <prefab>:<value json>[@object id] ...
import hashlib, json, os, subprocess, sys, time
ids = dict(l.split() for l in open("ids.txt")); name, field, ns, *rest = sys.argv[1:]
g = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()
opt = {"branch": g("symbolic-ref", "--short", "HEAD"), "head": g("rev-parse", "HEAD")}; vals = []
for r in rest:
    if r.split("=")[0] in opt: opt[r.split("=")[0]] = r.split("=")[1]; continue
    p, v = r.split(":", 1); v, _, i = v.partition("@"); vals.append({"file": f"Assets/{p}.prefab", "id": i or ids[p], "path": field, "value": json.loads(v)})
f = {"class": "Enemy", "from": "x", "to": field}
if ns != "?": f.update(full=ns + ".Enemy", script="aaaa000000000000000000000000000" + ("1" if ns == "Game" else "2"))
json.dump({"version": 1, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "summary": name, "fields": [f], "values": vals, "overrides": [], "reserialize": [], **opt,
           "hashes": {x["file"]: hashlib.sha1(open(x["file"], "rb").read()).hexdigest() for x in vals}}, open(f".ai/.state/migrations/{name}.json", "w"))
PY
job() { ( cd "$P" && python3 job.py "$@" ); }
echo "== $("$UNITY" -version 2>/dev/null | head -1) in $P"
unity T.Make make; [ -s "$P/ids.txt" ] || { echo "Unity couldn't set the project up; see $P/make.log"; exit 1; }
( cd "$P" && printf 'Library/\nTemp/\nLogs/\nUserSettings/\n.ai/.state/\n*.csproj\n*.sln\n*.log\n' > .gitignore && git init -q -b main && git add -A && git -c user.name=t -c user.email=t@t commit -qm base )

# ---- which job runs, which class it means, and what happens when a value doesn't fit
CURVE='{"m_Curve":[{"time":0,"value":1,"inSlope":0,"outSlope":2,"weightedMode":0,"inWeight":0.3,"outWeight":0.3},{"time":1,"value":3,"inSlope":2,"outSlope":0,"weightedMode":0,"inWeight":0.3,"outWeight":0.3}]}'
C0="$(sum Assets/C.prefab)"; F0="$(sum Assets/F.prefab)"
job a-right stamina Other A:5; job b-branch stamina Other branch=other B:6; job c-partly stamina Other 'C:3' 'C:4@123456' D:8
job d-commit stamina Other head=2222222222222222222222222222222222222222 E:9; job f-kind stamina Other 'F:{"$ref":null}'; job g-game armor Game G:7; job h-curve curve Game "H:$CURVE"; job i-old armor '?' G:1
unity AiDocs.Bridge.Bridge.RunOnce run1; H="$(history)"
has "a job on its branch and commit runs"              "$H" "a-right	applied to 1 file(s)"
has "another branch: it waits"                         "$H" "b-branch	waits: it was queued on branch other"
has "a commit git doesn't know: it waits"              "$H" "d-commit	waits: the commit it was queued on (222222222) can't be compared"
has "two classes of one name: the job's own is used"   "$H" "g-game	applied to 1 file(s)"
has "a value for a missing object: not called applied" "$H" "c-partly	set aside, not finished"
is  "...nothing is written to that file"               "$(sum Assets/C.prefab)" "$C0"
has "a value of the wrong kind is set aside at once"   "$H" "f-kind	set aside, not finished"
is  "...and its file is left alone"                    "$(sum Assets/F.prefab)" "$F0"
has "a job that doesn't say which class waits"         "$(cat "$P/run1.log")" "several classes are named Enemy"
has "jobs says what's wrong and what to do"            "$(cli jobs)" "jobs retry c-partly --partial"
cli jobs drop b-branch >/dev/null; cli jobs drop d-commit >/dev/null; cli jobs drop f-kind >/dev/null; cli jobs drop i-old >/dev/null; cli jobs retry c-partly --partial >/dev/null
unity AiDocs.Bridge.Bridge.RunOnce run2; unity T.Dump dump1
is  "the values that were written"                     "$(tr '\n' ' ' < "$P/values.txt")" "A=5 B=0 C=3 D=8 E=0 F=0 G=7 H=0:1:2,1:3:0 S=0 "

# ---- no git: the repository's own files tell the commit; no repository: a job that names a commit waits
job k-nogit stamina Other B:12; job l-nogit stamina Other branch=other E:13
PATH=/nonexistent "$UNITY" -batchmode -nographics -quit -projectPath "$P" -executeMethod AiDocs.Bridge.Bridge.RunOnce -logFile "$P/run3.log"; H="$(history)"
has "git can't be started: the right branch still runs" "$H" "k-nogit	applied to 1 file(s)"
has "...and another branch waits"                      "$H" "l-nogit	waits: it was queued on branch other"
cli jobs drop l-nogit >/dev/null; job m-norepo stamina Other E:14; mv "$P/.git" "$P/.git-away"; unity AiDocs.Bridge.Bridge.RunOnce run4
has "no repository: a job that names a commit waits"   "$(history)" "m-norepo	waits: Git can't say which branch and commit"
mv "$P/.git-away" "$P/.git"; cli jobs drop m-norepo >/dev/null

# ---- Unity stops after the files are saved and before the job is gone
job n-stop stamina Other E:15; mkfifo "$Q/zz.json"; is "stopped after saving the prefab" "$(stopped Assets/E.prefab)" "changed"
[ -f "$Q/n-stop.json" ] && [ -f "$Q/n-stop.json.running" ] && ok "...the job and its running mark are still there" || bad "...the job and its running mark are still there" "$(ls "$Q")"
rm -f "${Q:?}/zz.json"; unity AiDocs.Bridge.Bridge.RunOnce run5
has "...the next start finishes it off"                "$(history)" "n-stop	had been applied to 1 file(s) before Unity stopped; finished now"
is  "...nothing is left"                               "$(ls "$Q")" ""
is  "...one changelog entry"                           "$(grep -c 'n-stop' "$P/.ai/AI_CHANGELOG.md")" "1"
cli edit Assets/S.unity create Root Popup >/dev/null; mkfifo "$E/zz.json"; is "stopped after saving an edit that adds an object" "$(stopped Assets/S.unity)" "changed"
rm -f "${E:?}/zz.json"; unity AiDocs.Bridge.Bridge.RunOnce run6; has "...the next start reports it as done" "$(cat "$E"/*.result.json)" '"ok": true'
unity T.Dump dump2; has "...and the object is there once" "$(tr '\n' ' ' < "$P/values.txt")" "S=1 "

# ---- a prefab that got a missing script after the edit was queued: Unity won't save it, and the message says why
lamp() { printf '%%YAML 1.1\n%%TAG !u! tag:unity3d.com,2011:\n--- !u!1 &1000\nGameObject:\n  serializedVersion: 6\n  m_Component:\n  - component: {fileID: 1001}\n'"$1"'  m_Name: Lamp\n  m_IsActive: 1\n--- !u!4 &1001\nTransform:\n  m_GameObject: {fileID: 1000}\n  m_LocalScale: {x: 1, y: 1, z: 1}\n  m_Children: []\n  m_Father: {fileID: 0}\n'"${2:-}" > "$P/Assets/Lamp.prefab"; }
lamp ""; printf 'fileFormatVersion: 2\nguid: fedcba9876543210fedcba9876543210\n' > "$P/Assets/Lamp.prefab.meta"; ( cd "$P" && git add -A && git commit -qm lamp )
cli edit Assets/Lamp.prefab create Lamp Bulb >/dev/null
lamp '  - component: {fileID: 1002}\n' '--- !u!114 &1002\nMonoBehaviour:\n  m_GameObject: {fileID: 1000}\n  m_Enabled: 1\n  m_Script: {fileID: 11500000, guid: 0123456789abcdef0123456789abcdef, type: 3}\n'
cli jobs retry "$(basename "$(ls "$E"/*.json | grep -v result | head -n1)" .json)" >/dev/null   # the file changed since: apply it anyway
unity AiDocs.Bridge.Bridge.RunOnce run7; has "a prefab with a missing script: the edit says why it failed" "$(cli edit status)" "can't save a prefab with a missing script, and \`Lamp\` has one"
has "...and a new edit is refused at once"             "$(cli edit Assets/Lamp.prefab create Lamp Bulb2)" "Not queued: Unity can't save a prefab with a missing script"
echo; echo "$PASS passed, $FAIL failed"; [ "$FAIL" = 0 ] && rm -rf "${P:?}" || echo "The project is kept in $P"
exit "$FAIL"
