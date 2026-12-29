"""What a change means, for people and agents reviewing it. Used by ai-scene.py (S below is that module):

  enum_checks   (part of the guard) enum values saved in scenes, prefabs and assets that now mean another member
  scene_diff    `ai-log.sh scene-diff [<scene or prefab> ...] [--base <rev>] [--staged] [--all]`
                what changed inside scenes and prefabs (binary too), object by object
  impact        `ai-log.sh impact [--base <rev>] [--staged] [--all]`
                the scenes a change can affect, as a checklist to retest
"""
import ast, math, os, re, sys

S = None   # the ai-scene module, set by its review()


def _fields_module():   # ai-fields.py, for its C# field parser
    global _fields
    if _fields is None:
        import importlib.util
        hook = sys.excepthook
        spec = importlib.util.spec_from_file_location("ai_fields", os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai-fields.py"))
        _fields = importlib.util.module_from_spec(spec)
        try: spec.loader.exec_module(_fields)
        finally: sys.excepthook = hook
    return _fields


_fields = None


# ================================================================ enums: Unity saves the number, not the name
ENUM = re.compile(r"\benum\s+(\w+)\s*(?::\s*([\w.]+))?\s*\{")
WIDTH = {"byte": 1, "sbyte": 1, "short": 2, "ushort": 2, "long": 8, "ulong": 8}
BACKED = re.compile(r"\[\s*field\s*:[^\]]*\bSerializeField\b[^\]]*\]\s*(?:\[[^\]]*\]\s*)*(?:(?:public|private|protected|internal|virtual|"
                    r"override|sealed|new)\s+)*([\w.]+(?:\s*<[^;={}]*?>)?(?:\s*\[\s*\])?)\s+(\w+)\s*\{")


def _number(expr, known):
    """The value of a C# constant expression (1 << 3, A | B, 0x10, ~0), or None."""
    e = re.sub(r"\b(0[xX][0-9a-fA-F]+|\d+)[uUlL]+\b", r"\1", expr.strip())
    e = re.sub(r"\(\s*(?:int|uint|byte|sbyte|short|ushort|long|ulong)\s*\)", "", e)
    def ev(n):
        if isinstance(n, ast.Expression): return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool): return n.value
        if isinstance(n, ast.Name): return known[n.id]
        if isinstance(n, ast.Attribute): return known[n.attr]
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.USub): return -v
            if isinstance(n.op, ast.Invert): return ~v
            if isinstance(n.op, ast.UAdd): return v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.LShift) and 0 <= b < 64: return a << b
            if isinstance(n.op, ast.RShift) and 0 <= b < 64: return a >> b
            if isinstance(n.op, ast.BitOr): return a | b
            if isinstance(n.op, ast.BitAnd): return a & b
            if isinstance(n.op, ast.BitXor): return a ^ b
            if isinstance(n.op, ast.Add): return a + b
            if isinstance(n.op, ast.Sub): return a - b
            if isinstance(n.op, ast.Mult): return a * b
        raise ValueError
    try:
        v = ev(ast.parse(e, mode="eval"))
        return v if isinstance(v, int) else None
    except (ValueError, KeyError, SyntaxError, TypeError, RecursionError):
        return None


def _scopes(t):   # [(start, end, class name)] of the classes in comment- and string-free code
    return [(m.start(), S.match_brace(t, m.end() - 1), m.group(1)) for m in S.CLASS_DECL.finditer(t)]


def _clean(text):
    return re.sub(r"'(?:[^'\\\n]|\\.)'", "' '", S.blank_strings(text))


def enums_of(text):
    """{"Outer.State": {"members": {name: number or None}, "flags": bool, "width": bytes, "unclear": bool}}"""
    if not re.search(r"\benum\b", text): return {}
    t = _clean(text)
    scopes, out = _scopes(t), {}
    for m in ENUM.finditer(t):
        outer = [n for a, b, n in scopes if a < m.start() < b]
        body = t[m.end():S.match_brace(t, m.end() - 1) - 1]
        members, nxt = {}, 0
        unclear = bool(re.search(r"(?m)^\s*#", body))   # #if inside: the numbers depend on the build
        for part in re.sub(r"\[[^\]]*\]", "", re.sub(r"(?m)^\s*#.*$", "", body)).split(","):
            pm = re.match(r"\s*@?(\w+)\s*(?:=\s*(.+?)\s*)?$", part, re.S)
            if not pm: continue
            if pm.group(2): nxt = _number(pm.group(2), members)
            members[pm.group(1)] = nxt
            nxt = None if nxt is None else nxt + 1
        before = t[max(t.rfind(c, 0, m.start()) for c in ";{}") + 1:m.start()]
        out[".".join(outer + [m.group(1)])] = {"members": members, "flags": bool(re.search(r"\bFlags(?:Attribute)?\b", before)),
                                               "width": WIDTH.get((m.group(2) or "int").split(".")[-1], 4), "unclear": unclear}
    return out


def changed_numbers(old, new):
    """What each saved number meant and means now -> ({number: (old name, new name or None)} for numbers whose member
    moved or went away, {number: (old name, new name)} for numbers whose member seems renamed)."""
    was, now = {}, {}
    for n, v in old.items():
        if v is not None: was.setdefault(v, []).append(n)
    for n, v in new.items():
        if v is not None: now.setdefault(v, []).append(n)
    moved, renamed = {}, {}
    for v, names in was.items():
        at = now.get(v, [])
        if set(names) & set(at): continue
        if any(n in new and new[n] is None for n in names): continue   # its number can't be worked out
        if at and not any(n in new for n in names) and not any(n in old for n in at): renamed[v] = (names[0], at[0])
        else: moved[v] = (names[0], at[0] if at else None)
    return moved, renamed


def keep_numbers(old, new, flags, used):
    """The enum's members with the numbers that keep saved values right."""
    out, taken = [], {v for v in old.values() if v is not None}
    def free():
        n = max([v for v in taken if v > 0] or [0])
        return (1 << n.bit_length()) if flags else max(taken or {-1}) + 1
    for n, v in new.items():
        if n in old and old[n] is not None: out.append((n, old[n]))
        elif n in old: out.append((n, v))
        else:
            if v is None or v in taken: v = free()
            taken.add(v); out.append((n, v))
    out += [(n, old[n]) for n in used if n not in new]
    return ", ".join(f"{n} = {v}" for n, v in sorted(out, key=lambda x: (x[1] is None, x[1] or 0)))


