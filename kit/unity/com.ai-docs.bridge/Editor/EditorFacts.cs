// Writes .ai/generated/unity-editor-facts.md: project settings only the Editor knows exactly
// (build target, scripting defines, Build Settings, tags, layers, sorting layers, player settings, Addressables).
// Rewritten only when something in it changes, so it doesn't make noise in git.
using System;
using System.Collections;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace AiDocs.Bridge
{
    static class EditorFacts
    {
        static double due = -1;
        const int MaxAddressables = 300;

        static EditorFacts() { EditorApplication.projectChanged += Schedule; }

        internal static void Schedule() { due = EditorApplication.timeSinceStartup + 5; }

        internal static void Tick(double now)
        {
            if (due < 0 || now < due || Bridge.Busy) return;
            due = -1;
            Write();
        }

        internal static void Write()
        {
            if (!Bridge.Enabled) return;
            try { Bridge.WriteIfChanged(Bridge.AiPath(Path.Combine("generated", "unity-editor-facts.md")), Build()); }
            catch (Exception e) { Debug.LogWarning("[AI Docs] editor facts: " + e.Message); }
        }

        static string Build()
        {
            var sb = new StringBuilder();
            sb.Append("# Unity Editor facts (generated)\n\n");
            sb.Append("Written by the Unity Editor (AI Docs Bridge, `Packages/com.ai-docs.bridge`) whenever these settings change. ");
            sb.Append("Don't edit. These come from the Editor itself, so they are exact.\n\n");
            sb.Append("## Project\n\n");
            sb.Append("- Unity version: ").Append(Application.unityVersion).Append('\n');
            sb.Append("- Product: ").Append(PlayerSettings.productName).Append(" by ").Append(PlayerSettings.companyName)
              .Append(", version ").Append(PlayerSettings.bundleVersion).Append('\n');
            var group = EditorUserBuildSettings.selectedBuildTargetGroup;
            sb.Append("- Active build target: ").Append(EditorUserBuildSettings.activeBuildTarget).Append('\n');
#pragma warning disable 618
            sb.Append("- Application id (").Append(group).Append("): ").Append(PlayerSettings.GetApplicationIdentifier(group)).Append('\n');
            var defines = PlayerSettings.GetScriptingDefineSymbolsForGroup(group);
#pragma warning restore 618
            sb.Append("- Scripting define symbols (").Append(group).Append("): ")
              .Append(string.IsNullOrEmpty(defines) ? "none" : "`" + defines.Replace(";", "`, `") + "`").Append('\n');

            sb.Append("\n## Build Settings scenes\n\n");
            var scenes = EditorBuildSettings.scenes;
            if (scenes.Length == 0) sb.Append("- none\n");
            int index = 0;
            foreach (var s in scenes)
                sb.Append("- ").Append(s.enabled ? (index++).ToString() : "off").Append(": `").Append(s.path).Append("`\n");

            sb.Append("\n## Tags and layers\n\n");
            sb.Append("- Tags: ").Append(string.Join(", ", UnityEditorInternal.InternalEditorUtility.tags.Select(t => "`" + t + "`").ToArray())).Append('\n');
            var layers = Enumerable.Range(0, 32).Select(i => new { i, n = LayerMask.LayerToName(i) })
                                   .Where(l => !string.IsNullOrEmpty(l.n)).Select(l => l.i + " `" + l.n + "`");
            sb.Append("- Layers: ").Append(string.Join(", ", layers.ToArray())).Append('\n');
            sb.Append("- Sorting layers (back to front): ").Append(string.Join(", ", SortingLayer.layers.Select(l => "`" + l.name + "`").ToArray())).Append('\n');

            Addressables(sb);
            return sb.ToString();
        }

        // read through reflection, so the bridge doesn't depend on the Addressables package
        static void Addressables(StringBuilder sb)
        {
            var t = Type.GetType("UnityEditor.AddressableAssets.AddressableAssetSettingsDefaultObject, Unity.Addressables.Editor");
            if (t == null) return;
            var settings = t.GetProperty("Settings") != null ? t.GetProperty("Settings").GetValue(null, null) : null;
            sb.Append("\n## Addressables\n\n");
            if (settings == null) { sb.Append("- installed, but no settings asset yet\n"); return; }
            var groups = settings.GetType().GetProperty("groups").GetValue(settings, null) as IEnumerable;
            int count = 0;
            foreach (var g in groups ?? new object[0])
            {
                if (g == null) continue;
                var gt = g.GetType();
                sb.Append("- Group `").Append(gt.GetProperty("Name").GetValue(g, null)).Append("`\n");
                var entries = gt.GetProperty("entries").GetValue(g, null) as IEnumerable;
                foreach (var e in entries ?? new object[0])
                {
                    if (++count > MaxAddressables) break;
                    var et = e.GetType();
                    var labels = et.GetProperty("labels").GetValue(e, null) as IEnumerable;
                    var ls = labels == null ? "" : string.Join(", ", labels.Cast<object>().Select(x => x.ToString()).ToArray());
                    sb.Append("  - `").Append(et.GetProperty("address").GetValue(e, null)).Append("` → `")
                      .Append(et.GetProperty("AssetPath").GetValue(e, null)).Append('`')
                      .Append(ls.Length > 0 ? " (labels: " + ls + ")" : "").Append('\n');
                }
            }
            if (count > MaxAddressables) sb.Append("- ...and more entries (first ").Append(MaxAddressables).Append(" shown)\n");
        }
    }
}
