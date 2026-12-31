#!/usr/bin/env bash
# Checks in a real Unity Editor (batch mode, throwaway project) that fields renamed directly in binary files keep their values:
#   UNITY=/path/to/Unity bash tests/unity/field-renames.sh [folder for the project]
# Not part of tests/run.sh: it needs an Editor with a license and takes a few minutes. Run it after changing rename_fields() in
# ai_unity_reader.py or rename_binary() in ai-fields.py, and with each new Unity version.
set -u
[ -n "${UNITY:-}" ] || { echo "Set UNITY to the Unity executable (on macOS: .../Unity.app/Contents/MacOS/Unity)"; exit 1; }
KIT="$(cd "$(dirname "$0")/../../kit" && pwd)"
P="$(mktemp -d "${1:-${TMPDIR:-/tmp}}/ai-docs-fields.XXXXXX")" || exit 1; PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "  ok    $1"; }; bad() { FAIL=$((FAIL + 1)); echo "  FAIL  $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | head -12 | sed 's/^/          /'; }
is() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "$(diff <(printf '%s\n' "$3") <(printf '%s\n' "$2"))"; fi; }
unity() { "$UNITY" -batchmode -nographics -quit -projectPath "$P" -executeMethod "$1" -logFile "$P/$2.log"; grep -hE 'error CS|Exception:' "$P/$2.log" | sort -u | head -5; }
cli() { ( cd "$P" && bash .ai/bin/ai-log.sh "$@" 2>&1 ); }
sums() { ( cd "$P" && cksum Assets/*.prefab Assets/*.unity Assets/*.asset ); }

mkdir -p "$P/Assets/Editor" "$P/Packages" "$P/ProjectSettings" "$P/.ai/bin"
printf '{"dependencies":{"com.unity.modules.animation":"1.0.0"}}\n' > "$P/Packages/manifest.json"
cp "$KIT"/.ai/bin/* "$P/.ai/bin/"; cp "$KIT/.ai/AI_CHANGELOG.md" "$KIT/.ai/config" "$P/.ai/"
cat > "$P/Assets/Base.cs" <<'CS'
using UnityEngine;
public class Base : MonoBehaviour { public int hp; }
CS
cat > "$P/Assets/Hero.cs" <<'CS'
using System; using System.Collections.Generic; using UnityEngine;
public enum Mode { Idle, Run, Fly }
[Serializable] public class Stats { public int a; public string b; }
public interface IPower { }
[Serializable] public class Fire : IPower { public int heat; }
public class Hero : Base {
  public int armor;
  public string title;
  public bool ready;
  public Color tint;
  public List<int> nums;
  public AnimationCurve curve;
  public GameObject target;
  public Mode mode;
  public Stats stats;
  public List<Stats> all;
  [SerializeReference] public IPower power;
  public float kept;
}
CS
cat > "$P/Assets/Config.cs" <<'CS'
using UnityEngine;
public class Config : ScriptableObject { public float speed; public string label; }
CS
cat > "$P/Assets/Editor/T.cs" <<'CS'
using UnityEngine; using UnityEditor; using System.IO; using System.Linq; using System.Collections.Generic; using UnityEditor.SceneManagement;
public static class T {
  static void Set(Object c, int k) { var s = new SerializedObject(c); var p = s.GetIterator(); int n = k;
    if (c is Hero) { s.FindProperty("nums").arraySize = 3; s.FindProperty("all").arraySize = 2; s.FindProperty("power").managedReferenceValue = new Fire(); s.FindProperty("target").objectReferenceValue = ((Component)c).gameObject; s.ApplyModifiedPropertiesWithoutUndo(); s.Update(); p = s.GetIterator(); }
    while (p.Next(true)) { if (p.propertyPath.StartsWith("m_") || p.propertyPath.Contains(".m_") || p.propertyPath.EndsWith("Array.size")) continue; n++;
      if (p.propertyType == SerializedPropertyType.Integer) p.intValue = n; else if (p.propertyType == SerializedPropertyType.Float) p.floatValue = n / 64f;
      else if (p.propertyType == SerializedPropertyType.String) p.stringValue = "text " + n; else if (p.propertyType == SerializedPropertyType.Boolean) p.boolValue = true;
      else if (p.propertyType == SerializedPropertyType.Enum) p.enumValueIndex = 2;
      else if (p.propertyType == SerializedPropertyType.AnimationCurve) p.animationCurveValue = new AnimationCurve(new Keyframe(0, n), new Keyframe(1, 2)); }
    s.ApplyModifiedPropertiesWithoutUndo(); }
  public static void Make() { EditorSettings.serializationMode = SerializationMode.ForceBinary;
    var g = new GameObject("Hero"); Set(g.AddComponent<Hero>(), 100); var src = PrefabUtility.SaveAsPrefabAsset(g, "Assets/Hero.prefab"); Object.DestroyImmediate(g);
    var i = (GameObject)PrefabUtility.InstantiatePrefab(src); Over(i.GetComponent<Hero>(), 7); PrefabUtility.SaveAsPrefabAsset(i, "Assets/Variant.prefab"); Object.DestroyImmediate(i);
    var s = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene); var a = new GameObject("Plain"); Set(a.AddComponent<Hero>(), 200); Set(a.AddComponent<Base>(), 3);
    var b = (GameObject)PrefabUtility.InstantiatePrefab(src); b.name = "Instance"; Over(b.GetComponent<Hero>(), 9); EditorSceneManager.SaveScene(s, "Assets/Main.unity");
    var c = ScriptableObject.CreateInstance<Config>(); Set(c, 300); AssetDatabase.CreateAsset(c, "Assets/Config.asset"); AssetDatabase.SaveAssets(); Dump(); }
  static void Over(Hero h, int v) { var s = new SerializedObject(h); s.FindProperty("hp").intValue = v; s.FindProperty("armor").intValue = v; s.FindProperty("nums.Array.data[1]").intValue = v; s.FindProperty("stats.b").stringValue = "over " + v; s.ApplyModifiedPropertiesWithoutUndo(); PrefabUtility.RecordPrefabInstancePropertyModifications(h); }
  static string V(SerializedProperty p) { switch (p.propertyType) { case SerializedPropertyType.Integer: return p.intValue.ToString(); case SerializedPropertyType.Float: return p.floatValue.ToString("R"); case SerializedPropertyType.String: return p.stringValue;
    case SerializedPropertyType.Boolean: return p.boolValue.ToString(); case SerializedPropertyType.Enum: return p.enumValueIndex.ToString(); case SerializedPropertyType.ArraySize: return p.intValue.ToString();
    case SerializedPropertyType.ObjectReference: return p.objectReferenceValue == null ? "none" : p.objectReferenceValue.name; case SerializedPropertyType.AnimationCurve: return string.Join(",", p.animationCurveValue.keys.Select(k => k.time + ":" + k.value).ToArray());
    default: return p.propertyType.ToString(); } }
  static void Add(List<string> o, string w, Object c) { var p = new SerializedObject(c).GetIterator(); while (p.Next(true)) if (!p.propertyPath.StartsWith("m_") && !p.propertyPath.Contains(".m_") && !p.propertyPath.StartsWith("managedRef") && !p.propertyPath.StartsWith("references")) o.Add(w + " " + p.propertyPath + " = " + V(p) + (p.prefabOverride ? " (override)" : "")); }
  public static void Dump() { var o = new List<string>();
    foreach (var f in new[] { "Hero", "Variant" }) foreach (var c in AssetDatabase.LoadAssetAtPath<GameObject>("Assets/" + f + ".prefab").GetComponents<Base>()) Add(o, f, c);
    foreach (var g in EditorSceneManager.OpenScene("Assets/Main.unity").GetRootGameObjects()) foreach (var c in g.GetComponents<Base>()) Add(o, g.name, c);
    Add(o, "Config", AssetDatabase.LoadAssetAtPath<Config>("Assets/Config.asset")); File.WriteAllLines("values.txt", o.ToArray()); }
  public static void Resave() { AssetDatabase.ForceReserializeAssets(); AssetDatabase.SaveAssets(); Dump(); }
}
CS
echo "== $("$UNITY" -version 2>/dev/null | head -1) in $P"
unity T.Make make; [ -s "$P/values.txt" ] || { echo "Unity couldn't set the project up; see $P/make.log"; exit 1; }
( cd "$P" && printf 'Library/\nTemp/\nLogs/\nUserSettings/\n.ai/\n*.csproj\n*.sln\n*.log\nvalues.txt\n' > .gitignore && git init -q -b main && git add -A && git -c user.name=t -c user.email=t@t commit -qm base )

# every field gets a new name: shorter, longer, the same length, one Unity has in its own table ("size"), and one only a nested class used ("b")
REN='s/hp/health/ s/armor/b/ s/title/size/ s/ready/isReadyToFightAtTheStartOfTheLevel/ s/tint/hue/ s/nums/numbers/ s/curve/arc/ s/target/goal/ s/mode/kind/ s/stats/info/ s/all/every/ s/power/force/'
EXPR=(); for r in $REN; do r="${r#s/}"; r="${r%/}"; EXPR+=(-e "s/ ${r%/*};/ ${r#*/};/"); done
sed "${EXPR[@]}" "$P/Assets/Hero.cs" > "$P/h" && mv "$P/h" "$P/Assets/Hero.cs"; sed "${EXPR[@]}" "$P/Assets/Base.cs" > "$P/h" && mv "$P/h" "$P/Assets/Base.cs"
sed -e 's/ speed;/ pace;/' -e 's/ label;/ caption;/' "$P/Assets/Config.cs" > "$P/h" && mv "$P/h" "$P/Assets/Config.cs"
WANT="$(sed -E -e 's/^([A-Za-z]+) hp /\1 health /' -e 's/^([A-Za-z]+) armor /\1 b /' -e 's/^([A-Za-z]+) title/\1 size/' -e 's/^([A-Za-z]+) ready /\1 isReadyToFightAtTheStartOfTheLevel /' -e 's/^([A-Za-z]+) tint/\1 hue/' -e 's/^([A-Za-z]+) nums/\1 numbers/' \
  -e 's/^([A-Za-z]+) curve/\1 arc/' -e 's/^([A-Za-z]+) target/\1 goal/' -e 's/^([A-Za-z]+) mode/\1 kind/' -e 's/^([A-Za-z]+) stats/\1 info/' -e 's/^([A-Za-z]+) all/\1 every/' -e 's/^([A-Za-z]+) power/\1 force/' -e 's/^([A-Za-z]+) speed/\1 pace/' -e 's/^([A-Za-z]+) label/\1 caption/' "$P/values.txt")"
out="$(cli fields rename Hero.armor b)"   # it could also have moved to Base.health, so this one has to be said
is "every value is moved without a job for Unity"      "$(ls "$P/.ai/.state/migrations" 2>/dev/null; cli fields | head -1)" "OK"
[ -n "$(ls "$P/.ai/.state/migrations" 2>/dev/null)" ] && echo "$out"
B="$(sums)"; unity T.Dump dump; is "Unity reads every value under its new name"        "$(cat "$P/values.txt")" "$WANT"
is "...and leaves the files as they are"               "$(sums)" "$B"
unity T.Resave resave; is "...and the values survive when Unity saves the files again" "$(cat "$P/values.txt")" "$WANT"
[ "$(sums)" != "$B" ] && ok "...(it did save them)" || bad "...(it did save them)"
echo; echo "$PASS passed, $FAIL failed"; [ "$FAIL" = 0 ] && rm -rf "${P:?}" || echo "The project is kept in $P"
exit "$FAIL"