class EnumData:
    """Finds the values of some enums saved in components, ScriptableObjects and prefab overrides."""

    def __init__(s, src, decl, bases, changed, where):   # changed: {qualified enum name}, where: {name: its file}
        s.src, s.decl, s.bases, s.changed, s.where = src, decl, bases, changed, where
        s.classes, s.file_of = {}, {}
        F = _fields_module()
        simple = {q.split(".")[-1] for q in changed}
        s.all_enums = {}   # simple name -> [(qualified name, file)]
        for f, t in src.items():
            if "enum" in t:
                for q in enums_of(t): s.all_enums.setdefault(q.split(".")[-1], []).append((q, f))
        s.outers = {}
        rx = re.compile(r"\b(?:" + "|".join(map(re.escape, simple)) + r")\b")
        # classes that name one of the enums, then [Serializable] classes that hold those, until nothing is added
        todo, seen = {f for f, t in src.items() if rx.search(t)}, set()
        while todo:
            fresh = set()
            for f in todo:
                seen.add(f)
                try: cs = F.parse_cs(src[f])[0]
                except Exception: continue
                t = _clean(src[f]); sc = _scopes(t)
                for a, b, n in sc: s.outers.setdefault(n, [x for a2, b2, x in sc if a2 < a and b <= b2])
                for m in BACKED.finditer(t):   # [field: SerializeField] public State Mode { get; }
                    own = [n for a, b, n in sc if a < m.start() < b]
                    if own and own[-1] in cs:
                        cs[own[-1]]["fields"].append((f"<{m.group(2)}>k__BackingField", re.sub(r"\s+", "", m.group(1)), None, []))
                for c, v in cs.items():
                    F.merge_class(s.classes, c, v); s.file_of.setdefault(c, f)
                    fresh.add(c)
            holders = [c for c in fresh if s.classes[c].get("serializable") or c in s.outers]
            rx = re.compile(r"\b(?:" + "|".join(map(re.escape, holders)) + r")\b") if holders else None
            todo = {f for f, t in src.items() if f not in seen and rx.search(t)} if rx else set()
        s._holds = {}

    def enum_of(s, ftype, cls):   # the changed enum a field type names in class cls, or None
        name = ftype.split(".")[-1]
        cands = s.all_enums.get(name)
        if not cands or not any(q in s.changed for q, _ in cands): return None
        prefix = ftype.split(".")[:-1]
        if prefix:
            hit = [(q, f) for q, f in cands if q.split(".")[-2:-1] == prefix[-1:]] or [(q, f) for q, f in cands if "." not in q]
        else:
            scope = [cls] + S.ancestry(cls, s.bases) + s.outers.get(cls, [])
            hit = [(q, f) for q, f in cands if "." in q and q.split(".")[-2] in scope] or [(q, f) for q, f in cands if "." not in q]
        if not hit: return None
        q = hit[0][0]
        if q not in s.changed: return None
        if len({f for x, f in hit if x == q}) > 1:   # the same name in several namespaces: the one this file can see
            ns = re.search(r"\bnamespace\s+([\w.]+)", s.src.get(s.where[q], ""))
            here = s.src.get(s.file_of.get(cls), "")
            if ns and not re.search(r"\b(?:namespace|using)\s+" + re.escape(ns.group(1)) + r"\b", here): return None
        return q

    @staticmethod
    def unwrap(ftype):   # "List<State>" / "State[]" / "State?" -> ("State", list?)
        m = re.fullmatch(r"(?:[\w.]+\.)?List<(.+)>", ftype)
        if m: return m.group(1), True
        if ftype.endswith("[]"): return ftype[:-2], True
        return ftype.rstrip("?"), False

    def fields(s, cls):
        for c in [cls] + S.ancestry(cls, s.bases):
            for name, ftype, _, formerly in (s.classes.get(c) or {}).get("fields", []): yield c, name, ftype, formerly

    def nested(s, elem):   # a [Serializable] class saved inside its holder
        n = elem.split(".")[-1]
        return n if (s.classes.get(n) or {}).get("serializable") else None

    def holds(s, cls, seen=()):   # {top-level field names of cls that hold one of the enums}
        if cls in s._holds: return s._holds[cls]
        out = set()
        for c, name, ftype, _ in s.fields(cls):
            el = s.unwrap(ftype)[0]
            n = s.nested(el)
            if s.enum_of(el, c) or (n and n not in seen and n != cls and s.holds(n, seen + (cls,))): out.add(name)
        if not seen: s._holds[cls] = out
        return out

    def values(s, cls, v, path="", depth=0):
        """-> [(enum, field path, number)] saved in a component's (or nested object's) dict."""
        out = []
        if depth > 7 or not isinstance(v, dict): return out
        for c, name, ftype, formerly in s.fields(cls):
            key = name if name in v else next((f for f in formerly if f in v), None)
            if key is None: continue
            el, many = s.unwrap(ftype); x = v[key]
            label = re.sub(r"^<(\w+)>k__BackingField$", r"\1", name)
            q = s.enum_of(el, c)
            if q:
                xs = s.numbers(x, q) if many else [x]
                out += [(q, path + label + (f"[{i}]" if many else ""), int(n)) for i, n in enumerate(xs)
                        if isinstance(n, (int, float)) and not isinstance(n, bool)]
                continue
            n = s.nested(el)
            if n:
                for i, item in enumerate(x if many and isinstance(x, list) else [x]):
                    out += s.values(n, item, path + label + (f"[{i}]" if many else "") + ".", depth + 1)
        return out

    def numbers(s, x, q):   # a saved list of enum values: a list, or the packed hex Unity writes in text files
        if isinstance(x, list): return x
        w = s.width.get(q, 4)
        if isinstance(x, (bytes, bytearray)): raw = bytes(x)
        else:
            h = str(x)
            if isinstance(x, float) or not re.fullmatch(r"(?:[0-9a-f]{2})+", h): return []
            raw = bytes.fromhex(h)
        return [int.from_bytes(raw[i:i + w], "little", signed=True) for i in range(0, len(raw) - w + 1, w)]

    width = {}

    def at_path(s, cls, pp):   # the enum that an override's propertyPath sets, or None
        parts, i = pp.split("."), 0
        while i < len(parts):
            hit = next(((c, t) for c, n, t, _ in s.fields(cls) if n == parts[i]), None)
            if not hit: return None
            el, many = s.unwrap(hit[1]); i += 1
            if many:
                if parts[i:i + 1] != ["Array"] or not parts[i + 1:i + 2] or not parts[i + 1].startswith("data["): return None
                i += 2
            q = s.enum_of(el, hit[0])
            if q: return q if i == len(parts) else None
            cls = s.nested(el)
            if not cls: return None
        return None


