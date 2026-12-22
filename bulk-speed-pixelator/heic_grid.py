"""Read independent HEVC grid items and assemble a clean still-image HEIF.

Never copy the original mdat wholesale. It can contain old versions of
edited tiles, thumbnails, depth maps and other unredacted images.
"""
import io
import math
from struct import pack, unpack, unpack_from


class UnsupportedGrid(ValueError):
    pass


def require(condition):
    if not condition:
        raise UnsupportedGrid("Unsupported HEIF grid layout")


def boxes(data):
    pos = 0
    while pos < len(data):
        size, kind = unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            size, = unpack_from(">Q", data, pos + 8)
            header = 16
        size = size or len(data) - pos
        require(header <= size <= len(data) - pos)
        yield kind, data[pos + header:pos + size]
        pos += size


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.pos = 0

    def number(self, width):
        start = self.pos
        self.pos += width
        require(self.pos <= len(self.data))
        return int.from_bytes(self.data[start:self.pos], "big")


def locations(data, meta):
    r = Reader(meta[b'iloc'])
    version = r.number(4) >> 24
    require(version <= 2)
    a, b = r.number(1), r.number(1)
    width = 4 if version == 2 else 2
    items = {}
    for _ in range(r.number(width)):
        key = r.number(width)
        method = r.number(2) if version else 0
        require(method in (0, 1) and r.number(2) == 0)
        source = meta[b'idat'] if method else data
        base = r.number(b >> 4)
        count = r.number(2)
        require(count == 1)
        if version:
            r.number(b & 15)
        start = base + r.number(a >> 4)
        length = r.number(a & 15)
        require(length and start + length <= len(source))
        items[key] = memoryview(source)[start:start + length]
    return items


def properties(meta):
    iprp = dict(boxes(meta[b'iprp']))
    props = list(boxes(iprp[b'ipco']))
    r = Reader(iprp[b'ipma'])
    flags = r.number(4)
    width = 2 if flags & 1 else 1
    result = {}
    for _ in range(r.number(4)):
        key = r.number(4 if flags >> 24 else 2)
        result[key] = []
        for _ in range(r.number(1)):
            index = r.number(width) & (0x7fff if width == 2 else 127)
            if index:
                result[key].append(props[index - 1])
    return result


def read(data):
    meta = dict(boxes(dict(boxes(memoryview(data)))[b'meta'][4:]))
    primary = int.from_bytes(meta[b'pitm'][4:], 'big')
    return primary, meta, locations(data, meta), properties(meta)


def grid(data):
    primary, meta, items, props = read(data)
    refs = meta[b'iref']
    width = 4 if refs[0] else 2
    ids = []
    for kind, body in boxes(refs[4:]):
        r = Reader(body)
        if kind == b'dimg' and r.number(width) == primary:
            ids.extend(r.number(width) for _ in range(r.number(2)))
    descriptor = bytes(items[primary])
    version, flags, rows, cols = unpack_from(">4B", descriptor)
    require(version == 0 and len(ids) == (rows + 1) * (cols + 1) <= 1000)
    size = unpack(">II" if flags & 1 else ">HH", descriptor[4:])
    main = props[primary]
    require(not any(k in (b'imir', b'clap') for k, _ in main))
    rotation = dict(main).get(b'irot', b'\0')[0] & 3
    tiles = []
    for key in ids:
        p = dict(props[key])
        require(b'hvcC' in p and not p.keys() & {b'irot', b'imir', b'clap'})
        tiles.append((items[key], props[key]))
    return descriptor, size, rotation, main, tiles


def box(kind, *parts):
    body = b''.join(parts)
    return pack(">I4s", len(body) + 8, kind) + body


def u16(n):
    return pack(">H", n)


def u32(n):
    return pack(">I", n)


