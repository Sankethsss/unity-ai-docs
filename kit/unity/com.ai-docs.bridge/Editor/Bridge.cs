// AI Docs Bridge: lets AI coding agents see what the Unity Editor sees.
// - .ai/generated/unity-console.md: compile errors and warnings, and errors/exceptions logged in the Editor
// - .ai/.state/unity-bridge.json: a heartbeat, so the kit's hooks know Unity is open and when it last compiled
// - refreshes the project when scripts change on disk, even while Unity is in the background
// - applies the serialized-field migrations and renamed-method calls queued in .ai/.state/migrations/ (Migrations.cs)
// - applies the scene and prefab edits queued in .ai/.state/edits/ by `ai-log.sh edit` (Edits.cs)
// - writes .ai/generated/unity-editor-facts.md (see EditorFacts.cs)
// Part of the Agentic Documentation kit. Editor only: nothing of it goes into a build.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.Compilation;
using UnityEngine;

namespace AiDocs.Bridge
{
    [InitializeOnLoad]
    static class Bridge
    {
        internal static readonly string Root = Path.GetDirectoryName(Application.dataPath);
        internal static string AiPath(string rel) { return Path.Combine(Path.Combine(Root, ".ai"), rel); }
        internal static bool Enabled { get { return Directory.Exists(Path.Combine(Root, ".ai")); } }

        // Files next to a scene and in its folder (Scene/LightingData.asset, ...). Saving a scene can create some: Unity 6
        // moves lighting settings into "<Scene>Settings.lighting" the first time it saves an older scene.
        internal static List<string> FilesNear(string scenePath)
        {
            var list = new List<string>();
            try
            {
                var dir = Path.Combine(Root, Path.GetDirectoryName(scenePath) ?? "");
                var sub = Path.Combine(dir, Path.GetFileNameWithoutExtension(scenePath));
                if (Directory.Exists(dir)) list.AddRange(Directory.GetFiles(dir));
                if (Directory.Exists(sub)) list.AddRange(Directory.GetFiles(sub, "*", SearchOption.AllDirectories));
            }
            catch (Exception) { }
            return list.Where(f => !f.EndsWith(".meta"))
                       .Select(f => f.Substring(Root.Length + 1).Replace('\\', '/')).ToList();
        }

        // ---- queued jobs and branch switches: a job carries the branch and commit it was queued on. After a switch to
        // another branch (or a reset/rebase that dropped that commit) it waits instead of changing the wrong files.
        static string gitBranch, gitHead;
        static double gitAt = -100;

        static string Git(string args, out int code)
        {
            code = -1;
            try
            {
                var p = new System.Diagnostics.Process();
                p.StartInfo = new System.Diagnostics.ProcessStartInfo("git", "-C \"" + Root + "\" " + args)
                { RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false, CreateNoWindow = true };
                p.Start();
                var o = p.StandardOutput.ReadToEnd();
                if (!p.WaitForExit(5000)) { try { p.Kill(); } catch (Exception) { } return null; }
                code = p.ExitCode;
                return o.Trim();
            }
            catch (Exception) { return null; }   // git can't be started
        }

        // The commit and branch read from the repository's own files, for when git can't be started or doesn't answer.
        static bool HeadFromFiles(out string head, out string branch)
        {
            head = null; branch = "";
            try
            {
                string git = null;
                for (var d = Root; !string.IsNullOrEmpty(d) && git == null; d = Path.GetDirectoryName(d))
                {
                    var g = Path.Combine(d, ".git");
                    if (Directory.Exists(g)) git = g;
                    else if (File.Exists(g))   // a worktree or submodule: "gitdir: <path>"
                    {
                        var t = File.ReadAllText(g).Trim();
                        if (!t.StartsWith("gitdir: ")) return false;
                        git = Path.Combine(d, t.Substring(8).Trim());
                    }
                }
                if (git == null) return false;
                var common = Path.Combine(git, "commondir");   // a worktree keeps its branches in the main repository
                common = File.Exists(common) ? Path.Combine(git, File.ReadAllText(common).Trim()) : git;
                var h = File.ReadAllText(Path.Combine(git, "HEAD")).Trim();
                if (h.StartsWith("ref: "))
                {
                    var r = h.Substring(5).Trim();
                    if (r.StartsWith("refs/heads/")) branch = r.Substring(11);
                    h = null;
                    foreach (var dir in new[] { git, common })
                        if (h == null && File.Exists(Path.Combine(dir, r))) h = File.ReadAllText(Path.Combine(dir, r)).Trim();
                    var packed = Path.Combine(common, "packed-refs");
                    if (h == null && File.Exists(packed))
                        foreach (var line in File.ReadAllLines(packed)) if (line.EndsWith(" " + r)) h = line.Substring(0, line.IndexOf(' '));
                }
                if (h == null || h.Length < 40 || h.Any(c => "0123456789abcdef".IndexOf(c) < 0)) return false;
                head = h; return true;
            }
            catch (Exception) { return false; }
        }

