#!/usr/bin/env python3
"""Benchmark the agent docs: the same tasks, with vs without the .ai docs, in real Claude Code sessions.

  python3 bench/bench.py run    --project /path/to/UnityProject --tasks bench/tasks-<project> --out OUT [--runs 3] [--only T1,T3] [--parallel 4]
  python3 bench/bench.py grade  --tasks bench/tasks-<project> --out OUT
  python3 bench/bench.py report --out OUT

run    Makes a code-only copy of the project for every task x condition x run (no Library, art, audio or
       git history), then runs `claude -p` in each one. "with" copies keep .ai/, AGENTS.md, CLAUDE.md and
       .claude/ (so the hooks run); "without" copies have none of them. Saves each session's JSON result,
       its final answer and its file diff (docs files excluded).
grade  For each task and run, shows a separate Claude session the rubric, the verified facts and the two
       answers as A/B in random order, with lines that mention the docs removed. Saves scores.
report Averages cost, tokens, turns, time and score per task and condition into OUT/report.md.

A task is a folder with prompt.md (the developer's request) and rubric.md (numbered criteria). An optional
facts.md next to the task folders lists verified facts for the grader. Needs the `claude` CLI, logged in
(set CLAUDE_BIN to use a specific binary), plus git and rsync.
"""
import argparse, concurrent.futures as cf, json, os, random, re, shutil, statistics, subprocess, sys, time

EXCLUDES = ["/Library", "/Temp", "/Logs", "/obj", "/UserSettings", "/.git", "/.idea", "/Build", "/Builds",
            "*.png", "*.jpg", "*.jpeg", "*.psd", "*.tga", "*.tif", "*.wav", "*.mp3", "*.ogg", "*.mp4", "*.mov",
            "*.fbx", "*.exr", "*.hdr", "*.aar", "*.jar", "*.a", "*.so", "*.dylib", "*.framework", "*.bundle",
            "/.ai/.state"]
DOCS = ["/.ai", "/AGENTS.md", "/CLAUDE.md", "/.claude",   # the docs, and every other file the kit installs:
        "/GEMINI.md", "/.gemini", "/.cursor/rules/ai-docs.mdc", "/.cursor/commands", "/.cursor/hooks.json", "/.windsurf",
        "/.agents", "/.github/copilot-instructions.md", "/.github/prompts", "/.aider.conf.yml", "/Packages/com.ai-docs.bridge", "/AiDocs.Bridge.Editor.csproj"]
DOC_LINE = re.compile(r"\.ai/|ai-log|AI_CHANGELOG|AGENTS\.md|changelog entry|PROJECT_MAP|project map|unity-facts|project notes|project docs|own notes|feature page|log command|--why"
                      r"|\bverify`? (?:check|command)|docs? (?:tool|command|kit)|\b(?:in|because) the map\b|working tree is clean|restored the committed|project's check", re.I)
RUN_PATH = re.compile(r"/[^\s`'\"()]*/runs/[^/\s]+__(?:with|without)__\d+/[^/\s`]+/?")   # a session's own folder names its condition
DESKTOP_CLI = os.path.expanduser("~/Library/Application Support/Claude/claude-code-fixed/a/claude.app/Contents/MacOS/claude")


def claude_bin():
    if os.environ.get("CLAUDE_BIN"): return os.environ["CLAUDE_BIN"]
    if shutil.which("claude"): return "claude"
    if os.path.exists(DESKTOP_CLI): return DESKTOP_CLI
    sys.exit("claude CLI not found: install it or set CLAUDE_BIN")


def sh(cmd, cwd=None, check=True, **kw):
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True, **kw)


def tasks_in(d, only=None):
    ts = sorted(t for t in os.listdir(d) if os.path.isfile(os.path.join(d, t, "prompt.md")))
    if only: ts = [t for t in ts if t.split("-")[0] in only or t in only]
    return ts