class Writer:
    """Assign new item IDs, deduplicate properties and rebuild all offsets."""
    def __init__(self):
        self.entries = []
        self.props = {}
        self.associations = []
        self.refs = []
        self.payloads = []

    def add(self, kind, payload, props=(), hidden=False):
        key = len(self.entries) + 1
        mime = b'application/rdf+xml\0' if kind == b'mime' else b''
        self.entries.append(box(b'infe', u32(2 << 24 | hidden), u16(key), u16(0), kind, b'\0', mime))
        self.payloads.append(payload)
        links = []
        for name, value in props:
            if name not in (b'ispe', b'pixi', b'hvcC', b'colr', b'irot', b'pasp'):
                continue
            prop = box(name, value)
            index = self.props.setdefault(prop, len(self.props) + 1)
            require(index <= 32767)
            links.append(u16(index | (0x8000 if name in (b'hvcC', b'irot') else 0)))
        if links:
            self.associations.append(u16(key) + bytes([len(links)]) + b''.join(links))
        return key

    def reference(self, kind, key, targets):
        self.refs.append(box(kind, u16(key), u16(len(targets)), *map(u16, targets)))

    def finish(self):
        ftyp = box(b'ftyp', b'heic', u32(0), b'mif1heic')
        # Put mdat first so offsets are known before writing iloc.
        offset = len(ftyp) + 8
        locations = []
        for key, payload in enumerate(self.payloads, 1):
            locations.append(u16(key) + u16(0) + u16(1) + u32(offset) + u32(len(payload)))
            offset += len(payload)
        count = u16(len(locations))
        meta = box(b'meta', u32(0),
                   box(b'hdlr', bytes(8), b'pict', bytes(13)),
                   box(b'pitm', u32(0), u16(1)),
                   box(b'iloc', u32(0), b'\x44\0', count, *locations),
                   box(b'iinf', u32(0), count, *self.entries),
                   box(b'iprp', box(b'ipco', *self.props),
                       box(b'ipma', u32(1), u32(len(self.associations)), *self.associations)),
                   box(b'iref', u32(0), *self.refs))
        return ftyp + box(b'mdat', *self.payloads) + meta


def encode(image, quality, options):
    buf = io.BytesIO()
    image.save(buf, 'HEIF', quality=quality, tile_size=0, **options)
    key, _, items, props = read(buf.getvalue())
    require(b'hvcC' in dict(props[key]))
    return items[key], props[key]


def edit(data, upright, mask, options):
    descriptor, size, rotation, main, tiles = grid(data)
    stored = upright.rotate(-90 * rotation, expand=True) if rotation else upright
    if rotation:
        mask = mask.rotate(-90 * rotation, expand=True)
    require(stored.size == size and stored.mode == 'RGB')
    tw, th = unpack(">II", dict(tiles[0][1])[b'ispe'][4:])
    cols = descriptor[3] + 1
    require(0 < tw <= 4096 and 0 < th <= 4096)
    require((size[0] + tw - 1) // tw == cols and (size[1] + th - 1) // th == descriptor[2] + 1)
    writer = Writer()
    primary = writer.add(b'grid', descriptor, main)
    ids = []
    color = {k: v for k, v in options.items() if k not in ('exif', 'xmp', 'thumbnails')}
    for i, (payload, props) in enumerate(tiles):
        require(unpack(">II", dict(props)[b'ispe'][4:]) == (tw, th))
        x, y = i % cols * tw, i // cols * th
        area = (x, y, x + tw, y + th)
        if mask.crop(area).getbbox():
            tile = stored.crop(area)
            target = len(payload)
            payload, props = encode(tile, 60, color)
            if not 0.8 * target <= len(payload) <= 1.2 * target:
                quality = max(10, min(95, round(60 + 15 * math.log2(target / len(payload)))))
                candidate = encode(tile, quality, color)
                if abs(len(candidate[0]) - target) < abs(len(payload) - target):
                    payload, props = candidate
        ids.append(writer.add(b'hvc1', payload, props, hidden=True))
    writer.reference(b'dimg', primary, ids)
    for kind, content in ((b'Exif', options.get('exif')), (b'mime', options.get('xmp'))):
        if content:
            if kind == b'Exif':
                content = u32(6) + content
            writer.reference(b'cdsc', writer.add(kind, content), [primary])
    for edge in options.get('thumbnails', []):
        thumb = upright.copy()
        thumb.thumbnail((edge, edge))
        writer.reference(b'thmb', writer.add(b'hvc1', *encode(thumb, 65, color)), [primary])
    return writer.finish()
