// Queued jobs (.ai/.state/edits/*.json, .ai/.state/migrations/*.json): when they may run, and what happened to them.
// - A job runs only on the branch it was queued on, while the files it changes still have the content they had when
//   it was queued ("hashes"), and while it is younger than JOB_MAX_DAYS. Otherwise it waits.
// - "<job>.running" marks a job being applied; it goes only after the job itself is gone. Finding one later means Unity
//   stopped mid-way (crash or quit). Once every file is saved it says "applied" with their content: such a job is only
//   finished off (logged and removed), not run again.
// - A job whose values couldn't all be written is set aside as "<job>.failed" with the files that are still to do.
// - Jobs that keep throwing are set aside as "<job>.failed" after a few attempts.
// - Every step is logged in .ai/.state/jobs.log (`bash .ai/bin/ai-log.sh jobs` shows the queue and the log).
// - After a save, a file that Unity rewrote far beyond the change (a format upgrade) is reported.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEngine;

namespace AiDocs.Bridge
{
    static class Jobs
    {
        const int MaxFailures = 5;
        static readonly HashSet<string> warned = new HashSet<string>();

        static string Full(string rel) { return Path.Combine(Bridge.Root, rel); }

        internal static string Sha1(string rel)
        {
            try
            {
                using (var sha = SHA1.Create())
                {
                    var b = sha.ComputeHash(File.ReadAllBytes(Full(rel)));
                    var sb = new StringBuilder();
                    foreach (var x in b) sb.Append(x.ToString("x2"));
                    return sb.ToString();
                }
            }
            catch (Exception) { return null; }   // missing or unreadable
        }

        static Dictionary<string, string> Hashes(Dictionary<string, object> job)
        {
            var out_ = new Dictionary<string, string>();
            object h;
            if (job.TryGetValue("hashes", out h) && h is Dictionary<string, object>)
                foreach (var kv in (Dictionary<string, object>)h) out_[kv.Key] = kv.Value as string;
            return out_;
        }

        internal static IEnumerable<string> Files(Dictionary<string, object> job) { return Hashes(job).Keys; }

        static int MaxDays()   // the last JOB_MAX_DAYS= line wins, as for every setting in .ai/config
        {
            int days = 7;
            try
            {
                foreach (var line in File.ReadAllLines(Bridge.AiPath("config")))
                    if (line.StartsWith("JOB_MAX_DAYS="))
                    {
                        int d; if (int.TryParse(line.Substring(13).Trim().Trim('"', '\''), out d)) days = d;
                    }
            }
            catch (Exception) { }
            return days;
        }

        static bool Created(Dictionary<string, object> job, out DateTime when)
        {
            object c; when = DateTime.MinValue;
            return job.TryGetValue("created", out c) && c is string &&
                   DateTime.TryParseExact((string)c, new[] { "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm" }, CultureInfo.InvariantCulture,
                                          DateTimeStyles.AssumeLocal, out when);
        }

        // null if the job may run now, else why it waits
        internal static string Blocked(Dictionary<string, object> job, string jobFile)
        {
            var why = Bridge.WrongRepoState(job);
            if (why != null) return why;
            DateTime when;
            int max = MaxDays();
            if (max > 0 && Created(job, out when) && (DateTime.Now - when).TotalDays > max)
                return "it was queued on " + when.ToString("yyyy-MM-dd") + ", more than " + max + " days ago (JOB_MAX_DAYS), so it isn't applied on its own; " +
                       "`bash .ai/bin/ai-log.sh jobs retry <id>` applies it to the files as they are now, `jobs drop <id>` removes it";
            foreach (var kv in Hashes(job))
            {
                var now = Sha1(kv.Key);
                if (now != kv.Value && now != null && WasInterrupted(jobFile))   // most likely its own half-done work
                    return "Unity stopped while applying it (a crash or quit), so `" + kv.Key + "` may already hold part of it; " +
                           "`bash .ai/bin/ai-log.sh jobs` says whether it is safe to repeat (`jobs retry <id>`)";
                if (now != kv.Value)
                    return "`" + kv.Key + "` " + (now == null ? "is missing" : "changed") + " since the job was queued (a checkout, stash, revert or save), so it " +
                           "would apply to a different file than the agent saw; `jobs retry <id>` applies it anyway, `jobs drop <id>` removes it";
            }
            return null;
        }

