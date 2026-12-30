// Applies the serialized-field migrations that `bash .ai/bin/ai-log.sh fields apply` queues in .ai/.state/migrations/.
// When a field is renamed, the values saved under the old name in binary scenes, prefabs and assets are copied
// here, once the code with the new name has compiled. This replaces [FormerlySerializedAs]: no attribute is added
// to the code. Values equal to the old default were left out on purpose, so they take the new default; those files
// are re-saved so the new value is written into them too.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;
using Object = UnityEngine.Object;

namespace AiDocs.Bridge
{
    static class Migrations
    {
        static string Dir { get { return Bridge.AiPath(Path.Combine(".state", "migrations")); } }
        static readonly HashSet<string> warned = new HashSet<string>();
        static readonly List<string> created = new List<string>();   // files Unity made while the bridge saved a scene

        internal static int PendingCount()
        {
            try { return Directory.Exists(Dir) ? Directory.GetFiles(Dir, "*.json").Length : 0; }
            catch (Exception) { return 0; }
        }

        internal static void ApplyAll(bool verbose = false)
        {
            if (!Bridge.Enabled || !Directory.Exists(Dir)) return;
            var files = Directory.GetFiles(Dir, "*.json").OrderBy(f => f).ToArray();
            if (files.Length == 0) return;
            if (Bridge.Busy || EditorUtility.scriptCompilationFailed)
            {
                if (verbose) Debug.LogWarning("[AI Docs] Field migrations wait until scripts compile without errors and play mode is off.");
                return;
            }
            foreach (var file in files)
            {
                Dictionary<string, object> m = null;
                try
                {
                    m = (Dictionary<string, object>)Json.Parse(File.ReadAllText(file));
                    var why = Jobs.Blocked(m, file);
                    if (why != null) { Jobs.WarnOnce(file, "Queued change " + Str(m, "summary") + " (" + Path.GetFileName(file) + ")", why); continue; }
                    // renaming calls and moving values are safe to repeat, so an interrupted attempt that changed no file yet runs
                    // again here; one that did waits above (its files changed), until `jobs retry` queues it for them as they are
                    if (Jobs.WasInterrupted(file)) Jobs.Log(file, "running again after an interrupted attempt");
                    var before = Jobs.Take(Jobs.Files(m));
                    List<string> changed, notes;
                    string wait;
                    string kind = Str(m, "kind");
                    bool calls = kind == "calls", anims = kind == "anims", convert = kind == "convert";
                    Jobs.Begin(file);
                    bool ok;
                    try
                    {
                        ok = calls ? ApplyCalls(m, out changed, out notes, out wait)
                           : anims ? ApplyAnims(m, out changed, out notes, out wait)
                           : Apply(m, out changed, out notes, out wait);
                    }
                    finally { Jobs.End(file); }
                    if (ok)
                    {
                        notes.AddRange(Jobs.RewriteNotes(before));
                        Jobs.Rechain(before, file);
                        File.Delete(file);
                        Jobs.Done(file);
                        Jobs.Log(file, "applied to " + changed.Count + " file(s)" + (notes.Count > 0 ? "; " + string.Join("; ", notes.ToArray()) : ""));
                        warned.Remove(file);
                        if (calls) LogEntry("Renamed the saved calls " + Str(m, "summary"), changed, notes,
                                            "saved button / animation-event calls renamed to the new method name by the AI Docs Bridge", created);
                        else if (anims) LogEntry("Updated animation clips " + Str(m, "summary"), changed, notes,
                                                 "the clips animate the renamed object or field again (curves re-bound by the AI Docs Bridge)", created);
                        else if (convert) LogEntry("Converted saved values to a new field type: " + Str(m, "summary"), changed, notes,
                                                   "saved values converted to the field's new type by the AI Docs Bridge, so they aren't lost", created);
                        else LogEntry("Moved saved values of renamed field " + Str(m, "summary"), changed, notes,
                                      "saved values moved to the renamed field by the AI Docs Bridge, so they aren't lost", created);
                        created.Clear();
                        Debug.Log("[AI Docs] " + (calls ? "Renamed saved calls " : anims ? "Updated animation clips " : "Applied field migration ") + Str(m, "summary") + " to " + changed.Count + " file(s)." +
                                  (notes.Count > 0 ? " Notes: " + string.Join("; ", notes.ToArray()) : ""));
                    }
                    else Warn(file, wait, verbose);
                }
                catch (Exception e) { Warn(file, e.GetType().Name + ": " + e.Message, true); Jobs.Failed(file, e.GetType().Name + ": " + e.Message); }
            }
        }