def enum_checks(st, staged, files_of, code):
    """-> (problems, notes): enum members whose number changed while scenes, prefabs or assets saved the old number."""
    old_all, new_all, old_file, new_file = {}, {}, {}, {}
    for p, c in st.items():
        if not p.endswith(".cs"): continue
        before = S.head_file(p) if c != "A" else None
        after = S.target_file(p, staged) if c != "D" else None
        if before and b"enum" in before:
            for q, e in enums_of(before.decode("utf-8", "replace")).items(): old_all[(p, q)] = e
        if after and b"enum" in after:
            for q, e in enums_of(after.decode("utf-8", "replace")).items(): new_all[(p, q)] = e
    if not old_all or not new_all: return [], []
    pairs = {}   # name now -> (name before, file now, before, now)
    for (p, q), e in old_all.items():
        n = (p, q) if (p, q) in new_all else None
        if not n:
            same = [k for k in new_all if k[1] == q and k not in old_all]   # moved to another file
            gone = [k for k in old_all if k[0] == p and k not in new_all]
            fresh = [k for k in new_all if k[0] == p and k not in old_all]
            if len(same) == 1: n = same[0]
            elif len(gone) == 1 and len(fresh) == 1:   # the enum itself renamed
                a, b = set(e["members"]), set(new_all[fresh[0]]["members"])
                if a and len(a & b) * 2 >= len(a): n = fresh[0]
        if n and new_all[n]["members"] != e["members"]: pairs[n[1]] = (q, n[0], e, new_all[n])
    accepted, notes, work = S.accepted_now(), [], {}
    for q, (oq, p, a, b) in pairs.items():
        if a["unclear"] or b["unclear"]:
            notes.append(f"The members of enum `{q}` (`{p}`) are inside #if blocks, so whether saved numbers still mean the same can't be checked.")
            continue
        moved, renamed = changed_numbers(a["members"], b["members"])
        moved = {v: x for v, x in moved.items() if f"{q}.{x[0]}={v}" not in accepted}
        if moved or renamed: work[q] = (moved, renamed, p, a, b)
    if not work: return [], notes
    files, idx = files_of(), S.index()
    src, decl, bases = code()
    D = EnumData(src, decl, bases, set(work), {q: w[2] for q, w in work.items()})
    D.width = {q: w[4]["width"] for q, w in work.items()}
    # the scripts whose components save one of the enums, and the prefabs that hold them (instances can override it)
    by_path = {p: g for g, p in idx.items()}
    scripts = {}
    for c in decl:
        g = by_path.get(decl[c])
        if g and S.stem(decl[c]) == c and D.holds(c): scripts[g] = c
    if not scripts: return [], notes
    names = {n.encode() for c in scripts.values() for n in D.holds(c)}
    summ = S.scanned(files)
    direct = {f for f, sm in summ.items() if not f.endswith(".meta") and not scripts.keys().isdisjoint(sm.get("g", ()))}
    holders, frontier = {}, {f for f in direct if f.endswith(".prefab")}
    while frontier:
        gs = {by_path[f] for f in frontier if f in by_path} - set(holders)
        for g in gs: holders[g] = 1
        frontier = {f for f, sm in summ.items() if f.endswith((".prefab", ".unity")) and not gs.isdisjoint(sm.get("g", ()))} if gs else set()
        direct |= frontier
        frontier = {f for f in frontier if f.endswith(".prefab")}
    unread = [f for f, sm in summ.items() if "x" in sm and not f.endswith(".meta") and not S.third_party(f)
              and any(g.encode() in (S.read_bytes(f) or b"") or S.swapped(g) in (S.read_bytes(f) or b"") for g in scripts)]
    moved_files = {S.meta_guid_of(S.head_file(p)): p[:-5] for p, c in st.items() if c == "D" and p.endswith(".meta")}

    def saved(doc):   # {(object id or override key, field path): (enum, number, label)}
        out = {}
        for pid in doc.order:
            cid, t, v = doc.obj[pid]
            if cid == 114 and not doc.is_stub(pid):
                c = scripts.get(S.guid_of(v.get("m_Script") or {}, doc.ext))
                if not c: continue
                for q, path, n in D.values(c, v): out[(pid, path)] = (q, n, f"{S.obj_label(doc, pid)}.{path}")
            elif cid == 1001:
                for m in doc.mods(pid):
                    pp = str(m.get("propertyPath", ""))
                    if not any(pp == n or pp.startswith(n + ".") for n in (x.decode() for x in names)): continue
                    tg = m.get("target") or {}; g = S.guid_of(tg, doc.ext)
                    pf = S.Doc.load(idx[g]) if g in holders and g in idx else None
                    i = tg.get("m_PathID")
                    if not pf or i not in pf.obj: continue
                    c = S.stub_class(pf, i) if pf.is_stub(i) else pf.comp_name(i)[0]
                    q = D.at_path(c, pp) if c in decl else None
                    try: n = int(str(m.get("value", "")))
                    except ValueError: continue
                    if q: out[(pid, g, i, pp)] = (q, n, f"`{doc.path(('pi', pid))}` (prefab instance) › {c}.{pp}")
        return out

    hits = {}   # (enum, number) -> [line]
    for f in sorted(direct):
        if S.third_party(f): continue
        data = S.target_file(f, staged) if (staged or f in st) else S.read_bytes(f)
        if not data or not any(n in data for n in names): continue
        try: now = saved(S.Doc.from_bytes(f, data))
        except Exception: unread.append(f); continue
        was = None
        if st.get(f) in ("A", "M"):   # saved again since: only values that are still the old ones are wrong
            old_path = f if st[f] == "M" else moved_files.get(by_path.get(f))
            if not old_path: continue   # a new file was saved with the new numbers
            try: was = saved(S.Doc.from_bytes(f, S.head_file(old_path)))
            except Exception: was = {}
        for k, (q, n, label) in now.items():
            if was is not None and (k not in was or was[k][1] != n): continue
            hits.setdefault((q, n), []).append(f"`{f}`: {label}")
    problems = []
    for q, (moved, renamed, p, a, b) in sorted(work.items()):
        lines, keys, used = [], [], []
        for v, (name, to) in sorted(moved.items()):
            found = [l for (hq, n), ls in hits.items() if hq == q
                     and (n == v or (a["flags"] and v > 0 and n != -1 and n > 0 and n & v == v)) for l in ls]
            if not found: continue
            used.append(name); keys.append(f"{q}.{name}={v}")
            g = [t for t, _ in S.group(found)]
            lines.append(f"    - {v} was `{name}`, now " + (f"`{to}`" if to else "no member") + f": {len(found)} saved value{'s' if len(found) != 1 else ''}, e.g. "
                         + "; ".join(g[:3]) + (f"; …and {len(g) - 3} more" if len(g) > 3 else ""))
        if lines:
            problems.append(f"Enum `{q}` (`{p}`) gives new numbers to members that scenes, prefabs or assets have saved. Unity saves "
                            "the number, not the name, so these objects now mean something else, without any error:\n" + "\n".join(lines[:12])
                            + (f"\n    - …and {len(lines) - 12} more members" if len(lines) > 12 else "")
                            + f"\n  Give the members explicit numbers that keep the old ones: `{keep_numbers(a['members'], b['members'], a['flags'], used)}`. "
                            f"If these values should change meaning: `bash .ai/bin/ai-log.sh guard accept {' '.join(keys)}`.")
        for v, (name, to) in sorted(renamed.items()):
            n = len(hits.get((q, v), []))
            if n: notes.append(f"`{q}.{name}` ({v}) is now `{to}`: {n} saved value{'s' if n != 1 else ''} keep{'s' if n == 1 else ''} the number, "
                               f"so {'they mean' if n != 1 else 'it means'} `{to}` (right if it was renamed, wrong if `{to}` is a new member that took its place).")
    if unread:
        notes.append(f"Enum {', '.join(f'`{q}`' for q in sorted(work))} changed numbers; values saved in these files couldn't be read, so check them: "
                     + ", ".join(f"`{f}`" for f in sorted(set(unread))[:6]))
    return problems, notes


