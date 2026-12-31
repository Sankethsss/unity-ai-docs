"""Read Unity scene, prefab and asset files: binary (serialized file format 15-23, with type trees) and text (YAML).

Shared by ai-unity-facts.py and ai-fields.py.
"""
import json, os, re, struct, subprocess, tempfile, time


# ================================================================ reading serialized Unity files
# Minimal reader for Unity scene/prefab files: binary (serialized file format 15-23, with type trees) and text.


_STRUCTS = {}


def _struct(fmt):
    st = _STRUCTS[fmt] = struct.Struct(fmt)
    return st


class Placed(str):   # a string of a binary object that knows where it is: `at`, the offset of its length in the object
    at = -1


class R:
    placed = False   # read strings as Placed (to rewrite them)

    def __init__(s, b, le=False):
        s.b, s.p, s.e = b, 0, "<" if le else ">"

    def u(s, fmt):
        st = _STRUCTS.get(s.e + fmt) or _struct(s.e + fmt)
        v = st.unpack_from(s.b, s.p)[0]
        s.p += st.size
        return v

    def cstr(s):
        i = s.b.index(b"\0", s.p)
        v = s.b[s.p:i].decode("utf-8", "replace")
        s.p = i + 1
        return v

    def align(s):
        s.p = (s.p + 3) & ~3


class Layout(R):   # a file's metadata, remembering where its type trees start and where it is padded to 4 bytes (for rename_fields)
    def __init__(s, b, le=False):
        super().__init__(b, le); s.trees, s.aligned = [], []

    def align(s):
        p = s.p; super().align(); s.aligned.append((p, s.p))


# ---------------------------------------------------------------- writing project files safely
WRITTEN = []   # project files written by this run, in order (named when a later write fails)


class WriteFailed(Exception):
    def __init__(s, path, err):
        super().__init__(f"{path}: {err}"); s.path, s.err = path, err


def write_atomic(path, data, root=None):
    """Write bytes so that a failure (full disk, a size limit, the process killed) leaves the old file whole: write a
    temporary file next to it, flush it to disk, then swap it in. Keeps the file's permissions, and a symlink keeps
    pointing to the same file. Raises WriteFailed (the file is then unchanged)."""
    real = os.path.realpath(path)
    tmp = None
    if os.path.exists(real) and not os.access(real, os.W_OK):   # read-only (e.g. not checked out): leave it alone
        raise WriteFailed(os.path.relpath(path, root) if root else path, "the file is read-only")
    stale = re.compile(r"\.%s\.[A-Za-z0-9_]{8}\.tmp$" % re.escape(os.path.basename(real)))
    try:
        for f in os.listdir(os.path.dirname(real) or "."):   # left by an earlier run that was killed before its swap
            if stale.match(f):
                try: os.remove(os.path.join(os.path.dirname(real), f))
                except OSError: pass
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real), prefix="." + os.path.basename(real) + ".", suffix=".tmp")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data); fh.flush(); os.fsync(fh.fileno())
        if os.path.exists(real): os.chmod(tmp, os.stat(real).st_mode & 0o7777)
        else:
            um = os.umask(0); os.umask(um); os.chmod(tmp, 0o666 & ~um)
        os.replace(tmp, real)
    except (OSError, ValueError) as e:
        if tmp:
            try: os.remove(tmp)
            except OSError: pass
        raise WriteFailed(os.path.relpath(path, root) if root else path, e.strerror if isinstance(e, OSError) and e.strerror else e)
    WRITTEN.append(os.path.relpath(path, root) if root else path)


def write_failed_message(e):
    done = [w for w in WRITTEN if w != e.path]
    return (f"Stopped: could not write `{e.path}` ({e.err}). That file is unchanged."
            + (" Already updated: " + ", ".join(f"`{w}`" for w in done) + "." if done else " Nothing else was changed.")
            + " Fix the cause (disk space, permissions) and run the command again: it only redoes what's still needed.")


# Unity's shared type-tree strings, in table order (a name offset with the high bit set points into this table)
COMMON_STRINGS = ('AABB|AnimationClip|AnimationCurve|AnimationState|Array|Base|BitField|bitset|bool|char|ColorRGBA|'
                  'Component|data|deque|double|dynamic_array|FastPropertyName|first|float|Font|GameObject|'
                  'Generic Mono|GradientNEW|GUID|GUIStyle|int|list|long long|map|Matrix4x4f|MdFour|MonoBehaviour|'
                  'MonoScript|m_ByteSize|m_Curve|m_EditorClassIdentifier|m_EditorHideFlags|m_Enabled|'
                  'm_ExtensionPtr|m_GameObject|m_Index|m_IsArray|m_IsStatic|m_MetaFlag|m_Name|m_ObjectHideFlags|'
                  'm_PrefabInternal|m_PrefabParentObject|m_Script|m_StaticEditorFlags|m_Type|m_Version|Object|pair|'
                  'PPtr<Component>|PPtr<GameObject>|PPtr<Material>|PPtr<MonoBehaviour>|PPtr<MonoScript>|'
                  'PPtr<Object>|PPtr<Prefab>|PPtr<Sprite>|PPtr<TextAsset>|PPtr<Texture>|PPtr<Texture2D>|'
                  'PPtr<Transform>|Prefab|Quaternionf|Rectf|RectInt|RectOffset|second|set|short|size|SInt16|SInt32|'
                  'SInt64|SInt8|staticvector|string|TextAsset|TextMesh|Texture|Texture2D|Transform|TypelessData|'
                  'UInt16|UInt32|UInt64|UInt8|unsigned int|unsigned long long|unsigned short|vector|Vector2f|'
                  'Vector3f|Vector4f|m_ScriptingClassIdentifier|Gradient|Type*|int2_storage|int3_storage|BoundsInt|'
                  'm_CorrespondingSourceObject|m_PrefabInstance|m_PrefabAsset|FileSize|Hash128|RenderingLayerMask').split("|")
COMMON_NAMES, _o = {}, 0
for _s in COMMON_STRINGS:
    COMMON_NAMES[_o] = _s; _o += len(_s) + 1


def _name(buf, off):
    if off & 0x80000000:
        return COMMON_NAMES.get(off & 0x7FFFFFFF, "?")
    i = buf.index(b"\0", off)
    return buf[off:i].decode("utf-8", "replace")


class Node:
    __slots__ = ("type", "name", "size", "flags", "kids", "array", "fn")

    def __init__(s, t, n, size, flags, array):
        s.type, s.name, s.size, s.flags, s.kids, s.array, s.fn = t, n, size, flags, [], array, None


_TREES = {}   # type trees already built, by their bytes: files of one project share most of them


def _read_tree(r, v):
    n, sl = r.u("i"), r.u("i")
    rec = 32 if v >= 19 else 24
    n = max(n, 0)
    table = r.b[r.p:r.p + n * rec]; r.p += n * rec
    if len(table) != n * rec: raise ValueError("type tree past the end of the file")
    buf = r.b[r.p:r.p + sl]; r.p += sl
    key = (r.e, rec, table, buf)
    root = _TREES.get(key)
    if root is not None: return root
    stack = []
    for row in struct.iter_unpack(r.e + ("HBBIIiiiQ" if rec == 32 else "HBBIIiii"), table):
        level, tflags, to, no, size, meta = row[1], row[2], row[3], row[4], row[5], row[7]
        node = Node(_name(buf, to), _name(buf, no), size, meta, bool(tflags & 1))
        while len(stack) > level: stack.pop()
        if stack: stack[-1].kids.append(node)
        else: root = node
        stack.append(node)
    if root is not None and len(_TREES) < 20000: _TREES[key] = root
    return root


PRIM = {"bool": "?", "char": "c", "SInt8": "b", "UInt8": "B", "SInt16": "h", "short": "h", "UInt16": "H",
        "unsigned short": "H", "int": "i", "SInt32": "i", "UInt32": "I", "unsigned int": "I", "Type*": "i",
        "float": "f", "double": "d", "SInt64": "q", "long long": "q", "UInt64": "Q", "unsigned long long": "Q",
        "FileSize": "Q"}


def read_value(r, node):
    """The value of one object (or field) laid out as `node` describes, read at r.p. Each node is turned into a reader
    function once (_compile); a run of fixed-size fields, or an array of them, is then read in one struct call."""
    f = node.fn
    if f is None or f[0] != r.e: f = _compile(node, r.e)
    return f[1](r)


def _array_of(node):
    return node if node.array else node.kids[0]


def _fixed(node, top=False):
    """(struct codes, how to build the value from the unpacked tuple) when the node is a primitive or a plain struct
    of them with no alignment inside (`top`: the node's own alignment, after it, is the caller's), else None."""
    if (node.flags & 0x4000 and not top) or node.type == "string": return None
    if node.type in PRIM:
        code = PRIM[node.type]
        return code, ["t[%d].decode('latin-1')" if code == "c" else "t[%d]"]
    if node.array or (node.kids and node.kids[0].array) or node.type in ("ReferencedObject", "TypelessData"):
        return None
    codes, parts = "", []
    for k in node.kids:
        sub = _fixed(k)
        if sub is None: return None
        codes += sub[0]; parts.append((k.name, sub[1]))
    return codes, parts


def _build_expr(spec, counter):
    if isinstance(spec, list) and spec and isinstance(spec[0], str):   # a primitive
        i = counter[0]; counter[0] += 1
        return spec[0] % i
    return "{" + ", ".join("%r: %s" % (name, _build_expr(sub, counter)) for name, sub in spec) + "}"


def _fixed_reader(node, e, top=False):
    """(struct, build(tuple) -> value) for a fixed node, or None."""
    fx = _fixed(node, top)
    if fx is None: return None
    codes, spec = fx
    build = eval("lambda t: " + _build_expr(spec, [0]), {})
    return _STRUCTS.get(e + codes) or _struct(e + codes), build


def _compile(node, e):
    al = node.flags & 0x4000
    if node.type == "string":
        def f(r):
            n = r.u("i"); v = r.b[r.p:r.p + n].decode("utf-8", "replace")
            if r.placed: v = Placed(v); v.at = r.p - 4
            r.p += n
            r.align(); return v
    elif node.type in PRIM:
        st = _STRUCTS.get(e + PRIM[node.type]) or _struct(e + PRIM[node.type])
        size, ch = st.size, node.type == "char"

        def f(r):
            v = st.unpack_from(r.b, r.p)[0]; r.p += size
            if ch: v = v.decode("latin-1")
            if al: r.align()
            return v
    elif node.array or (node.kids and node.kids[0].array):
        arr = _array_of(node)
        item = arr.kids[1]
        tail = arr is not node and arr.flags & 0x4000
        if item.type in ("UInt8", "char", "SInt8") and not item.kids:
            def items(r, n):
                v = r.b[r.p:r.p + n]; r.p += n; return v
        else:
            fx = _fixed_reader(item, e)
            if fx is not None and fx[0].size:
                st, build = fx
                size = st.size

                def items(r, n):
                    end = r.p + n * size
                    if end > len(r.b): raise ValueError("array past the end of the object")
                    v = [build(t) for t in st.iter_unpack(r.b[r.p:end])]; r.p = end; return v
            else:
                def items(r, n):
                    return [read_value(r, item) for _ in range(n)]

        def f(r):
            n = r.u("i")
            if n < 0 or n > 10_000_000: raise ValueError("bad array size")
            v = items(r, n)
            if tail: r.align()
            if al: r.align()
            return v
    elif node.type == "ReferencedObject":   # [SerializeReference] entry
        kids = node.kids

        def f(r):
            if getattr(r, "refs", None) is None:
                v = {k.name: read_value(r, k) for k in kids}
            else:
                v = {k.name: read_value(r, k) for k in kids if k.name != "data"}
                t = v.get("type") or {}
                tree = r.refs.get((t.get("class", ""), t.get("ns", ""), t.get("asm", "")))
                if tree is None and t.get("class"): raise ValueError("unknown [SerializeReference] class")
                v["data"] = read_value(r, tree) if tree is not None else {}
            if al: r.align()
            return v
    elif node.type == "TypelessData":
        def f(r):
            n = r.u("i"); v = r.b[r.p:r.p + n]; r.p += n
            if al: r.align()
            return v
    else:
        fx = _fixed_reader(node, e, top=True)
        if fx is None:   # a struct with strings, arrays or alignment inside: field by field
            kids = node.kids

            def f(r):
                v = {k.name: read_value(r, k) for k in kids}
                if al: r.align()
                return v
        else:
            st, build = fx
            size = st.size

            def f(r):
                v = build(st.unpack_from(r.b, r.p)); r.p += size
                if al: r.align()
                return v
    node.fn = (e, f)
    return node.fn