        // null if the job can run now, else why it waits. A job that names a commit runs only when that can be checked.
        internal static string WrongRepoState(Dictionary<string, object> job)
        {
            object b, h;
            var jb = job.TryGetValue("branch", out b) ? b as string : null;
            var jh = job.TryGetValue("head", out h) ? h as string : null;
            if (string.IsNullOrEmpty(jh)) return null;
            if (EditorApplication.timeSinceStartup - gitAt > 2)
            {
                int code;
                gitAt = EditorApplication.timeSinceStartup;
                gitHead = Git("rev-parse HEAD", out code); if (code != 0) gitHead = null;
                gitBranch = Git("symbolic-ref --short -q HEAD", out code) ?? "";
                if (string.IsNullOrEmpty(gitHead) && !HeadFromFiles(out gitHead, out gitBranch)) gitHead = null;
            }
            if (string.IsNullOrEmpty(gitHead))
                return "Git can't say which branch and commit the project is on, so it can't be checked that this is still the project it was queued for; " +
                       "make `git status` work in the project folder, or `bash .ai/bin/ai-log.sh jobs retry <id>` queues it for the files as they are now";
            if (!string.IsNullOrEmpty(jb) && jb != gitBranch)
                return "it was queued on branch " + jb + ", and the project is on " + (gitBranch == "" ? "a detached HEAD" : "branch " + gitBranch) + " now";
            if (jh != gitHead)
            {
                int code; Git("merge-base --is-ancestor " + jh + " " + gitHead, out code);
                if (code != 0) return "the commit it was queued on (" + jh.Substring(0, Math.Min(9, jh.Length)) + ") " +
                                      (code == 1 ? "is no longer in this branch's history" : "can't be compared with this branch's history (git doesn't know it, or didn't answer)");
            }
            return null;
        }

        // Passive refresh (on script changes on disk) only while an agent is working: hooks touch .ai/.state/agent-active.
        // Teammates who never run an agent get Unity's normal behaviour (refresh on focus).
        internal static bool AgentActive()
        {
            try
            {
                var f = AiPath(Path.Combine(".state", "agent-active"));
                return File.Exists(f) && (DateTime.UtcNow - File.GetLastWriteTimeUtc(f)).TotalMinutes < 30;
            }
            catch (Exception) { return false; }
        }

        internal static List<string> Created(List<string> before, string scenePath)
        {
            var made = before == null ? new List<string>() : FilesNear(scenePath).Except(before).ToList();
            foreach (var f in made) reported.Add(f);
            return made;
        }

        // Opening and closing a scene next to the open ones can make Unity regenerate the open scene's lighting a few
        // seconds later (Assets/Scenes/<Scene>/LightingData.asset, ReflectionProbe-0.exr, ...). Before the bridge opens a
        // scene, it notes the files near every open scene; 10 s later it logs the files that appeared since.
        static Dictionary<string, List<string>> lateWatch;
        static double lateCheckAt;
        static readonly HashSet<string> reported = new HashSet<string>();

        internal static void WatchOpenScenes()
        {
            if (lateWatch == null)
            {
                lateWatch = new Dictionary<string, List<string>>();
                for (int i = 0; i < UnityEngine.SceneManagement.SceneManager.sceneCount; i++)
                {
                    var p = UnityEngine.SceneManagement.SceneManager.GetSceneAt(i).path;
                    if (!string.IsNullOrEmpty(p) && !lateWatch.ContainsKey(p)) lateWatch[p] = FilesNear(p);
                }
            }
            lateCheckAt = EditorApplication.timeSinceStartup + 10;
        }

        static void CheckLateFiles(double now)
        {
            if (lateWatch == null || now < lateCheckAt || Busy) return;
            var made = new List<string>();
            foreach (var kv in lateWatch)
                foreach (var f in FilesNear(kv.Key).Except(kv.Value))
                    if (!reported.Contains(f) && !made.Contains(f)) made.Add(f);
            lateWatch = null;
            if (made.Count > 0) Migrations.LateFiles(made);
        }