        static void Warn(string file, string why, bool always)
        {
            if (!always && !warned.Add(file)) return;
            Debug.LogWarning("[AI Docs] Field migration " + Path.GetFileName(file) + " is waiting: " + why);
        }

        static string Str(Dictionary<string, object> d, string k)
        {
            object v;
            return d != null && d.TryGetValue(k, out v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : "";
        }

        static List<Dictionary<string, object>> List(Dictionary<string, object> d, string k)
        {
            object v;
            if (!d.TryGetValue(k, out v) || !(v is List<object>)) return new List<Dictionary<string, object>>();
            return ((List<object>)v).OfType<Dictionary<string, object>>().ToList();
        }

        static bool Apply(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); wait = null;
            // the code must have the new field before values can be put into it
            foreach (var f in List(m, "fields"))
            {
                var type = FindType(Str(f, "class"));
                if (type == null) { wait = "class " + Str(f, "class") + " is not compiled (yet)"; return false; }
                if (FindField(type, Str(f, "to")) == null) { wait = "field " + Str(f, "class") + "." + Str(f, "to") + " is not compiled (yet)"; return false; }
            }
            foreach (var f in List(m, "types"))   // converted values: the field must have its new type first
            {
                var is_ = FieldTypes(Str(f, "class"), Str(f, "field"));
                if (!is_.Contains(Str(f, "type"))) { wait = Str(f, "class") + "." + Str(f, "field") + " doesn't have the type " + Str(f, "type") + " (yet)"; return false; }
            }
            var values = List(m, "values");
            var overrides = List(m, "overrides");
            object rs;
            var reserialize = m.TryGetValue("reserialize", out rs) && rs is List<object>
                ? ((List<object>)rs).Select(x => Convert.ToString(x)).ToList() : new List<string>();
            var paths = values.Select(v => Str(v, "file")).Concat(overrides.Select(o => Str(o, "file"))).Distinct().OrderBy(p => p).ToList();
            foreach (var path in paths.Concat(reserialize))
            {
                var scene = SceneManager.GetSceneByPath(path);
                if (path.EndsWith(".unity") && scene.isLoaded && scene.isDirty)
                { wait = "save or close the open scene " + path; return false; }
            }
            foreach (var path in paths)
            {
                var vs = values.Where(v => Str(v, "file") == path).ToList();
                var os = overrides.Where(o => Str(o, "file") == path).ToList();
                var before = path.EndsWith(".unity") ? Bridge.FilesNear(path) : null;
                if (path.EndsWith(".unity")) ApplyScene(path, vs, os, notes);
                else ApplyAsset(path, vs, os, notes);
                changed.Add(path);
                created.AddRange(Bridge.Created(before, path));
            }
            var rest = reserialize.Where(p => File.Exists(Path.Combine(Bridge.Root, p))).ToList();
            if (rest.Count > 0)
            {
                AssetDatabase.ForceReserializeAssets(rest);
                foreach (var p in rest) if (!changed.Contains(p)) changed.Add(p);
            }
            foreach (var p in changed) SaveFile(p);
            return true;
        }

        // Save one file, not every unsaved asset in the Editor: AssetDatabase.SaveAssets() would also write assets the
        // developer changed in the Inspector and hasn't saved (they'd show up as changes nobody made on purpose).
        internal static void SaveFile(string path)
        {
#if UNITY_2021_2_OR_NEWER   // SaveAssetIfDirty arrived during 2021.1
            var g = AssetDatabase.AssetPathToGUID(path);
            if (!string.IsNullOrEmpty(g)) AssetDatabase.SaveAssetIfDirty(new GUID(g));
#else
            AssetDatabase.SaveAssets();   // no way to save one asset before Unity 2021.2
#endif
        }

        static Type FindType(string name)
        {
            foreach (var t in TypeCache.GetTypesDerivedFrom<Object>())
                if (t.Name == name && !t.IsAbstract) return t;
            foreach (var t in TypeCache.GetTypesDerivedFrom<Object>())
                if (t.Name == name) return t;
            return null;
        }