def guid_hex(b):
    return "".join("%x%x" % (c & 15, c >> 4) for c in b)


def parse(data, rows=None):
    """-> (externals [guid hex], objects [(pathID, classID, tree, bytes)], little-endian, {[SerializeReference]
    class: its type tree} or None) or None. Type trees are shared between files: don't change them.
    rows: a list that gets (path ID, where the object table holds the start, start, size, index of its type) of every
    object, and then (format version, where the objects' data begins, the metadata's Layout)."""
    h = R(data)
    msize, fsize, v, doff = h.u("I"), h.u("I"), h.u("I"), h.u("I")
    if v < 15 or v > 23: return None
    le = data[16] == 0
    h.p = 20
    if v >= 22:
        msize, fsize, doff = h.u("I"), h.u("q"), h.u("q"); h.u("q")
    r = R(data, le) if rows is None else Layout(data, le)
    r.p = h.p
    r.cstr(); r.u("i"); has_tree = r.u("?")
    if not has_tree: return None
    types = []
    for _ in range(r.u("i")):
        cid = r.u("i")
        if v >= 16: r.u("B")
        if v >= 17: r.u("h")
        if (v < 16 and cid < 0) or (v >= 16 and cid == 114): r.p += 16
        r.p += 16
        if rows is not None: r.trees.append(r.p)
        tree = _read_tree(r, v)
        if v >= 21: k = r.u("i"); r.p += 4 * k
        types.append((cid, tree))
    objs = []
    for _ in range(r.u("i")):
        r.align(); pid = r.u("q"); at = r.p
        start = r.u("q") if v >= 22 else r.u("I")
        size = r.u("I"); ti = r.u("i")
        if v < 17:
            cid = r.u("H"); r.u("h")
            if v >= 15: r.u("B")
            ti = next((n for n, (c, t) in enumerate(types) if c == ti), None)
            tree = types[ti][1] if ti is not None else None
        else:
            cid, tree = types[ti]
        if rows is not None: rows.append((pid, at, start, size, ti))
        if tree is not None:
            objs.append((pid, cid, tree, data[doff + start: doff + start + size]))
    if rows is not None: rows.append((v, doff, r))
    for _ in range(r.u("i")):
        r.u("i"); r.align(); r.u("q")
    ext = []
    for _ in range(r.u("i")):
        r.cstr(); g = r.b[r.p:r.p + 16]; r.p += 16; r.u("i"); r.cstr()
        ext.append(guid_hex(g))
    refs = None
    if v >= 20:   # [SerializeReference] data: the layout of each class it holds
        try:
            found = {}
            for _ in range(r.u("i")):
                r.u("i"); r.u("B"); r.u("h")
                r.p += 32   # script id and type hash (a reference type always has both)
                tree = _read_tree(r, v)
                if v >= 21: found[(r.cstr(), r.cstr(), r.cstr())] = tree
            refs = found   # read_value finds them through the reader (R.refs)
        except Exception:
            pass
    return ext, objs, le, refs


def objects(data):
    """-> (externals [guid hex], [(pathID, classID, type name, dict or None)]), read through each type tree."""
    res = parse(data)
    if not res: return None
    ext, objs, le, refs = res
    out = []
    for pid, cid, tree, b in objs:
        try:
            rd = R(b, le); rd.refs = refs
            out.append((pid, cid, tree.type, read_value(rd, tree)))
        except Exception:
            out.append((pid, cid, tree.type, None))
    return ext, out