# ================================================================ scene-diff
SETTINGS = {29: "Occlusion culling settings", 104: "Render settings", 157: "Lightmap settings", 196: "Navigation settings"}
DIFF_SKIP = {"m_Father", "m_Children", "m_RootOrder", "m_Component", "m_LocalEulerAnglesHint", "serializedVersion", "m_PrefabInstance",
                    "m_CorrespondingSourceObject", "m_PrefabAsset", "m_PrefabParentObject", "m_PrefabInternal", "m_GameObject", "m_Script",
                    "m_EditorClassIdentifier", "__stripped", "m_ObjectHideFlags", "m_EditorHideFlags", "m_ConstrainProportionsScale"}
VEC = ({"x", "y"}, {"x", "y", "z"}, {"x", "y", "z", "w"}, {"r", "g", "b", "a"})
TRANSFORM = {"m_LocalPosition": "position", "m_LocalRotation": "rotation", "m_LocalScale": "scale", "m_AnchoredPosition": "anchored position",
             "m_SizeDelta": "size", "m_AnchorMin": "anchor min", "m_AnchorMax": "anchor max", "m_Pivot": "pivot"}


def _num(x):
    if isinstance(x, bool): return float(x)
    if isinstance(x, (int, float)): return float(x)
    return None


def _same(a, b, da, db, ids, tol=1e-5):
    """Two saved values mean the same: references by what they point to, numbers with rounding (text or binary)."""
    if S.is_pptr(a) and S.is_pptr(b):
        i = a.get("m_PathID", 0) or 0
        ga, gb = S.guid_of(a, da.ext), S.guid_of(b, db.ext)
        return ga == gb and ((ids.get(i, i) if not ga else i) == (b.get("m_PathID", 0) or 0))
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None: return na == nb or math.isclose(na, nb, rel_tol=tol, abs_tol=tol) or (na != na and nb != nb)
    if isinstance(a, dict) and isinstance(b, dict):
        return all(_same(a.get(k), b.get(k), da, db, ids, tol) for k in (set(a) | set(b)) - DIFF_SKIP)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y, da, db, ids, tol) for x, y in zip(a, b))
    if type(a) != type(b) and str(a) == str(b): return True   # a text file's 7 is a number, a string field's "7" isn't
    return a == b


def _euler(q):
    x, y, z, w = (float(q.get(k, 0) or 0) for k in "xyzw")
    d = lambda r: round(math.degrees(r), 1) % 360 + 0.0
    return (d(math.asin(max(-1.0, min(1.0, 2 * (w * x - y * z))))), d(math.atan2(2 * (w * y + x * z), 1 - 2 * (x * x + y * y))),
            d(math.atan2(2 * (w * z + x * y), 1 - 2 * (x * x + z * z))))


def _tidy(v):   # 12.000001 -> 12 in vectors
    return {k: round(x, 3) + 0.0 if isinstance(x, float) else x for k, x in v.items()} if isinstance(v, dict) else v


def _show(doc, x):
    if isinstance(x, (bytes, bytearray)): return f"{len(x)} bytes"
    if isinstance(x, dict) and set(x) in VEC: x = _tidy(x)
    return S.fmt(doc, x) or "…"


def _leaves(a, b, da, db, ids, path, out):
    """The fields that differ -> [(path, before text or None, after text or None)]."""
    if _same(a, b, da, db, ids): return
    if isinstance(a, dict) and isinstance(b, dict) and not S.is_pptr(a) and not S.is_pptr(b) and set(a) not in VEC \
            and S.addressable_guid(a) is None and S.addressable_guid(b) is None:
        for k in list(a) + [k for k in b if k not in a]:
            if k in DIFF_SKIP or k == "m_PersistentCalls": continue
            q = f"{path}.{k}" if path else k
            if k not in a: out.append((q, None, _show(db, b[k])))
            elif k not in b: out.append((q, _show(da, a[k]), None))
            else: _leaves(a[k], b[k], da, db, ids, q, out)
        return
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b) and len(a) <= 200:
        for i, (x, y) in enumerate(zip(a, b)): _leaves(x, y, da, db, ids, f"{path}[{i}]", out)
        return
    if isinstance(a, list) and isinstance(b, list):   # a list that grew or shrank: which items came and went
        left, came = list(a), []
        for y in b:
            i = next((i for i, x in enumerate(left) if _same(x, y, da, db, ids)), None) if len(left) <= 500 else None
            if i is None: came.append(y)
            else: left.pop(i)
        some = lambda d, l: ", ".join(_show(d, v) for v in l[:4]) + (f" and {len(l) - 4} more" if len(l) > 4 else "")
        out.append((path, f"{len(a)} items", f"{len(b)} items" + (f"; added {some(db, came)}" if came else "") + (f"; removed {some(da, left)}" if left else "")))
        return
    x, y = _show(da, a), _show(db, b)
    out.append((path, x, y if x != y else y + " (changed)"))


def _nice(path): return re.sub(r"^m_([A-Z])", lambda m: m.group(1).lower(), path)


VERSION_ONLY = "\0version"   # a component that differs only in fields another Unity or package version adds or drops


def _value_lines(name, leaves, project, limit=8):
    out, extra = [], 0
    for p, x, y in leaves:
        label = p if project else _nice(p)
        if x is None or y is None:
            if not project: extra += 1; continue   # a field another Unity or package version adds or drops
            out.append(f"{name}.{label}: " + (f"new, {y}" if x is None else f"no longer saved (was {x})"))
        else: out.append(f"{name}.{label}: {x} → {y}")
    if len(out) > limit: out = out[:limit] + [f"{name}: …and {len(out) - limit} more fields"]
    if extra and not out: out.append(VERSION_ONLY)
    return out


def _calls(doc, pid, ids=None):   # {comparable call: text} of a component's saved UnityEvent calls
    out = {}
    for field, where, cls, meth, arg, i in S.doc_events(doc, pid):
        key = (field, (ids or {}).get(i, i) if i else where, cls, meth, arg)
        n = 0
        while key + (n,) in out: n += 1
        out[key + (n,)] = (S.nice_field(field), f"{cls}.{meth}({arg})" + (f" on {where}" if where else ""))
    return out


def _call_lines(name, a, b):
    out, gone, new = [], {}, {}
    for k, (f, t) in a.items():
        if k not in b: gone.setdefault(f, []).append(t)
    for k, (f, t) in b.items():
        if k not in a: new.setdefault(f, []).append(t)
    for f in list(gone) + [x for x in new if x not in gone]:
        g, n = gone.get(f, []), new.get(f, [])
        if len(g) == 1 and len(n) == 1: out.append(f"{name}.{f}: called {g[0]}, now calls {n[0]}")
        else:
            out += [f"{name}.{f}: no longer calls {t}" for t in g] + [f"{name}.{f}: now calls {t}" for t in n]
    return out