        // The type of a field in every class of that name, written as ai_review.py's canon() writes it (int, string, Foo, Foo[])
        static HashSet<string> FieldTypes(string cls, string field)
        {
            var found = new HashSet<string>();
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (a.IsDynamic) continue;
                Type[] types;
                try { types = a.GetTypes(); }
                catch (ReflectionTypeLoadException e) { types = e.Types.Where(t => t != null).ToArray(); }
                foreach (var t in types)
                {
                    if (t.Name != cls && !t.Name.StartsWith(cls + "`")) continue;
                    var f = FindField(t, field);
                    if (f != null) found.Add(Canon(f.FieldType));
                }
            }
            return found;
        }

        static string Canon(Type t)
        {
            if (t.IsArray) return Canon(t.GetElementType()) + "[]";
            if (t.IsGenericType && t.GetGenericTypeDefinition() == typeof(List<>)) return Canon(t.GetGenericArguments()[0]) + "[]";
            if (t.IsEnum) return t.Name;
            switch (Type.GetTypeCode(t))
            {
                case TypeCode.Int32: return "int"; case TypeCode.UInt32: return "uint"; case TypeCode.Int64: return "long"; case TypeCode.UInt64: return "ulong";
                case TypeCode.Int16: return "short"; case TypeCode.UInt16: return "ushort"; case TypeCode.Byte: return "byte"; case TypeCode.SByte: return "sbyte";
                case TypeCode.Single: return "float"; case TypeCode.Double: return "double"; case TypeCode.Boolean: return "bool";
                case TypeCode.String: return "string"; case TypeCode.Char: return "char";
                default: return t.Name;
            }
        }

        static FieldInfo FindField(Type t, string name)
        {
            for (; t != null; t = t.BaseType)
            {
                var f = t.GetField(name, BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                if (f != null) return f;
            }
            return null;
        }

        // ---------------------------------------------------------------- scenes, prefabs, assets

        static void ApplyScene(string path, List<Dictionary<string, object>> values, List<Dictionary<string, object>> overrides, List<string> notes)
        {
            var scene = SceneManager.GetSceneByPath(path);
            bool wasLoaded = scene.isLoaded;
            if (!wasLoaded) { Bridge.WatchOpenScenes(); scene = EditorSceneManager.OpenScene(path, OpenSceneMode.Additive); }
            try
            {
                var local = new Dictionary<long, Object>();
                var all = new List<GameObject>();
                foreach (var root in scene.GetRootGameObjects())
                    foreach (var t in root.GetComponentsInChildren<Transform>(true)) all.Add(t.gameObject);
                foreach (var go in all)
                {
                    AddLocal(local, go);
                    foreach (var c in go.GetComponents<Component>()) if (c != null) AddLocal(local, c);
                }
                SetValues(path, values, local, notes);
                foreach (var go in all.Where(PrefabUtility.IsOutermostPrefabInstanceRoot))
                    RenameOverrides(go, overrides);
                EditorSceneManager.MarkSceneDirty(scene);
                EditorSceneManager.SaveScene(scene);
            }
            finally
            {
                if (!wasLoaded) EditorSceneManager.CloseScene(scene, true);
            }
        }

        static void AddLocal(Dictionary<long, Object> local, Object o)
        {
            var id = GlobalObjectId.GetGlobalObjectIdSlow(o);
            if (id.targetPrefabId == 0) local[unchecked((long)id.targetObjectId)] = o;
        }

        static void ApplyAsset(string path, List<Dictionary<string, object>> values, List<Dictionary<string, object>> overrides, List<string> notes)
        {
            if (values.Count > 0)
            {
                var local = new Dictionary<long, Object>();
                foreach (var o in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    string g; long lid;
                    if (o != null && AssetDatabase.TryGetGUIDAndLocalFileIdentifier(o, out g, out lid)) local[lid] = o;
                }
                SetValues(path, values, local, notes);
                SaveFile(path);
            }
            if (overrides.Count > 0 && path.EndsWith(".prefab"))
            {
                var contents = PrefabUtility.LoadPrefabContents(path);
                try
                {
                    foreach (var t in contents.GetComponentsInChildren<Transform>(true))
                        if (t.gameObject != contents && PrefabUtility.IsOutermostPrefabInstanceRoot(t.gameObject))
                            RenameOverrides(t.gameObject, overrides);
                    PrefabUtility.SaveAsPrefabAsset(contents, path);
                }
                finally { PrefabUtility.UnloadPrefabContents(contents); }
            }
        }

        static void SetValues(string path, List<Dictionary<string, object>> values, Dictionary<long, Object> local, List<string> notes)
        {
            foreach (var v in values)
            {
                long id;
                Object target;
                if (!long.TryParse(Str(v, "id"), out id) || !local.TryGetValue(id, out target))
                { notes.Add(path + ": object " + Str(v, "id") + " not found"); continue; }
                var so = new SerializedObject(target);
                var prop = so.FindProperty(Str(v, "path"));
                if (prop == null) { notes.Add(path + ": " + target.name + " has no field " + Str(v, "path")); continue; }
                object value; v.TryGetValue("value", out value);
                if (!Set(prop, value, local)) notes.Add(path + ": " + target.name + "." + Str(v, "path") + " could not be set (unsupported value)");
                so.ApplyModifiedPropertiesWithoutUndo();
                EditorUtility.SetDirty(target);
            }
        }

        static void RenameOverrides(GameObject instanceRoot, List<Dictionary<string, object>> overrides)
        {
            if (overrides.Count == 0) return;
            var mods = PrefabUtility.GetPropertyModifications(instanceRoot);
            if (mods == null) return;
            bool changed = false;
            foreach (var mod in mods)
            {
                if (mod.target == null) continue;
                string g; long lid;
                if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(mod.target, out g, out lid)) continue;
                foreach (var o in overrides)
                    if (Str(o, "prefab") == g && Str(o, "target") == lid.ToString(CultureInfo.InvariantCulture) && mod.propertyPath == Str(o, "from"))
                    {
                        mod.propertyPath = Str(o, "to"); changed = true;
                        if (o.ContainsKey("set")) { mod.value = Str(o, "set"); mod.objectReference = null; }   // converted to the field's new type
                    }
            }
            if (changed) PrefabUtility.SetPropertyModifications(instanceRoot, mods);
        }