def run(a):
    cli = claude_bin()
    probe = sh([cli, "-p", "Reply with OK.", "--output-format", "json"], check=False, timeout=120)
    if '"is_error":true' in probe.stdout.replace(" ", "") or probe.returncode:
        msg = "Not logged in" if "Not logged in" in probe.stdout else (probe.stdout or probe.stderr)[:300]
        sys.exit(f"The claude CLI can't run sessions: {msg}\nLog it in once by running:  \"{cli}\"  and then /login")
    out = os.path.abspath(a.out); name = os.path.basename(os.path.abspath(a.project))
    for cond in ("with", "without"):
        base = os.path.join(out, "base-" + cond)
        if not os.path.exists(base):
            ex = sum((["--exclude", e] for e in EXCLUDES + (DOCS if cond == "without" else [])), [])
            sh(["rsync", "-a", *ex, a.project.rstrip("/") + "/", base + "/"])
    jobs = []
    for t in tasks_in(a.tasks, a.only):
        prompt = open(os.path.join(a.tasks, t, "prompt.md")).read().strip()
        for r in range(1, a.runs + 1):
            for cond in ("with", "without"):
                rid = f"{t}__{cond}__{r}"
                if os.path.exists(os.path.join(out, "raw", rid + ".json")): continue
                jobs.append((rid, cond, prompt))
    os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    print(f"{len(jobs)} sessions to run, {a.parallel} at a time")

    def one(job):
        rid, cond, prompt = job
        wd = os.path.join(out, "runs", rid, name)
        if os.path.exists(wd): shutil.rmtree(os.path.dirname(wd))
        shutil.copytree(os.path.join(out, "base-" + cond), wd, symlinks=True)
        for c in (["git", "init", "-q"], ["git", "add", "-A"],
                  ["git", "-c", "user.email=bench@local", "-c", "user.name=bench", "commit", "-qm", "base"]):
            sh(c, cwd=wd)
        t0 = time.time()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        try:
            p = subprocess.run([cli, "-p", prompt, "--permission-mode", "acceptEdits", "--output-format", "json"],
                               cwd=wd, capture_output=True, text=True, env=env, timeout=a.timeout)
            try: res = json.loads(p.stdout)
            except ValueError: res = {"is_error": True, "result": (p.stdout + p.stderr)[-2000:]}
        except subprocess.TimeoutExpired:
            res = {"is_error": True, "result": f"timed out after {a.timeout}s"}
        res["wall_s"] = round(time.time() - t0, 1)
        sh(["git", "add", "-A", "-N"], cwd=wd, check=False)
        diff = sh(["git", "diff", "--", ".", ":(exclude).ai", ":(exclude).claude", ":(exclude)AGENTS.md"], cwd=wd, check=False).stdout
        os.makedirs(os.path.join(out, "answers"), exist_ok=True); os.makedirs(os.path.join(out, "diffs"), exist_ok=True)
        open(os.path.join(out, "answers", rid + ".md"), "w").write(str(res.get("result", "")))
        open(os.path.join(out, "diffs", rid + ".diff"), "w").write(diff)
        json.dump(res, open(os.path.join(out, "raw", rid + ".json"), "w"), indent=1)
        return rid, res

    with cf.ThreadPoolExecutor(a.parallel) as ex:
        for rid, res in ex.map(one, jobs):
            u = res.get("usage", {})
            print(f"  {rid}: {'ERROR' if res.get('is_error') else 'ok'}  ${res.get('total_cost_usd', 0):.2f}  "
                  f"turns {res.get('num_turns')}  {res.get('wall_s')}s  out_tokens {u.get('output_tokens')}")


def blind(text):
    """The answer without what gives the condition away: sentences that mention the docs are removed, not whole lines
    (a line often holds the finding too, so dropping it would cost the "with" answer points it earned)."""
    text = RUN_PATH.sub("", text); out = []
    for line in text.splitlines():
        if not DOC_LINE.search(line): out.append(line); continue
        line = re.sub(r"\s*\([^()]*\)", lambda m: "" if DOC_LINE.search(m.group(0)) else m.group(0), line)
        kept = [s for s in re.split(r"(?<=[.!?])\s+", line) if not DOC_LINE.search(s)]
        rest = " ".join(kept).strip()
        if rest and rest not in ("-", "*") and not re.fullmatch(r"(?:[-*]\s*)?\*\*[^*]+\*\*:?", rest): out.append(rest)
    return "\n".join(out)