def _comp_diff(da, a, db, b, ids):
    va, vb = da.obj[a][2], db.obj[b][2]
    name, kind = db.comp_name(b)
    cid = db.obj[b][0]
    out = []
    if cid in (4, 224):
        for k, label in TRANSFORM.items():
            x, y = va.get(k), vb.get(k)
            if x is None or y is None or _same(x, y, da, db, ids, 1e-3): continue
            if k == "m_LocalRotation":
                p, q = _euler(x), _euler(y)
                if all(min(abs(i - j), 360 - abs(i - j)) < 0.11 for i, j in zip(p, q)): continue
                out.append(f"{label}: ({', '.join(f'{i:g}' for i in p)})° → ({', '.join(f'{i:g}' for i in q)})°")
            else: out.append(f"{label}: {_show(da, x)} → {_show(db, y)}")
        return out
    ea, eb = va.get("m_Enabled", 1) not in (0, "0", False), vb.get("m_Enabled", 1) not in (0, "0", False)
    if ea != eb: out.append(f"{name} turned {'on' if eb else 'off'}")
    if S.guid_of(va.get("m_Script") or {}, da.ext) != S.guid_of(vb.get("m_Script") or {}, db.ext):
        was = da.comp_name(a)[0]   # Unity moved its UI scripts from a built-in library to a package: same script, new guid
        if was != name and was != "UI component": out.append(f"the script {was} became {name}")
    if S.fsm_of(va) and S.fsm_of(vb):
        if not _same(va["fsm"], vb["fsm"], da, db, ids): out.append(f"{name}: the state machine `{S.fsm_of(vb).get('name')}` changed (compare it in PlayMaker)")
        return out
    out += _call_lines(name, _calls(da, a, ids), _calls(db, b))
    leaves = []
    drop = lambda v: {k: x for k, x in v.items() if k != "m_Enabled"}
    _leaves(drop(va), drop(vb), da, db, ids, "", leaves)
    return out + _value_lines(name, leaves, kind in ("project", "missing"))


def _overrides(doc, pi, mods):   # {what is overridden: its value} for some of an instance's modifications, readably
    g = doc.prefab_of(pi)
    pf = S.Doc.load(S.index()[g]) if g in S.index() else None
    out, vec = {}, {}
    for m in mods:
        pp = str(m.get("propertyPath", ""))
        if re.match(r"^(?:.*\.)?fsm\.", pp): out["the PlayMaker state machine"] = "changed"; continue
        if re.match(r"^m_(RootOrder|LocalEulerAnglesHint|ConstrainProportionsScale)\b", pp): continue
        t, where = (m.get("target") or {}).get("m_PathID"), ""
        if pf and t in pf.obj:
            n = pf.node_of_obj(t); path = pf.path(n) if n else ""
            comp = "" if pf.obj[t][0] in (1, 1001) or pp.split(".")[0] in TRANSFORM else pf.comp_name(t)[0] + "."
            where = (f"`{path.split('/', 1)[1]}` › " if "/" in path else "") + comp
        ref = m.get("objectReference") or {}
        val = S.fmt(doc, ref) if (S.guid_of(ref, doc.ext) or S.local_id(ref)) else S.fmt(doc, str(m.get("value", "")))
        v = re.match(r"^(.*)\.([xyzwrgba])$", pp)
        if v: vec.setdefault(where + TRANSFORM.get(v.group(1), _nice(v.group(1))), {})[v.group(2)] = val.strip('"')
        else:
            pp = re.sub(r"\.m_PersistentCalls\.m_Calls\.Array\.data\[(\d+)\]\.m_(\w+)", r"[\1] \2", pp)
            out[where + {"m_Name": "name", "m_IsActive": "active"}.get(pp, _nice(pp).replace(".Array.data", ""))] = val
    for k, d in vec.items(): out[f"{k} ({', '.join(d)})"] = "(" + ", ".join(d.values()) + ")"
    return out


def _instance_diff(da, a, db, b, ids):
    out = []
    ga, gb = da.prefab_of(a), db.prefab_of(b)
    if ga != gb: out.append(f"now an instance of {S.asset_desc(gb) if gb else 'nothing'} (was {S.asset_desc(ga) if ga else 'nothing'})")
    key = lambda d, m: (S.guid_of(m.get("target") or {}, d.ext), (m.get("target") or {}).get("m_PathID"), str(m.get("propertyPath")))
    ma, mb = {key(da, m): m for m in da.mods(a)}, {key(db, m): m for m in db.mods(b)}
    def eq(x, y):
        if not _same(x.get("objectReference") or {"m_FileID": 0, "m_PathID": 0}, y.get("objectReference") or {"m_FileID": 0, "m_PathID": 0}, da, db, ids): return False
        p, q = str(x.get("value", "")), str(y.get("value", ""))
        try: return p == q or math.isclose(float(p), float(q), rel_tol=1e-4, abs_tol=1e-3)
        except ValueError: return False
    diff = {k for k in set(ma) | set(mb) if k not in ma or k not in mb or not eq(ma[k], mb[k])}
    oa = _overrides(da, a, [m for k, m in ma.items() if k in diff]); ob = _overrides(db, b, [m for k, m in mb.items() if k in diff])
    lines = [f"{k}: {oa[k]} → {v}" if k in oa else f"now overrides {k} = {v}" for k, v in ob.items() if oa.get(k) != v or k == "the PlayMaker state machine"]
    lines += [f"no longer overrides {k} (was {v})" for k, v in oa.items() if k not in ob]
    if len(lines) > 12: lines = lines[:12] + [f"…and {len(lines) - 12} more overrides"]
    for field, what in (("m_RemovedComponents", "component"), ("m_RemovedGameObjects", "object")):
        def ids_of(d, i):
            mod = d.obj[i][2].get("m_Modification") or {}
            return {(S.guid_of(x, d.ext), x.get("m_PathID")) for x in (mod.get(field) or d.obj[i][2].get(field) or []) if S.is_pptr(x)}
        x, y = ids_of(da, a), ids_of(db, b)
        for got, verb in ((y - x, "removes"), (x - y, "no longer removes")):
            for g, i in sorted(got, key=str):
                pf = S.Doc.load(S.index()[g]) if g in S.index() else None
                lines.append(f"{verb} the prefab's {what} " + (pf.describe_local(i) if pf else f"{i}"))
    return out + lines