        // ---------------------------------------------------------------- values

        static double Num(object v)
        {
            if (v is bool) return (bool)v ? 1 : 0;
            if (v is string)
            {
                double d;
                return double.TryParse((string)v, NumberStyles.Float, CultureInfo.InvariantCulture, out d) ? d : 0;
            }
            return v == null ? 0 : Convert.ToDouble(v, CultureInfo.InvariantCulture);
        }

        static float F(Dictionary<string, object> d, string k)
        {
            object v;
            return d != null && d.TryGetValue(k, out v) ? (float)Num(v) : 0f;
        }

        static bool Set(SerializedProperty p, object v, Dictionary<long, Object> local)
        {
            var d = v as Dictionary<string, object>;
            switch (p.propertyType)
            {
                case SerializedPropertyType.Integer:
                case SerializedPropertyType.Character:
                    p.longValue = (long)Num(v); return true;
                case SerializedPropertyType.Enum:
                    p.intValue = (int)Num(v); return true;
                case SerializedPropertyType.LayerMask:
                    p.intValue = d != null ? (int)F(d, "m_Bits") : (int)Num(v); return true;
                case SerializedPropertyType.Boolean:
                    p.boolValue = Num(v) != 0; return true;
                case SerializedPropertyType.Float:
                    p.doubleValue = Num(v); return true;
                case SerializedPropertyType.String:
                    p.stringValue = v as string ?? ""; return true;
                case SerializedPropertyType.Color:
                    if (d == null) return false;
                    p.colorValue = new Color(F(d, "r"), F(d, "g"), F(d, "b"), F(d, "a")); return true;
                case SerializedPropertyType.Vector2:
                    if (d == null) return false;
                    p.vector2Value = new Vector2(F(d, "x"), F(d, "y")); return true;
                case SerializedPropertyType.Vector3:
                    if (d == null) return false;
                    p.vector3Value = new Vector3(F(d, "x"), F(d, "y"), F(d, "z")); return true;
                case SerializedPropertyType.Vector4:
                    if (d == null) return false;
                    p.vector4Value = new Vector4(F(d, "x"), F(d, "y"), F(d, "z"), F(d, "w")); return true;
                case SerializedPropertyType.Vector2Int:
                    if (d == null) return false;
                    p.vector2IntValue = new Vector2Int((int)F(d, "x"), (int)F(d, "y")); return true;
                case SerializedPropertyType.Vector3Int:
                    if (d == null) return false;
                    p.vector3IntValue = new Vector3Int((int)F(d, "x"), (int)F(d, "y"), (int)F(d, "z")); return true;
                case SerializedPropertyType.Quaternion:
                    if (d == null) return false;
                    p.quaternionValue = new Quaternion(F(d, "x"), F(d, "y"), F(d, "z"), F(d, "w")); return true;
                case SerializedPropertyType.Rect:
                    if (d == null) return false;
                    p.rectValue = new Rect(F(d, "x"), F(d, "y"), F(d, "width"), F(d, "height")); return true;
                case SerializedPropertyType.ObjectReference:
                case SerializedPropertyType.ExposedReference:
                {
                    object r = null;
                    if (d != null) d.TryGetValue("$ref", out r);
                    if (r == null) { p.objectReferenceValue = null; return true; }
                    var o = Resolve(r as Dictionary<string, object>, local);
                    if (o == null) return false;
                    p.objectReferenceValue = o; return true;
                }
                case SerializedPropertyType.Generic:
                    if (p.isArray)
                    {
                        var l = v as List<object>;
                        if (l == null) return false;
                        p.arraySize = l.Count;
                        bool ok = true;
                        for (int i = 0; i < l.Count; i++) ok &= Set(p.GetArrayElementAtIndex(i), l[i], local);
                        return ok;
                    }
                    if (d == null) return false;
                    bool all = true;
                    foreach (var kv in d)
                    {
                        var c = p.FindPropertyRelative(kv.Key);
                        if (c != null) all &= Set(c, kv.Value, local);
                    }
                    return all;
                default:
                    return false;   // AnimationCurve, Gradient, managed references: not carried over
            }
        }