        const string StampKey = "AiDocs.CompiledAt", MessagesKey = "AiDocs.CompileMessages";
        const string RefreshPref = "AiDocs.BackgroundRefresh";
        const int MaxLogs = 30, MaxWarnings = 20;

        static readonly List<CompilerMessage> compileMessages = new List<CompilerMessage>();
        static readonly object logLock = new object();
        static readonly List<string> logs = new List<string>();
        static volatile bool logsDirty, scriptsChanged, migrationsChanged, editsChanged;
        static double nextBeat, nextLogWrite, nextMigrationTry, nextEditTry, nextRefreshCheck;
        static FileSystemWatcher scriptWatcher, migrationWatcher, editWatcher;
        static bool started;

        static Bridge()
        {
            if (!Enabled) return;
            CompilationPipeline.compilationStarted += _ => { lock (compileMessages) compileMessages.Clear(); Beat(); };
            CompilationPipeline.assemblyCompilationFinished += (path, messages) => { lock (compileMessages) compileMessages.AddRange(messages); };
            CompilationPipeline.compilationFinished += _ => OnCompiled();
            Application.logMessageReceivedThreaded += OnLog;
            EditorApplication.update += Update;
            // Started from the first update, not EditorApplication.delayCall: other plugins can clear that queue
            // (or throw in it, which skips the callbacks after theirs), and then this would never start.
        }

        static long Now { get { return DateTimeOffset.UtcNow.ToUnixTimeSeconds(); } }

        static void OnLoad()
        {
            Watch();
            if (string.IsNullOrEmpty(SessionState.GetString(StampKey, "")))
            {
                // Unity just started: the first compile happened before this code was loaded
                if (EditorUtility.scriptCompilationFailed) CompilationPipeline.RequestScriptCompilation();
                else SaveCompile(new CompilerMessage[0]);
            }
            WriteConsole();
            Beat();
            migrationsChanged = true;
            EditorFacts.Schedule();
        }

        static void OnCompiled()
        {
            CompilerMessage[] messages;
            lock (compileMessages) messages = compileMessages.ToArray();
            SaveCompile(messages);
            WriteConsole();
            Beat();
        }

        // compile results are kept in SessionState, so they survive the domain reload after a successful compile
        static void SaveCompile(CompilerMessage[] messages)
        {
            var sb = new StringBuilder();
            foreach (var m in messages)
                sb.Append(m.type == CompilerMessageType.Error ? "E" : "W").Append('\t')
                  .Append(Rel(m.file)).Append('\t').Append(m.line).Append('\t')
                  .Append(Clean(m.message)).Append('\n');
            SessionState.SetString(MessagesKey, sb.ToString());
            SessionState.SetString(StampKey, Now.ToString());
        }

        // "Assets/X.cs(2,47): error CS1525: Invalid expression" -> "CS1525: Invalid expression"
        static string Clean(string message)
        {
            var s = (message ?? "").Replace('\n', ' ').Replace('\t', ' ');
            var m = System.Text.RegularExpressions.Regex.Match(s, @"^.*?\(\d+,\d+\): (?:error|warning) (.*)$");
            return m.Success ? m.Groups[1].Value : s;
        }

        static int ErrorCount()
        {
            return SessionState.GetString(MessagesKey, "").Split('\n').Count(r => r.StartsWith("E\t"));
        }

        static string Rel(string file)
        {
            if (string.IsNullOrEmpty(file)) return "";
            file = file.Replace('\\', '/');
            var root = Root.Replace('\\', '/') + "/";
            return file.StartsWith(root) ? file.Substring(root.Length) : file;
        }

        static void OnLog(string message, string stack, LogType type)
        {
            if (type != LogType.Error && type != LogType.Exception && type != LogType.Assert) return;
            if (message != null && message.StartsWith("[AI Docs]")) return;
            var first = (message ?? "").Split('\n')[0].Trim();
            if (first.Length > 300) first = first.Substring(0, 300) + "...";
            var where = (stack ?? "").Split('\n').Select(l => l.Trim())
                                     .FirstOrDefault(l => l.Contains("Assets/") || l.Contains("Packages/")) ?? "";
            var at = where.LastIndexOf("(at ", StringComparison.Ordinal);
            if (at >= 0) where = where.Substring(at + 4).TrimEnd(')');
            var line = DateTime.Now.ToString("HH:mm:ss") + " " + type + ": " + first + (where.Length > 0 ? " (at `" + where + "`)" : "");
            lock (logLock)
            {
                logs.RemoveAll(l => l.Substring(9) == line.Substring(9));
                logs.Insert(0, line);
                if (logs.Count > MaxLogs) logs.RemoveRange(MaxLogs, logs.Count - MaxLogs);
            }
            logsDirty = true;
        }