def diff_docs(da, db):
    """-> [(object heading, [what changed])] between two versions of a scene or prefab."""
    nodes = lambda d: [("go", p) for p in d.order if d.obj[p][0] == 1 and not d.is_stub(p)] + [("pi", p) for p in d.instances()]
    na, nb = nodes(da), nodes(db)
    sb, sa = set(nb), set(na)
    pair = {n: n for n in na if n in sb}
    # objects deleted and made again (new ids) at the same path are the same object to a reader
    pa, pb = {}, {}
    for n in na:
        if n not in pair: pa.setdefault((n[0], da.path(n)), []).append(n)
    for n in nb:
        if n not in sa: pb.setdefault((n[0], db.path(n)), []).append(n)
    for k, l in pa.items():
        if len(l) == 1 and len(pb.get(k, [])) == 1: pair[l[0]] = pb[k][0]
    ids, comps = {a[1]: b[1] for a, b in pair.items()}, {}
    for a, b in pair.items():   # components: by id, else the same kind in the same order
        ca, cb = da.components(a), db.components(b)
        both = [(c, c) for c in ca if c in cb]
        ra, rb = [c for c in ca if c not in cb], [c for c in cb if c not in ca]
        for c in list(ra):
            m = next((x for x in rb if db.comp_name(x)[0] == da.comp_name(c)[0]), None)
            if m is not None: both.append((c, m)); ra.remove(c); rb.remove(m); ids[c] = m
        comps[a] = (both, ra, rb)
    new = set(nb) - set(pair.values())
    gone = set(na) - set(pair)
    rows = []
    def tree(doc, n):
        kids = doc.children(n); return 1 + sum(tree(doc, k) for k in kids) if len(kids) < 5000 else 1
    def head(doc, n, verb):
        names = [x for x in (doc.comp_name(c)[0] for c in doc.components(n)) if x not in S.HIDDEN]
        what = f"prefab instance of {S.asset_desc(doc.prefab_of(n[1]))}" if n[0] == "pi" and doc.prefab_of(n[1]) else ", ".join(names)
        k = tree(doc, n) - 1
        return f"{verb} `{doc.path(n)}`" + (f": {what}" if what else "") + (f" (with {k} object{'s' if k != 1 else ''} below it)" if k else "")
    for n in nb:
        if n in new and db.parent(n) not in new:
            det = []
            def calls(x, seen):   # what the new objects' buttons call is worth knowing
                if x in seen: return
                seen.add(x)
                for c in db.components(x):
                    for f, t in _calls(db, c).values(): det.append((f"`{db.path(x)}` › " if x != n else "") + f"{db.comp_name(c)[0]}.{f} calls {t}")
                for k in db.children(x): calls(k, seen)
            calls(n, set())
            rows.append((head(db, n, "Added"), det[:8] + ([f"…and {len(det) - 8} more calls"] if len(det) > 8 else [])))
    for n in na:
        if n in gone and da.parent(n) not in gone: rows.append((head(da, n, "Removed"), []))
    for a in na:
        if a not in pair: continue
        b, det = pair[a], []
        both, ra, rb = comps[a]
        up_a, up_b = da.parent(a), db.parent(b)
        if da.name(a) != db.name(b): det.append(f"renamed from `{da.name(a)}`")
        if (pair.get(up_a) if up_a else None) != up_b and not (up_a in gone and up_b in new and da.path(up_a) == db.path(up_b)):
            det.append("moved from " + (f"under `{da.path(up_a)}`" if up_a else "the top level") + " to " + (f"under `{db.path(up_b)}`" if up_b else "the top level"))
        if da.active(a) != db.active(b) and a[0] == "go": det.append("switched " + ("on" if db.active(b) else "off") + " (active)")
        if a[0] == "go":
            va, vb = da.obj[a[1]][2], db.obj[b[1]][2]
            for k, label in (("m_TagString", "tag"), ("m_Layer", "layer"), ("m_StaticEditorFlags", "static flags")):
                if k in va and k in vb and not _same(va[k], vb[k], da, db, ids): det.append(f"{label}: {va[k]} → {vb[k]}")
            ta, tb = da.go_tf.get(a[1]), db.go_tf.get(b[1])
            if ta in da.obj and tb in db.obj and (ta, tb) not in both: both = [(ta, tb)] + both
        else: det += _instance_diff(da, a[1], db, b[1], ids)
        for x, y in both: det += _comp_diff(da, x, db, y, ids)
        det += [f"component removed: {da.comp_name(c)[0]}" for c in ra]
        for c in rb:
            l = S.comp_lines(db, c, db.path(b))
            det.append(f"component added: {db.comp_name(c)[0]}" + (f" ({l[0].split(': ', 1)[-1]})" if l and ": " in l[0] else "")); det += l[1:4]
        ka = [pair[k] for k in da.children(a) if k in pair]; kb = [k for k in db.children(b) if k not in new]
        if ka != kb and set(ka) == set(kb): det.append("order of its children changed (the drawing order in UI)")
        if det: rows.append((f"`{db.path(b)}`", det))
    for cid, label in SETTINGS.items():
        x = next((p for p in da.order if da.obj[p][0] == cid), None); y = next((p for p in db.order if db.obj[p][0] == cid), None)
        if x is None or y is None: continue
        leaves = []; _leaves(da.obj[x][2], db.obj[y][2], da, db, ids, "", leaves)
        l = _value_lines("", leaves, False)
        if l: rows.append((label, [t.lstrip(".") for t in l]))
    return rows


def fold(rows):
    """The same change on 4 or more objects is listed once."""
    by = {}
    for h, d in rows:
        if d and h.startswith("`"): by.setdefault(tuple(d), []).append(h)
    out, done = [], set()
    for h, d in rows:
        k = tuple(d)
        if h.startswith("`") and len(by.get(k, ())) >= 4:
            if k not in done: done.add(k); out.append((f"{len(by[k])} objects ({', '.join(by[k][:4])}{', …' if len(by[k]) > 4 else ''})", d))
        else: out.append((h, d))
    return out


def _options(args):   # --base and --staged; --base compares with where the branch started, as a pull request does
    args = S.take_base(args)
    staged, all_ = "--staged" in args, "--all" in args
    rest = [a for a in args if a not in ("--staged", "--all")]
    if S.git_out("rev-parse", "--verify", "-q", S.BASE + "^{commit}") is None:
        print(f"No commit `{S.BASE}` to compare with (this needs git)."); return None
    if S.BASE != "HEAD": S.BASE = (S.git_out("merge-base", S.BASE, "HEAD") or S.BASE).strip()
    return rest, staged, all_


def _since(staged):
    b = "the last commit" if S.BASE == "HEAD" else f"`{S.BASE[:9]}`"
    return ("staged, compared with " if staged else "since ") + b


def _moves(st, staged):   # {path now: path before} of files that moved with their .meta
    old = {S.meta_guid_of(S.head_file(p)): p[:-5] for p, c in st.items() if c == "D" and p.endswith(".meta")}
    out = {}
    for p, c in st.items():
        if c == "A" and p.endswith(".meta"):
            g = S.meta_guid_of(S.target_file(p, staged))
            if g in old: out[p[:-5]] = old[g]
    return out