        static Object Resolve(Dictionary<string, object> r, Dictionary<long, Object> local)
        {
            if (r == null) return null;
            long id;
            if (!long.TryParse(Str(r, "id"), out id)) return null;
            var guid = Str(r, "guid");
            if (guid == "") { Object o; return local.TryGetValue(id, out o) ? o : null; }
            var path = AssetDatabase.GUIDToAssetPath(guid);
            if (string.IsNullOrEmpty(path))
            {
                if (guid == "0000000000000000e000000000000000") path = "Resources/unity_builtin_extra";
                else if (guid == "0000000000000000f000000000000000") path = "Library/unity default resources";
            }
            if (!string.IsNullOrEmpty(path))
                foreach (var o in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    string g; long lid;
                    if (o != null && AssetDatabase.TryGetGUIDAndLocalFileIdentifier(o, out g, out lid) && lid == id) return o;
                }
            foreach (var kind in new[] { 1, 2 })
            {
                GlobalObjectId gid;
                if (GlobalObjectId.TryParse("GlobalObjectId_V1-" + kind + "-" + guid + "-" + unchecked((ulong)id) + "-0", out gid))
                {
                    var o = GlobalObjectId.GlobalObjectIdentifierToObjectSlow(gid);
                    if (o != null) return o;
                }
            }
            return null;
        }

        // ---------------------------------------------------------------- renamed methods: saved calls

