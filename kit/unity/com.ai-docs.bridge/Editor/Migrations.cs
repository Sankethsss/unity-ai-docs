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
            Jobs.DropOldMarks(Dir);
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
                Jobs.Snapshot before = null;
                try
                {
                    m = (Dictionary<string, object>)Json.Parse(File.ReadAllText(file));
                    List<string> done; bool logged;
                    if (Jobs.WasApplied(file, m, out done, out logged))   // Unity stopped after the last save: only the bookkeeping is left
                    {
                        if (!logged) { LogJob(m, done, new List<string>()); Jobs.Logged(file); }
                        File.Delete(file);
                        Jobs.Done(file);
                        Jobs.Log(file, "had been applied to " + done.Count + " file(s) before Unity stopped; finished now");
                        continue;
                    }
                    var why = Jobs.Blocked(m, file);
                    if (why != null) { Jobs.WarnOnce(file, "Queued change " + Str(m, "summary") + " (" + Path.GetFileName(file) + ")", why); continue; }
                    // renaming calls and moving values are safe to repeat, so an interrupted attempt that changed no file yet runs
                    // again here; one that did waits above (its files changed), until `jobs retry` queues it for them as they are
                    if (Jobs.WasInterrupted(file)) Jobs.Log(file, "running again after an interrupted attempt");
                    before = Jobs.Take(Jobs.Files(m));
                    List<string> changed, notes;
                    Dictionary<string, List<string>> failed;   // file -> why nothing was written to it
                    string wait;
                    string kind = Str(m, "kind");
                    Jobs.Begin(file);
                    bool ok = kind == "calls" ? ApplyCalls(m, out changed, out notes, out failed, out wait)
                            : kind == "anims" ? ApplyAnims(m, out changed, out notes, out failed, out wait)
                            : Apply(m, out changed, out notes, out failed, out wait);
                    if (ok)
                    {
                        if (failed.Count == 0) Jobs.Applied(file, changed);
                        notes.AddRange(Jobs.RewriteNotes(before));
                        Jobs.Rechain(before, file);
                        LogJob(m, changed, notes);
                        created.Clear();
                        warned.Remove(file);
                        var noted = notes.Count > 0 ? "; " + string.Join("; ", notes.ToArray()) : "";
                        if (failed.Count > 0)
                        {
                            var problems = failed.SelectMany(kv => kv.Value).ToArray();
                            Jobs.SetAside(file, m, failed);
                            Jobs.Done(file);
                            Debug.LogError("[AI Docs] " + Str(m, "summary") + ": not finished. " + (changed.Count > 0 ? "Applied to " + changed.Count + " file(s), but n" : "N") +
                                           "othing was written to " + string.Join(", ", failed.Keys.Select(x => "`" + x + "`").ToArray()) + ": " + string.Join("; ", problems.Take(10).ToArray()) +
                                           ". The job is set aside with those files; `bash .ai/bin/ai-log.sh jobs` says what to do." + noted);
                            continue;
                        }
                        Jobs.Logged(file);
                        File.Delete(file);
                        Jobs.Done(file);   // the running mark goes last: until here a stop can be told from a finished job
                        Jobs.Log(file, "applied to " + changed.Count + " file(s)" + noted);
                        Debug.Log("[AI Docs] " + (kind == "calls" ? "Renamed saved calls " : kind == "anims" ? "Updated animation clips " : "Applied field migration ") + Str(m, "summary") + " to " + changed.Count + " file(s)." +
                                  (notes.Count > 0 ? " Notes: " + string.Join("; ", notes.ToArray()) : ""));
                    }
                    else { Jobs.End(file); Warn(file, wait, verbose); }   // it waits for the code: nothing was changed
                }
                catch (Exception e)
                {
                    if (!Jobs.Touched(before)) Jobs.End(file);   // (else it stopped half-way: the mark stays, and the job waits)
                    Warn(file, e.GetType().Name + ": " + e.Message, true); Jobs.Failed(file, e.GetType().Name + ": " + e.Message);
                }
            }
        }

        static void LogJob(Dictionary<string, object> m, List<string> changed, List<string> notes)
        {
            var kind = Str(m, "kind"); var what = Str(m, "summary");
            if (kind == "calls") LogEntry("Renamed the saved calls " + what, changed, notes,
                                          "saved button / animation-event calls renamed to the new method name by the AI Docs Bridge", created);
            else if (kind == "anims") LogEntry("Updated animation clips " + what, changed, notes,
                                               "the clips animate the renamed object or field again (curves re-bound by the AI Docs Bridge)", created);
            else if (kind == "convert") LogEntry("Converted saved values to a new field type: " + what, changed, notes,
                                                 "saved values converted to the field's new type by the AI Docs Bridge, so they aren't lost", created);
            else LogEntry("Moved saved values of renamed field " + what, changed, notes,
                          "saved values moved to the renamed field by the AI Docs Bridge, so they aren't lost", created);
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

        static void Problem(Dictionary<string, List<string>> failed, string path, string why)
        {
            List<string> l;
            if (!failed.TryGetValue(path, out l)) failed[path] = l = new List<string>();
            l.Add("`" + path + "`: " + why);
        }

        // Writes a job's values file by file. A file gets all of its values or none: when one can't be set, the file is left as it
        // is and named in `failed` (with "partial" in the job, the others are written and that one becomes a note).
        static bool Apply(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out Dictionary<string, List<string>> failed, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); failed = new Dictionary<string, List<string>>(); wait = null;
            bool partial = Str(m, "partial") == "True";
            // the code must have the new field before values can be put into it
            foreach (var f in List(m, "fields"))
            {
                var type = ClassOf(f, out wait);
                if (type == null) return false;
                if (FindField(type, Str(f, "to")) == null) { wait = "field " + Str(f, "class") + "." + Str(f, "to") + " is not compiled (yet)"; return false; }
            }
            foreach (var f in List(m, "types"))   // converted values: the field must have its new type first
            {
                var is_ = FieldTypes(Str(f, "class"), Str(f, "full"), Str(f, "field"));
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
                var problems = new List<string>();
                if (path.EndsWith(".unity")) ApplyScene(path, vs, os, problems, notes, partial);
                else ApplyAsset(path, vs, os, problems, notes, partial);
                foreach (var p in problems) Problem(failed, path, p);
                if (problems.Count == 0) changed.Add(path);
                created.AddRange(Bridge.Created(before, path));
            }
            var bad = failed;
            var rest = reserialize.Where(p => !bad.ContainsKey(p) && File.Exists(Path.Combine(Bridge.Root, p))).ToList();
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

        // The class a job means. Several classes can have one name in different namespaces, so a job names the script (its guid)
        // and the full name; a job queued by an older kit has only the name, which must then be the only one.
        static Type ClassOf(Dictionary<string, object> f, out string wait)
        {
            wait = null;
            string name = Str(f, "class"), full = Str(f, "full"), script = Str(f, "script");
            if (script != "")
            {
                var ms = AssetDatabase.LoadAssetAtPath<MonoScript>(AssetDatabase.GUIDToAssetPath(script));
                var c = ms == null ? null : ms.GetClass();
                if (c != null && c.Name == name) return c;
            }
            var all = TypeCache.GetTypesDerivedFrom<Object>().Where(t => t.Name == name).ToList();
            if (full != "")
            {
                var t = all.FirstOrDefault(x => x.FullName == full);
                if (t == null) wait = "class " + full + " is not compiled (yet)";
                return t;
            }
            if (all.Count == 1) return all[0];
            wait = all.Count == 0 ? "class " + name + " is not compiled (yet)"
                 : "several classes are named " + name + " (" + string.Join(", ", all.Select(t => t.FullName).ToArray()) + ") and the job doesn't say which; drop it (`bash .ai/bin/ai-log.sh jobs drop <id>`) and queue it again";
            return null;
        }

        // The type of a field in every class of that name, written as ai_review.py's canon() writes it (int, string, Foo, Foo[])
        // (full: the class's full name, when the job has it: then only that class counts)
        static HashSet<string> FieldTypes(string cls, string full, string field)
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
                    if (full != "" && t.FullName != full && !t.IsGenericType) continue;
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

        static void ApplyScene(string path, List<Dictionary<string, object>> values, List<Dictionary<string, object>> overrides, List<string> problems, List<string> notes, bool partial)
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
                var found = partial ? notes : problems;
                var ready = SetValues(values, local, found);   // nothing is changed in the scene until everything is known to fit
                var mods = RenameOverrides(all.Where(PrefabUtility.IsOutermostPrefabInstanceRoot), overrides, found, notes);
                if (problems.Count > 0) return;
                Commit(ready);
                foreach (var kv in mods) PrefabUtility.SetPropertyModifications(kv.Key, kv.Value);
                EditorSceneManager.MarkSceneDirty(scene);
                if (!EditorSceneManager.SaveScene(scene)) problems.Add("Unity couldn't save the scene");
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

        static void ApplyAsset(string path, List<Dictionary<string, object>> values, List<Dictionary<string, object>> overrides, List<string> problems, List<string> notes, bool partial)
        {
            var found = partial ? notes : problems;
            var ready = new List<SerializedObject>();
            if (values.Count > 0)
            {
                var local = new Dictionary<long, Object>();
                foreach (var o in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    string g; long lid;
                    if (o != null && AssetDatabase.TryGetGUIDAndLocalFileIdentifier(o, out g, out lid)) local[lid] = o;
                }
                ready = SetValues(values, local, found);
            }
            bool nested = overrides.Count > 0 && path.EndsWith(".prefab");
            if (nested) Overrides(path, overrides, found, notes, null);   // a look first: both kinds of values, or none
            if (problems.Count > 0) return;
            if (ready.Count > 0) { Commit(ready); SaveFile(path); }
            if (nested) Overrides(path, overrides, new List<string>(), new List<string>(), problems);
        }

        // the overrides of the prefab instances inside a prefab; saved: where to report a failed save (null: only look)
        static void Overrides(string path, List<Dictionary<string, object>> overrides, List<string> found, List<string> notes, List<string> saved)
        {
            var contents = PrefabUtility.LoadPrefabContents(path);
            try
            {
                var roots = contents.GetComponentsInChildren<Transform>(true).Select(t => t.gameObject)
                                    .Where(g => g != contents && PrefabUtility.IsOutermostPrefabInstanceRoot(g)).ToList();
                var mods = RenameOverrides(roots, overrides, found, notes);
                if (saved == null || mods.Count == 0) return;
                foreach (var kv in mods) PrefabUtility.SetPropertyModifications(kv.Key, kv.Value);
                bool ok; PrefabUtility.SaveAsPrefabAsset(contents, path, out ok);
                if (!ok) saved.Add("Unity couldn't save the prefab");
            }
            finally { PrefabUtility.UnloadPrefabContents(contents); }
        }

        // Puts the values into serialized copies of the objects, without changing the objects: Commit() does that, once all fit.
        static List<SerializedObject> SetValues(List<Dictionary<string, object>> values, Dictionary<long, Object> local, List<string> problems)
        {
            var ready = new Dictionary<long, SerializedObject>();
            foreach (var v in values)
            {
                long id;
                Object target;
                if (!long.TryParse(Str(v, "id"), out id) || !local.TryGetValue(id, out target))
                { problems.Add("the object with id " + Str(v, "id") + " wasn't found, so `" + Str(v, "path") + "` can't be set"); continue; }
                SerializedObject so;
                if (!ready.TryGetValue(id, out so)) ready[id] = so = new SerializedObject(target);
                var prop = so.FindProperty(Str(v, "path"));
                if (prop == null) { problems.Add("`" + target.name + "` has no field `" + Str(v, "path") + "`"); continue; }
                object value; v.TryGetValue("value", out value);
                bool fits;
                try { fits = Set(prop, value, local); }
                catch (Exception e) { if (!(e is InvalidCastException || e is FormatException || e is OverflowException)) throw; fits = false; }
                if (!fits) problems.Add("`" + target.name + "`." + Str(v, "path") + " can't take the value (a type the bridge can't set, or a missing object)");
            }
            return ready.Values.ToList();
        }

        static void Commit(List<SerializedObject> ready)
        {
            foreach (var so in ready) { so.ApplyModifiedPropertiesWithoutUndo(); EditorUtility.SetDirty(so.targetObject); }
        }

        // -> the changed modifications of each instance (not set yet)
        static Dictionary<GameObject, PropertyModification[]> RenameOverrides(IEnumerable<GameObject> roots, List<Dictionary<string, object>> overrides, List<string> problems, List<string> notes)
        {
            var out_ = new Dictionary<GameObject, PropertyModification[]>();
            if (overrides.Count == 0) return out_;
            var hit = new HashSet<Dictionary<string, object>>();
            var lost = new HashSet<string>();   // overrides of an object the prefab no longer has: they do nothing
            foreach (var root in roots)
            {
                var mods = PrefabUtility.GetPropertyModifications(root);
                if (mods == null) continue;
                bool changed = false;
                foreach (var mod in mods)
                {
                    if (mod.target == null) { lost.Add(mod.propertyPath); continue; }
                    string g; long lid;
                    if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(mod.target, out g, out lid)) continue;
                    foreach (var o in overrides)
                    {
                        if (Str(o, "prefab") != g || Str(o, "target") != lid.ToString(CultureInfo.InvariantCulture) || mod.propertyPath != Str(o, "from")) continue;
                        mod.propertyPath = Str(o, "to"); changed = true; hit.Add(o);
                        if (o.ContainsKey("set")) { mod.value = Str(o, "set"); mod.objectReference = null; }   // converted to the field's new type
                        break;
                    }
                }
                if (changed) out_[root] = mods;
            }
            foreach (var o in overrides.Where(x => !hit.Contains(x)))
                if (lost.Contains(Str(o, "from"))) notes.Add("the override of `" + Str(o, "from") + "` is for an object the prefab no longer has; left alone");
                else problems.Add("the prefab instance's override of `" + Str(o, "from") + "` wasn't found");
            return out_;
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
                    if (v != null && !(v is string)) return false;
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
                case SerializedPropertyType.AnimationCurve:
                {
                    object ks;
                    if (d == null || !d.TryGetValue("m_Curve", out ks) || !(ks is List<object>)) return false;
                    var curve = new AnimationCurve();
                    foreach (var k in ((List<object>)ks).OfType<Dictionary<string, object>>())
                        curve.AddKey(new Keyframe(F(k, "time"), F(k, "value"), F(k, "inSlope"), F(k, "outSlope"), F(k, "inWeight"), F(k, "outWeight"))
                                     { weightedMode = (WeightedMode)(int)F(k, "weightedMode") });
                    if (curve.length != ((List<object>)ks).Count) return false;
                    p.animationCurveValue = curve; return true;
                }
                case SerializedPropertyType.ObjectReference:
                case SerializedPropertyType.ExposedReference:
                {
                    object r = null;
                    if (d != null) d.TryGetValue("$ref", out r);
                    if (r == null) { p.objectReferenceValue = null; return true; }
                    var o = Resolve(r as Dictionary<string, object>, local);
                    if (o == null) return false;
                    p.objectReferenceValue = o;
                    return p.objectReferenceValue == o;   // (Unity drops an object the field can't hold)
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
                    return false;   // Gradient, managed references: not carried over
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
        static bool ApplyCalls(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out Dictionary<string, List<string>> failed, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); failed = new Dictionary<string, List<string>>(); wait = null;
            string cls = Str(m, "class"), from = Str(m, "from"), to = Str(m, "to");
            var type = ClassOf(m, out wait);
            if (type == null) return false;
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
                        if (n > 0)
                        {
                            EditorSceneManager.MarkSceneDirty(scene);
                            if (!EditorSceneManager.SaveScene(scene)) Problem(failed, path, "Unity couldn't save the scene");
                        }
                    }
                    finally { if (!wasLoaded) EditorSceneManager.CloseScene(scene, true); }
                }
                else if (path.EndsWith(".prefab"))
                {
                    var root = PrefabUtility.LoadPrefabContents(path);
                    try
                    {
                        foreach (var c in root.GetComponentsInChildren<Component>(true)) n += RenameCalls(c, from, to, isTarget);
                        if (n > 0)
                        {
                            bool saved; PrefabUtility.SaveAsPrefabAsset(root, path, out saved);
                            if (!saved) Problem(failed, path, "Unity couldn't save the prefab");
                        }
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
                if (n > 0 && !failed.ContainsKey(path)) changed.Add(path);
                else if (n == 0) notes.Add("no saved call to " + cls + "." + from + " in `" + path + "`");
                created.AddRange(Bridge.Created(before, path));
            }
            if (changed.Count == 0 && failed.Count == 0)   // the job was queued because there are some
                foreach (var path in files) Problem(failed, path, "no saved call to " + cls + "." + from + " was found");
            return true;
        }

        // Animation clips name what they animate by path and property: a renamed or moved GameObject, or a renamed script
        // field, leaves their curves bound to nothing. This re-binds them (binary clips; text clips are rewritten by the kit).
        static bool ApplyAnims(Dictionary<string, object> m, out List<string> changed, out List<string> notes, out Dictionary<string, List<string>> failed, out string wait)
        {
            changed = new List<string>(); notes = new List<string>(); failed = new Dictionary<string, List<string>>(); wait = null;
            var paths = List(m, "paths");
            var fields = new List<KeyValuePair<Type, Dictionary<string, object>>>();
            foreach (var f in List(m, "fields"))
            {
                var t = ClassOf(f, out wait);
                if (t == null) return false;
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
