"""Replace single images inside a HEIC file and keep all other items, such as HDR gain maps, depth and EXIF.

A HEIC file is a list of items. A phone photo is a grid of small HEVC tiles. Only the changed tiles get new data.
"""
import io
from struct import error as StructError
from struct import pack, unpack, unpack_from


class UnsupportedLayout(ValueError):
    pass


def require(condition):
    if not condition:
        raise UnsupportedLayout("This HEIC type is not supported. No copy was written.")


def boxes(data):
    pos = 0
    while pos < len(data):
        size, kind = unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            size, = unpack_from(">Q", data, pos + 8)
            header = 16
        size = size or len(data) - pos  # 0: to the end of the file
        require(header <= size <= len(data) - pos)
        yield kind, bytes(data[pos + header:pos + size])
        pos += size


def box(kind, *parts):
    body = b"".join(parts)
    return pack(">I4s", len(body) + 8, kind) + body


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def number(self, width):
        start, self.pos = self.pos, self.pos + width
        require(self.pos <= len(self.data))
        return int.from_bytes(self.data[start:self.pos], "big")


class Heif:
    def __init__(self, data):
        try:
            self.read(data)
        except (KeyError, IndexError, StructError) as err:
            raise UnsupportedLayout("This HEIC type is not supported. No copy was written.") from err

    def read(self, data):
        self.top = list(boxes(memoryview(data)))
        kinds = [kind for kind, _ in self.top]
        # A moov box holds other file positions, which a new layout makes wrong.
        require(kinds.count(b"meta") == 1 and b"moov" not in kinds)
        meta = dict(self.top)[b"meta"]
        self.meta_head, self.meta = meta[:4], list(boxes(meta[4:]))
        parts = dict(self.meta)
        self.primary = int.from_bytes(parts[b"pitm"][4:], "big")
        self.items = self.read_locations(parts[b"iloc"], data, parts.get(b"idat", b""))
        self.read_properties(parts[b"iprp"])
        self.refs = self.read_references(parts.get(b"iref", b"\0\0\0\0"))

    @staticmethod
    def read_locations(iloc, data, idat):
        """Return {item: (in idat, bytes)}. Files with parts in other files are not supported."""
        r = Reader(iloc)
        version = r.number(4) >> 24
        require(version <= 2)
        a, b = r.number(1), r.number(1)
        width = 4 if version == 2 else 2
        items = {}
        for _ in range(r.number(width)):
            key = r.number(width)
            method = r.number(2) & 15 if version else 0
            require(method in (0, 1) and r.number(2) == 0)
            source, base, found = idat if method else data, r.number(b >> 4), []
            for _ in range(r.number(2)):
                if version:
                    r.number(b & 15)
                start = base + r.number(a >> 4)
                length = r.number(a & 15)
                require(length and start + length <= len(source))
                found.append(bytes(source[start:start + length]))
            items[key] = bool(method), b"".join(found)
        return items

    def read_properties(self, iprp):
        self.props, self.links = [], {}  # links: {item: [(essential, index from 1)]}
        for kind, body in boxes(iprp):
            if kind == b"ipco":
                self.props = list(boxes(body))
                continue
            require(kind == b"ipma")
            r = Reader(body)
            flags = r.number(4)
            width = 2 if flags & 1 else 1
            for _ in range(r.number(4)):
                links = self.links.setdefault(r.number(4 if flags >> 24 else 2), [])
                for _ in range(r.number(1)):
                    value, top = r.number(width), 1 << (8 * width - 1)
                    links.append((bool(value & top), value & (top - 1)))

    @staticmethod
    def read_references(iref):
        width, found = 4 if iref[0] else 2, []
        for kind, body in boxes(iref[4:]):
            r = Reader(body)
            found.append((kind, r.number(width), [r.number(width) for _ in range(r.number(2))]))
        return found

    def properties(self, item):
        return [self.props[index - 1] for _, index in self.links.get(item, []) if index]

    def size(self, item):
        return unpack(">II", dict(self.properties(item))[b"ispe"][4:12])

    def tiles(self):
        """Return (columns, rows, [items]) of the main picture. A picture without a grid is one tile."""
        if b"hvcC" in dict(self.properties(self.primary)):
            return 1, 1, [self.primary]
        found = [targets for kind, item, targets in self.refs if (kind, item) == (b"dimg", self.primary)]
        grid = self.items[self.primary][1]
        require(len(found) == 1 and len(grid) in (8, 12) and grid[0] == 0)
        rows, cols = grid[2] + 1, grid[3] + 1
        require(len(found[0]) == rows * cols)
        for item in found[0]:
            kinds = dict(self.properties(item))
            require(b"hvcC" in kinds and not kinds.keys() & {b"irot", b"imir", b"clap"})
        return cols, rows, found[0]

    def thumbnails(self):
        return [item for kind, item, targets in self.refs if kind == b"thmb" and self.primary in targets
                and b"hvcC" in dict(self.properties(item))]

    def replace(self, item, payload, props):
        """Give an item new HEVC data. It keeps its other properties, such as color profile and rotation."""
        def is_new(kind, body):
            return kind in (b"hvcC", b"pixi") or (kind == b"colr" and body[:4] == b"nclx")
        links = [(essential, index) for essential, index in self.links[item]
                 if index and not is_new(*self.props[index - 1])]
        new = []
        for prop in props:
            if is_new(*prop):
                if prop not in self.props:
                    self.props.append(prop)
                new.append((prop[0] == b"hvcC", self.props.index(prop) + 1))
        # Descriptive properties must come before the ones that turn the picture.
        first = next((n for n, (_, i) in enumerate(links) if self.props[i - 1][0] in (b"irot", b"imir", b"clap")), len(links))
        self.links[item] = links[:first] + new + links[first:]
        self.items[item] = False, payload

    def write(self):
        wide = max(self.items) > 65535

        def key(n):
            return pack(">I" if wide else ">H", n)
        require(len(self.props) < 32768)
        links = b"".join(
            key(item) + bytes([len(found)]) + b"".join(pack(">H", essential << 15 | index) for essential, index in found)
            for item, found in sorted(self.links.items()))
        iprp = box(b"iprp", box(b"ipco", *(box(*prop) for prop in self.props)),
                   box(b"ipma", pack(">II", (1 << 24 if wide else 0) | 1, len(self.links)), links))
        idat = b"".join(data for inside, data in self.items.values() if inside)

        def meta(start):
            entries, inside_at = [], 0
            for item, (inside, data) in self.items.items():
                at = inside_at if inside else start
                entries.append(key(item) + pack(">HHHII", inside, 0, 1, at, len(data)))
                if inside:
                    inside_at += len(data)
                else:
                    start += len(data)
            iloc = box(b"iloc", pack(">IBB", (2 if wide else 1) << 24, 0x44, 0), key(len(entries)), *entries)
            own = {b"iloc": iloc, b"iprp": iprp, b"idat": box(b"idat", idat) if idat else b""}
            return box(b"meta", self.meta_head, *(own.get(kind, box(kind, body)) for kind, body in self.meta))
        head = b"".join(box(kind, body) for kind, body in self.top if kind == b"ftyp")
        rest = b"".join(box(kind, body) for kind, body in self.top if kind not in (b"ftyp", b"meta", b"mdat", b"free", b"skip"))
        start = len(head) + len(meta(0)) + len(rest) + 8
        payload = b"".join(data for inside, data in self.items.values() if not inside)
        require(start + len(payload) < 1 << 32)
        return head + meta(start) + rest + box(b"mdat", payload)


def encode(image, quality, options):
    """Return (HEVC data, properties) of one image."""
    buf = io.BytesIO()
    image.save(buf, "HEIF", quality=quality, tile_size=0, **options)
    made = Heif(buf.getvalue())
    props = made.properties(made.primary)
    require(b"hvcC" in dict(props) and made.size(made.primary) == image.size)
    return made.items[made.primary][1], props