def scene_diff(args):
    opt = _options(args)
    if opt is None: return 1
    names, staged, all_ = opt
    bad = [n for n in names if n.startswith("--")]
    if bad:
        print("Usage: bash .ai/bin/ai-log.sh scene-diff [<scene or prefab> ...] [--base <branch or commit>] [--staged] [--all]"); return 2
    st = S.changes(staged)
    moves = _moves(st, staged)
    changed = [p for p in sorted(st) if p.endswith((".unity", ".prefab")) and p not in moves.values()]
    if names:
        files = []
        for n in names:
            hit = [p for p in changed if p == n or os.path.basename(p) == n or S.stem(p) == n or p.endswith("/" + n)] or S.find_file(n, (".unity", ".prefab"))
            if not hit: print(f"No scene or prefab named `{n}`."); return 1
            files += hit
    else: files = [p for p in changed if all_ or not S.third_party(p)]
    if not files:
        print(f"No scene or prefab changed ({_since(staged)})."); return 0
    lines = []
    for p in dict.fromkeys(files):
        c = st.get(p)
        a, b = (S.head_file(moves.get(p, p)) if c != "A" or p in moves else None), (S.target_file(p, staged) if c != "D" else None)
        title = f"## `{p}`" + (f" (moved from `{moves[p]}`)" if p in moves else "")
        try: da = S.Doc.from_bytes(p, a) if a else None; db = S.Doc.from_bytes(p, b) if b else None
        except Exception:
            lines += [title, "- changed, but it can't be read here (no type information, or not a Unity file)"]; continue
        count = lambda d: sum(1 for x in d.order if d.obj[x][0] in (1, 1001) and not d.is_stub(x))
        if not a: lines += [title, f"- new, {count(db)} objects (`bash .ai/bin/ai-log.sh scene {p}` lists them)"]; continue
        if not b: lines += [title, f"- deleted ({count(da)} objects)"]; continue
        rows, other = [], 0
        for h, d in (diff_docs(da, db) if a != b else []):
            d2 = [x for x in d if x != VERSION_ONLY]
            if d2 or not d: rows.append((h, d2))
            else: other += 1
        rows = fold(rows)
        lines.append(title)
        if da.binary != db.binary: lines.append(f"- saved as {'binary' if db.binary else 'text'} now (was {'binary' if da.binary else 'text'})")
        if other: lines.append(f"- {other} object{'s' if other != 1 else ''} only gained or lost saved fields that another Unity or package version adds or drops")
        if not rows and not other:
            lines.append("- no change to objects, components or values" + (" (Unity only saved it again)" if a != b else "")); continue
        for h, d in rows:
            lines.append(f"- {h}"); lines += [f"    · {x}" for x in d]
    print(f"What changed in scenes and prefabs ({_since(staged)}). Position and rotation are local.\n")
    limit = 200
    if len(lines) > limit and not all_:
        lines = lines[:limit] + [f"… cut at {limit} lines of {len(lines)}. Name one scene or prefab, or add --all."]
    print("\n".join(lines))
    return 0


# ================================================================ impact
def _build_state():
    """scene path -> "" (enabled in Build Settings), or why it isn't in a build."""
    raw = S.read_bytes("ProjectSettings/EditorBuildSettings.asset")
    if not raw: return lambda p: ""
    on = {m.group(2).decode("utf-8", "replace").strip(): m.group(1) == b"1" for m in re.finditer(rb"- enabled: (\d)\s+path: ([^\r\n]*)", raw)}
    text = raw[:1] == b"%"
    def state(p):
        if text: return "" if on.get(p) else ("disabled in Build Settings" if p in on else "not in Build Settings")
        return "" if p.encode() in raw else "not in Build Settings"
    return state


EDITOR_ONLY = re.compile(r"/(?:Editor|Editor Default Resources|Tests|Gizmos)/")


def _users(files):   # guid -> files that refer to it (an asset's import settings count as the asset)
    out = {}
    for f, sm in S.scanned(files).items():
        t = f[:-5] if f.endswith(".meta") else f
        gs = sm.get("g", ())
        if "x" in sm:   # not readable as objects: its bytes still name the guids of text references
            gs = [x.decode() for x in set(re.findall(rb"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", S.read_bytes(f) or b""))]
        for g in gs: out.setdefault(g, set()).add(t)
    return out


_places = {}


def _uses(f, g):
    """Does a scene or prefab really use a guid, and where -> (used?, [object paths]). Scenes saved before Unity 2018.3 keep a link to
    the prefab an object was unpacked from; that link alone isn't a use."""
    if (f, g) not in _places:
        doc = S.Doc.load(f)
        if not doc: _places[(f, g)] = (True, []); return _places[(f, g)]
        out, used = [], False
        for pid in doc.order:
            cid, t, v = doc.obj[pid]
            if cid == 1001:
                hit = doc.prefab_of(pid) == g or any(S.guid_of(m.get("objectReference") or {}, doc.ext) == g for m in doc.mods(pid))
            elif doc.is_stub(pid): hit = S.guid_of(v.get("m_Script") or {}, doc.ext) == g
            else: hit = any(S.guid_of(pp, doc.ext) == g for _, pp in S.doc_sites(doc, pid))
            if hit:
                used = True; n = doc.node_of_obj(pid)
                if n: out.append(doc.path(n))
        _places[(f, g)] = (used, list(dict.fromkeys(out)))
    return _places[(f, g)]


def _reach(guids, users, by_path):
    """Everything that uses the guids, directly or through prefabs and assets -> {file: (guid it uses, the file before it or None)}"""
    got, todo = {}, [(g, None) for g in guids]
    while todo:
        nxt = []
        for g, via in todo:
            for f in sorted(users.get(g, ())):
                if f in got or f == via or (f.endswith((".unity", ".prefab")) and not _uses(f, g)[0]): continue
                got[f] = (g, via)
                if not f.endswith(".unity") and f in by_path: nxt.append((by_path[f], f))
        todo = nxt
    return got


def _where(scene, g, limit=2):   # " on `Canvas/Start`": the objects of a scene that use a guid (or "")
    o = _uses(scene, g)[1]
    return (" on " + ", ".join(f"`{x}`" for x in o[:limit]) + (f" and {len(o) - limit} more" if len(o) > limit else "")) if o else ""


