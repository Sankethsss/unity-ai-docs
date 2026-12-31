"""What a change means, for people and agents reviewing it. Used by ai-scene.py (S below is that module):

  enum_checks   (part of the guard) enum values saved in scenes, prefabs and assets that now mean another member
  type_checks   (part of the guard) values saved for a field whose new type can't hold them
  convert_fields  `ai-log.sh fields convert`: carries those values over to the new type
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


def _classes(text):   # ai-fields' classes, with [field: SerializeField] properties among their fields -> (classes, {class: outer classes})
    F = _fields_module()
    cs = F.parse_cs(text)[0]
    t = _clean(text); sc = _scopes(t)
    for m in BACKED.finditer(t):   # [field: SerializeField] public State Mode { get; }
        own = [n for a, b, n in sc if a < m.start() < b]
        if own and own[-1] in cs:
            cs[own[-1]]["fields"].append((f"<{m.group(2)}>k__BackingField", re.sub(r"\s+", "", m.group(1)), None, []))
    return cs, {n: [x for a2, b2, x in sc if a2 < a and b <= b2] for a, b, n in sc}


class SavedFields:
    """Finds the saved values of some fields (match() picks them) in components, ScriptableObjects and prefab overrides,
    also inside [Serializable] classes and lists of them."""

    def __init__(s, src, decl, bases, names):   # names: what a file must mention for its classes to matter
        s.src, s.decl, s.bases = src, decl, bases
        s.classes, s.file_of, s.outers, s._holds = {}, {}, {}, {}
        F = _fields_module()
        s.all_enums = {}   # simple name -> [(qualified name, file)]
        for f, t in src.items():
            if "enum" in t:
                for q in enums_of(t): s.all_enums.setdefault(q.split(".")[-1], []).append((q, f))
        rx = re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b")
        # classes in files that mention a name, then those that hold their [Serializable] classes, until nothing is added
        todo, seen = {f for f, t in src.items() if rx.search(t)}, set()
        while todo:
            fresh = set()
            for f in todo:
                seen.add(f)
                try: cs, outers = _classes(src[f])
                except Exception: continue
                for n, o in outers.items(): s.outers.setdefault(n, o)
                for c, v in cs.items():
                    F.merge_class(s.classes, c, v); s.file_of.setdefault(c, f)
                    fresh.add(c)
            holders = [c for c in fresh if s.classes[c].get("serializable") or c in s.outers]
            rx = re.compile(r"\b(?:" + "|".join(map(re.escape, holders)) + r")\b") if holders else None
            todo = {f for f, t in src.items() if f not in seen and rx.search(t)} if rx else set()

    def match(s, cls, name, ftype): raise NotImplementedError   # -> a key for a field to report, or None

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

    def holds(s, cls, seen=()):   # {top-level field names of cls that hold one of the fields}
        if cls in s._holds: return s._holds[cls]
        out = set()
        for c, name, ftype, _ in s.fields(cls):
            n = s.nested(s.unwrap(ftype)[0])
            if s.match(c, name, ftype) is not None or (n and n not in seen and n != cls and s.holds(n, seen + (cls,))): out.add(name)
        if not seen: s._holds[cls] = out
        return out

    def raw(s, cls, v, path="", depth=0):
        """-> [(key, field path, the field's type, value)] saved in a component's (or nested object's) dict."""
        out = []
        if depth > 7 or not isinstance(v, dict): return out
        for c, name, ftype, formerly in s.fields(cls):
            key = name if name in v else next((f for f in formerly if f in v), None)
            if key is None: continue
            label = path + re.sub(r"^<(\w+)>k__BackingField$", r"\1", name)
            q = s.match(c, name, ftype)
            if q is not None: out.append((q, label, ftype, v[key])); continue
            el, many = s.unwrap(ftype); n = s.nested(el)
            if n:
                x = v[key]
                for i, item in enumerate(x if many and isinstance(x, list) else [x]):
                    out += s.raw(n, item, label + (f"[{i}]" if many else "") + ".", depth + 1)
        return out

    def at_path(s, cls, pp):   # (key, type, the rest of the path) of the field an override's propertyPath sets, or None
        parts, i = pp.split("."), 0
        while i < len(parts):
            hit = next(((c, t) for c, n, t, _ in s.fields(cls) if n == parts[i]), None)
            if not hit: return None
            i += 1
            q = s.match(hit[0], parts[i - 1], hit[1])
            if q is not None: return q, hit[1], ".".join(parts[i:])
            el, many = s.unwrap(hit[1])
            if many:
                if parts[i:i + 1] != ["Array"] or not parts[i + 1:i + 2] or not parts[i + 1].startswith("data["): return None
                i += 2
            cls = s.nested(el)
            if not cls: return None
        return None

    def component(s, cls, v, doc):   # -> [(field path, key, value)] of one component; at an override: override()
        return [(path, q, x) for q, path, _, x in s.raw(cls, v)]

    def override(s, key, ftype, rest, m, doc): return m.get("value")   # an override's value, None if it isn't one to report


def _packed(x, w):   # a saved list of whole numbers: a list, or the packed hex Unity writes in text files (w: bytes per number)
    if isinstance(x, list): return x
    if isinstance(x, (bytes, bytearray)): raw = bytes(x)
    else:
        h = str(x)
        if isinstance(x, float) or not re.fullmatch(r"(?:[0-9a-f]{2})+", h): return []
        raw = bytes.fromhex(h)
    return [int.from_bytes(raw[i:i + w], "little", signed=True) for i in range(0, len(raw) - w + 1, w)]


class EnumData(SavedFields):
    def __init__(s, src, decl, bases, changed, where, width):   # changed: {qualified enum name}, where: {name: its file}
        s.changed, s.where, s.width = changed, where, width
        super().__init__(src, decl, bases, {q.split(".")[-1] for q in changed})

    def match(s, cls, name, ftype): return s.enum_of(s.unwrap(ftype)[0], cls)

    def component(s, cls, v, doc):
        out = []
        for q, path, ftype, x in s.raw(cls, v):
            many = s.unwrap(ftype)[1]
            out += [(path + (f"[{i}]" if many else ""), q, int(n)) for i, n in enumerate(_packed(x, s.width.get(q, 4)) if many else [x])
                    if isinstance(n, (int, float)) and not isinstance(n, bool)]
        return out

    def override(s, key, ftype, rest, m, doc):
        if rest and not re.fullmatch(r"Array\.data\[\d+\]", rest): return None
        try: return int(str(m.get("value", "")))
        except ValueError: return None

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


def find_saved(D, st, staged, files, decl):
    """Every value D looks for, as it was saved before the change -> ([(key, value, value now, file, label, Doc, (object id, field path))], [unreadable files]).
    Values in files saved since the last commit come with both; others have value now = value."""
    idx = S.index(); by_path = {p: g for g, p in idx.items()}
    # the scripts whose components save one of the fields, and the prefabs that hold them (instances can override it)
    scripts = {}
    for c in decl:
        g = by_path.get(decl[c])
        if g and S.stem(decl[c]) == c and D.holds(c): scripts[g] = c
    if not scripts: return [], []
    names = {n for c in scripts.values() for n in D.holds(c)}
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

    def saved(doc):   # {(object id or override key, field path): (key, value, label)}
        out = {}
        for pid in doc.order:
            cid, t, v = doc.obj[pid]
            if cid == 114 and not doc.is_stub(pid):
                c = scripts.get(S.guid_of(v.get("m_Script") or {}, doc.ext))
                if not c: continue
                for path, q, n in D.component(c, v, doc): out[(pid, path)] = (q, n, f"{S.obj_label(doc, pid)}.{path}")
            elif cid == 1001:
                for m in doc.mods(pid):
                    pp = str(m.get("propertyPath", ""))
                    if not any(pp == n or pp.startswith(n + ".") for n in names): continue
                    tg = m.get("target") or {}; g = S.guid_of(tg, doc.ext)
                    pf = S.Doc.load(idx[g]) if g in holders and g in idx else None
                    i = tg.get("m_PathID")
                    if not pf or i not in pf.obj: continue
                    c = S.stub_class(pf, i) if pf.is_stub(i) else pf.comp_name(i)[0]
                    at = D.at_path(c, pp) if c in decl else None
                    if not at: continue
                    q, n = at[0], D.override(*at, m, doc)
                    if n is not None: out[(pid, g, i, pp)] = (q, n, f"`{doc.path(('pi', pid))}` (prefab instance) › {c}.{pp}")
        return out

    found, enc = [], [n.encode() for n in names]
    for f in sorted(direct):
        if S.third_party(f): continue
        data = S.target_file(f, staged) if (staged or f in st) else S.read_bytes(f)
        if not data or not any(n in data for n in enc): continue
        try: dn = S.Doc.from_bytes(f, data); now = saved(dn)
        except Exception: unread.append(f); continue
        if st.get(f) in ("A", "M"):   # saved again since
            old_path = f if st[f] == "M" else moved_files.get(by_path.get(f))
            if not old_path: continue   # a new file was saved with the new code
            try: do = S.Doc.from_bytes(f, S.head_file(old_path)); was = saved(do)
            except Exception: continue
            found += [(q, x, now[k][1] if k in now else None, f, label, do, (k[0], k[1] if len(k) == 2 else k[1:])) for k, (q, x, label) in was.items()]
        else: found += [(q, x, x, f, label, dn, (k[0], k[1] if len(k) == 2 else k[1:])) for k, (q, x, label) in now.items()]
    return found, sorted(set(unread))


def enum_checks(st, staged, files_of, code):
    """-> (problems, notes): enum members whose number changed while scenes, prefabs or assets saved the old number."""
    old_all, new_all = {}, {}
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
    src, decl, bases = code()
    D = EnumData(src, decl, bases, set(work), {q: w[2] for q, w in work.items()}, {q: w[4]["width"] for q, w in work.items()})
    hits = {}   # (enum, number) -> [line]
    found, unread = find_saved(D, st, staged, files_of(), decl)
    for q, n, now, f, label, *_ in found:
        if now == n: hits.setdefault((q, n), []).append(f"`{f}`: {label}")   # (set again since the commit: right)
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
                     + ", ".join(f"`{f}`" for f in unread[:6]))
    return problems, notes


# ================================================================ fields whose type changed
# What Unity keeps was measured with Unity 2022.3 (values saved with the old type, loaded with the new one): it differs between text and
# binary files (float 2.75 -> int is 2 from a text file, 0 from a binary one). Pairs that weren't measured are reported as notes.
ALIAS = {"Int32": "int", "UInt32": "uint", "Int64": "long", "UInt64": "ulong", "Int16": "short", "UInt16": "ushort", "Byte": "byte", "SByte": "sbyte",
         "Single": "float", "Double": "double", "Boolean": "bool", "String": "string", "Char": "char"}
INTS = {"sbyte": (1, True), "byte": (1, False), "short": (2, True), "ushort": (2, False), "int": (4, True), "uint": (4, False), "long": (8, True),
        "ulong": (8, False), "enum": (4, True)}
SCALARS = set(INTS) | {"float", "double", "bool", "string", "char"}
STRUCTS = {**{n: dict.fromkeys(k, "float") for n, k in (("Vector2", "xy"), ("Vector3", "xyz"), ("Vector4", "xyzw"), ("Quaternion", "xyzw"), ("Color", "rgba"))},
           "Vector2Int": dict.fromkeys("xy", "int"), "Vector3Int": dict.fromkeys("xyz", "int"), "Color32": {"rgba": "uint"}, "LayerMask": {"m_Bits": "uint"},
           "Rect": dict.fromkeys(("x", "y", "width", "height"), "float")}
SPECIAL = {"AnimationCurve", "Gradient", "Bounds", "BoundsInt", "RectInt", "RectOffset", "GUIStyle", "Matrix4x4", "Hash128"}
NOT_SAVED = re.compile(r"^(?:[\w.]+\.)?(?:Dictionary|HashSet|Queue|Stack|LinkedList|SortedDictionary|SortedList|Action|Func|Tuple|Task|IEnumerable|IList|"
                       r"ICollection|IReadOnlyList|IDictionary|Nullable)\b|^(?:object|dynamic|DateTime|TimeSpan|decimal|Type)$|\[,|\]\[|^\(")


def canon(ftype):   # one name for the same saved type: System.Int32 = int, List<int> = int[]
    t = re.sub(r"\s", "", ftype)
    el, many = SavedFields.unwrap(t)
    base = el.split("<")[0].split(".")[-1] + el[len(el.split("<")[0]):]
    return ALIAS.get(base, base) + ("[]" if many else "")


class TypeData(SavedFields):
    def __init__(s, src, decl, bases, changed, old_classes, old_enums):   # changed: {(class, field): (type before, type now)}
        s.changed, s.old_classes, s.old_enums = changed, old_classes, old_enums
        names = {c for c, _ in changed}
        for ts in changed.values(): names |= {w for t in ts for w in re.findall(r"[A-Za-z_]\w*", t)} - SCALARS - set(STRUCTS) - set(ALIAS) - {"List", "System", "UnityEngine", "GameObject", "Transform"}
        super().__init__(src, decl, bases, names)

    def match(s, cls, name, ftype): return (cls, name) if (cls, name) in s.changed else None

    def component(s, cls, v, doc):
        return [(path, q, _portable(x, doc)) for q, path, _, x in s.raw(cls, v)]

    def override(s, key, ftype, rest, m, doc):
        ref = m.get("objectReference") or {}
        return Override(rest, _portable(ref, doc) if (S.guid_of(ref, doc.ext) or S.local_id(ref)) else str(m.get("value", "")))

    def kind(s, t):   # of one element: a scalar's name, "enum", "struct", "special", "class", "ref", "unsaved" or None (unknown)
        n = canon(t)
        if n in SCALARS: return n
        if n in STRUCTS: return "struct"
        if n in SPECIAL: return "special"
        if n.endswith("[]") or NOT_SAVED.search(t): return "unsaved"
        if n in s.all_enums or n in s.old_enums: return "enum"
        c = s.classes.get(n) or s.old_classes.get(n)
        if n in ("GameObject", "Object") or n in S.UNITY_BASES or S.UNITY_BASES & set(S.ancestry(n, s.bases)): return "ref"
        if c: return "class" if c.get("serializable") else "unsaved"
        return None

    def convert(s, old, new, x, text, doc, path="", depth=0):
        """-> [(path below the field, value before, "lost", "changed" or "unsure", what it becomes)] for saved values (not the
        empty ones) that the new type doesn't hold."""
        zero = _fields_module().is_zero
        if zero(x) or canon(old) == canon(new) or (isinstance(x, dict) and "rid" in x) or depth > 6: return []
        one = lambda verdict, now="": [(path, x, verdict, now)]
        (oe, om), (ne, nm) = SavedFields.unwrap(re.sub(r"\s", "", old)), SavedFields.unwrap(re.sub(r"\s", "", new))
        ok, nk = s.kind(oe), s.kind(ne)
        if nk == "unsaved": return one("lost")
        if om != nm: return one("lost")   # one value <-> a list
        if om:
            wo, wn = INTS.get(ok, (1 if ok == "bool" else 0,))[0], INTS.get(nk, (1 if nk == "bool" else 0,))[0]
            if text and wo and not isinstance(x, list):   # whole numbers are packed as hex in text files
                if not wn: return one("lost")
                if wo != wn: return one("unsure")
                x = _packed(x, wo)
            out = []
            for i, v in enumerate(x if isinstance(x, list) else []): out += s.convert(oe, ne, v, text, doc, f"{path}[{i}]", depth + 1)
            return out
        if ok is None and S.is_pptr(x): ok = "ref"
        if ok == "ref":
            if nk in SCALARS or nk in ("struct", "special", "class"): return one("lost")
            fit = s.fits(x, canon(ne), doc)
            return [] if fit else one("lost" if fit is False else "unsure")
        if nk == "ref": return one("lost")
        if ok is None or nk is None: return one("unsure")
        if ok in SCALARS and nk in SCALARS:
            verdict, now = _scalar(ok, nk, x, text)
            return one(verdict, now) if verdict else []
        if "special" in (ok, nk) or (ok in SCALARS) != (nk in SCALARS) or not isinstance(x, dict): return one("lost")
        if ok == nk == "struct":
            a, b = STRUCTS[canon(oe)], STRUCTS[canon(ne)]
            got = [(k, s.convert(a[k], b[k], v, text, doc, k, depth + 1) if k in b else [(k, v, "lost", "")]) for k, v in x.items() if k in a and not zero(v)]
            bad = [g for k, r in got for g in r]
            if not bad: return []
            if any(g[2] == "unsure" for g in bad): return one("unsure")
            whole = len(bad) == len(got) and all(g[2] == "lost" for g in bad)
            return one("lost") if whole else one("changed", "without " + ", ".join(g[0] for g in bad if g[2] == "lost") if any(g[2] == "lost" for g in bad) else "rounded down")
        if ok == nk == "class":   # another [Serializable] class: fields of the same name are kept
            had = {f[0]: f[1] for f in (s.old_classes.get(canon(oe)) or s.classes.get(canon(oe)) or {}).get("fields", [])}
            has = {n: t for _, n, t, _ in s.fields(canon(ne))}
            has.update({o: t for _, _, t, was in s.fields(canon(ne)) for o in was})
            out = []
            for k, v in x.items():
                if k not in had or zero(v): continue
                p = f"{path}.{k}" if path else k
                out += s.convert(had[k], has[k], v, text, doc, p, depth + 1) if k in has else [(p, v, "lost", "")]
            return out
        return one("lost")

    def fits(s, pp, want, doc):   # can a field of type `want` hold this reference? None: can't tell
        if want == "Object": return True
        g, i, got = pp.get("guid"), pp.get("m_PathID", 0), None
        d = doc
        if g:
            f = S.index().get(g, "")
            d = S.Doc.load(f) if f.endswith((".prefab", ".asset")) else None
            if f.endswith(".mat"): got = "Material"
            elif f.lower().endswith((".png", ".jpg", ".jpeg", ".tga", ".psd", ".tif", ".tiff", ".exr", ".hdr")): got = "Texture2D" if i == 2800000 else "Sprite"
            elif f.lower().endswith((".wav", ".mp3", ".ogg", ".aif", ".aiff")): got = "AudioClip"
        if d and i in d.obj:
            if d.is_stub(i): got = S.stub_class(d, i)
            else: got = d.comp_name(i)[0] if d.obj[i][0] == 114 else d.obj[i][1]
        if not got: return None
        up = S.ancestry(got, s.bases)
        in_scene = got not in ("Material", "Texture2D", "Sprite", "AudioClip") and "ScriptableObject" not in up
        if want == got or want in up: return True
        if want == "Component": return in_scene and got != "GameObject"
        if (want, got) in (("Transform", "RectTransform"), ("Texture", "Texture2D")): return True
        if "GameObject" in (want, got): return False
        if want in ("Collider", "Renderer", "Joint", "Collider2D", "Joint2D") and got.endswith(want): return True
        if want in ("Behaviour", "MonoBehaviour", "ScriptableObject"): return None if not up else False
        known = lambda n: n in s.decl or n in ("Transform", "RectTransform", "Rigidbody", "Rigidbody2D", "Camera", "Light", "AudioSource", "Animator", "Material",
                                               "Texture2D", "Sprite", "AudioClip", "Collider", "Renderer", "Collider2D")
        return False if known(want) and known(got) else None


class Override:   # what a prefab instance sets: the rest of the property path below the field, and its value
    def __init__(s, rest, value): s.rest, s.value = rest, value
    def __eq__(s, o): return isinstance(o, Override) and (s.rest, s.value) == (o.rest, o.value)


def _portable(x, doc):   # references by guid, so that versions of a binary file can be compared
    if S.is_pptr(x): return {"m_FileID": 0, "m_PathID": x.get("m_PathID", 0) or 0, "guid": S.guid_of(x, doc.ext)}
    if isinstance(x, dict): return {k: _portable(v, doc) for k, v in x.items()}
    if isinstance(x, list): return [_portable(v, doc) for v in x]
    return x


def _scalar(o, n, x, text):   # -> (None: kept, or "lost" / "changed" / "unsure", what it becomes)
    def number(v):
        try: return float(v)
        except (TypeError, ValueError): return None
    def whole(v):   # into a whole number type: too large or negative values wrap round
        w, signed = INTS[n]; v = int(v)
        if n == "enum": return None, ""
        m = v & ((1 << 8 * w) - 1)
        if signed and m >> (8 * w - 1): m -= 1 << 8 * w
        return (None, "") if m == v else ("changed", str(m))
    v = number(x)
    if text:   # a text file keeps "2.75"; the new type reads what it can of it
        if n == "string":
            if o in ("bool", "char", "enum"): return "changed", f'"{x if o != "bool" else int(v or 0)}"'
            return None, ""
        if v is None or v != v or abs(v) == math.inf: return "lost", ""
        if o == "string" and n in ("bool", "char"): return "unsure", ""
        if n in ("float", "double"): return None, ""
        if n == "bool": return (None, "") if int(v) else ("lost", "")
        if n == "char" or o == "char": return "unsure", ""
        if int(v) != v: return "changed", str(int(v))
        return whole(v)
    if "string" in (o, n): return "lost", ""
    if {o, n} == {"float", "double"}: return None, ""
    four = ("int", "uint", "enum")
    if o in four and n in INTS: return whole(v)
    if o in four and n in ("float", "bool"): return None, ""
    if (o, n) == ("bool", "int"): return None, ""
    if (o, n) in (("float", "int"), ("bool", "float"), ("long", "int")): return "lost", ""
    if o == "float" and n == "bool" and abs(v) < 1: return "lost", ""
    return "unsure", ""


def changed_types(st, staged, files_of, code):
    """-> ({(class, field): (type before, type now)}, {class: file}, key(), TypeData, what find_saved() found, unreadable files)"""
    F = _fields_module()
    old_cls, new_cls, where, old_enums = {}, {}, {}, set()
    for p, c in st.items():
        if not p.endswith(".cs"): continue
        for data, into in ((S.head_file(p) if c != "A" else None, old_cls), (S.target_file(p, staged) if c != "D" else None, new_cls)):
            if not data: continue
            t = data.decode("utf-8", "replace")
            try: cs = _classes(F.DIRECTIVE.sub("", t))[0]
            except Exception: continue
            for k, v in cs.items():
                F.merge_class(into, k, v)
                if into is new_cls: where.setdefault(k, p)
            if into is old_cls: old_enums |= {q.split(".")[-1] for q in enums_of(t)}
    changed = {}
    for c, v in old_cls.items():
        now = {f[0]: f[1] for f in new_cls.get(c, {}).get("fields", [])}
        for name, t, _, _ in v["fields"]:
            if name in now and canon(t) != canon(now[name]): changed[(c, name)] = (t, now[name])
    def key(k):   # Class.field:NewType, as `guard accept` takes it
        return k[0] + "." + re.sub(r"^<(.+)>k__BackingField$", r"\1", k[1]) + ":" + re.sub(r"\s", "", changed[k][1])
    accepted = S.accepted_now()
    changed = {k: v for k, v in changed.items() if key(k) not in accepted}
    if not changed: return {}, where, key, None, [], []
    src, decl, bases = code()
    decl = {**decl, **{c: where[c] for c, _ in changed if c in where}}   # the class that changed, not another one of its name
    D = TypeData(src, decl, bases, changed, old_cls, old_enums)
    found, unread = find_saved(D, st, staged, files_of(), decl)
    return changed, where, key, D, found, unread


def _still_old(x, now, old, new, doc, zero, saved):   # saved: was the file saved since the last commit?
    """Is a saved value still the one from before the type changed (or gone since), and not set again?"""
    if now is None or zero(now.value if isinstance(now, Override) else now): return True
    if now != x: return False
    # Unity rewrites a whole binary file with the new types, so 3 (int) where 3.0 (float) was is a new value; two sizes of whole
    # number look the same here
    if doc.binary and saved and not isinstance(x, Override):
        return type(now) is type(x) and not (canon(old) in INTS and canon(new) in INTS)
    return True


def type_checks(st, staged, files_of, code):
    """-> (problems, notes, waiting): values saved for fields whose type changed, that Unity drops or changes when it loads them."""
    changed, where, key, D, found, unread = changed_types(st, staged, files_of, code)
    if not changed: return [], [], []
    queued, waiting = pending_conversions(), []
    for k in sorted(changed):
        if key(k) in queued: waiting.append(f"`{key(k).split(':')[0]}` ({changed[k][0]} → {changed[k][1]}): its converted values wait for the Unity Editor, which writes them once the new code has compiled.")
    zero, hits = _fields_module().is_zero, {}   # (class, field) -> {verdict: [line]}
    for k, x, now, f, label, doc, _ in found:
        if key(k) in queued: continue
        old, new = changed[k]; text = not doc.binary
        if isinstance(x, Override): rows = _override_rows(D, old, new, x, text, doc)
        else: rows = D.convert(old, new, x, text, doc)
        for sub, v, verdict, becomes in rows:
            if not _still_old(x, now, old, new, doc, zero, f in st) or (verdict == "unsure" and (now != x or (f in st and isinstance(x, Override)))): continue   # set again since the commit
            tail = " (already saved without it)" if now != x else ""
            shown = _show(doc, v)
            line = f"`{f}`: {label}{'' if not sub or sub.startswith('[') else '.'}{sub} = {shown}" + (f" → {becomes}" if becomes else "") + tail
            hits.setdefault(k, {}).setdefault(verdict, []).append(line)
    problems, notes = [], []
    for k, by in sorted(hits.items()):
        old, new = changed[k]; name = key(k).split(":")[0]; lines = []
        for verdict, what in (("lost", "lost (the field comes up empty)"), ("changed", "changed")):
            ls = by.get(verdict)
            if not ls: continue
            g = [t for t, _ in S.group(ls)]
            lines.append(f"    - {len(ls)} saved value{'s' if len(ls) != 1 else ''} {what}, e.g. " + "; ".join(g[:3]) + (f"; …and {len(g) - 3} more" if len(g) > 3 else ""))
        if lines:
            problems.append(f"`{name}` (`{where.get(k[0])}`) changed type from `{old}` to `{new}`. Unity can't fit these saved values into the new type "
                            "and says nothing about it:\n" + "\n".join(lines)
                            + "\n  Carry them over: `bash .ai/bin/ai-log.sh fields convert`. Or keep the old field and add one with the new type and another name. "
                            f"If they can go: `bash .ai/bin/ai-log.sh guard accept '{key(k)}'`.")
        u = by.get("unsure")
        if u:
            g = [t for t, _ in S.group(u)]
            notes.append(f"`{name}` changed type from `{old}` to `{new}`; check in Unity that {'these values' if len(u) != 1 else 'this value'} survived: "
                         + "; ".join(g[:3]) + (f"; …and {len(g) - 3} more" if len(g) > 3 else ""))
    if unread:
        notes.append(f"{', '.join(f'`{key(k).split(chr(58))[0]}`' for k in sorted(changed)[:5])} changed type; values saved in these files couldn't be read, so check them: "
                     + ", ".join(f"`{f}`" for f in unread[:6]))
    return problems, notes, waiting


def _override_rows(D, old, new, x, text, doc):
    """convert() for a prefab override: a value as text, for the field or something inside it."""
    v, rest = x.value, x.rest
    if v in ("", "0") or rest.endswith("Array.size"): return []
    lost = [("", v, "lost", "")]
    while rest:
        (oe, om), (ne, nm) = SavedFields.unwrap(old), SavedFields.unwrap(new)
        if om != nm: return lost
        if om:
            m = re.match(r"Array\.data\[\d+\]\.?", rest)
            if not m: return []
            old, new, rest = oe, ne, rest[m.end():]; continue
        part, _, rest = rest.partition(".")
        a = STRUCTS.get(canon(old)) or {f[0]: f[1] for f in (D.old_classes.get(canon(old)) or D.classes.get(canon(old)) or {}).get("fields", [])}
        b = STRUCTS.get(canon(new)) or {n: t for _, n, t, _ in D.fields(canon(new))}
        if part not in a: return []
        if part not in b: return lost
        old, new = a[part], b[part]
    rows = D.convert(old, new, v, True, doc)
    if not rows and not text and not isinstance(v, dict) and D.convert(old, new, _num_or(v), False, doc): return [("", v, "unsure", "")]
    return rows


def _num_or(v):
    try: return float(v)
    except ValueError: return v


# ---------------------------------------------------------------- fields convert: carry the values over to the new type
NO = object()   # can't be converted


class Converter:
    """Turns a value saved with a field's old type into one for its new type (D: the TypeData that found it)."""

    def __init__(s, D): s.D, s.members = D, {}

    def enum(s, t):   # {member: number} of a project enum
        n = canon(t)
        if n not in s.members:
            s.members[n] = {}
            for q, f in s.D.all_enums.get(n, []):
                s.members[n] = {k: v for k, v in enums_of(s.D.src[f])[q]["members"].items() if v is not None}; break
        return s.members[n]

    def value(s, old, new, x, doc, node=None):   # node: the GameObject of the component, for references
        D = s.D
        if canon(old) == canon(new): return x
        (oe, om), (ne, nm) = SavedFields.unwrap(re.sub(r"\s", "", old)), SavedFields.unwrap(re.sub(r"\s", "", new))
        ok, nk = D.kind(oe), D.kind(ne)
        if om:
            w = INTS.get(ok, (1 if ok == "bool" else 0,))[0]
            items = x if isinstance(x, list) else _packed(x, w) if w else []
            if not nm: return s.value(oe, ne, items[0], doc, node) if len(items) == 1 else NO
            out = [s.value(oe, ne, v, doc, node) for v in items]
            return NO if any(v is NO for v in out) else out
        if nm:
            v = s.value(oe, ne, x, doc, node)
            return NO if v is NO else [v]
        if S.is_pptr(x): return s.reference(x, canon(ne), doc) if nk == "ref" or nk is None else NO
        if ok in SCALARS and nk in SCALARS: return s.scalar(oe, ne, ok, nk, x)
        if ok == nk == "struct" and isinstance(x, dict):
            a, b = STRUCTS[canon(oe)], STRUCTS[canon(ne)]
            if "Color32" in (canon(oe), canon(ne)) or "LayerMask" in (canon(oe), canon(ne)): return NO
            pairs = [(k, k) for k in b] if set(a) & set(b) else list(zip(a, b))
            return {n: (s.scalar(a[o], b[n], a[o], b[n], x.get(o, 0)) if o in a else 0) for o, n in pairs}
        if nk == "struct" and canon(ne) == "LayerMask" and ok in INTS: return {"m_Bits": int(x)}
        return NO

    def scalar(s, old, new, o, n, x):
        if o == "enum" and n == "string":
            return next((k for k, v in s.enum(old).items() if v == x), NO)
        if o == "string" and n == "enum":
            m = s.enum(new); t = str(x).strip()
            return next((v for k, v in m.items() if k.lower() == t.lower()), int(t) if re.fullmatch(r"-?\d+", t) else NO)
        if n == "string":
            if o == "bool": return "True" if x else "False"
            if o == "char": return chr(int(x))
            return f"{x:.9g}" if isinstance(x, float) else str(x)
        t = str(x).strip()
        if o == "string" and n == "bool" and t.lower() in ("true", "false"): return int(t.lower() == "true")
        try: v = float(t)
        except ValueError: return NO
        if v != v or abs(v) == math.inf: return NO
        if n in ("float", "double"): return v
        if n == "bool": return int(v != 0)
        v = int(math.floor(abs(v) + 0.5)) * (1 if v >= 0 else -1)   # to the nearest whole number, halves away from zero
        if n in INTS and n != "enum":
            w, signed = INTS[n]
            if not (-(1 << 8 * w - 1) if signed else 0) <= v < (1 << 8 * w - (1 if signed else 0)): return NO
        return v

    def reference(s, pp, want, doc):   # the same GameObject's object of the new type
        g, i = pp.get("guid"), pp.get("m_PathID", 0)
        f = S.index().get(g, "") if g else None
        d = doc if not g else S.Doc.load(f) if f.endswith(".prefab") else None
        if not d or i not in d.obj or d.is_stub(i): return NO
        node = d.node_of_obj(i)
        if not node or node[0] != "go": return NO
        if want == "GameObject": to = node[1]
        else:
            fit = [c for c in d.components(node) if s.D.fits({"m_FileID": 0, "m_PathID": c, "guid": None}, want, d)]
            if len(fit) != 1: return NO
            to = fit[0]
        return {"m_FileID": 0, "m_PathID": to, "guid": g}


def _yaml(v):   # a value as Unity writes it after "field: " in a text file, or None if it isn't a one-line value
    if isinstance(v, bool): return str(int(v))
    if isinstance(v, float): return f"{v:.9g}"
    if isinstance(v, int): return str(v)
    if isinstance(v, str):
        if v == "": return ""
        if re.fullmatch(r"[\w./][\w ./+-]*", v) and not v.endswith(" "): return v
        return None if "\n" in v or not v.isascii() else "'" + v.replace("'", "''") + "'"
    if S.is_pptr(v): return "{fileID: %d%s}" % (v["m_PathID"], f", guid: {v['guid']}, type: 3" if v.get("guid") else "")
    if isinstance(v, dict) and set(v) in VEC: return "{" + ", ".join(f"{k}: {_yaml(x)}" for k, x in v.items()) + "}"
    return None


def convert_fields(args):
    """`fields convert`: write the saved values that a field's new type would lose, converted to it. Simple values in text files at once,
    the rest through the Unity Editor, once the new code has compiled."""
    F = _fields_module(); F.ROOT = S.ROOT; F.STAGED = False
    if args:
        print("Usage: bash .ai/bin/ai-log.sh fields convert   (every field whose type changed since the last commit; leave one out with\n"
              "       guard accept '<Class.field:NewType>')"); return 2
    st = S.changes(False); S.accepted_now().clear(); S.accepted_now().update(S.live_guard_state().get("accept", []))
    changed, where, key, D, found, unread = changed_types(st, False, S.project_files, lambda: S.code_index(S.project_files()))
    if not changed: print("No serialized field changed its type since the last commit."); return 0
    C, text, jobs, left, zero = Converter(D), {}, {}, [], F.is_zero
    waiting = pending_conversions()
    for h in found:
        k, x, now, f, label, doc = h[:6]; pid, path = h[6]
        old, new = changed[k]; over = isinstance(x, Override)
        if key(k) in waiting: continue
        rows = _override_rows(D, old, new, x, not doc.binary, doc) if over else D.convert(old, new, x, not doc.binary, doc)
        if not rows or not _still_old(x, now, old, new, doc, zero, f in st): continue
        if over and f in st and all(r[2] == "unsure" for r in rows): continue   # written already: an override's text looks the same
        if over:
            v = NO if x.rest or isinstance(x.value, dict) else C.value(old, new, x.value if canon(old) == "string" else _num_or(x.value), doc)
        else: v = C.value(old, new, x, doc)
        one = NO if v is NO else _yaml(v)
        if v is NO or (over and one is None): left.append(f"`{f}`: {label} = {_show(doc, x.value if over else x)}"); continue
        if not over and k[1].startswith("<"): path = path[:len(path) - len(k[1]) + len("<>k__BackingField")] + k[1]   # an auto-property's field
        simple = "." not in path and "[" not in path if not over else True
        if not doc.binary and simple and one is not None and one is not NO and st.get(f) != "A":
            text.setdefault(f, []).append((pid, path, one, over))
        else: jobs.setdefault(f, []).append((k, pid, path, v, over))
    done = []
    for f, items in sorted(text.items()):
        n = _write_text(f, items)
        if n: done.append(f"{f} ({n} value{'s' if n != 1 else ''})")
    if jobs:
        keys = sorted({k for l in jobs.values() for k, *_ in l})
        top = {}
        for l in jobs.values():
            for k, pid, path, v, over in l: top.setdefault(k, set())
        values, overs = [], []
        for f, l in sorted(jobs.items()):
            for k, pid, path, v, over in l:
                if over:
                    i, g, t, pp = pid, path[0], path[1], path[2]
                    overs.append({"file": f, "prefab": g, "target": str(t), "from": pp, "to": pp, "set": _yaml_plain(v)})
                else: values.append({"file": f, "id": str(pid), "path": _unity_path(path), "value": F.to_json(v)})
        job = {"version": 1, "kind": "convert", "created": F.time.strftime("%Y-%m-%d %H:%M:%S"),
               "summary": ", ".join(f"{key(k).split(':')[0]} ({changed[k][0]} → {changed[k][1]})" for k in keys), "keys": [key(k) for k in keys],
               "types": [{**F.class_ref(S.ROOT, k[0], where[k[0]]), "field": k[1], "type": canon(changed[k][1])} for k in keys],
               "values": values, "overrides": overs, **F.job_stamp(S.ROOT, sorted(jobs))}
        os.makedirs(F.migrations_dir(), exist_ok=True)
        name = F.time.strftime("%Y%m%d-%H%M%S") + "-convert.json"
        F.write_atomic(os.path.join(F.migrations_dir(), name), F.json.dumps(job, indent=1).encode())
        print(f"Queued for Unity: {len(values) + len(overs)} value(s) in {len(jobs)} file(s). The Unity Editor writes them once the new code has compiled "
              "(open the project if it's closed; until then don't save these files in Unity, or the old values are gone from them).")
        olds = [f"`{f}` (Unity {v})" for f in sorted(jobs) for v in [F.upgrades(S.ROOT, (S.read_bytes(f) or b"")[:4096])] if v]
        if olds: print("Unity re-saves these in its current version, so their diff is large: " + ", ".join(olds[:12]) + (f" and {len(olds) - 12} more" if len(olds) > 12 else ""))
    if done:
        print("Converted saved values in:"); [print(f"  - {d}") for d in done]
        print("Name these files in your changelog entry.")
    if not jobs and not done and not left: print("Nothing to convert: every saved value fits the new type, or is converted already.")
    if left:
        print(f"Can't be converted ({len(left)}); set these by hand, or accept losing them with `guard accept`:")
        [print(f"  - {l}") for l in left[:20]]
        if len(left) > 20: print(f"  - …and {len(left) - 20} more")
    if unread: print("Couldn't be read, so check them in Unity: " + ", ".join(f"`{f}`" for f in unread[:10]))
    return 1 if left else 0


def _yaml_plain(v): return "" if v is None else (f"{v:.9g}" if isinstance(v, float) else str(int(v)) if isinstance(v, bool) else str(v))


def _unity_path(path):   # shots[0].tag -> shots.Array.data[0].tag
    return re.sub(r"\[(\d+)\]", r".Array.data[\1]", path)


def _write_text(f, items):
    """items: [(component id, field, value text, False)] or, for overrides, [(instance id, (guid, target id, path), value text, True)]"""
    F = _fields_module(); full = os.path.join(S.ROOT, f); data = open(full, "rb").read(); n = 0
    out, pos = [], 0
    for m in F._DOC.finditer(data):
        out.append(data[pos:m.start(4)]); body = m.group(4); pos = m.end(4)
        for pid, path, v, over in items:
            if pid != int(m.group(2)): continue
            if over:
                g, t, pp = path
                pat = (rb"(- target: \{fileID: " + str(t).encode() + rb", guid: " + g.encode() + rb"[^\n]*\n\s+propertyPath: "
                       + re.escape(pp.encode()) + rb"\r?\n\s+value:)[^\r\n]*")
                body, c = re.subn(pat, lambda x: x.group(1) + b" " + v.encode(), body); n += c
            else:
                b = F.yaml_block(body, path)
                if not b: continue
                end = b"\r\n" if body[b[0]:b[1]].endswith(b"\r\n") else b"\n"
                body = body[:b[0]] + b"  " + path.encode() + b": " + v.encode() + end + body[b[1]:]; n += 1
        out.append(body)
    out.append(data[pos:])
    if n: F.write_atomic(full, b"".join(out), S.ROOT)
    return n


def pending_conversions():   # {Class.field:NewType} queued for the Unity Editor
    F = _fields_module(); F.ROOT = S.ROOT; out = set()
    for f in F.pending_migrations():
        m = F.migration_info(f)
        if m.get("kind") == "convert": out |= set(m.get("keys", []))
    return out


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