        internal static void WriteConsole()
        {
            if (!Enabled) return;
            var stamp = SessionState.GetString(StampKey, "");
            var rows = SessionState.GetString(MessagesKey, "").Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries)
                                   .Select(r => r.Split('\t')).Where(r => r.Length >= 4).ToList();
            var errors = rows.Where(r => r[0] == "E").ToList();
            var warnings = rows.Where(r => r[0] == "W").ToList();
            long t; long.TryParse(stamp, out t);
            var when = t > 0 ? DateTimeOffset.FromUnixTimeSeconds(t).ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss") : "not yet";
            var sb = new StringBuilder();
            sb.Append("# Unity console (generated)\n\n");
            sb.Append("Written by the Unity Editor (AI Docs Bridge, `Packages/com.ai-docs.bridge`). Don't edit. ");
            sb.Append("Compile results are rewritten after every compile; Editor errors are the latest ones since Unity started.\n\n");
            sb.Append("Unity ").Append(Application.unityVersion).Append(" · last compile: ").Append(when)
              .Append(" · ").Append(errors.Count).Append(" error(s), ").Append(warnings.Count).Append(" warning(s)\n");
            sb.Append("<!-- compiled-at: ").Append(t).Append(" errors: ").Append(errors.Count).Append(" -->\n");
            sb.Append("\n## Compile errors\n\n");
            if (errors.Count == 0) sb.Append("- none\n");
            foreach (var r in errors) sb.Append("- `").Append(r[1]).Append(':').Append(r[2]).Append("`: ").Append(r[3]).Append('\n');
            sb.Append("\n## Compile warnings\n\n");
            if (warnings.Count == 0) sb.Append("- none\n");
            foreach (var r in warnings.Take(MaxWarnings)) sb.Append("- `").Append(r[1]).Append(':').Append(r[2]).Append("`: ").Append(r[3]).Append('\n');
            if (warnings.Count > MaxWarnings) sb.Append("- ...and ").Append(warnings.Count - MaxWarnings).Append(" more\n");
            sb.Append("\n## Errors and exceptions logged in the Editor (newest first)\n\n");
            lock (logLock)
            {
                if (logs.Count == 0) sb.Append("- none\n");
                foreach (var l in logs) sb.Append("- ").Append(l).Append('\n');
            }
            WriteIfChanged(AiPath(Path.Combine("generated", "unity-console.md")), sb.ToString());
        }

        internal static bool WriteIfChanged(string path, string text)
        {
            try
            {
                if (File.Exists(path) && File.ReadAllText(path) == text) return false;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.WriteAllText(path, text);
                return true;
            }
            catch (Exception e) { Debug.LogWarning("[AI Docs] could not write " + path + ": " + e.Message); return false; }
        }

        static void Beat()
        {
            if (!Enabled) return;
            var json = "{\"time\": " + Now + ", \"pid\": " + System.Diagnostics.Process.GetCurrentProcess().Id +
                       ", \"unity\": \"" + Application.unityVersion + "\", \"compiling\": " +
                       (EditorApplication.isCompiling ? "true" : "false") + ", \"playing\": " +
                       (EditorApplication.isPlayingOrWillChangePlaymode ? "true" : "false") + ", \"errors\": " + ErrorCount() + ", \"compiledAt\": " +
                       (SessionState.GetString(StampKey, "") == "" ? "0" : SessionState.GetString(StampKey, "")) +
                       ", \"pendingMigrations\": " + Migrations.PendingCount() + ", \"pendingEdits\": " + Edits.PendingCount() + "}\n";
            try
            {
                var path = AiPath(Path.Combine(".state", "unity-bridge.json"));
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.WriteAllText(path, json);
            }
            catch (Exception) { }
        }

        static void Watch()
        {
            try
            {
                scriptWatcher = new FileSystemWatcher(Application.dataPath, "*.cs") { IncludeSubdirectories = true };
                FileSystemEventHandler h = (s, e) => scriptsChanged = true;
                scriptWatcher.Changed += h; scriptWatcher.Created += h; scriptWatcher.Deleted += h;
                scriptWatcher.Renamed += (s, e) => scriptsChanged = true;
                scriptWatcher.EnableRaisingEvents = true;
            }
            catch (Exception e) { Debug.LogWarning("[AI Docs] can't watch scripts: " + e.Message); }
            try
            {
                var dir = AiPath(Path.Combine(".state", "migrations"));
                Directory.CreateDirectory(dir);
                migrationWatcher = new FileSystemWatcher(dir, "*.json");
                FileSystemEventHandler m = (s, e) => migrationsChanged = true;
                migrationWatcher.Created += m; migrationWatcher.Changed += m;
                migrationWatcher.EnableRaisingEvents = true;
                var edir = AiPath(Path.Combine(".state", "edits"));
                Directory.CreateDirectory(edir);
                editWatcher = new FileSystemWatcher(edir, "*.json");
                FileSystemEventHandler ed = (s, e) => { if (!e.Name.EndsWith(".result.json")) editsChanged = true; };
                editWatcher.Created += ed; editWatcher.Changed += ed;
                editWatcher.EnableRaisingEvents = true;
            }
            catch (Exception) { }
        }

