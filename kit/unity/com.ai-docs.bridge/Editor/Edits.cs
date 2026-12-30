// Applies the scene and prefab edits that `bash .ai/bin/ai-log.sh edit ...` queues in .ai/.state/edits/.
// Agents can't safely edit binary scenes (or wire buttons by hand in YAML), so each edit is done here with Unity's
// own API and the scene or prefab is saved. The result goes to <id>.result.json for the waiting command.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEditor.Events;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace AiDocs.Bridge
{
    static class Edits
    {
        static string Dir { get { return Bridge.AiPath(Path.Combine(".state", "edits")); } }

        internal static int PendingCount()
        {
            try { return Directory.Exists(Dir) ? Directory.GetFiles(Dir, "*.json").Count(f => !f.EndsWith(".result.json")) : 0; }
            catch (Exception) { return 0; }
        }

        // edits that are safe to run twice (setting a value, a name, active, removing): repeated after an interruption
        static readonly HashSet<string> Again = new HashSet<string> { "set", "active", "rename", "unwire", "remove-component", "delete" };

        internal static void ApplyAll()
        {
            if (!Bridge.Enabled || !Directory.Exists(Dir) || Bridge.Busy || EditorUtility.scriptCompilationFailed) return;
            Jobs.DropOldMarks(Dir);
            var files = Directory.GetFiles(Dir, "*.json").Where(f => !f.EndsWith(".result.json")).OrderBy(f => f).ToArray();
            foreach (var file in files)
            {
                string id = Path.GetFileNameWithoutExtension(file), message;
                bool ok;
                try
                {
                    var e = (Dictionary<string, object>)Json.Parse(File.ReadAllText(file));
                    List<string> done; bool logged;
                    bool finished = Jobs.WasApplied(file, e, out done, out logged);   // saved before Unity stopped: only its result is missing
                    var why = finished ? null : Jobs.Blocked(e, file);
                    if (why != null) { Jobs.WarnOnce(file, "Edit " + id, why); continue; }
                    // Unity stopped while applying it last time: an edit that adds something (an object, a component, a
                    // button call) may already be there, so it isn't repeated
                    if (finished)
                    {
                        ok = true;
                        message = Str(e, "op") + " `" + Str(e, "path") + "` in `" + Str(e, "file") + "` (it was saved before Unity stopped)";
                    }
                    else if (Jobs.WasInterrupted(file) && Again.Contains(Str(e, "op")) == false)
                    {
                        ok = false;
                        message = "interrupted: Unity stopped while applying `" + Str(e, "op") + "` to `" + Str(e, "file") + "`, and that operation isn't safe to repeat. " +
                                  "Look at the scene (`bash .ai/bin/ai-log.sh scene ...`) and queue the edit again if it's missing";
                    }
                    else
                    {
                        var before = Jobs.Take(Jobs.Files(e));
                        Jobs.Begin(file);
                        ok = Apply(e, out message);
                        if (ok)
                        {
                            Jobs.Applied(file, new[] { Str(e, "file") });
                            var notes = Jobs.RewriteNotes(before);
                            if (notes.Count > 0) message += ". " + string.Join(". ", notes.ToArray());
                            Jobs.Rechain(before, file);
                        }
                    }
                }
                catch (Exception ex) { ok = false; message = ex.GetType().Name + ": " + ex.Message; }
                try
                {
                    File.WriteAllText(Path.Combine(Dir, id + ".result.json"),
                        "{\"ok\": " + (ok ? "true" : "false") + ", \"message\": \"" + Escape(message) + "\"}\n");
                    File.Delete(file);
                }
                catch (Exception ex)   // the job is still there: its mark stays too, so it isn't applied twice
                {
                    Jobs.Log(file, (ok ? "applied" : "failed") + ", but the job couldn't be removed: " + ex.Message);
                    Debug.LogWarning("[AI Docs] Edit " + id + (ok ? " was applied" : " failed") + ", but its job file couldn't be removed: " + ex.Message);
                    continue;
                }
                Jobs.Done(file);   // removes the running mark, last
                Jobs.Log(file, (ok ? "applied: " : "failed: ") + message);
                if (ok) Debug.Log("[AI Docs] Edit: " + message);
                else Debug.LogWarning("[AI Docs] Edit failed: " + message);
            }
        }

        static string Escape(string s)
        {
            var sb = new StringBuilder();
            foreach (var c in s ?? "")
            {
                if (c == '"' || c == '\\') sb.Append('\\').Append(c);
                else if (c == '\n') sb.Append("\\n");
                else if (c < ' ') sb.Append(' ');
                else sb.Append(c);
            }
            return sb.ToString();
        }

        static string Str(Dictionary<string, object> d, string k)
        {
            object v;
            return d.TryGetValue(k, out v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : "";
        }

        // ---------------------------------------------------------------- open, edit, save

        static bool Apply(Dictionary<string, object> e, out string message)
        {
            var file = Str(e, "file");
            var op = Str(e, "op");
            var path = Str(e, "path");
            object a; e.TryGetValue("args", out a);
            var args = ((a as List<object>) ?? new List<object>()).Select(x => Convert.ToString(x, CultureInfo.InvariantCulture)).ToList();
            var what = op + " " + (path == "" ? "/" : "`" + path + "`") + (args.Count > 0 ? " " + string.Join(" ", args.ToArray()) : "") + " in `" + file + "`";
            if (!File.Exists(Path.Combine(Bridge.Root, file))) { message = what + ": the file doesn't exist"; return false; }

            var before = file.EndsWith(".unity") ? Bridge.FilesNear(file) : null;
            if (file.EndsWith(".unity"))
            {
                var scene = SceneManager.GetSceneByPath(file);
                bool wasLoaded = scene.isLoaded;
                if (wasLoaded && scene.isDirty)
                { message = what + ": the scene is open in the Editor with unsaved changes; save or revert it, then run the edit again"; return false; }
                if (!wasLoaded) { Bridge.WatchOpenScenes(); scene = EditorSceneManager.OpenScene(file, OpenSceneMode.Additive); }
                try
                {
                    var roots = scene.GetRootGameObjects();
                    string err = Do(op, path, args, p => Find(roots, p), (go, parent) =>
                    {
                        if (parent == null) SceneManager.MoveGameObjectToScene(go, scene);
                    });
                    if (err != null) { message = what + ": " + err; return false; }
                    EditorSceneManager.MarkSceneDirty(scene);
                    if (!EditorSceneManager.SaveScene(scene)) { message = what + ": Unity couldn't save the scene"; return false; }
                }
                finally { if (!wasLoaded) EditorSceneManager.CloseScene(scene, true); }
            }
            else if (file.EndsWith(".prefab"))
            {
                var root = PrefabUtility.LoadPrefabContents(file);
                try
                {
                    string err = Do(op, path, args, p => Find(new[] { root }, p), (go, parent) => { if (parent == null) go.transform.SetParent(root.transform, false); });
                    if (err != null) { message = what + ": " + err; return false; }
                    bool saved; PrefabUtility.SaveAsPrefabAsset(root, file, out saved);
                    if (!saved) { message = what + ": Unity couldn't save the prefab"; return false; }
                }
                finally { PrefabUtility.UnloadPrefabContents(root); }
            }
            else { message = what + ": only scenes and prefabs can be edited"; return false; }
            var made = Bridge.Created(before, file);
            message = what + (made.Count > 0 ? ". Unity also created " + string.Join(", ", made.Select(x => "`" + x + "`").ToArray()) +
                                               " when it saved the scene: name it in your changelog entry and commit it" : "");
            return true;
        }

        static GameObject Find(GameObject[] roots, string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            var parts = path.Split('/');
            foreach (var r in roots.Where(x => x.name == parts[0]))
            {
                var t = r.transform;
                for (int i = 1; i < parts.Length && t != null; i++)
                {
                    Transform next = null;
                    foreach (Transform c in t) if (c.name == parts[i]) { next = c; break; }
                    t = next;
                }
                if (t != null) return t.gameObject;
            }
            return null;
        }

        static Component FindComponent(GameObject go, string name)
        {
            return go.GetComponents<Component>().FirstOrDefault(c => c != null && (c.GetType().Name == name || c.GetType().FullName == name));
        }

        static string Do(string op, string path, List<string> args, Func<string, GameObject> find, Action<GameObject, GameObject> placeRoot)
        {
            GameObject go = op == "create" && path == "" ? null : find(path);
            if (go == null && !(op == "create" && path == "")) return "no GameObject `" + path + "`";
            switch (op)
            {
                case "set": return Set(go, args[0], args[1], find);
                case "wire": return Wire(go, args[0], args[1], args[2], args.Count > 3 ? args[3] : null, find);
                case "unwire": return Unwire(go, args[0], args[1]);
                case "add-component":
                {
                    var named = TypeCache.GetTypesDerivedFrom<Component>().Where(x => x.Name == args[0] || x.FullName == args[0]).ToList();
                    if (named.Count > 1 && named.All(x => x.FullName != args[0]))
                        return "several components are named `" + args[0] + "`; give the full name: " + string.Join(", ", named.Select(x => x.FullName).ToArray());
                    var t = named.FirstOrDefault(x => x.FullName == args[0]) ?? named.FirstOrDefault();
                    if (t == null) return "no component type `" + args[0] + "` (is the script compiled?)";
                    if (go.AddComponent(t) == null) return "Unity refused to add `" + args[0] + "`";
                    return null;
                }
                case "remove-component":
                {
                    var c = FindComponent(go, args[0]);
                    if (c == null) return "`" + path + "` has no `" + args[0] + "`";
                    if (PrefabUtility.IsPartOfPrefabInstance(c) && !PrefabUtility.IsAddedComponentOverride(c))
                        return "`" + args[0] + "` comes from a prefab; remove it in the prefab instead";
                    Object.DestroyImmediate(c, true);
                    return null;
                }
                case "create":
                {
                    bool ui = go != null && go.GetComponent<RectTransform>() != null;
                    var n = ui ? new GameObject(args[0], typeof(RectTransform)) : new GameObject(args[0]);
                    if (go != null) n.transform.SetParent(go.transform, false);
                    placeRoot(n, go);
                    return null;
                }
                case "delete":
                    if (PrefabUtility.IsPartOfPrefabInstance(go) && !PrefabUtility.IsOutermostPrefabInstanceRoot(go))
                        return "`" + path + "` is inside a prefab instance; delete it in the prefab, or delete the whole instance";
                    Object.DestroyImmediate(go, true);
                    return null;
                case "active":
                    go.SetActive(args[0] == "true" || args[0] == "1");
                    return null;
                case "rename":
                    go.name = args[0];
                    return null;
            }
            return "unknown operation `" + op + "`";
        }

        // ---------------------------------------------------------------- set a field

        static string Set(GameObject go, string compField, string value, Func<string, GameObject> find)
        {
            int dot = compField.IndexOf('.');
            if (dot < 0) return "say the field as <Component>.<field>";
            string cn = compField.Substring(0, dot), field = compField.Substring(dot + 1);
            Object target = cn == "GameObject" ? (Object)go : FindComponent(go, cn);
            if (target == null) return "no `" + cn + "` on `" + go.name + "`";
            var so = new SerializedObject(target);
            var p = Prop(so, field);
            if (p == null) return "`" + cn + "` has no serialized field `" + field + "`";
            var err = SetValue(p, value, find);
            if (err != null) return cn + "." + field + ": " + err;
            so.ApplyModifiedProperties();
            EditorUtility.SetDirty(target);
            return null;
        }

        static SerializedProperty Prop(SerializedObject so, string field)
        {
            return so.FindProperty(field) ?? so.FindProperty("m_" + char.ToUpperInvariant(field[0]) + field.Substring(1));
        }

        static float[] Floats(string v)
        {
            v = v.Trim().TrimStart('(').TrimEnd(')');
            return v.Split(',').Select(x => float.Parse(x.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture)).ToArray();
        }

        static string SetValue(SerializedProperty p, string v, Func<string, GameObject> find)
        {
            var inv = CultureInfo.InvariantCulture;
            try
            {
                switch (p.propertyType)
                {
                    case SerializedPropertyType.Integer: p.longValue = long.Parse(v, inv); return null;
                    case SerializedPropertyType.Float: p.doubleValue = double.Parse(v, NumberStyles.Float, inv); return null;
                    case SerializedPropertyType.Boolean: p.boolValue = v == "true" || v == "1"; return null;
                    case SerializedPropertyType.String: p.stringValue = v; return null;
                    case SerializedPropertyType.Enum:
                    {
                        int i = Array.IndexOf(p.enumNames, v);
                        if (i < 0) i = Array.IndexOf(p.enumDisplayNames, v);
                        if (i < 0 && !int.TryParse(v, out i)) return "not one of " + string.Join(", ", p.enumNames);
                        p.enumValueIndex = i; return null;
                    }
                    case SerializedPropertyType.Color:
                    {
                        Color c;
                        if (v.StartsWith("#") && ColorUtility.TryParseHtmlString(v, out c)) { p.colorValue = c; return null; }
                        var f = Floats(v);
                        p.colorValue = new Color(f[0], f[1], f[2], f.Length > 3 ? f[3] : 1f); return null;
                    }
                    case SerializedPropertyType.Vector2: { var f = Floats(v); p.vector2Value = new Vector2(f[0], f[1]); return null; }
                    case SerializedPropertyType.Vector3: { var f = Floats(v); p.vector3Value = new Vector3(f[0], f[1], f[2]); return null; }
                    case SerializedPropertyType.Vector4: { var f = Floats(v); p.vector4Value = new Vector4(f[0], f[1], f[2], f[3]); return null; }
                    case SerializedPropertyType.ObjectReference:
                    {
                        if (v == "none" || v == "null" || v == "") { p.objectReferenceValue = null; return null; }
                        var want = RefType(p);
                        Object o = null;
                        if (v.StartsWith("scene:"))
                        {
                            var rest = v.Substring(6);
                            string comp = null;
                            int c = rest.LastIndexOf(':');
                            if (c > 0) { comp = rest.Substring(c + 1); rest = rest.Substring(0, c); }
                            var g = find(rest);
                            if (g == null) return "no GameObject `" + rest + "`";
                            if (comp != null) o = FindComponent(g, comp);
                            else if (want == null || want == typeof(GameObject) || want == typeof(Object)) o = g;
                            else o = g.GetComponent(want);
                            if (o == null) return "`" + rest + "` has no " + (comp ?? (want != null ? want.Name : "matching component"));
                        }
                        else
                        {
                            var assets = AssetDatabase.LoadAllAssetsAtPath(v);
                            if (assets == null || assets.Length == 0) return "no asset at `" + v + "`";
                            o = assets.FirstOrDefault(x => x != null && want != null && want.IsInstanceOfType(x)) ?? AssetDatabase.LoadMainAssetAtPath(v);
                        }
                        p.objectReferenceValue = o;
                        if (p.objectReferenceValue != o) return "`" + v + "` isn't a " + (want != null ? want.Name : "valid value") + " for this field";
                        return null;
                    }
                }
            }
            catch (Exception e) { return "can't read `" + v + "` (" + e.Message + ")"; }
            return "fields of type " + p.propertyType + " can't be set this way yet";
        }

        static Type RefType(SerializedProperty p)   // "PPtr<$Sprite>" -> Sprite
        {
            var t = p.type;
            int i = t.IndexOf('<'), j = t.LastIndexOf('>');
            if (i < 0 || j < i) return null;
            var name = t.Substring(i + 1, j - i - 1).TrimStart('$');
            return TypeCache.GetTypesDerivedFrom<Object>().FirstOrDefault(x => x.Name == name) ?? (name == "Object" ? typeof(Object) : null);
        }

        // ---------------------------------------------------------------- button calls (UnityEvents)

        static UnityEventBase EventOf(Component c, string name)
        {
            foreach (var n in new[] { name, "m_" + char.ToUpperInvariant(name[0]) + name.Substring(1) })
                for (var t = c.GetType(); t != null; t = t.BaseType)
                {
                    var f = t.GetField(n, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                    if (f != null && typeof(UnityEventBase).IsAssignableFrom(f.FieldType))
                    {
                        var v = f.GetValue(c) as UnityEventBase;
                        if (v == null && !f.FieldType.IsAbstract)   // a component added in this session isn't serialized yet
                        { v = (UnityEventBase)Activator.CreateInstance(f.FieldType); f.SetValue(c, v); }
                        return v;
                    }
                    var pr = t.GetProperty(n, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                    if (pr != null && typeof(UnityEventBase).IsAssignableFrom(pr.PropertyType)) return pr.GetValue(c, null) as UnityEventBase;
                }
            return null;
        }

        static string Wire(GameObject go, string compEvent, string targetPath, string compMethod, string arg, Func<string, GameObject> find)
        {
            int d1 = compEvent.IndexOf('.'), d2 = compMethod.LastIndexOf('.');
            if (d1 < 0 || d2 < 0) return "say <Component>.<event> and <Component>.<Method>";
            var comp = FindComponent(go, compEvent.Substring(0, d1));
            if (comp == null) return "no `" + compEvent.Substring(0, d1) + "` on `" + go.name + "`";
            var evt = EventOf(comp, compEvent.Substring(d1 + 1));
            if (evt == null) return "`" + compEvent + "` isn't an event (UnityEvent) field";
            var tgo = find(targetPath);
            if (tgo == null) return "no GameObject `" + targetPath + "`";
            string tn = compMethod.Substring(0, d2), mn = compMethod.Substring(d2 + 1);
            Object target = tn == "GameObject" ? (Object)tgo : FindComponent(tgo, tn);
            if (target == null) return "no `" + tn + "` on `" + targetPath + "`";
            var methods = target.GetType().GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)
                .Where(m => m.Name == mn && m.ReturnType == typeof(void) && m.GetParameters().Length <= 1).ToList();
            if (methods.Count == 0)
            {
                var callable = target.GetType().GetMethods(BindingFlags.Instance | BindingFlags.Public)
                    .Where(m => m.ReturnType == typeof(void) && m.GetParameters().Length <= 1 && !m.IsSpecialName && m.DeclaringType != typeof(Object) && m.DeclaringType != typeof(Component) && m.DeclaringType != typeof(Behaviour) && m.DeclaringType != typeof(MonoBehaviour))
                    .Select(m => m.Name).Distinct().OrderBy(n => n).Take(25).ToArray();
                return "`" + tn + "` has no public void method `" + mn + "` with at most one parameter" +
                       (callable.Length > 0 ? ". It has: " + string.Join(", ", callable) : "");
            }
            Undo.RecordObject(comp, "AI Docs wire");
            var flags = BindingFlags.Static | BindingFlags.Public;
            MethodInfo mi;
            if (arg == null)
            {
                mi = methods.FirstOrDefault(m => m.GetParameters().Length == 0);
                if (mi != null)
                {
                    UnityEventTools.AddVoidPersistentListener(evt, (UnityAction)Delegate.CreateDelegate(typeof(UnityAction), target, mi));
                }
                else
                {   // a dynamic call: the event passes its own value (e.g. a Slider's float)
                    var et = evt.GetType();
                    while (et != null && !(et.IsGenericType && et.GetGenericTypeDefinition() == typeof(UnityEvent<>))) et = et.BaseType;
                    if (et == null) return "`" + mn + "` takes a parameter: give an argument";
                    var argT = et.GetGenericArguments()[0];
                    mi = methods.FirstOrDefault(m => m.GetParameters()[0].ParameterType == argT);
                    if (mi == null) return "`" + mn + "` doesn't take the event's " + argT.Name + "; give an argument";
                    var del = Delegate.CreateDelegate(typeof(UnityAction<>).MakeGenericType(argT), target, mi);
                    typeof(UnityEventTools).GetMethods(flags).First(m => m.Name == "AddPersistentListener" && m.IsGenericMethod && m.GetGenericArguments().Length == 1)
                        .MakeGenericMethod(argT).Invoke(null, new object[] { evt, del });
                }
            }
            else
            {
                mi = methods.FirstOrDefault(m => m.GetParameters().Length == 1);
                if (mi == null) return "`" + mn + "` takes no parameter: leave the argument out";
                var pt = mi.GetParameters()[0].ParameterType;
                var inv = CultureInfo.InvariantCulture;
                if (pt == typeof(string)) UnityEventTools.AddStringPersistentListener(evt, (UnityAction<string>)Delegate.CreateDelegate(typeof(UnityAction<string>), target, mi), arg);
                else if (pt == typeof(int)) UnityEventTools.AddIntPersistentListener(evt, (UnityAction<int>)Delegate.CreateDelegate(typeof(UnityAction<int>), target, mi), int.Parse(arg, inv));
                else if (pt == typeof(float)) UnityEventTools.AddFloatPersistentListener(evt, (UnityAction<float>)Delegate.CreateDelegate(typeof(UnityAction<float>), target, mi), float.Parse(arg, NumberStyles.Float, inv));
                else if (pt == typeof(bool)) UnityEventTools.AddBoolPersistentListener(evt, (UnityAction<bool>)Delegate.CreateDelegate(typeof(UnityAction<bool>), target, mi), arg == "true" || arg == "1");
                else if (typeof(Object).IsAssignableFrom(pt))
                {
                    Object o = null;
                    if (arg.StartsWith("scene:")) { var g = find(arg.Substring(6)); o = g == null ? null : (pt == typeof(GameObject) ? (Object)g : g.GetComponent(pt)); }
                    else if (arg != "none") o = AssetDatabase.LoadAllAssetsAtPath(arg).FirstOrDefault(x => x != null && pt.IsInstanceOfType(x));
                    if (o == null && arg != "none") return "argument `" + arg + "` isn't a " + pt.Name;
                    var del = Delegate.CreateDelegate(typeof(UnityAction<>).MakeGenericType(pt), target, mi);
                    typeof(UnityEventTools).GetMethods(flags).First(m => m.Name == "AddObjectPersistentListener")
                        .MakeGenericMethod(pt).Invoke(null, new object[] { evt, del, o });
                }
                else return "arguments of type " + pt.Name + " can't be set in the Inspector";
            }
            EditorUtility.SetDirty(comp);
            return null;
        }

        static string Unwire(GameObject go, string compEvent, string which)
        {
            int d1 = compEvent.IndexOf('.');
            if (d1 < 0) return "say <Component>.<event>";
            var comp = FindComponent(go, compEvent.Substring(0, d1));
            if (comp == null) return "no `" + compEvent.Substring(0, d1) + "` on `" + go.name + "`";
            var evt = EventOf(comp, compEvent.Substring(d1 + 1));
            if (evt == null) return "`" + compEvent + "` isn't an event (UnityEvent) field";
            int n = evt.GetPersistentEventCount(), idx;
            var hits = new List<int>();
            if (int.TryParse(which, out idx)) { if (idx >= 0 && idx < n) hits.Add(idx); }
            else for (int i = 0; i < n; i++) if (evt.GetPersistentMethodName(i) == which) hits.Add(i);
            if (hits.Count == 0) return "`" + compEvent + "` has no call `" + which + "`";
            Undo.RecordObject(comp, "AI Docs unwire");
            foreach (var i in hits.OrderByDescending(x => x)) UnityEventTools.RemovePersistentListener(evt, i);
            EditorUtility.SetDirty(comp);
            return null;
        }
    }
}