def impact(args):
    opt = _options(args)
    if opt is None: return 1
    rest, staged, all_ = opt
    if rest:
        print("Usage: bash .ai/bin/ai-log.sh impact [--base <branch or commit>] [--staged] [--all]"); return 2
    st = S.changes(staged)
    wide = set((S.git_out(*(["diff", "--name-only", "--relative"] + (["--cached"] if staged else []) + [S.BASE, "--", "ProjectSettings", "Packages"])) or "").splitlines())
    if not staged: wide |= set((S.git_out("ls-files", "--others", "--exclude-standard", "--", "ProjectSettings", "Packages") or "").splitlines())
    wide = sorted(p for p in wide if not p.endswith(".meta") and not p.startswith("Packages/com.ai-docs.bridge/"))
    moves = _moves(st, staged)
    paths = {}
    for p, c in st.items():   # a changed .meta is a change of its asset's import settings
        a = p[:-5] if p.endswith(".meta") else p
        if not a.startswith("Assets/") or a in moves.values() or os.path.isdir(os.path.join(S.ROOT, a)): continue
        if p.endswith(".meta"): paths.setdefault(a, "import settings")
        else: paths[a] = {"A": "new", "D": "deleted"}.get(c, "changed")
    for p in moves:
        if p in paths: paths[p] = "moved"
    if not paths and not wide:
        print(f"Nothing under Assets/, Packages/ or ProjectSettings/ changed ({_since(staged)})."); return 0
    files = S.project_files(); idx = S.index()
    src, decl, bases = S.code_index(files)
    by_path = {p: g for g, p in idx.items()}
    users = _users(files) if paths else {}
    state = _build_state()
    direct, through, runtime, quiet = {}, {}, {}, []   # scene -> reasons, scene -> reasons (code), asset -> loaded by, no effect
    def why(scene, name, g, via):
        return f"`{name}`" + (f" (in `{os.path.basename(via)}`)" if via else "") + _where(scene, g)
    def loaded(asset, name):   # reached, but no scene holds it: what loads it at runtime
        k = S.res_key(asset)
        hits = [re.match(r"`([^`]+)`", h).group(1) for h in S.code_hits(src, r'"' + re.escape(k) + r'"') if not EDITOR_ONLY.search("/" + h[1:].split("`")[0])] if k else []
        how = (f"`Resources.Load(\"{k}\")`" + (" in " + ", ".join(f"`{h}`" for h in hits[:3]) if hits else "")) if k else None
        if not how and any("AddressableAssetsData" in u for u in users.get(by_path.get(asset, ""), ())): how = "Addressables"
        if how: runtime.setdefault((asset, how), []).append(name)
        return bool(how)
    code_text = lambda d: re.sub(r"\s+", " ", S.strip_comments((d or b"").decode("utf-8", "replace"))).strip()
    for p, kind in sorted(paths.items()):
        name = os.path.basename(p)
        if EDITOR_ONLY.search("/" + p): quiet.append((p, "only runs in the Editor")); continue
        if p.endswith(".cs") and kind == "changed" and code_text(S.head_file(p)) == code_text(S.target_file(p, staged)):
            quiet.append((p, "only comments or spacing changed")); continue
        if p.endswith((".asmdef", ".asmref", ".rsp")): wide.append(p); continue
        if p.endswith(".unity"):
            if kind != "deleted": direct.setdefault(p, []).insert(0, {"new": "new scene", "moved": "moved", "import settings": "import settings changed"}.get(kind, "the scene itself changed"))
            else: quiet.append((p, "scene deleted (`guard` lists what still loads it)"))
            continue
        g = by_path.get(p) or S.meta_guid_of(S.head_file(p + ".meta"))
        guids = [g] if g else []
        classes = []
        if p.endswith(".cs"):
            text = (S.target_file(p, staged) if kind != "deleted" else S.head_file(p)) or b""
            classes = [m.group(1) for m in S.CLASS_DECL.finditer(S.no_strings(text.decode("utf-8", "replace")))]
            classes += [q.split(".")[-1] for q in enums_of(text.decode("utf-8", "replace"))]
            for c in list(classes):
                for d in S.descendants(c, bases):
                    if decl.get(d) in by_path: guids.append(by_path[decl[d]])
        got = _reach(dict.fromkeys(guids), users, by_path)
        scenes = [f for f in got if f.endswith(".unity") and (all_ or not S.third_party(f))]
        for f in scenes: direct.setdefault(f, []).append(why(f, name, *got[f]))
        found = bool(scenes)
        for f in [p] + [x for x in got if not x.endswith(".unity")]: found |= loaded(f, name)
        if classes:   # scripts that name the changed classes, and the scenes those are in
            rx = re.compile(r"\b(?:" + "|".join(map(re.escape, dict.fromkeys(classes))) + r")\b")
            callers = [f for f, t in src.items() if f != p and not S.third_party(f) and not EDITOR_ONLY.search("/" + f) and rx.search(t) and rx.search(S.no_strings(t))]
            for f in callers:
                r = _reach([by_path[f]], users, by_path) if f in by_path else {}
                for x in r:
                    if x.endswith(".unity") and (all_ or not S.third_party(x)): through.setdefault(x, {}).setdefault(name, []).append(os.path.basename(f)); found = True
                    elif not x.endswith(".unity"): found |= loaded(x, name)
            if callers and not found:
                quiet.append((p, "used by " + ", ".join(f"`{os.path.basename(f)}`" for f in callers[:5]) + (f" and {len(callers) - 5} more" if len(callers) > 5 else "")
                             + ", which no scene or loaded prefab holds (objects made from code?)")); found = True
        if not found: quiet.append((p, "copied into the build as is; code opens it by path, so search the code for its name" if "/StreamingAssets/" in p
                                    else "no scene, prefab or loading code found that uses it"))

    n = len(paths) + len(wide)
    print(f"Impact of {n} changed file{'s' if n != 1 else ''} ({_since(staged)}). Found from saved references and code; it doesn't replace playing the game.")
    if wide:
        print("\n## Affects the whole project\n" + "\n".join(f"- `{p}`" for p in sorted(set(wide))[:20]) + (f"\n- …and {len(set(wide)) - 20} more" if len(set(wide)) > 20 else ""))
    def listing(title, items):   # items: [(scene, reason text)]; scenes with the same reason share a line
        by = {}
        for f, r in items: by.setdefault((bool(state(f)), r), []).append(f)
        print(f"\n## {title} ({len(items)} scene{'s' if len(items) != 1 else ''})")
        rows = []
        for (off, r), fs in sorted(by.items(), key=lambda x: (x[0][0], x[1][0])):
            names = ", ".join(f"`{f}`" + (f" ({state(f)})" if off else "") for f in fs) if len(fs) <= 3 else \
                f"{len(fs)} scenes" + (" that aren't enabled in Build Settings" if off else "") + ": " + ", ".join(f"`{S.stem(f)}`" for f in fs)
            rows.append(f"- [ ] {names}: {r}")
        cap = len(rows) if all_ else 40
        print("\n".join(rows[:cap]) + (f"\n- …and {len(rows) - cap} more lines (--all)" if len(rows) > cap else ""))
    if direct: listing("Retest", [(f, "; ".join(dict.fromkeys(r[:4])) + (f"; and {len(r) - 4} more change{'s' if len(r) != 5 else ''}" if len(r) > 4 else "")) for f, r in sorted(direct.items())])
    code_only = {f: r for f, r in through.items() if f not in direct}
    if code_only:
        def text(r): return "; ".join(f"`{k}` through " + ", ".join(f"`{x}`" for x in dict.fromkeys(v[:3])) + (f" and {len(set(v)) - 3} more" if len(set(v)) > 3 else "") for k, v in sorted(r.items())[:4])
        listing("Reached only through other scripts, check if that code path matters", [(f, text(r)) for f, r in sorted(code_only.items())])
    if runtime:
        print("\n## Loaded while the game runs (test wherever it appears)")
        rows = [f"- [ ] `{a}`, by {how}" + ("" if [os.path.basename(a)] == list(dict.fromkeys(ns)) else ": holds " + ", ".join(f"`{x}`" for x in dict.fromkeys(ns))) for (a, how), ns in sorted(runtime.items())]
        print("\n".join(rows[:30]) + (f"\n- …and {len(rows) - 30} more" if len(rows) > 30 else ""))
    if not direct and not code_only and not runtime and not wide: print("\nNo scene is affected, as far as saved references and code show.")
    if quiet:
        by = {}
        for p, why_ in quiet: by.setdefault((why_, os.path.basename(p) if sum(os.path.basename(x) == os.path.basename(p) for x, _ in quiet) > 3 else p), []).append(p)
        rows = [f"- `{ps[0]}`" + (f" and {len(ps) - 1} more files named `{b}`" if len(ps) > 1 else "") + f": {w}" for (w, b), ps in by.items()]
        print("\n## No scene to retest\n" + "\n".join(rows[:20]) + (f"\n- …and {len(rows) - 20} more" if len(rows) > 20 else ""))
    if any("scene itself" in r for rs in direct.values() for r in rs) or any(p.endswith(".prefab") for p in paths):
        print("\nWhat changed inside the scenes and prefabs: `bash .ai/bin/ai-log.sh scene-diff" + (f" --base {S.BASE[:9]}" if S.BASE != "HEAD" else "") + (" --staged" if staged else "") + "`")
    if not S.packages_known(): print("\n(`Library/PackageCache` is missing or still being filled, so package assets show as guids.)")
    return 0