def _rebuild(data, rows, le, new):
    """The file with some objects' bytes replaced ({path ID: bytes}), or None if its layout isn't one this understands.
    Only the objects' places and sizes and the file's length change; the type information stays as it is."""
    e = "<" if le else ">"
    (v, doff, _), rows = rows[-1], sorted(rows[:-1], key=lambda x: x[2])
    if not rows or len({pid for pid, *_ in rows}) != len(rows): return None
    size_at = (24, ">q") if v >= 22 else (4, ">I")
    if struct.unpack_from(size_at[1], data, size_at[0])[0] != len(data): return None
    for step in (16, 8, 4):   # objects start at multiples of this (it depends on the Unity version)
        end = 0
        for _, _, start, size, _ in rows:
            if start != -(-end // step) * step: break
            end = start + size
        else: break
    else: return None
    head, body, end = bytearray(data[:doff]), bytearray(), 0
    for pid, at, start, size, _ in rows:
        gap = data[doff + end:doff + start]
        if any(gap): return None   # something this doesn't know lies between two objects
        end = start + size
        b = new.get(pid, data[doff + start:doff + end])
        body += bytes(-len(body) % step)
        struct.pack_into(e + ("qI" if v >= 22 else "II"), head, at, len(body), len(b)); body += b
    out = head + body + data[doff + end:]
    struct.pack_into(size_at[1], out, size_at[0], len(out))
    return bytes(out)


def rewrite_strings(data, pick):
    """Change strings inside a binary scene, prefab or asset. pick(objects) gets the objects as objects() gives them, with
    strings that know their place, and returns [(path ID, the string, its new text)]. -> the new file, the same data when
    nothing was picked, or None when it can't be done safely: the file is written only if rebuilding it unchanged gives
    the same bytes, and if the result reads back with those strings changed and nothing else."""
    rows = []
    try:
        res = parse(data, rows)
        if not res: return None
        ext, objs, le, refs = res
        vals = []
        for pid, cid, tree, b in objs:
            rd = R(b, le); rd.refs = refs; rd.placed = True
            try: vals.append((pid, cid, tree.type, read_value(rd, tree)))
            except Exception: vals.append((pid, cid, tree.type, None))
        todo = {}
        for pid, s, text in pick(ext, vals): todo.setdefault(pid, {})[s.at] = text
        if not todo: return data
        if _rebuild(data, rows, le, {}) != data: return None
        e, new = "<" if le else ">", {}
        for pid, cid, tree, b in objs:
            if pid not in todo: continue
            out, last = b"", 0
            for at, text in sorted(todo[pid].items()):
                n = struct.unpack_from(e + "i", b, at)[0]; t = text.encode("utf-8")
                out += b[last:at] + struct.pack(e + "i", len(t)) + t + bytes(-len(t) % 4)
                last = at + 4 + n + (-n % 4)
            new[pid] = out + b[last:]
        done = _rebuild(data, rows, le, new)
        back = objects(done) if done else None
        if not back or back[0] != ext or len(back[1]) != len(vals): return None

        def want(v, t):   # the value with the new strings in
            if isinstance(v, Placed): return t.get(v.at, str(v))
            if isinstance(v, dict): return {k: want(x, t) for k, x in v.items()}
            if isinstance(v, list): return [want(x, t) for x in v]
            return v
        for (pid, cid, typ, v), (pid2, cid2, typ2, v2) in zip(vals, back[1]):
            if (pid, cid, typ) != (pid2, cid2, typ2) or repr(want(v, todo.get(pid, {}))) != repr(v2): return None
        return done
    except (ValueError, IndexError, KeyError, struct.error, RecursionError):
        return None


def _rename_in_tree(data, at, v, e, renames):
    """One type tree with some of the type's own fields renamed ({old: new}) -> (its new bytes, where it ended)."""
    rec = 32 if v >= 19 else 24
    n, sl = struct.unpack_from(e + "ii", data, at)
    begin = at + 8 + n * rec
    table, buf = bytearray(data[at + 8:begin]), data[begin:begin + sl]
    for old, new in renames.items():
        rows = range(0, n * rec, rec)
        offs = {i + k: struct.unpack_from(e + "I", table, i + k)[0] for i in rows for k in (4, 8)}   # type names, field names
        for i in rows:
            if table[i + 2] != 1 or _name(buf, offs[i + 8]) != old: continue   # level 1: a field of the script itself
            o, common = offs[i + 8], next((c for c, s in COMMON_NAMES.items() if s == new), None)
            if common is not None: struct.pack_into(e + "I", table, i + 8, common | 0x80000000)
            elif o & 0x80000000 or sum(x == o for x in offs.values()) > 1:   # others use this text too: add a new one
                struct.pack_into(e + "I", table, i + 8, len(buf)); buf += new.encode("utf-8") + b"\0"
            else:
                end = buf.index(b"\0", o); t = new.encode("utf-8")
                buf = buf[:o] + t + buf[end:]
                for w, x in offs.items():
                    if not x & 0x80000000 and x > o: struct.pack_into(e + "I", table, w, x + len(t) - (end - o))
            break
    return struct.pack(e + "ii", n, len(buf)) + bytes(table) + buf, begin + sl


def _new_metadata(data, layout, v, doff, e, trees):
    """The file with some type trees replaced ({index of the type: bytes, where the old one ended}). Everything after them
    in the metadata moves, and the objects' data only when the room before it isn't enough."""
    head = 48 if v >= 22 else 20
    msize = struct.unpack_from(">I", data, 20 if v >= 22 else 0)[0]
    end = head + msize
    if end > doff or any(data[end:doff]): return None
    cuts = sorted([(p, q, None) for p, q in layout.aligned] + [(layout.trees[t], q, b) for t, (b, q) in trees.items()])
    out, last = bytearray(data[:head]), head
    for p, q, new in cuts:
        if p < last or q > end: return None
        out += data[last:p]
        if new is None:
            if any(data[p:q]): return None
            out += bytes(-len(out) % 4)
        else: out += new
        last = q
    out += data[last:end]
    size = len(out) - head
    at = doff if len(out) <= doff else doff + -(-(len(out) - doff) // 16) * 16
    out += bytes(at - len(out)) + data[doff:]
    if v >= 22: struct.pack_into(">Iqq", out, 20, size, len(out), at)
    else: struct.pack_into(">II", out, 0, size, len(out)); struct.pack_into(">I", out, 12, at)
    return bytes(out)


def rename_fields(data, guids, renames):
    """Rename fields of the scripts with these guids in a binary scene, prefab or asset, by changing the names in the
    file's own description of them: the values, and the Unity version it was saved with, stay as they are. -> the new
    file, the same data when it has none of those fields, or None when it can't be done safely (as rewrite_strings())."""
    rows = []
    try:
        res = parse(data, rows)
        if not res: return None
        ext, objs, le, refs = res
        v, doff, layout = rows[-1]
        e, kind = "<" if le else ">", {pid: ti for pid, _, _, _, ti in rows[:-1]}
        vals = []
        for pid, cid, tree, b in objs:
            rd = R(b, le); rd.refs = refs
            try: vals.append((pid, cid, tree.type, read_value(rd, tree)))
            except Exception: vals.append((pid, cid, tree.type, None))
        mine, others = {}, set()
        for (pid, cid, tree, _), (_, _, _, val) in zip(objs, vals):
            if cid != 114: continue
            ms = val.get("m_Script") if val else None
            f = ms.get("m_FileID", 0) if ms else 0
            if ms and 0 < f <= len(ext) and ext[f - 1] in guids: mine[kind[pid]] = tree
            else: others.add(kind[pid])
        todo = {}
        for ti, tree in mine.items():
            names = [k.name for k in tree.kids]
            ren = {o: n for o, n in renames.items() if o in names}
            if not ren: continue
            if ti in others or any(n in names for n in ren.values()) or len(set(names)) != len(names): return None
            todo[ti] = ren
        if not todo: return data
        same = {ti: _rename_in_tree(data, layout.trees[ti], v, e, {}) for ti in todo}
        if _new_metadata(data, layout, v, doff, e, same) != data: return None
        done = _new_metadata(data, layout, v, doff, e, {ti: _rename_in_tree(data, layout.trees[ti], v, e, ren) for ti, ren in todo.items()})
        back = objects(done) if done else None
        if not back or back[0] != ext or len(back[1]) != len(vals): return None
        for (pid, cid, typ, val), (pid2, cid2, typ2, val2) in zip(vals, back[1]):
            ren = todo.get(kind[pid])
            if ren and val is None: return None
            if ren: val = {ren.get(k, k): x for k, x in val.items()}
            if (pid, cid, typ) != (pid2, cid2, typ2) or repr(val) != repr(val2): return None
        return done
    except (ValueError, IndexError, KeyError, struct.error, RecursionError):
        return None


# ---------------------------------------------------------------- text (YAML) scenes and prefabs
_DOC = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n(.*?)(?=^--- !u!|\Z)", re.S | re.M)
_REF = re.compile(r"\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}))?")


_HEAD = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n", re.M)   # an object's first line (as in _DOC)
_BOUND = re.compile(r"^--- !u!", re.M)   # where an object can start (and the one before it ends)
_INT = re.compile(r"-?(?:0|[1-9]\d*)")   # "0100000002000000" is a packed list (enums, ints), not a number
_FLOAT = re.compile(r"-?\d*\.\d+(e[-+]?\d+)?")
_TOP = re.compile(r"^  (\w+):(?: (.*))?$")
_TOP_ANY = re.compile(r"^  \w")
_MOD_TARGET = re.compile(r"^\s*- target: (.*)$")
_MOD_FIELD = re.compile(r"^\s+(propertyPath|value): ?(.*)$")


def _docs(text):
    """_DOC.findall(text), without its lazy scan to the next object at every character: the objects' first lines
    are found once, and each body runs to the next line starting with "--- !u!" (or the end)."""
    bounds = [m.start() for m in _BOUND.finditer(text)]
    out = []
    for n, b in enumerate(bounds):
        h = _HEAD.match(text, b)
        if not h: continue
        end = h.end()
        k = n + 1
        while k < len(bounds) and bounds[k] < end: k += 1
        out.append((h.group(1), h.group(2), h.group(3) or "", text[end:bounds[k] if k < len(bounds) else len(text)]))
    return out


def _yaml_scalar(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"": return v[1:-1]
    if _INT.fullmatch(v): return int(v)
    if _FLOAT.fullmatch(v): return float(v)
    return v


def yaml_objects(text):
    """Same shape as objects(): externals list + (pathID, classID, type, dict). PPtrs keep a 'guid' key instead of a
    file index, and '__refs' lists every reference to another asset as (field path, guid)."""
    out = []
    for cid, pid, stripped, body in _docs(text):
        if stripped: continue
        d = {"__refs": _yaml_refs(body)}
        typ = body.split("\n", 1)[0].strip().rstrip(":")
        lines = body.split("\n")[1:]
        for i, line in enumerate(lines):
            if line[:2] != "  " or line[2:3] == " ": continue   # deeper lines (most of a scene) can't be a field
            m = _TOP.match(line)
            if not m: continue
            k, v = m.group(1), m.group(2)
            if v is None:
                nxt = lines[i + 1] if i + 1 < len(lines) else ""
                if not nxt.startswith(("   ", "  - ")):
                    d[k] = ""; continue   # "field:" with nothing after it is an empty string
                if k == "m_Modification" or k == "m_Modifications":
                    mods, cur = [], None
                    for l2 in lines[i + 1:]:
                        if _TOP_ANY.match(l2): break
                        t = _MOD_TARGET.match(l2)
                        if t:
                            r = _REF.search(t.group(1)); cur = {"target": {"m_PathID": int(r.group(1)) if r else 0}}
                            mods.append(cur); continue
                        f = _MOD_FIELD.match(l2)
                        if f and cur is not None: cur[f.group(1)] = str(_yaml_scalar(f.group(2)))
                    d["m_Modification"] = {"m_Modifications": mods}
                continue
            r = _REF.match(v)
            if r:
                d[k] = {"m_FileID": 0, "m_PathID": int(r.group(1)), "guid": r.group(2)}
            else:
                d[k] = _yaml_scalar(v)
        out.append((int(pid), int(cid), typ, d))
    return [], out


_GREF = re.compile(r"\{fileID: -?\d+, guid: ([0-9a-f]{32})")
_AREF = re.compile(r"^ *(?:- )?m_AssetGUID: ([0-9a-f]{32})\s*$")


_KEY = re.compile(r"^( *)(- )?(\w[\w ]*?):( |$)")


def _yaml_refs(body):
    """[(field path, guid)] of every reference to another asset in one YAML object. Only the lines that hold a guid
    are looked at closely: the field path is rebuilt from the keys above them with less indentation (big scenes and
    prefabs have few such lines among many)."""
    if "guid: " not in body and "m_AssetGUID: " not in body: return []
    lines = body.split("\n")[1:]
    out = []
    for i, line in enumerate(lines):
        if "guid: " not in line and "GUID: " not in line: continue
        refs = [g.group(1) for g in _GREF.finditer(line)]
        a = _AREF.match(line)
        if not refs and not a: continue
        keys, limit = [], None   # the keys still "open" at line i: each with less indentation than the ones below it
        for j in range(i, -1, -1):
            m = _KEY.match(lines[j])
            if not m: continue
            ind = len(m.group(1)) + (2 if m.group(2) else 0)
            if limit is None or ind < limit:
                keys.append(m.group(3)); limit = ind
                if ind == 0: break
        keys.reverse()
        for g in refs: out.append((".".join(keys), g))
        if a: out.append((".".join(keys[:-1]), a.group(1)))   # an Addressables AssetReference
    return out


# ---------------------------------------------------------------- field values of project components
BASE_KEYS = {"m_ObjectHideFlags", "m_PrefabParentObject", "m_PrefabInternal", "m_CorrespondingSourceObject",
             "m_PrefabInstance", "m_PrefabAsset", "m_GameObject", "m_Enabled", "m_EditorHideFlags", "m_Script",
             "m_Name", "m_EditorClassIdentifier", "__refs"}
BUILTIN_GUID = re.compile(r"^0{16}[0-9a-f]0{15}$")   # Unity's built-in resources (default sprites, shaders, ...)
# The old UnityEngine.UI.dll (Unity 4.6 to 2019.1): Unity maps references to it onto the UI package when it loads them
REMAPPED_GUIDS = {"f70555f144d8491a825f0804e09c671c", "f5f67c52d1564df4a8936ccd202a3bd8"}
# Unity's UI and TextMesh Pro components keep these script guids in every version, so they can be named even when
# Library/PackageCache isn't there (a project Unity hasn't opened on this machine, or CI)
KNOWN_PACKAGE_SCRIPTS = {
    "fe87c0e1cc204ed48ad3b37840f39efc": "Image", "1344c3c82d62a2a41a3576d8abb8e3ea": "RawImage",
    "4e29b1a8efbd4b44bb3f3716e73f07ff": "Button", "5f7201a12d95ffc409449d95f23cf332": "Text",
    "9085046f02f69544eb97fd06b6048fe2": "Toggle", "67db9e8f0e2ae9c40bc1e2b64352a6b4": "Slider",
    "2a4db7a114972834c8e4117be1d82ba3": "Scrollbar", "1aa08ab6e0800fa44ae55d278d1423e3": "ScrollRect",
    "d199490a83bb2b844b9695cbf13b01ef": "InputField", "0d0b652f32a2cc243917e4028fa0f046": "Dropdown",
    "31a19414c41e5ae4aae2af33fee712f6": "Mask", "3312d7739989d2b4e91e6319e9a96d76": "RectMask2D",
    "e19747de3f5aca642ab2be37e372fb86": "Outline", "cfabb0440166ab443bba8876756fdfa9": "Shadow",
    "0cd44c1031e13a943bb63640046fad76": "CanvasScaler", "dc42784cf147c0c48a680349fa168899": "GraphicRaycaster",
    "76c392e42b5098c458856cdf6ecaaaa1": "EventSystem", "4f231c4fb786f3946a6b90b886c48677": "StandaloneInputModule",
    "30649d3a9faa99c48a7b1166b86bf2a0": "HorizontalLayoutGroup", "59f8146938fff824cb5fd77236b75775": "VerticalLayoutGroup",
    "8a8695521f0d02e499659fee002a26c2": "GridLayoutGroup", "3245ec927659c4140ac4f8d17403cc18": "ContentSizeFitter",
    "306cc8c2b49d7114eaa3623786fc2126": "LayoutElement", "86710e43de46f6f4bac7c8e50813a599": "AspectRatioFitter",
    "f4688fdb7df04437aeb418b961361dc5": "TextMeshProUGUI", "9541d86e2fd84c1d9990edf0852d74ab": "TextMeshPro",
    "2da0c512f12947e489f739169773d7ca": "TMP_InputField", "7b743370ac3e4ec2a1668f5455a8ef8a": "TMP_Dropdown",
}
OLD_UI = {-765806418: "Image", 708705254: "Text", 1392445389: "Button", -1862395651: "EventTrigger"}   # its class IDs


def _asset_refs(v, path, out):  # every (field path, guid) of an Addressables AssetReference in a binary object's value
    if isinstance(v, dict):
        g = v.get("m_AssetGUID")
        if isinstance(g, str) and re.fullmatch(r"[0-9a-f]{32}", g): out.append((path, g)); return
        for k, x in v.items(): _asset_refs(x, f"{path}.{k}" if path else k, out)
    elif isinstance(v, list):
        for x in v: _asset_refs(x, path, out)


def _pptrs(v, path, out):  # every (field path, PPtr) inside a binary object's value
    if isinstance(v, dict):
        if len(v) == 2 and "m_FileID" in v and "m_PathID" in v:
            out.append((path, v)); return
        for k, x in v.items(): _pptrs(x, f"{path}.{k}" if path else k, out)
    elif isinstance(v, list):
        for x in v: _pptrs(x, path, out)


def component_fields(data, known=None, deleted=None):
    """-> (components [(object path, script guid, {field: simple value})], prefab overrides [(prefab guid, propertyPath, value)],
    problems [(where, kind, component, field, guid, saved field names)]: missing scripts (kind "script") and references
    to assets that no longer exist ("ref", "prefab", "override"). known: {guid: asset path} of every asset; None checks only for empty script slots."""
    res = yaml_objects(data.decode("utf-8", "replace")) if data[:5] == b"%YAML" else objects(data)
    if not res: return None
    ext, objs = res
    def guid_of(pp):
        if not isinstance(pp, dict): return None
        if pp.get("guid"): return pp["guid"]
        fid = pp.get("m_FileID", 0)
        return ext[fid - 1] if 0 < fid <= len(ext) else None
    by = {pid: (cid, v) for pid, cid, t, v in objs if v is not None}
    go_name = {pid: v.get("m_Name", "") for pid, (cid, v) in by.items() if cid == 1}
    go_tf = {}; tf_parent = {}
    for pid, (cid, v) in by.items():
        if cid in (4, 224):
            g = v.get("m_GameObject", {}).get("m_PathID"); go_tf[g] = pid
            tf_parent[pid] = v.get("m_Father", {}).get("m_PathID", 0)
    def path(g):
        names, t, seen = [go_name.get(g, "?")], go_tf.get(g), set()
        while t and tf_parent.get(t) and t not in seen:
            seen.add(t); t = tf_parent[t]
            pg = next((k for k, x in go_tf.items() if x == t), None)
            if pg is None: break
            names.append(go_name.get(pg, "?"))
        return "/".join(reversed(names))
    comps, overrides = [], []
    for pid, (cid, v) in by.items():
        if cid == 114:
            g = guid_of(v.get("m_Script"))
            if not g: continue
            fields = {k: x for k, x in v.items() if k not in BASE_KEYS and isinstance(x, (str, int, float, bool))}
            comps.append((path(v.get("m_GameObject", {}).get("m_PathID")), g, fields))
        elif cid == 1001:
            src = guid_of(v.get("m_SourcePrefab") or v.get("m_ParentPrefab"))
            for m in v.get("m_Modification", {}).get("m_Modifications", []) or []:
                if isinstance(m, dict) and m.get("propertyPath"):
                    overrides.append((src, m["propertyPath"], m.get("value", "")))
    problems = []   # (object path, kind, component, field, guid, saved field names)
    gone = lambda g: (known is not None and g not in known and not BUILTIN_GUID.match(g) and g not in REMAPPED_GUIDS) \
        or bool(deleted and g in deleted)   # deleted: guids of project assets deleted in git history (known without Library/)
    bad = {i + 1 for i, g in enumerate(ext) if gone(g)}
    types = {pid: t for pid, cid, t, v in objs}
    def prefab_name(src):
        return os.path.basename(known[src])[:-7] if known and src in known else "a prefab"
    def instance_name(stub):   # an object that stands in for one inside a nested prefab instance
        v = by.get(stub, (0, {}))[1] or {}
        inst = by.get((v.get("m_PrefabInstance") or v.get("m_PrefabInternal") or {}).get("m_PathID"), (0, {}))[1] or {}
        return f"an object of the `{prefab_name(guid_of(inst.get('m_SourcePrefab') or inst.get('m_ParentPrefab')))}` instance"
    for pid, cid, t, v in objs:
        if v is None or t == "EditorExtension": continue   # EditorExtension: a stand-in for an object of a nested prefab
        go = v.get("m_GameObject", {}).get("m_PathID") if isinstance(v.get("m_GameObject"), dict) else None
        if go in go_name and types.get(go) != "EditorExtension": where = f"`{path(go)}`"
        elif go and go in by: where = instance_name(go)
        elif go: where = "an object of a nested prefab instance"   # text files leave out those stand-in objects
        elif cid == 1: where = f"`{path(pid)}`"
        else: where = ""
        sg = guid_of(v.get("m_Script")) if cid == 114 else None
        comp = os.path.splitext(os.path.basename(known[sg]))[0] if known and sg in known else t
        if sg in REMAPPED_GUIDS: comp = OLD_UI.get(v["m_Script"].get("m_PathID"), "UI component")
        if cid == 114 and isinstance(v.get("m_Script"), dict) and (not sg or gone(sg)):
            saved = tuple(sorted(k for k in v if k not in BASE_KEYS and not k.startswith("m_")))
            problems.append((where, "script", "", "", sg or "", saved))
        if cid == 1001:
            src = guid_of(v.get("m_SourcePrefab") or v.get("m_ParentPrefab"))
            where = f"the `{prefab_name(src)}` prefab instance"
        refs = v.get("__refs") if "__refs" in v else None
        if refs is None:
            found = []
            if bad: _pptrs(v, "", found)
            refs = [(f, ext[pp["m_FileID"] - 1]) for f, pp in found if pp["m_FileID"] in bad]
            if known is not None: _asset_refs(v, "", refs)
        for f, g in refs:
            if not gone(g) or f == "m_Script" or f.startswith("m_Modification.m_Modifications.target"): continue
            if cid == 1001 and f in ("m_SourcePrefab", "m_ParentPrefab"): problems.append((where, "prefab", "", "", g, ()))
            elif cid == 1001: problems.append((where, "override", "", "", g, ()))
            else: problems.append((where, "ref", comp, f, g, ()))
    return comps, overrides, sorted(set(problems), key=lambda x: (x[1] != "script", x[0], x[2], x[3], x[4]))


# ---------------------------------------------------------------- whole objects from text (YAML) files
# yaml_objects() above keeps only top-level simple fields; yaml_full() keeps everything (nested maps, lists, UnityEvent
# calls), in the same shape as objects() for binary files. Unity writes a small, regular YAML subset.
def _flow(s, i=0):
    """Parse a flow value ({a: 1, b: {c: 2}}, [x, y] or a scalar) starting at s[i] -> (value, next index)."""
    while i < len(s) and s[i] == " ": i += 1
    if i < len(s) and s[i] == "{":
        d, i = {}, i + 1
        while True:
            while i < len(s) and s[i] in " ,": i += 1
            if i >= len(s) or s[i] == "}": return _pptr(d), i + 1
            j = s.index(":", i); k = s[i:j].strip()
            if k == "guid":   # keep it text: an all-digit guid must not become a number
                e = j + 1
                while e < len(s) and s[e] not in ",}": e += 1
                d[k], i = s[j + 1:e].strip(), e
            else:
                v, i = _flow(s, j + 1); d[k] = v
    if i < len(s) and s[i] == "[":
        out, i = [], i + 1
        while True:
            while i < len(s) and s[i] in " ,": i += 1
            if i >= len(s) or s[i] == "]": return out, i + 1
            v, i = _flow(s, i); out.append(v)
    if i < len(s) and s[i] in "'\"":
        q, j = s[i], i + 1
        while j < len(s):
            if s[j] == q and not (q == "'" and s[j + 1:j + 2] == "'"): break
            j += 2 if (q == "'" and s[j] == "'") else 1
        return s[i + 1:j].replace("''", "'") if q == "'" else s[i + 1:j], j + 1
    j = i
    while j < len(s) and s[j] not in ",}]": j += 1
    return _yaml_scalar(s[i:j]), j


def _pptr(d):
    if "fileID" in d:
        return {"m_FileID": 0, "m_PathID": int(d["fileID"]) if str(d["fileID"]).lstrip("-").isdigit() else 0,
                "guid": d.get("guid")}
    return d


def _value(text):
    text = text.strip()
    if text[:1] in "{[": return _flow(text)[0]
    if text[:1] in "'\"": return _flow(text)[0]
    return _yaml_scalar(text)


def _block(lines, i, ind):
    """Parse the block (map or list) whose lines start at lines[i] with indentation ind -> (value, next i)."""
    if i < len(lines) and lines[i][1].startswith("- "):
        out = []
        while i < len(lines) and lines[i][0] == ind and lines[i][1].startswith("- "):
            rest = lines[i][1][2:]
            if re.match(r"^[\w\[\]. ]+:( |$)", rest) and not rest.startswith("{"):
                lines[i] = (ind + 2, rest)            # "- key: v" starts a map one level in
                v, i = _block(lines, i, ind + 2)
            else:
                v, i = _value(rest), i + 1
                while i < len(lines) and lines[i][0] > ind: i += 1
            out.append(v)
        return out, i
    d = {}
    while i < len(lines) and lines[i][0] == ind and not lines[i][1].startswith("- "):
        m = re.match(r"^([^:]+?):(?: (.*))?$", lines[i][1], re.S)   # (a joined quoted value can hold line breaks)
        if not m: i += 1; continue
        k, rest = m.group(1).strip(), m.group(2)
        i += 1
        if rest is None or rest == "":
            if i < len(lines) and (lines[i][0] > ind or (lines[i][0] == ind and lines[i][1].startswith("- "))):
                d[k], i = _block(lines, i, lines[i][0])
            else:
                d[k] = ""
        else:
            parts = [rest]
            while i < len(lines) and lines[i][0] > ind:   # a plain or quoted scalar wrapped onto more lines
                parts.append(lines[i][1]); i += 1
            d[k] = _value(" ".join(parts))
    return d, i


def _open_quote(line):
    """The quote character if the line's value starts a quoted string that doesn't end on this line, else None."""
    t = line.strip()
    if t.startswith("- "): t = t[2:]
    m = re.match(r"^[^'\"{\[][^:]*?: (.*)$", t)
    v = (m.group(1) if m else t).strip()
    if not v or v[0] not in "'\"": return None
    inner = v[1:].replace("''", "") if v[0] == "'" else re.sub(r'\\.', "", v[1:])
    return None if v[0] in inner else v[0]


def _join_quoted(rows):
    """A quoted string that spans lines (a value with line breaks: Unity writes the rest at any indentation, even
    column 0) is joined onto its first line, so indentation can't end the block early."""
    out, buf, q, nl = [], None, None, False
    for l in rows:
        if buf is not None:   # YAML folding: a line break inside the string is a space, an empty line a line break
            t2 = l.strip()
            if not t2: buf += "\n"; nl = True; continue
            buf += ("" if nl else " ") + t2; nl = False
            t = l.replace("''", "") if q == "'" else re.sub(r'\\.', "", l)
            if q in t: out.append(buf); buf = None
            continue
        q = _open_quote(l)
        if q: buf, nl = l, False
        else: out.append(l)
    if buf is not None: out.append(buf)
    return out


_DOC_ALL = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?[^\n]*\n(.*?)(?=^--- !u!|\Z)", re.S | re.M)


def yaml_full(text):
    """-> ([], [(pathID, classID, type name, dict)]): every object of a text scene, prefab or asset, whole. PPtrs are
    {"m_FileID": 0, "m_PathID": id, "guid": g or None}. Stripped objects (stand-ins for objects of a prefab instance)
    are included, with "__stripped": True."""
    out = []
    for cid, pid, stripped, body in _docs(text):   # as _DOC_ALL.findall(text), faster
        rows = body.split("\n")
        typ = rows[0].strip().rstrip(":")
        # "- " (an empty string in a list) must stay a list item once stripped
        lines = [(len(l) - len(l.lstrip(" ")), "- " if l.strip() == "-" else l.strip()) for l in _join_quoted(rows[1:]) if l.strip()]
        try:
            d = _block(lines, 0, lines[0][0])[0] if lines else {}
        except Exception:
            d = {}
        if not isinstance(d, dict): d = {}
        if stripped: d["__stripped"] = True
        out.append((int(pid), int(cid), typ, d))
    return [], out


def read_objects(data):
    """objects() for binary files, yaml_full() for text ones; None if unreadable."""
    if data[:5] == b"%YAML" or data[:1] == b"%":
        return yaml_full(data.decode("utf-8", "replace"))
    try:
        return objects(data)
    except Exception:
        return None


def guid_of(pp, ext):
    """The asset guid a PPtr points to, or None for a reference inside the same file (or no reference)."""
    if not isinstance(pp, dict): return None
    if pp.get("guid"): return pp["guid"]
    fid = pp.get("m_FileID", 0)
    return ext[fid - 1] if isinstance(fid, int) and 0 < fid <= len(ext) else None


def is_pptr(v):
    return isinstance(v, dict) and "m_PathID" in v and "m_FileID" in v and len(v) <= 3


# ---------------------------------------------------------------- the Input System
# An .inputactions file is JSON: maps of actions, their bindings, and control schemes. Code finds actions and maps by
# name ("Jump", "Player/Jump", "Player"); PlayerInput keeps its default map and control scheme by name, and with
# "Send Messages" or "Broadcast Messages" it calls On<Action> on the object's scripts (On + the action's name as a type
# name). Renaming an action keeps its id, so references to it survive, but none of those names do.
PLAYER_INPUT_BEHAVIORS = {0: "Send Messages", 1: "Broadcast Messages", 2: "Invoke Unity Events", 3: "Invoke C# Events"}


def input_actions(data):
    """-> {"maps": [(map name, [(action name, type)])], "schemes": [control scheme names]}, or None if unreadable."""
    if not data: return None
    try:
        j = json.loads(to_utf8(data).decode("utf-8", "replace") if isinstance(data, bytes) else data)
    except ValueError:
        return None
    if not isinstance(j, dict) or not isinstance(j.get("maps", []), list): return None
    maps = []
    for m in j.get("maps") or []:
        if not isinstance(m, dict) or not isinstance(m.get("name"), str): continue
        acts = [(a["name"], str(a.get("type") or "")) for a in m.get("actions") or []
                if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"]]
        maps.append((m["name"], acts))
    schemes = [c["name"] for c in j.get("controlSchemes") or [] if isinstance(c, dict) and isinstance(c.get("name"), str)]
    return {"maps": maps, "schemes": schemes}


def input_names(info):
    """{name: kind} code can find in an .inputactions file: "action" (Jump), "path" (Player/Jump), "map", "scheme"."""
    out = {}
    if not info: return out
    for s in info["schemes"]: out[s] = "scheme"
    for m, acts in info["maps"]:
        for a, _ in acts:
            out.setdefault(a, "action"); out[m + "/" + a] = "path"
    for m, _ in info["maps"]: out[m] = "map"
    return out


def input_message(action):
    """The method PlayerInput calls for an action with Send or Broadcast Messages: "On" + the name as the Input System
    makes a C# type name of it (a leading digit gets "_", only letters, digits and _ are kept, the first letter is
    capitalised): "Jump" -> OnJump, "Primary Fire" -> OnPrimaryFire, "primary fire" -> OnPrimaryfire."""
    n = "_" + action if action[:1].isdigit() else action
    n = "".join(c for c in n if c.isalnum() or c == "_")
    if n[:1].islower(): n = n[0].upper() + n[1:]
    return "On" + n


def player_inputs(data):
    """[[actions asset guid or "", behavior number, default map, default control scheme, object name]] of the PlayerInput
    components in a scene or prefab (text or binary): components with its fields, whatever their script guid."""
    if not data or b"m_NotificationBehavior" not in data: return []
    try: res = read_objects(data)
    except Exception: res = None
    if not res: return []
    ext, objs = res
    names = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
    out = []
    for pid, cid, t, v in objs:
        if not isinstance(v, dict) or "m_NotificationBehavior" not in v or "m_Actions" not in v: continue
        go = v.get("m_GameObject")
        b = v.get("m_NotificationBehavior")
        out.append([guid_of(v.get("m_Actions"), ext) or "", b if isinstance(b, int) else -1,
                    str(v.get("m_DefaultActionMap") or ""), str(v.get("m_DefaultControlScheme") or ""),
                    str(names.get(go.get("m_PathID") if isinstance(go, dict) else None, "") or "")])
    return sorted(out)


# ---------------------------------------------------------------- Timeline signals
def _short_cls(t):   # "Game.Fx+Inner, Assembly-CSharp" -> "Inner"
    return re.split(r"[.+]", str(t or "").split(",")[0].strip())[-1]


def _calls(ev):   # ["Class.Method"] of one UnityEvent's saved calls
    pc = ev.get("m_PersistentCalls") if isinstance(ev, dict) else None
    out = []
    for c in (pc or {}).get("m_Calls") or [] if isinstance(pc, dict) else []:
        if isinstance(c, dict) and c.get("m_MethodName"):
            out.append((_short_cls(c.get("m_TargetAssemblyTypeName")) or "?") + "." + str(c["m_MethodName"]))
    return out


def signal_parts(data, objs=None):
    """-> ([[signal guid, ["Class.Method"], object name]] of SignalReceiver reactions, [[signal guid, time]] of the
    SignalEmitter markers in a timeline). Read by their fields, text or binary."""
    if not data or (b"m_Signals" not in data and b"m_EmitOnce" not in data): return [], []
    try: res = objs or read_objects(data)
    except Exception: res = None
    if not res: return [], []
    ext, objs = res
    names = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
    recv, emit = [], []
    for pid, cid, t, v in objs:
        if not isinstance(v, dict): continue
        ev = v.get("m_Events")
        if isinstance(ev, dict) and isinstance(ev.get("m_Signals"), list):
            go = v.get("m_GameObject")
            obj = str(names.get(go.get("m_PathID") if isinstance(go, dict) else None, "") or "")
            evs = ev.get("m_Events") if isinstance(ev.get("m_Events"), list) else []
            for i, sig in enumerate(ev["m_Signals"]):
                recv.append([guid_of(sig, ext) or "", _calls(evs[i]) if i < len(evs) else [], obj])
        if "m_EmitOnce" in v and "m_Asset" in v and "m_Time" in v:
            t_ = v.get("m_Time")
            emit.append([guid_of(v.get("m_Asset"), ext) or "", round(t_, 3) if isinstance(t_, (int, float)) else 0])
    return sorted(recv), sorted(emit)


# ---------------------------------------------------------------- UI Toolkit
_UXML_TAG = re.compile(r"<([A-Za-z_][\w:.]*)\b([^<>]*?)/?>", re.S)
_UXML_ATTR = re.compile(r"\b(name|class)\s*=\s*\"([^\"]*)\"")


def uxml_names(data):
    """-> (element names, class names) in a .uxml file (Q("name") and Q(className: "c") find these). Templates and
    styles aren't elements."""
    text = to_utf8(data).decode("utf-8", "replace") if isinstance(data, bytes) else (data or "")
    names, classes = set(), set()
    for tag, attrs in _UXML_TAG.findall(text):
        if tag.split(":")[-1].split(".")[-1] in ("Template", "Style", "UXML", "AttributeOverrides"): continue
        for k, v in _UXML_ATTR.findall(attrs):
            if k == "name" and v: names.add(v)
            elif k == "class": classes |= set(v.split())
    return names, classes


def ui_documents(data, objs=None):
    """[[.uxml guid, object name]] of the UIDocument components in a scene or prefab."""
    if not data or b"m_PanelSettings" not in data: return []
    try: res = objs or read_objects(data)
    except Exception: res = None
    if not res: return []
    ext, objs = res
    names = {pid: v.get("m_Name", "") for pid, cid, t, v in objs if cid == 1 and isinstance(v, dict)}
    out = []
    for pid, cid, t, v in objs:
        if isinstance(v, dict) and "m_PanelSettings" in v and "m_SourceAsset" in v:
            go = v.get("m_GameObject")
            out.append([guid_of(v.get("m_SourceAsset"), ext) or "",
                        str(names.get(go.get("m_PathID") if isinstance(go, dict) else None, "") or "")])
    return sorted(out)


# ---------------------------------------------------------------- Visual Scripting
_VS_MEMBER = re.compile(rb'"member"\s*:\s*\{')
_VS_TYPE = re.compile(rb'"type"\s*:\s*"([\w.+`]+)"')   # a unit that names only a class (Expose, Literal)


def graph_members(data):
    """[[class, member]] that Visual Scripting graphs saved in this file (script and state graph assets, or graphs
    embedded in a scene or prefab) call or read: each unit's "member" (name and target type, saved as JSON). A class that
    a unit names without a member has "" as the member."""
    if not data or b"Unity.VisualScripting." not in data and b'"member"' not in data: return []
    out = {(_short_cls(t.decode()), "") for t in _VS_TYPE.findall(data)
           if not re.match(rb"(?:System|UnityEngine|UnityEditor|Unity)\.", t)}
    for m in _VS_MEMBER.finditer(data):
        i, depth, j = m.end() - 1, 0, m.end() - 1
        while j < len(data) and j - i < 4000:
            c = data[j:j + 1]
            if c == b"{": depth += 1
            elif c == b"}":
                depth -= 1
                if depth == 0: break
            elif c == b'"':   # skip a JSON string
                j += 1
                while j < len(data) and data[j:j + 1] != b'"':
                    j += 2 if data[j:j + 1] == b"\\" else 1
            j += 1
        try: d = json.loads(data[i:j + 1].decode("utf-8", "replace").replace("''", "'"))
        except ValueError: continue
        if isinstance(d, dict) and isinstance(d.get("name"), str) and d["name"]:
            t = d.get("targetType") or d.get("targetTypeName") or ""
            if isinstance(t, str) and t: out.add((_short_cls(t), d["name"]))
    return sorted([list(x) for x in out])


# ---------------------------------------------------------------- Localization string and asset tables
def loc_tables(data):
    """-> (table collection name, [keys]) of a Localization table's shared data asset, or None."""
    if not data or b"m_TableCollectionName" not in data: return None
    try: res = read_objects(data)
    except Exception: res = None
    if not res: return None
    for pid, cid, t, v in res[1]:
        if isinstance(v, dict) and "m_TableCollectionName" in v and isinstance(v.get("m_Entries"), list):
            keys = [str(e.get("m_Key")) for e in v["m_Entries"] if isinstance(e, dict) and e.get("m_Key") not in (None, "")]
            return str(v.get("m_TableCollectionName") or ""), keys
    return None


# ---------------------------------------------------------------- names kept in settings: Addressables, tags and layers
BUILTIN_TAGS = {"Untagged", "Respawn", "Finish", "EditorOnly", "MainCamera", "Player", "GameController"}


def addr_entries(data):
    """[(asset guid, address, [labels])] of an Addressables group asset, or None if it isn't one."""
    if not data or b"m_SerializeEntries" not in data: return None
    try: res = read_objects(data)
    except Exception: res = None
    if not res: return None
    for pid, cid, t, v in res[1]:
        if isinstance(v, dict) and isinstance(v.get("m_SerializeEntries"), list):
            return [(str(e.get("m_GUID") or ""), str(e.get("m_Address") or ""),
                     [str(l) for l in e.get("m_SerializedLabels") or [] if l not in (None, "")])
                    for e in v["m_SerializeEntries"] if isinstance(e, dict)]
    return None


def addr_label_table(data):
    """The labels defined in AddressableAssetSettings (m_LabelTable), or None."""
    if not data or b"m_LabelTable" not in data: return None
    try: res = read_objects(data)
    except Exception: res = None
    for pid, cid, t, v in (res or ([], []))[1]:
        if isinstance(v, dict) and isinstance(v.get("m_LabelTable"), dict):
            return [str(l) for l in v["m_LabelTable"].get("m_LabelNames") or [] if l not in (None, "")]
    return None


def tag_manager(data):
    """{"tags": [...], "layers": [32 names, "" for unnamed], "sorting": [(name, uniqueID)]} of
    ProjectSettings/TagManager.asset, or None."""
    if not data: return None
    try: res = read_objects(data)
    except Exception: res = None
    for pid, cid, t, v in (res or ([], []))[1]:
        if isinstance(v, dict) and ("tags" in v or "layers" in v):
            tags = [str(x) for x in v.get("tags") or [] if x not in (None, "")]
            layers = ["" if x is None else str(x) for x in v.get("layers") or []]
            sorting = [(str(x.get("name") or ""), x.get("uniqueID")) for x in v.get("m_SortingLayers") or [] if isinstance(x, dict)]
            return {"tags": tags, "layers": layers, "sorting": sorting}
    return None


def file_key(st):
    """What the caches in .ai/.state/ know a file by: size, modification time and change time. The change time can't be
    set, so a file replaced by one with the same size and time (a restored backup) is read again too."""
    return f"{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


# ---------------------------------------------------------------- every asset's guid
_assets = {}


_deleted = {}


def deleted_assets(root):
    """{guid: path} of project assets whose .meta was deleted in git history (one git log; cached per HEAD). Works
    without Library/: a reference to one of these guids points to an asset that is gone, not to a package."""
    if root in _deleted: return _deleted[root]
    out = {}
    try:
        head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip()
        cache = os.path.join(root, ".ai", ".state", "deleted-guids.tsv")
        try:
            lines = open(cache, encoding="utf-8").read().split("\n")
            if head and lines[0] == head:
                out = dict(l.split("\t", 1) for l in lines[1:] if "\t" in l)
                _deleted[root] = out; return out
        except OSError:
            pass
        log = subprocess.run(["git", "-C", root, "log", "--diff-filter=D", "--no-renames", "--relative", "--format=", "-p",
                              "--", "Assets/*.meta"], capture_output=True, text=True, timeout=60, errors="replace").stdout
        cur = None
        for line in log.split("\n"):
            if line.startswith("--- "):   # "--- a/path" (a tab after a path with spaces; quoted with C escapes if unusual)
                p = line[4:].rstrip("\t")
                if p.startswith('"') and p.endswith('"'):
                    p = p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
                cur = p[2:-5] if p.startswith("a/") and p.endswith(".meta") else None
            elif cur and line.startswith("-guid: "): out.setdefault(line[7:].strip(), cur)
        if head and os.path.isdir(os.path.join(root, ".ai")):
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            open(cache, "w", encoding="utf-8").write(head + "\n" + "\n".join(f"{g}\t{p}" for g, p in out.items()))
    except (OSError, subprocess.SubprocessError):
        pass
    _deleted[root] = out
    return out


def to_utf8(data):
    """C# files can be saved as UTF-16 (Visual Studio does it on Windows): -> the same text as UTF-8 bytes."""
    if not data: return data
    if data[:3] == b"\xef\xbb\xbf": return data[3:]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"): return data.decode("utf-16", "replace").encode("utf-8")
    if len(data) > 3 and data[1:2] == b"\x00" and data[3:4] == b"\x00" and data[:1] != b"\x00":
        return data.decode("utf-16-le", "replace").encode("utf-8")
    return data


def read_code(path):
    """A C# file as text, whatever its encoding (UTF-8, UTF-8 with BOM, UTF-16)."""
    with open(path, "rb") as fh: return to_utf8(fh.read()).decode("utf-8", "replace")


def config_value(root, key, default=""):
    """KEY=value from .ai/config; the last line wins."""
    v = default
    try:
        for line in open(os.path.join(root, ".ai", "config"), errors="ignore"):
            if line.startswith(key + "="): v = line.split("=", 1)[1].strip().strip("\"'") or default
    except OSError:
        pass
    return v


# Third-party folders (their scripts/prefabs aren't reported as the project's): a folder with one of these names
# right under Assets/ or one level down, any case ("Third Party Assets", "Plugins", "Vendor", "UniWebView", ...).
# Keep in step with THIRD_PARTY_RE in ai-log.sh. Add more in .ai/config: THIRD_PARTY=Assets/Shared Audio,SomeSdk
THIRD_PARTY_NAMES = (r"plugins|third[ _-]?party[^/]*|vendors?|asset ?store[^/]*|samples|textmesh ?pro|"
                     r"googlemobileads|uniwebview|externaldependencymanager|levelplay|ironsource|maxsdk|"
                     r"unity-logs-viewer|demigiant|firebase|facebooksdk|applovin|appsflyer|playmaker|dotween[^/]*|gleyplugins")
_TP = {}


def third_party_re(root):
    if root not in _TP:
        pats = [r"Assets/(?:[^/]+/)?(?:%s)/" % THIRD_PARTY_NAMES]
        for x in config_value(root, "THIRD_PARTY").split(","):
            x = x.strip().strip("/")
            if x: pats.append(re.escape(x) + "/" if x.startswith("Assets/") else r"Assets/(?:[^/]+/)*" + re.escape(x) + "/")
        _TP[root] = re.compile("^(?:" + "|".join(pats) + ")", re.I)
    return _TP[root]


def is_third_party(root, p):
    return bool(third_party_re(root).match(p))


_VENDOR_KINDS = [   # what an Asset Store pack or SDK ships with, as (kind, test on a lower-case file or folder name)
    ("readme", lambda n: "readme" in n),
    ("license", lambda n: re.search(r"licen[cs]e|eula|third[ _-]?party[ _-]?notices", n) is not None),
    ("changelog", lambda n: re.search(r"change ?log|release ?notes|version ?history", n) is not None),
    ("docs", lambda n: "documentation" in n or "manual" in n or n in ("docs", "doc")),
    ("pdf", lambda n: n.endswith(".pdf")),
    ("samples", lambda n: n in ("demo", "demos", "example", "examples", "sample", "samples", "demo scenes", "example scenes")),
    ("about", lambda n: n == "about"),
    ("version", lambda n: re.search(r"\bv?\d+\.\d+\.\d+\b", n) is not None),
    ("dll", lambda n: n.endswith(".dll")),
]


def _company(root):
    try:
        m = re.search(r"^  companyName: (.+)$", open(os.path.join(root, "ProjectSettings", "ProjectSettings.asset"), errors="ignore").read(), re.M)
        return m.group(1).strip().lower() if m else ""
    except OSError:
        return ""


def _others_copyright(root, rel_dir, sample=20):
    """Most scripts in the folder start with someone else's copyright line (not the project's company): vendor code."""
    files = []
    for d, _, fs in os.walk(os.path.join(root, rel_dir)):
        files += [os.path.join(d, f) for f in fs if f.endswith(".cs")]
        if len(files) >= sample: break
    if len(files) < 3: return False
    company, hits = _company(root), 0
    generic = ("games", "game", "studio", "studios", "digital", "interactive", "entertainment", "the", "inc", "llc", "ltd", "gmbh")
    words = [w for w in re.findall(r"[a-z]{3,}", company) if w not in generic] or ([company.strip()] if company.strip() else [])
    for p in files[:sample]:
        try: head = read_code(p)[:600].lower()
        except OSError: continue
        m = re.search(r"(?:copyright|\(c\)|©)[^\n]*", head)
        if m and not any(w in m.group(0) for w in words): hits += 1
    return hits >= 0.8 * min(len(files), sample)


def vendor_folders(root):
    """Folders right under Assets/ (or one level down) that look like Asset Store packs or SDKs, and aren't already
    third-party: two kinds of signs in the folder itself (a readme, license, changelog, documentation, a PDF, a Demo,
    Examples or About folder, a version number in a file name, a DLL), or a readme/docs with its own Editor folder, or
    a reverse-domain name (com.company.tool). install.sh puts them in THIRD_PARTY= in .ai/config."""
    out = []
    def look(rel_dir, depth):
        full = os.path.join(root, rel_dir)
        try: names = [n for n in os.listdir(full) if not n.endswith(".meta") and not n.startswith(".")]
        except OSError: return
        if depth > 0 and not is_third_party(root, rel_dir + "/"):
            low = [n.lower() for n in names]
            kinds = {k for k, test in _VENDOR_KINDS for n in low if test(n)}
            base = os.path.basename(rel_dir)
            if len(kinds) >= 2 or (kinds & {"readme", "docs", "pdf", "license"} and "editor" in low) \
                    or re.fullmatch(r"[a-z][a-z0-9]*(\.[a-z0-9_-]+){1,3}", base) or _others_copyright(root, rel_dir) \
                    or (kinds == {"samples"} and len(names) == 1):   # nothing but a pack's Examples / Demo folder
                out.append(rel_dir); return
        if depth < 2:
            for n in sorted(names):
                if os.path.isdir(os.path.join(full, n)) and not is_third_party(root, f"{rel_dir}/{n}/"):
                    look(f"{rel_dir}/{n}", depth + 1)
    if os.path.isdir(os.path.join(root, "Assets")): look("Assets", 0)
    return out


_pkg_dirs = {}


def package_cache_dir(root):
    """Library/PackageCache of the project, or, in a git worktree that Unity never opened (no Library/), the one of
    the main checkout: the same packages, so package scripts and assets still get their names. None if neither."""
    if root in _pkg_dirs: return _pkg_dirs[root]
    d = os.path.join(root, "Library", "PackageCache")
    if not os.path.isdir(d):
        d = None
        try:
            common = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                    capture_output=True, text=True, timeout=10).stdout.strip()
            main = os.path.dirname(common) if common.endswith(os.sep + ".git") else ""
            if main and os.path.realpath(main) != os.path.realpath(root) and \
                    os.path.isdir(os.path.join(main, "Library", "PackageCache")):
                d = os.path.join(main, "Library", "PackageCache")
        except (OSError, subprocess.SubprocessError):
            pass
    _pkg_dirs[root] = d
    return d


_filling = {}   # {root: Library/PackageCache was changing while it was read}


def _still_filling(cache_dir):
    """Whether Library/PackageCache changed in the last minute: Unity (or a copy) may still be adding files to it, and
    an asset that isn't there yet would look deleted. AI_DOCS_PACKAGES_SETTLE: seconds without a change to wait for."""
    try: wait = float(os.environ.get("AI_DOCS_PACKAGES_SETTLE", "60"))
    except ValueError: wait = 60.0
    now = time.time(); newest = 0
    for d, _, _ in os.walk(cache_dir):
        try: st = os.stat(d)
        except OSError: return True
        newest = max([newest] + [t for t in (st.st_ctime, st.st_mtime) if t <= now + 1])   # a date in the future says nothing
    return now - newest < wait


def packages_known(root):
    """Whether an unknown guid is really missing: all package assets are known (or the project has no packages)."""
    if package_cache_dir(root) is None: return not os.path.exists(os.path.join(root, "Packages", "manifest.json"))
    asset_index(root)
    return not _filling.get(root)


def asset_index(root):   # once per process (the combined checks share it)
    if root not in _assets: _assets[root] = _asset_index(root)
    return _assets[root]


def _asset_index(root):
    """{guid: project-relative path} of every asset in Assets/, embedded packages and Library/PackageCache.

    Package guids are cached in .ai/.state/package-guids.txt (keyed by the PackageCache folder names), and the guid
    of each project .meta file in .ai/.state/meta-guids.tsv (keyed by its size and modification time), so a second
    run only stats the files instead of reading 1000s of them."""
    rel = lambda p: os.path.relpath(p, root).replace(os.sep, "/")
    out = {}
    state = os.path.join(root, ".ai", ".state")
    can_cache = os.path.isdir(os.path.join(root, ".ai"))

    def read_guid(full):
        try:
            m = re.search(r"guid: ([0-9a-f]{32})", open(full, errors="ignore").read(512))
        except OSError:
            return None
        return m.group(1) if m else None

    def scan(top, cache=None, seen=None):
        found = []   # (path, size:mtime or None, guid if cached else None), in walk order
        for d, dirs, files in os.walk(top):
            for f in files:
                if not f.endswith(".meta"): continue
                full = os.path.join(d, f)
                r = rel(full)
                if cache is None:
                    found.append((r, None, None))
                else:
                    try: st = os.stat(full)
                    except OSError: continue
                    key = file_key(st)
                    hit = cache.get(r)
                    found.append((r, key, hit[1] if hit and hit[0] == key else None))
        todo = [r for r, key, g in found if g is None]
        read = {}
        if len(todo) > 50:   # many to read (a first run): a few threads, as opening a file releases Python's lock
            try:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    read = dict(zip(todo, pool.map(read_guid, [os.path.join(root, r) for r in todo])))
            except (ImportError, RuntimeError):
                read = {}
        for r, key, g in found:
            if g is None:
                g = read[r] if r in read else read_guid(os.path.join(root, r))
            if seen is not None: seen[r] = (key, g or "")
            if g: out[g] = r[:-5]

    cache_dir = package_cache_dir(root)
    if cache_dir:
        borrowed = os.path.dirname(os.path.dirname(cache_dir))   # the project the cache belongs to
        sig = "complete|" + "|".join(sorted(os.listdir(cache_dir)))   # "complete": older kits could save a partial list
        cache_file = os.path.join(state, "package-guids.txt")
        pkg = {}
        try:
            lines = open(cache_file, errors="ignore").read().split("\n")
            if lines[0] == sig:
                pkg = dict(l.split(" ", 1) for l in lines[1:] if " " in l)
        except OSError:
            pass
        if not pkg:
            scan(cache_dir); pkg = {g: os.path.relpath(os.path.join(root, p), borrowed).replace(os.sep, "/")
                                    for g, p in out.items()}
            _filling[root] = _still_filling(cache_dir)   # looked at after reading, so a change meanwhile counts too
            if can_cache and not _filling[root]:
                try:
                    os.makedirs(state, exist_ok=True)
                    tmp = cache_file + f".{os.getpid()}"
                    with open(tmp, "w") as fh: fh.write(sig + "\n" + "\n".join(f"{g} {p}" for g, p in pkg.items()))
                    os.replace(tmp, cache_file)
                except OSError:
                    pass
        out.update(pkg)
    pk = os.path.join(root, "Packages")
    for d in (os.listdir(pk) if os.path.isdir(pk) else []):
        if os.path.isdir(os.path.join(pk, d)): scan(os.path.join(pk, d))

    meta_file = os.path.join(state, "meta-guids.tsv")
    cache, seen = {}, {}
    if can_cache:
        try:
            for line in open(meta_file, encoding="utf-8", errors="ignore"):
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 3: cache[parts[0]] = (parts[1], parts[2])
        except OSError:
            pass
    scan(os.path.join(root, "Assets"), cache, seen)
    if can_cache and seen != cache:
        try:
            os.makedirs(state, exist_ok=True)
            tmp = meta_file + f".{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh:
                for r, (key, g) in seen.items(): fh.write(f"{r}\t{key}\t{g}\n")
            os.replace(tmp, meta_file)
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- files from git, many at once
class GitFiles:
    """Reads files from git ("HEAD:./path", ":./path" for the index) through one `git cat-file --batch` process,
    instead of starting `git show` for each file."""

    def __init__(s, root):
        s.root, s.proc, s.cache = root, None, {}

    def get(s, spec):
        if spec in s.cache: return s.cache[spec]
        data = None
        try:
            if s.proc is None:
                s.proc = subprocess.Popen(["git", "-C", s.root, "cat-file", "--batch"], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            s.proc.stdin.write(spec.encode("utf-8") + b"\n"); s.proc.stdin.flush()
            head = s.proc.stdout.readline().split()
            if len(head) == 3 and head[2].isdigit():
                body = s.proc.stdout.read(int(head[2])); s.proc.stdout.read(1)
                if head[1] == b"blob": data = body
            elif not head:
                raise OSError("git cat-file stopped")
        except (OSError, ValueError):
            if s.proc: s.proc.kill()
            s.proc = None
            try:   # fall back to one process per file
                r = subprocess.run(["git", "-C", s.root, "show", spec], capture_output=True)
                data = r.stdout if r.returncode == 0 else None
            except OSError:
                data = None
        s.cache[spec] = data
        return data


# ---------------------------------------------------------------- reading many files at once
def read_bytes(path):
    with open(path, "rb") as fh: return fh.read()


class Prefetch:
    """Reads files ahead in a few threads, in the order they'll be asked for: opening and reading a file releases
    Python's lock, so the next files load while this one is parsed. At most `ahead` files are held at once. read() of
    a path that wasn't listed (or came out of order) just reads it; errors are raised as open() raises them."""

    def __init__(s, paths, ahead=32, workers=8):
        s.order, s.i, s.fut, s.pool, s.ahead = list(paths), 0, {}, None, ahead
        if len(s.order) > 1:
            try:
                import concurrent.futures
                s.pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
            except Exception:   # no threads here: read one by one
                s.pool = None
        s._fill()

    def _fill(s):
        while s.pool is not None and s.i < len(s.order) and len(s.fut) < s.ahead:
            p = s.order[s.i]; s.i += 1
            if p in s.fut: continue
            try: s.fut[p] = s.pool.submit(read_bytes, p)
            except RuntimeError: s.pool = None   # can't start threads (interpreter shutting down)

    def read(s, path):
        f = s.fut.pop(path, None)
        try:
            return f.result() if f is not None else read_bytes(path)
        finally:
            s._fill()

    def close(s):
        if s.pool is not None:
            s.pool.shutdown(wait=False)
            s.pool = None


# ---------------------------------------------------------------- what each scene, prefab and asset refers to
SCAN_VERSION = 6   # 6: classes that graph units name without a member
# 5: PlayerInput ("i"), signal receivers and emitters ("sr", "se"), UIDocuments ("u"), graph members ("v")
_GUID_TXT = re.compile(rb"(?<![0-9a-f])([0-9a-f]{32})(?![0-9a-f])")   # what hex_guids() finds, faster
_NOT_HEX = bytes(c if c in b"0123456789abcdef" else 32 for c in range(256))


def hex_guids(data):
    """{every run of exactly 32 lowercase hex digits in data} (as _GUID_TXT.findall), as bytes: every other byte
    becomes a space and the words are split out in C, several times faster than the regex on big scenes."""
    return {w for w in data.translate(_NOT_HEX).split() if len(w) == 32}

_CALL_TXT = re.compile(rb"(?:m_MethodName|functionName): *([A-Za-z_][A-Za-z0-9_]*)")
_TYPE_TXT = re.compile(rb"m_TargetAssemblyTypeName: *([^,\r\n]+)")
_FSM_ACTIONS = re.compile(rb"actionNames:\n((?:[ \t]+- [\w.+`]+\n)+)")   # PlayMaker state machines: action classes
_MREF_TXT = re.compile(rb"type: \{class: ([\w`/]+), ns: ([\w.]*), asm: ")   # [SerializeReference] data: its class
_scans = {}


def _short_type(t):
    return t.split(",")[0].strip().split(".")[-1].split("+")[-1]


def summarize(data, is_meta=False):
    """-> {"o": own guid (.meta), "g": [guids it refers to], "m": [methods it calls by name (UnityEvents,
    animation events)], "t": [classes those calls name]}, or {"x": 1} if the file can't be read here."""
    g, m, t, r, pm, own = set(), set(), set(), set(), set(), None
    if is_meta or data[:1] == b"%":
        g = {x.decode() for x in hex_guids(data)}
        m = {x.decode() for x in _CALL_TXT.findall(data)} if b"m_MethodName" in data or b"functionName" in data else set()
        t = {_short_type(x.decode("utf-8", "replace")) for x in _TYPE_TXT.findall(data)}
        r = {(ns.decode() + "." if ns else "") + c.decode() for c, ns in _MREF_TXT.findall(data)}
        pm = {re.split(r"[.+]", x.strip()[2:])[-1] for blk in _FSM_ACTIONS.findall(data) for x in blk.decode().splitlines() if x.strip()}
        if is_meta:
            mm = re.search(rb"guid: ([0-9a-f]{32})", data[:512])
            own = mm.group(1).decode() if mm else None
            g.discard(own)
    else:
        try: res = objects(data)
        except Exception: res = None
        if not res: return {"x": 1}
        ext, objs = res
        g = {x for x in ext if x} | {x.decode() for x in hex_guids(data)}

        def walk(v):
            if isinstance(v, dict):
                if isinstance(v.get("class"), str) and "asm" in v and v["class"]:   # [SerializeReference] type
                    r.add((v["ns"] + "." if v.get("ns") else "") + v["class"])
                for k, x in v.items():
                    if isinstance(x, str):
                        if k in ("m_MethodName", "functionName") and x: m.add(x)
                        elif k == "m_TargetAssemblyTypeName" and x: t.add(_short_type(x))
                    elif k == "actionNames" and isinstance(x, list):   # PlayMaker state machine actions
                        pm.update(re.split(r"[.+]", a)[-1] for a in x if isinstance(a, str) and a)
                    elif isinstance(x, (dict, list)): walk(x)
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, (dict, list)): walk(x)
        for pid, cid, typ, v in objs: walk(v)
    out = {k: sorted(v) for k, v in (("g", g), ("m", m), ("t", t), ("r", r), ("p", pm)) if v}
    if own: out["o"] = own
    if not is_meta:
        pi = player_inputs(data)
        if pi: out["i"] = pi
        recv, emit = signal_parts(data)
        if recv: out["sr"] = recv
        if emit: out["se"] = emit
        ud = ui_documents(data)
        if ud: out["u"] = ud
        vs = graph_members(data)
        if vs: out["v"] = vs
    return out


def scan_index(root, files):
    """{path: summarize()} for the given project-relative files. Kept in .ai/.state/scan-index.json, keyed by each
    file's size and modification time, so later runs read only the files that changed."""
    if root in _scans: return _scans[root]
    path = os.path.join(root, ".ai", ".state", "scan-index.json")
    can_cache = os.path.isdir(os.path.join(root, ".ai"))
    old = {}
    if can_cache:
        try:
            j = json.load(open(path, encoding="utf-8"))
            if j.get("v") == SCAN_VERSION: old = j.get("files", {})
        except (OSError, ValueError):
            pass
    new, out, changed = {}, {}, False
    todo = []   # (file, size:mtime, cached summary or None)
    for f in files:
        try: st = os.stat(os.path.join(root, f))
        except OSError: continue
        key = file_key(st)
        hit = old.get(f)
        todo.append((f, key, hit[1] if hit and hit[0] == key else None))
    pf = Prefetch(os.path.join(root, f) for f, key, summ in todo if summ is None)
    try:
        for f, key, summ in todo:
            if summ is None:
                try: summ = summarize(pf.read(os.path.join(root, f)), f.endswith(".meta"))
                except OSError: continue
                changed = True
            new[f] = [key, summ]; out[f] = summ
    finally:
        pf.close()
    if can_cache and (changed or len(new) != len(old)):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + f".{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh: json.dump({"v": SCAN_VERSION, "files": new}, fh, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            pass
    _scans[root] = out
    return out


# ---------------------------------------------------------------- decisions shared with the team
def checks_path(root): return os.path.join(root, ".ai", "checks.json")


def load_checks(root, section, old_path=None):
    """One section of .ai/checks.json (committed, so CI and teammates see the same decisions: fields renamed or
    dropped, references allowed to break), merged with the older per-machine file in .ai/.state/ if there is one."""
    out = {}
    for p in ([old_path] if old_path else []) + [checks_path(root)]:
        try:
            j = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        part = j if p == old_path else j.get(section, {})
        for k, v in (part or {}).items():
            if isinstance(v, list): out[k] = list(dict.fromkeys(out.get(k, []) + v))
            elif isinstance(v, dict): out[k] = {**out.get(k, {}), **v}
            else: out[k] = v
    return out


def committed_checks(root, section, rev):   # the same section as it was in a commit
    try:
        r = subprocess.run(["git", "-C", root, "show", f"{rev}:./.ai/checks.json"], capture_output=True)
        return (json.loads(r.stdout.decode("utf-8")).get(section) or {}) if r.returncode == 0 else {}
    except (OSError, ValueError, AttributeError):
        return {}


def live_checks(root, section, now, base):
    """`now` without the decisions that `base` already has: those were made for an earlier change. A field, method or
    asset can come back, or the change was never made, and the old answer must not hide what happens to it now.
    "at" tells a decision that was made again (decide()) from the old one."""
    if not any(now.values()): return now
    was = committed_checks(root, section, base)
    at, was_at = now.get("at", {}), was.get("at", {})
    old = lambda k: at.get(k) == was_at.get(k)
    out = {}
    for name, v in now.items():
        w = was.get(name) or ({} if isinstance(v, dict) else [])
        if name == "at": out[name] = v
        elif isinstance(v, dict): out[name] = {k: x for k, x in v.items() if not (k in w and w[k] == x and old(k))}
        else: out[name] = [k for k in v if not (k in w and old(k))]
    return out


def decide(root, section, state, key):
    """Call when a decision about `key` is made: if the last commit has one for it already, note that this one is new."""
    was = committed_checks(root, section, "HEAD")
    if any(key in (v or ()) for name, v in was.items() if name != "at"):
        r = subprocess.run(["git", "-C", root, "rev-parse", "--short=10", "HEAD"], capture_output=True, text=True)
        state.setdefault("at", {})[key] = r.stdout.strip()


def save_checks(root, section, data):
    at = {k: v for k, v in (data.pop("at", None) or {}).items() if any(k in v2 for v2 in data.values())}
    if at: data["at"] = at
    p = checks_path(root)
    try: j = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError): j = {}
    j[section] = data
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + f".{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh: json.dump(j, fh, indent=1, sort_keys=True); fh.write("\n")
    os.replace(tmp, p)


# ---------------------------------------------------------------- which branch a queued job belongs to
def repo_stamp(root):
    """{"branch": current branch ("" when detached), "head": commit} for jobs queued for the Unity bridge, so it
    doesn't apply them after a branch switch."""
    def git(*a):
        try:
            r = subprocess.run(["git", "-C", root] + list(a), capture_output=True, text=True)
            return r.stdout.strip() if r.returncode == 0 else ""
        except OSError:
            return ""
    head = git("rev-parse", "HEAD")
    return {"branch": git("symbolic-ref", "--short", "-q", "HEAD"), "head": head} if head else {}


# ---------------------------------------------------------------- which class a queued job means
def _no_strings(t):   # C# without comments and with string literals emptied
    t = re.sub(r"/\*.*?\*/", " ", t, flags=re.S)
    t = re.sub(r"//[^\n]*", "", t)
    t = re.sub(r'@"(?:[^"]|"")*"', '""', t)
    return re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', t)


def qualified_classes(text):
    """The names [SerializeReference] data saves for each class in a C# file: "Namespace.Class", "Namespace.Outer/Inner"
    for nested classes, "Class`1" for generic ones. Handles several namespaces in one file, nested namespace blocks and
    file-scoped namespaces (`namespace X;`)."""
    t = re.sub(r"'(?:[^'\\\n]|\\.)'", "''", _no_strings(text))
    out, stack, file_ns = set(), [], ""
    tok = re.compile(r"\bnamespace\s+([\w.]+)\s*([;{])"
                     r"|\b(?:class|struct|record(?:\s+(?:class|struct))?)\s+(\w+)\s*(<[^>{;]*>)?[^;{}]*\{|[{}]")
    for m in tok.finditer(t):
        if m.group(1):
            if m.group(2) == ";": file_ns = m.group(1)
            else: stack.append(("ns", m.group(1)))
        elif m.group(3):
            name = m.group(3) + (f"`{m.group(4).count(',') + 1}" if m.group(4) else "")
            ns = ".".join(([file_ns] if file_ns else []) + [x for k, x in stack if k == "ns"])
            outer = [x for k, x in stack if k == "cls"]
            out.add((ns + "." if ns else "") + "/".join(outer + [name]))
            stack.append(("cls", name))
        elif m.group(0) == "{": stack.append(("", ""))
        elif stack: stack.pop()
    return out


def class_ref(root, cls, path, text=None):
    """{"class", "script", "full"}: what a job for the Unity bridge says about the class it is for. Two classes can have one
    name in different namespaces, so the script's guid and the full name (as .NET writes it: "Game.Outer+Enemy") go with it."""
    out = {"class": cls}
    try:
        if text is None: text = to_utf8(open(os.path.join(root, path), "rb").read()).decode("utf-8", "replace")
        full = {q for q in qualified_classes(text) if re.split(r"[./]", q)[-1].split("`")[0] == cls}
        if len(full) == 1: out["full"] = full.pop().replace("/", "+")
        m = re.search(rb"guid: ([0-9a-f]{32})", open(os.path.join(root, path + ".meta"), "rb").read(512))
        if m: out["script"] = m.group(1).decode()
    except (OSError, TypeError):
        pass
    return out


# ---------------------------------------------------------------- the Unity version a file was saved with
def saved_with(data):
    """Unity version a binary scene/prefab/asset was saved with (e.g. "5.6.0p3"), or None (text files don't say)."""
    if not data or data[:1] == b"%": return None
    try:
        h = R(data)
        h.u("I"); h.u("I"); v = h.u("I"); h.u("I")
        if v < 9 or v > 23: return None
        h.p = 20
        if v >= 22: h.u("I"); h.u("q"); h.u("q"); h.u("q")
        s = h.cstr()
        return s if re.match(r"^\d+\.\d+", s) else None
    except Exception:
        return None


def project_unity(root):
    try:
        m = re.search(r"m_EditorVersion:\s*(\S+)", open(os.path.join(root, "ProjectSettings", "ProjectVersion.txt")).read())
        return m.group(1) if m else None
    except OSError:
        return None


def upgrades(root, data):
    """The older Unity version a binary file was saved with, if saving it in this project's Unity upgrades it
    (a different year/major version: the whole file is rewritten, and old scenes gain a <Scene>Settings.lighting)."""
    old, cur = saved_with(data), project_unity(root)
    if not old or not cur: return None
    major = lambda s: tuple(s.split(".")[:2])
    return old if major(old) != major(cur) else None


def file_sha1(root, rel):
    import hashlib
    try: return hashlib.sha1(open(os.path.join(root, rel), "rb").read()).hexdigest()
    except OSError: return None


def job_stamp(root, files):
    """What a job for the Unity bridge depends on: the branch and commit, and the content of each file it changes
    (the bridge waits if any of them differ when it gets to the job)."""
    out = repo_stamp(root)
    out["hashes"] = {f: h for f in sorted(set(files)) for h in [file_sha1(root, f)] if h}
    return out


# ---------------------------------------------------------------- animation clip bindings
# A clip names what it animates by path (from the Animator's GameObject) and by property (a field name for scripts).
# Text clips also keep CRC32 hashes of the path and of script field names; Unity uses them at runtime, so a rename
# has to update them too (checked against what Unity writes when it re-saves the clip).
_CURVE = re.compile(r"^(    attribute: )(.*)\n(    path: )(.*)\n(    classID: )(\d+)\n(    script: )(\{[^}\n]*\})$", re.M)
_PATH_LINE = re.compile(r"^(    path: )(.*)$", re.M)   # every curve's path (position, rotation and scale curves have no attribute line)
_GENERIC = re.compile(r"^(      path: )(\d+)\n(      attribute: )(\d+)\n(      script: )(\{[^}\n]*\})$", re.M)
_SCRIPT_GUID = re.compile(r"guid: ([0-9a-f]{32})")


def clip_bindings(data):
    """[(path, attribute, classID, script guid or None)] of every curve in a clip, text or binary."""
    if not data: return []
    if data[:5] == b"%YAML":
        out = []
        for m in _CURVE.finditer(data.decode("utf-8", "replace")):
            g = _SCRIPT_GUID.search(m.group(8))
            out.append((m.group(4).strip(), m.group(2).strip(), int(m.group(6)), g.group(1) if g else None))
        listed = {o[0] for o in out}
        for m in _PATH_LINE.finditer(data.decode("utf-8", "replace")):
            if m.group(2).strip() not in listed: out.append((m.group(2).strip(), "m_LocalPosition", 4, None))   # transform curves
        return list(dict.fromkeys(out))
    res = None
    try: res = objects(data)
    except Exception: pass
    if not res: return []
    ext, objs = res
    out = []
    def walk(v):
        if isinstance(v, dict):
            if "attribute" in v and "path" in v and "classID" in v and isinstance(v.get("path"), str):
                sc = v.get("script") or {}
                fid = sc.get("m_FileID", 0) if isinstance(sc, dict) else 0
                out.append((v["path"], str(v["attribute"]), int(v.get("classID") or 0),
                            ext[fid - 1] if isinstance(fid, int) and 0 < fid <= len(ext) else None))
                return
            for x in v.values(): walk(x)
        elif isinstance(v, list):
            for x in v: walk(x)
    for pid, cid, t, v in objs:
        if cid == 74: walk(v)   # AnimationClip
    return list(dict.fromkeys(out))


def rebind_clip_text(text, paths=(), fields=()):
    """A text clip with its bindings renamed: paths [(old, new)] (a GameObject renamed or moved; children follow),
    fields [(script guids, old, new)] (a script field renamed; sub-fields like old.x follow). -> (new text, changes)."""
    import zlib
    crc = lambda s: zlib.crc32(s.encode("utf-8"))
    path_hash, attr_hash, n = {}, {}, [0]
    def new_path(p):
        for o, nw in paths:
            if o and (p == o or p.startswith(o + "/")): return nw + p[len(o):]
        return None
    def curve(m):
        attr, path, cid, script = m.group(2), m.group(4), m.group(6), m.group(8)
        np_, na = new_path(path.strip()), None
        g = _SCRIPT_GUID.search(script)
        if cid == "114" and g:
            for guids, o, nw in fields:
                if g.group(1) in guids and (attr == o or attr.startswith(o + ".")):
                    na = nw + attr[len(o):]; attr_hash[(g.group(1), crc(attr))] = crc(na)
        if na is None: return m.group(0)
        n[0] += 1
        return m.group(1) + na + "\n" + m.group(3) + path + "\n" + m.group(5) + cid + "\n" + m.group(7) + script
    def path_line(m):
        np_ = new_path(m.group(2).strip())
        if np_ is None: return m.group(0)
        path_hash[crc(m.group(2).strip())] = crc(np_); n[0] += 1
        return m.group(1) + np_
    text = _CURVE.sub(curve, text)
    if paths: text = _PATH_LINE.sub(path_line, text)
    def generic(m):
        p, a, script = int(m.group(2)), int(m.group(4)), m.group(6)
        g = _SCRIPT_GUID.search(script)
        p2 = path_hash.get(p, p); a2 = attr_hash.get((g.group(1), a), a) if g else a
        return m.group(1) + str(p2) + "\n" + m.group(3) + str(a2) + "\n" + m.group(5) + script
    if path_hash or attr_hash: text = _GENERIC.sub(generic, text)
    return text, n[0]