        // A method that buttons (UnityEvents) or animation events call was renamed: their saved method name is updated
        // in binary scenes, prefabs, assets and animation clips, once the method with the new name has compiled.
        static bool ApplyCalls(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); wait = null;
            string cls = Str(m, "class"), from = Str(m, "from"), to = Str(m, "to");
            var type = FindType(cls);
            if (type == null) { wait = "class " + cls + " is not compiled (yet)"; return false; }
            bool has = false;
            for (var t = type; t != null && !has; t = t.BaseType)
                has = t.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly).Any(x => x.Name == to);
            if (!has) { wait = "method " + cls + "." + to + " is not compiled (yet)"; return false; }
            object fs; m.TryGetValue("files", out fs);
            var files = ((fs as List<object>) ?? new List<object>()).Select(x => Convert.ToString(x)).ToList();
            bool anim = Str(m, "anim") == "True" || Str(m, "anim") == "true";
            foreach (var path in files)
            {
                var scene = SceneManager.GetSceneByPath(path);
                if (path.EndsWith(".unity") && scene.isLoaded && scene.isDirty) { wait = "save or close the open scene " + path; return false; }
            }
            Func<Object, bool> isTarget = o => o != null && (o.GetType() == type || o.GetType().IsSubclassOf(type));
            foreach (var path in files)
            {
                int n = 0;
                var before = path.EndsWith(".unity") ? Bridge.FilesNear(path) : null;
                if (path.EndsWith(".unity"))
                {
                    var scene = SceneManager.GetSceneByPath(path);
                    bool wasLoaded = scene.isLoaded;
                    if (!wasLoaded) { Bridge.WatchOpenScenes(); scene = EditorSceneManager.OpenScene(path, OpenSceneMode.Additive); }
                    try
                    {
                        foreach (var root in scene.GetRootGameObjects())
                            foreach (var c in root.GetComponentsInChildren<Component>(true)) n += RenameCalls(c, from, to, isTarget);
                        if (n > 0) { EditorSceneManager.MarkSceneDirty(scene); EditorSceneManager.SaveScene(scene); }
                    }
                    finally { if (!wasLoaded) EditorSceneManager.CloseScene(scene, true); }
                }
                else if (path.EndsWith(".prefab"))
                {
                    var root = PrefabUtility.LoadPrefabContents(path);
                    try
                    {
                        foreach (var c in root.GetComponentsInChildren<Component>(true)) n += RenameCalls(c, from, to, isTarget);
                        if (n > 0) PrefabUtility.SaveAsPrefabAsset(root, path);
                    }
                    finally { PrefabUtility.UnloadPrefabContents(root); }
                }
                else
                {
                    foreach (var o in AssetDatabase.LoadAllAssetsAtPath(path))
                    {
                        var clip = o as AnimationClip;
                        if (clip != null)
                        {
                            if (!anim) continue;
                            var evs = AnimationUtility.GetAnimationEvents(clip);
                            int k = 0;
                            foreach (var ev in evs) if (ev.functionName == from) { ev.functionName = to; k++; }
                            if (k > 0) { AnimationUtility.SetAnimationEvents(clip, evs); EditorUtility.SetDirty(clip); n += k; }
                        }
                        else if (o != null) n += RenameCalls(o, from, to, isTarget);
                    }
                    if (n > 0) SaveFile(path);
                }
                if (n > 0) changed.Add(path);
                created.AddRange(Bridge.Created(before, path));
            }
            return true;
        }

        // Animation clips name what they animate by path and property: a renamed or moved GameObject, or a renamed script
        // field, leaves their curves bound to nothing. This re-binds them (binary clips; text clips are rewritten by the kit).
        static bool ApplyAnims(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); wait = null;
            var paths = List(m, "paths");
            var fields = new List<KeyValuePair<Type, Dictionary<string, object>>>();
            foreach (var f in List(m, "fields"))
            {
                var t = FindType(Str(f, "class"));
                if (t == null) { wait = "class " + Str(f, "class") + " is not compiled (yet)"; return false; }
                if (FindField(t, Str(f, "to")) == null) { wait = "field " + Str(f, "class") + "." + Str(f, "to") + " is not compiled (yet)"; return false; }
                fields.Add(new KeyValuePair<Type, Dictionary<string, object>>(t, f));
            }
            object fs; m.TryGetValue("files", out fs);
            foreach (var path in ((fs as List<object>) ?? new List<object>()).Select(x => Convert.ToString(x)))
            {
                int n = 0;
                foreach (var o in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    var clip = o as AnimationClip;
                    if (clip == null) continue;
                    int k = 0;
                    foreach (var b in AnimationUtility.GetCurveBindings(clip))
                    {
                        EditorCurveBinding nb;
                        if (!Rebind(b, paths, fields, out nb)) continue;
                        var curve = AnimationUtility.GetEditorCurve(clip, b);
                        AnimationUtility.SetEditorCurve(clip, b, null);
                        AnimationUtility.SetEditorCurve(clip, nb, curve);
                        k++;
                    }
                    foreach (var b in AnimationUtility.GetObjectReferenceCurveBindings(clip))
                    {
                        EditorCurveBinding nb;
                        if (!Rebind(b, paths, fields, out nb)) continue;
                        var keys = AnimationUtility.GetObjectReferenceCurve(clip, b);
                        AnimationUtility.SetObjectReferenceCurve(clip, b, null);
                        AnimationUtility.SetObjectReferenceCurve(clip, nb, keys);
                        k++;
                    }
                    if (k > 0) { EditorUtility.SetDirty(clip); n += k; }
                }
                if (n > 0) { SaveFile(path); changed.Add(path); }
                else notes.Add(path + ": no curve used the old name any more");
            }
            return true;
        }

        static bool Rebind(EditorCurveBinding b, List<Dictionary<string, object>> paths,
                           List<KeyValuePair<Type, Dictionary<string, object>>> fields, out EditorCurveBinding nb)
        {
            nb = b;
            bool changedOne = false;
            foreach (var p in paths)
            {
                string from = Str(p, "from"), to = Str(p, "to");
                if (string.IsNullOrEmpty(from) || to == null) continue;
                if (b.path == from || b.path.StartsWith(from + "/")) { nb.path = to + b.path.Substring(from.Length); changedOne = true; break; }
            }
            foreach (var f in fields)
            {
                if (b.type == null || !(b.type == f.Key || b.type.IsSubclassOf(f.Key))) continue;
                string from = Str(f.Value, "from"), to = Str(f.Value, "to");
                if (b.propertyName == from || b.propertyName.StartsWith(from + "."))
                {
                    nb.propertyName = to + b.propertyName.Substring(from.Length); changedOne = true;
                }
            }
            return changedOne;
        }

        static int RenameCalls(Object o, string from, string to, Func<Object, bool> isTarget)
        {
            if (o == null) return 0;
            var so = new SerializedObject(o);
            var it = so.GetIterator();
            int n = 0;
            while (it.Next(true))
            {
                if (it.name != "m_MethodName" || it.propertyType != SerializedPropertyType.String || it.stringValue != from) continue;
                var tp = so.FindProperty(it.propertyPath.Substring(0, it.propertyPath.Length - "m_MethodName".Length) + "m_Target");
                if (tp == null || !isTarget(tp.objectReferenceValue)) continue;
                it.stringValue = to; n++;
            }
            if (n > 0) { so.ApplyModifiedPropertiesWithoutUndo(); EditorUtility.SetDirty(o); }
            return n;
        }

        // ---------------------------------------------------------------- changelog

        internal static void LateFiles(List<string> made)
        {
            LogEntry("Files Unity created after the AI Docs Bridge opened a scene", made, new List<string>(),
                     "created by Unity a few seconds after the bridge opened and closed a scene (e.g. lighting data of an open scene); keep them or delete them",
                     new List<string>());
        }

        static void LogEntry(string title, List<string> changed, List<string> notes, string why, List<string> made)
        {
            var path = Bridge.AiPath("AI_CHANGELOG.md");
            if (!File.Exists(path) || changed.Count == 0) return;
            var text = File.ReadAllText(path);
            const string marker = "<!-- NEW ENTRIES BELOW -->";
            int i = text.IndexOf(marker, StringComparison.Ordinal);
            if (i < 0) return;
            int eol = text.IndexOf('\n', i);
            if (eol < 0) { text += "\n"; eol = text.Length - 1; }
            var nl = text.Contains("\r\n") ? "\r\n" : "\n";
            var sb = new StringBuilder(nl);
            sb.Append("## ").Append(DateTime.Now.ToString("yyyy-MM-dd HH:mm")).Append(" - ").Append(title).Append(" (Unity Editor)").Append(nl);
            foreach (var f in changed)
                sb.Append("- `").Append(f).Append("` - ").Append(why).Append(nl);
            foreach (var f in made.Distinct())
                sb.Append("- `").Append(f).Append("` - created by Unity when it saved the scene (e.g. lighting settings moved into an asset)").Append(nl);
            foreach (var n in notes.Take(5)) sb.Append("- Note: ").Append(n).Append(nl);
            File.WriteAllText(path, text.Insert(eol + 1, sb.ToString()));
        }
    }
}