        internal static bool Busy
        {
            get
            {
                return EditorApplication.isCompiling || EditorApplication.isUpdating ||
                       EditorApplication.isPlayingOrWillChangePlaymode;
            }
        }

        static void Update()
        {
            if (!started)
            {
                started = true;
                try { OnLoad(); }
                catch (Exception e) { Debug.LogWarning("[AI Docs] start-up failed: " + e.Message); }
            }
            var now = EditorApplication.timeSinceStartup;
            if (now >= nextBeat) { nextBeat = now + 3; Beat(); }
            if (logsDirty && now >= nextLogWrite) { nextLogWrite = now + 1; logsDirty = false; WriteConsole(); }
            if (scriptsChanged && !Busy && EditorPrefs.GetBool(RefreshPref, true))
            {
                scriptsChanged = false;
                if (AgentActive()) AssetDatabase.Refresh();   // picks up scripts an agent changed, without waiting for Unity to get focus
            }
            if (now >= nextRefreshCheck && !Busy) { nextRefreshCheck = now + 1; RefreshIfAsked(); }
            if ((migrationsChanged || now >= nextMigrationTry) && !Busy)
            {
                migrationsChanged = false;
                nextMigrationTry = now + 30;
                Migrations.ApplyAll();
            }
            if ((editsChanged || now >= nextEditTry) && !Busy)
            {
                editsChanged = false;
                nextEditTry = now + 5;
                Edits.ApplyAll();
            }
            CheckLateFiles(now);
            EditorFacts.Tick(now);
        }

        // The Stop hook / verify waits for script changes to compile and writes .ai/.state/refresh-request (the newest
        // script's time) when Unity hasn't compiled them: refresh now, and compile if Unity's last compile is older.
        // File watchers can miss changes (some drives, or an Editor in the background), and a refresh that finds
        // nothing new doesn't compile, so the hook would otherwise wait for nothing.
        static void RefreshIfAsked()
        {
            var path = AiPath(Path.Combine(".state", "refresh-request"));
            if (!File.Exists(path) || !EditorPrefs.GetBool(RefreshPref, true)) return;   // the user turned it off
            long newest = 0, stamp = 0;
            try { long.TryParse(File.ReadAllText(path).Trim(), out newest); File.Delete(path); }
            catch (Exception) { return; }
            scriptsChanged = false;
            AssetDatabase.Refresh();
            long.TryParse(SessionState.GetString(StampKey, "0"), out stamp);
            if (!EditorApplication.isCompiling && newest >= stamp) CompilationPipeline.RequestScriptCompilation();
            Beat();
        }

        [MenuItem("Tools/AI Docs/Refresh Scripts In Background")]
        static void ToggleRefresh() { EditorPrefs.SetBool(RefreshPref, !EditorPrefs.GetBool(RefreshPref, true)); }

        [MenuItem("Tools/AI Docs/Refresh Scripts In Background", true)]
        static bool ToggleRefreshCheck()
        {
            Menu.SetChecked("Tools/AI Docs/Refresh Scripts In Background", EditorPrefs.GetBool(RefreshPref, true));
            return true;
        }

        [MenuItem("Tools/AI Docs/Apply Field Migrations Now")]
        static void ApplyNow() { Migrations.ApplyAll(true); }

        [MenuItem("Tools/AI Docs/Write Editor Facts Now")]
        static void FactsNow() { EditorFacts.Write(); }

        // for batch mode: Unity -batchmode -projectPath <p> -executeMethod AiDocs.Bridge.Bridge.RunOnce -quit
        public static void RunOnce()
        {
            if (!EditorUtility.scriptCompilationFailed) SaveCompile(new CompilerMessage[0]);
            WriteConsole();
            Migrations.ApplyAll(true);
            Edits.ApplyAll();
            EditorFacts.Write();
            Beat();
        }
    }
}