        internal static void WarnOnce(string jobFile, string what, string why)
        {
            if (!warned.Add(jobFile + "|" + why)) return;
            Debug.LogWarning("[AI Docs] " + what + " waits: " + why + ".");
            Log(jobFile, "waits: " + why);
        }

        internal static void Forget(string jobFile) { warned.RemoveWhere(w => w.StartsWith(jobFile + "|")); }

        // ---- running marks
        internal static bool WasInterrupted(string jobFile) { return File.Exists(jobFile + ".running"); }

        internal static void Begin(string jobFile)
        {
            try { File.WriteAllText(jobFile + ".running", DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss")); } catch (Exception) { }
        }

        internal static void End(string jobFile)
        {
            try { File.Delete(jobFile + ".running"); } catch (Exception) { }
        }

        // every file of the job is saved: note what they contain now, so a stop from here on isn't taken for a half-done job
        internal static void Applied(string jobFile, IEnumerable<string> changed)
        {
            try { File.AppendAllText(jobFile + ".running", "\napplied\n" + string.Join("\n", changed.Distinct().Select(f => f + "\t" + Sha1(f)).ToArray())); }
            catch (Exception) { }
        }

        internal static void Logged(string jobFile)
        {
            try { File.AppendAllText(jobFile + ".running", "\nlogged"); } catch (Exception) { }
        }

        // Was the job applied in full before Unity stopped, and are its files still as it left them?
        internal static bool WasApplied(string jobFile, Dictionary<string, object> job, out List<string> changed, out bool logged)
        {
            changed = new List<string>(); logged = false;
            try
            {
                if (!WasInterrupted(jobFile)) return false;
                var lines = File.ReadAllLines(jobFile + ".running");
                int i = Array.IndexOf(lines, "applied");
                if (i < 0) return false;
                var hashes = Hashes(job);
                var moved = new Dictionary<string, string>();
                foreach (var l in lines.Skip(i + 1))
                {
                    if (l == "logged") { logged = true; continue; }
                    var p = l.Split('\t');
                    if (p.Length != 2) continue;
                    if (Sha1(p[0]) != p[1]) return false;   // changed since (e.g. reverted): not done any more
                    changed.Add(p[0]);
                    string was;
                    if (hashes.TryGetValue(p[0], out was) && was != null && was != p[1]) moved[was] = p[1];
                }
                Rechain(moved, jobFile);
                return true;
            }
            catch (Exception) { return false; }
        }

        // marks whose job is gone: Unity stopped between removing the job and removing its mark
        internal static void DropOldMarks(string dir)
        {
            try { foreach (var f in Directory.GetFiles(dir, "*.running")) if (!File.Exists(f.Substring(0, f.Length - 8))) File.Delete(f); }
            catch (Exception) { }
        }

        internal static bool Touched(Snapshot before)
        {
            return before != null && before.hash.Any(kv => Sha1(kv.Key) != kv.Value);
        }

        // Some of the job's files couldn't be changed: the job stays, set aside, with only those files in it.
        internal static void SetAside(string jobFile, Dictionary<string, object> job, Dictionary<string, List<string>> failed)
        {
            foreach (var k in new[] { "values", "overrides" })
                if (job.ContainsKey(k) && job[k] is List<object>)
                    job[k] = ((List<object>)job[k]).Where(x => x is Dictionary<string, object> && failed.ContainsKey(Convert.ToString(((Dictionary<string, object>)x)["file"]))).ToList();
            foreach (var k in new[] { "files", "reserialize" })
                if (job.ContainsKey(k) && job[k] is List<object>) job[k] = ((List<object>)job[k]).Where(x => failed.ContainsKey(Convert.ToString(x))).ToList();
            if (job.ContainsKey("hashes") && job["hashes"] is Dictionary<string, object>)
                job["hashes"] = ((Dictionary<string, object>)job["hashes"]).Where(kv => failed.ContainsKey(kv.Key)).ToDictionary(kv => kv.Key, kv => kv.Value);
            job["problems"] = failed.SelectMany(kv => kv.Value).Select(x => (object)x).ToList();
            var tmp = jobFile + ".tmp";
            File.WriteAllText(tmp, Json.Write(job));
            if (File.Exists(jobFile + ".failed")) File.Delete(jobFile + ".failed");
            File.Move(tmp, jobFile + ".failed");
            File.Delete(jobFile);
            Log(jobFile, "set aside, not finished: " + string.Join("; ", failed.SelectMany(kv => kv.Value).Take(10).ToArray()));
        }

        // a job that threw: after MaxFailures attempts it is set aside (renamed to .failed) instead of retried forever
        internal static void Failed(string jobFile, string error)
        {
            int n = 0;
            try { int.TryParse(File.ReadAllText(jobFile + ".failures").Trim(), out n); } catch (Exception) { }
            n++;
            try { File.WriteAllText(jobFile + ".failures", n.ToString()); } catch (Exception) { }
            Log(jobFile, "attempt " + n + " failed: " + error);
            if (n < MaxFailures) return;
            try
            {
                if (File.Exists(jobFile + ".failed")) File.Delete(jobFile + ".failed");
                File.Move(jobFile, jobFile + ".failed");
                File.Delete(jobFile + ".failures");
                End(jobFile);
            }
            catch (Exception) { }
            Debug.LogWarning("[AI Docs] " + Path.GetFileName(jobFile) + " failed " + n + " times and was set aside (" + error +
                             "). `bash .ai/bin/ai-log.sh jobs` shows it; `jobs retry` / `jobs drop` decide.");
            Log(jobFile, "set aside after " + n + " failed attempts");
        }

        internal static string NotSaved(GameObject root)   // why Unity didn't save a prefab, as far as it can be told
        {
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
                if (UnityEditor.GameObjectUtility.GetMonoBehavioursWithMissingScriptCount(t.gameObject) > 0)
                    return "Unity can't save a prefab with a missing script, and `" + t.name + "` has one: repoint or remove it first";
            return "Unity couldn't save the prefab";
        }

        internal static void Done(string jobFile)
        {
            try { File.Delete(jobFile + ".failures"); } catch (Exception) { }
            End(jobFile);
            Forget(jobFile);
        }

        internal static void Log(string jobFile, string what)
        {
            try
            {
                var p = Bridge.AiPath(Path.Combine(".state", "jobs.log"));
                File.AppendAllText(p, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "\t" + Path.GetFileNameWithoutExtension(jobFile) + "\t" +
                                      what.Replace("\n", " ") + "\n");
                var lines = File.ReadAllLines(p);
                if (lines.Length > 600) File.WriteAllLines(p, lines.Skip(lines.Length - 500).ToArray());
            }
            catch (Exception) { }
        }

        // ---- before / after a job
        internal sealed class Snapshot
        {
            internal readonly Dictionary<string, string> hash = new Dictionary<string, string>();
            internal readonly Dictionary<string, byte[]> bytes = new Dictionary<string, byte[]>();
        }

        internal static Snapshot Take(IEnumerable<string> files)
        {
            var s = new Snapshot();
            foreach (var f in files.Distinct())
            {
                s.hash[f] = Sha1(f);
                try { s.bytes[f] = File.ReadAllBytes(Full(f)); } catch (Exception) { }
            }
            return s;
        }

        // A job changed these files: later jobs that expected the old content now expect the new one.
        internal static void Rechain(Snapshot before, string jobFile)
        {
            var moved = new Dictionary<string, string>();
            foreach (var kv in before.hash)
            {
                var now = Sha1(kv.Key);
                if (kv.Value != null && now != null && now != kv.Value) moved[kv.Value] = now;
            }
            Rechain(moved, jobFile);
        }

        static void Rechain(Dictionary<string, string> moved, string jobFile)   // {old content: new content}
        {
            if (moved.Count == 0) return;
            foreach (var dir in new[] { Path.Combine(".state", "edits"), Path.Combine(".state", "migrations") })
            {
                var d = Bridge.AiPath(dir);
                if (!Directory.Exists(d)) continue;
                foreach (var f in Directory.GetFiles(d, "*.json"))
                {
                    if (f == jobFile || f.EndsWith(".result.json")) continue;
                    try
                    {
                        var text = File.ReadAllText(f);
                        var t2 = text;
                        foreach (var kv in moved) t2 = t2.Replace("\"" + kv.Key + "\"", "\"" + kv.Value + "\"");
                        if (t2 != text) File.WriteAllText(f, t2);
                    }
                    catch (Exception) { }
                }
            }
        }

        // Saves that rewrote far more than the change: a format upgrade (binary header version) or most of a text file.
        internal static List<string> RewriteNotes(Snapshot before)
        {
            var notes = new List<string>();
            var upgraded = new List<string>(); var from = new SortedSet<string>(StringComparer.Ordinal); string to = null;
            foreach (var kv in before.bytes)
            {
                byte[] after;
                try { after = File.ReadAllBytes(Full(kv.Key)); } catch (Exception) { continue; }
                var b = kv.Value;
                if (b.Length > 0 && b[0] != (byte)'%')
                {
                    string v0 = BinaryVersion(b), v1 = BinaryVersion(after);
                    if (v0 != null && v1 != null && v0 != v1) { upgraded.Add(kv.Key); from.Add(v0); to = v1; }
                    continue;
                }
                int total, changed = ChangedLines(b, after, out total);
                if (changed > 200 && changed > total / 5)
                    notes.Add("Unity rewrote " + changed + " of " + total + " lines of `" + kv.Key + "` when it saved it (a format upgrade, not just the change); its diff is large");
            }
            if (upgraded.Count == 1)
                notes.Add("Unity upgraded `" + upgraded[0] + "` from " + from.Min + " to " + to + " when it saved it: the whole file was rewritten, so its diff is large");
            else if (upgraded.Count > 1)   // one line, however many files
                notes.Add("Unity upgraded " + upgraded.Count + " files (from " + string.Join(", ", from.ToArray()) + ") to " + to + " when it saved them: they were rewritten whole, so their diff is large");
            return notes;
        }

        static int ChangedLines(byte[] a, byte[] b, out int total)
        {
            var la = Encoding.UTF8.GetString(a).Split('\n');
            var lb = Encoding.UTF8.GetString(b).Split('\n');
            total = Math.Max(la.Length, lb.Length);
            var count = new Dictionary<string, int>();
            foreach (var l in la) { int n; count.TryGetValue(l, out n); count[l] = n + 1; }
            int same = 0;
            foreach (var l in lb) { int n; if (count.TryGetValue(l, out n) && n > 0) { count[l] = n - 1; same++; } }
            return Math.Max(la.Length, lb.Length) - same;
        }

        // the Unity version in a binary serialized file's header (formats 9 to 23), or null
        internal static string BinaryVersion(byte[] d)
        {
            try
            {
                if (d.Length < 48) return null;
                Func<int, uint> be = i => (uint)(d[i] << 24 | d[i + 1] << 16 | d[i + 2] << 8 | d[i + 3]);
                uint v = be(8);
                if (v < 9 || v > 23) return null;
                int p = v >= 22 ? 48 : 20;
                int end = Array.IndexOf(d, (byte)0, p);
                if (end < 0 || end - p > 32) return null;
                var s = Encoding.ASCII.GetString(d, p, end - p);
                return s.Length > 2 && char.IsDigit(s[0]) ? s : null;
            }
            catch (Exception) { return null; }
        }
    }
}