def grade(a):
    cli = claude_bin(); out = os.path.abspath(a.out)
    facts_p = os.path.join(a.tasks, "facts.md"); facts = open(facts_p).read() if os.path.exists(facts_p) else ""
    gpath = os.path.join(out, "grades.jsonl"); done = set()
    if os.path.exists(gpath): done = {(g["task"], g["run"]) for g in map(json.loads, open(gpath))}
    rng = random.Random(a.seed)
    for t in tasks_in(a.tasks, a.only):
        rubric = open(os.path.join(a.tasks, t, "rubric.md")).read()
        runs = sorted({int(f.split("__")[2][:-5]) for f in os.listdir(os.path.join(out, "raw")) if f.startswith(t + "__")})
        for r in runs:
            if (t, r) in done: continue
            pair = [os.path.join(out, "raw", f"{t}__{c}__{r}.json") for c in ("with", "without")]
            if not all(os.path.exists(x) for x in pair) or any(json.load(open(x)).get("is_error") for x in pair):
                print(f"  {t} run {r}: skipped (a session is missing or ended in an error)"); continue
            order = ["with", "without"]; rng.shuffle(order)
            parts = []
            for label, cond in zip("AB", order):
                rid = f"{t}__{cond}__{r}"
                ans = blind(open(os.path.join(out, "answers", rid + ".md")).read())
                diff = open(os.path.join(out, "diffs", rid + ".diff"), errors="replace").read()
                eol = "\nNOTE: this diff converts line endings (CRLF<->LF) of whole files." if ("\r" in diff and diff.count("\n-") > 40) else ""
                parts.append(f"### Answer {label}\n{ans}\n\n#### Files changed by answer {label} (git diff){eol}\n```diff\n{diff[:12000] or '(no files changed)'}\n```")
            prompt = (f"You are grading two answers to the same task on a Unity project. Be strict and consistent.\n\n"
                      f"## Task\n{open(os.path.join(a.tasks, t, 'prompt.md')).read()}\n## Rubric (1 point per criterion)\n{rubric}\n"
                      f"## Verified facts about the project\n{facts}\n## Answers\n" + "\n\n".join(parts) +
                      "\n\nScore each rubric criterion 1 or 0 for each answer. Subtract 1 per wrong or misleading claim that "
                      "contradicts the facts or the code (max -2). Reply with ONLY this JSON, no other text:\n"
                      '{"A": {"points": n, "max": n, "deductions": n, "final": n, "notes": "short reason"}, '
                      '"B": {"points": n, "max": n, "deductions": n, "final": n, "notes": "short reason"}}')
            p = sh([cli, "-p", prompt, "--output-format", "json"], check=False, timeout=600)
            try:
                text = json.loads(p.stdout)["result"]; g = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
            except Exception as e:  # keep going; the report shows missing grades
                print(f"  {t} run {r}: grading failed ({e})"); continue
            rec = {"task": t, "run": r, "A": order[0], "B": order[1], "scores": {order[0]: g["A"], order[1]: g["B"]}}
            open(gpath, "a").write(json.dumps(rec) + "\n")
            print(f"  {t} run {r}: with {g['A' if order[0] == 'with' else 'B']['final']}  without {g['B' if order[0] == 'with' else 'A']['final']}")


def report(a):
    out = os.path.abspath(a.out); rows = {}
    for f in sorted(os.listdir(os.path.join(out, "raw"))):
        t, cond, r = f[:-5].split("__"); res = json.load(open(os.path.join(out, "raw", f)))
        u = res.get("usage", {})
        tok = sum(u.get(k, 0) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        rows.setdefault((t, cond), []).append(dict(cost=res.get("total_cost_usd", 0) or 0, tok=tok, turns=res.get("num_turns") or 0,
                                                   secs=(res.get("duration_ms") or 0) / 1000, err=bool(res.get("is_error"))))
    scores = {}
    gp = os.path.join(out, "grades.jsonl")
    if os.path.exists(gp):
        for g in map(json.loads, open(gp)):
            for cond, s in g["scores"].items(): scores.setdefault((g["task"], cond), []).append((s["final"], s["max"]))
    m = lambda xs: statistics.mean(xs) if xs else 0
    sd = lambda xs: statistics.stdev(xs) if len(xs) > 1 else 0
    L = ["# Benchmark report\n", f"Source: `{out}`. Means per task; ± is the standard deviation across runs.\n",
         "| Task | Cond | Runs | Cost $ | Tokens | Turns | Seconds | Score |", "|---|---|---|---|---|---|---|---|"]
    tot = {"with": [], "without": []}
    for t in sorted({k[0] for k in rows}):
        for cond in ("with", "without"):
            rs = [x for x in rows.get((t, cond), []) if not x["err"]]
            sc = scores.get((t, cond), [])
            tot[cond] += rs
            L.append(f"| {t} | {cond} | {len(rs)} | {m([x['cost'] for x in rs]):.2f} ± {sd([x['cost'] for x in rs]):.2f} | "
                     f"{m([x['tok'] for x in rs]):,.0f} | {m([x['turns'] for x in rs]):.1f} | {m([x['secs'] for x in rs]):.0f} | "
                     + (f"{m([s for s, _ in sc]):.1f}/{sc[0][1]}" if sc else "-") + " |")
    L.append("")
    for cond in ("with", "without"):
        rs = tot[cond]
        L.append(f"- **{cond}**: {len(rs)} sessions, total ${sum(x['cost'] for x in rs):.2f}, "
                 f"mean {m([x['tok'] for x in rs]):,.0f} tokens, {m([x['turns'] for x in rs]):.1f} turns, {m([x['secs'] for x in rs]):.0f}s")
    errs = sum(x["err"] for v in rows.values() for x in v)
    if errs: L.append(f"\n{errs} session(s) ended in an error and are left out of the averages.")
    open(os.path.join(out, "report.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for c in ("run", "grade", "report"):
        p = sp.add_parser(c); p.add_argument("--out", required=True)
        if c != "report": p.add_argument("--tasks", required=True); p.add_argument("--only", type=lambda s: s.split(","))
    sp.choices["run"].add_argument("--project", required=True)
    sp.choices["run"].add_argument("--runs", type=int, default=1)
    sp.choices["run"].add_argument("--parallel", type=int, default=4)
    sp.choices["run"].add_argument("--timeout", type=int, default=1800)
    sp.choices["grade"].add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    {"run": run, "grade": grade, "report": report}[a.cmd](a)
