"""Turn Chrome's fragmented MP4 (moov + many moof/mdat) into a regular MP4 with one moov, a duration and a seek table.

Fragmented files play in Chrome and VLC but many players (and some uploaders) show no duration or cannot seek.
Only the container is rewritten; the H.264 samples are copied unchanged.

    py -3.14 qa/demo_video/remux.py in.mp4 out.mp4
"""
import struct
import sys

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"dinf", b"mvex"}


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def parse(data, start=0, end=None):
    """Yield (kind, payload_start, box_end) for boxes in data[start:end]."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            raise ValueError("corrupt box")
        yield kind, pos + header, pos + size
        pos += size


def find(data, start, end, kind):
    for k, a, b in parse(data, start, end):
        if k == kind:
            return a, b
    raise ValueError("missing box " + kind.decode())


def samples_from_fragments(data):
    """Return (per-sample list of (duration, size, flags, cts_offset), absolute offsets of each sample)."""
    samples, offsets = [], []
    for kind, a, b in parse(data):
        if kind != b"moof":
            continue
        moof_start = a - 8
        for k2, a2, b2 in parse(data, a, b):
            if k2 != b"traf":
                continue
            default_duration = default_size = default_flags = 0
            base = moof_start
            for k3, a3, _ in parse(data, a2, b2):
                if k3 == b"tfhd":
                    flags = struct.unpack(">I", data[a3:a3 + 4])[0] & 0xFFFFFF
                    p = a3 + 8                                  # version/flags + track id
                    if flags & 0x1:
                        base = struct.unpack(">Q", data[p:p + 8])[0]
                        p += 8
                    if flags & 0x2:
                        p += 4
                    if flags & 0x8:
                        default_duration = struct.unpack(">I", data[p:p + 4])[0]
                        p += 4
                    if flags & 0x10:
                        default_size = struct.unpack(">I", data[p:p + 4])[0]
                        p += 4
                    if flags & 0x20:
                        default_flags = struct.unpack(">I", data[p:p + 4])[0]
                elif k3 == b"trun":
                    version, flags = data[a3], struct.unpack(">I", data[a3:a3 + 4])[0] & 0xFFFFFF
                    count = struct.unpack(">I", data[a3 + 4:a3 + 8])[0]
                    p = a3 + 8
                    position = base
                    if flags & 0x1:
                        position = base + struct.unpack(">i", data[p:p + 4])[0]
                        p += 4
                    first_flags = None
                    if flags & 0x4:
                        first_flags = struct.unpack(">I", data[p:p + 4])[0]
                        p += 4
                    for index in range(count):
                        duration, size, sample_flags, cts = default_duration, default_size, default_flags, 0
                        if flags & 0x100:
                            duration = struct.unpack(">I", data[p:p + 4])[0]
                            p += 4
                        if flags & 0x200:
                            size = struct.unpack(">I", data[p:p + 4])[0]
                            p += 4
                        if flags & 0x400:
                            sample_flags = struct.unpack(">I", data[p:p + 4])[0]
                            p += 4
                        elif index == 0 and first_flags is not None:
                            sample_flags = first_flags
                        if flags & 0x800:
                            cts = struct.unpack(">i" if version else ">I", data[p:p + 4])[0]
                            p += 4
                        samples.append((duration, size, sample_flags, cts))
                        offsets.append(position)
                        position += size
    return samples, offsets


def rebuild(node, data, replacements, drop):
    """Copy a container box, swapping/dropping children."""
    out = b""
    for kind, a, b in parse(data, node[0], node[1]):
        if kind in drop:
            continue
        if kind in replacements:
            out += replacements[kind](data, a, b)
        elif kind in CONTAINERS:
            out += box(kind, rebuild((a, b), data, replacements, drop))
        else:
            out += data[a - 8:b] if b - a + 8 == struct.unpack(">I", data[a - 8:a - 4])[0] else data[a - 16:b]
    return out


def remux(source, target):
    data = open(source, "rb").read()
    samples, offsets = samples_from_fragments(data)
    if not samples:
        raise ValueError("no samples found")
    if any(s[3] for s in samples):
        raise ValueError("composition offsets are not supported")
    ftyp = next(data[a - 8:b] for k, a, b in parse(data) if k == b"ftyp")
    moov_a, moov_b = find(data, 0, len(data), b"moov")
    mdat = b"".join(data[offset:offset + size] for (_, size, _, _), offset in zip(samples, offsets))
    total = sum(s[0] for s in samples)
    mdhd_a, mdhd_b = None, None
    for k, a, b in parse(data, moov_a, moov_b):
        if k == b"trak":
            mdia = find(data, a, b, b"mdia")
            mdhd_a, mdhd_b = find(data, mdia[0], mdia[1], b"mdhd")
    version = data[mdhd_a]
    media_scale = struct.unpack(">I", data[mdhd_a + (20 if version else 12):mdhd_a + (24 if version else 16)])[0]
    movie_scale = struct.unpack(">I", data[moov_a + 8 + (20 if data[moov_a + 8] else 12) - 8 + 8:][:0] or b"\0\0\0\0")[0] if False else None
    mvhd_a, mvhd_b = find(data, moov_a, moov_b, b"mvhd")
    movie_scale = struct.unpack(">I", data[mvhd_a + (20 if data[mvhd_a] else 12):mvhd_a + (24 if data[mvhd_a] else 16)])[0]
    movie_duration = total * movie_scale // media_scale

    def set_duration(payload, version_byte, offset_v0, offset_v1, value):
        payload = bytearray(payload)
        if version_byte:
            payload[offset_v1:offset_v1 + 8] = struct.pack(">Q", value)
        else:
            payload[offset_v0:offset_v0 + 4] = struct.pack(">I", value)
        return bytes(payload)

    def mvhd(d, a, b):
        return box(b"mvhd", set_duration(d[a:b], d[a], 16, 24, movie_duration))

    def mdhd(d, a, b):
        return box(b"mdhd", set_duration(d[a:b], d[a], 16, 24, total))

    def tkhd(d, a, b):
        return box(b"tkhd", set_duration(d[a:b], d[a], 20, 28, movie_duration))

    # sample table
    stts, previous, run = b"", None, 0
    entries = []
    for duration, _, _, _ in samples:
        if duration == previous:
            run += 1
        else:
            if previous is not None:
                entries.append((run, previous))
            previous, run = duration, 1
    entries.append((run, previous))
    stts = box(b"stts", struct.pack(">II", 0, len(entries)) + b"".join(struct.pack(">II", n, d) for n, d in entries))
    stsz = box(b"stsz", struct.pack(">III", 0, 0, len(samples)) + b"".join(struct.pack(">I", s[1]) for s in samples))
    stsc = box(b"stsc", struct.pack(">IIIII", 0, 1, 1, len(samples), 1))
    sync = [i + 1 for i, s in enumerate(samples) if not s[2] & 0x10000]
    stss = box(b"stss", struct.pack(">II", 0, len(sync)) + b"".join(struct.pack(">I", i) for i in sync))

    def stbl(d, a, b):
        stsd = next(d[x - 8:y] for k, x, y in parse(d, a, b) if k == b"stsd")
        return box(b"stbl", stsd + stts + stss + stsc + stsz + b"@@STCO@@")

    replacements = {b"mvhd": mvhd, b"mdhd": mdhd, b"tkhd": tkhd, b"stbl": stbl}
    body = rebuild((moov_a, moov_b), data, replacements, {b"mvex"})
    moov = box(b"moov", body)
    chunk_offset = len(ftyp) + len(moov) + 8
    stco = box(b"stco", struct.pack(">III", 0, 1, chunk_offset))
    marker = b"@@STCO@@"
    # the placeholder sits inside stbl; its size was counted as 8 bytes, the real stco box is 20: fix sizes upward
    moov = moov.replace(marker, stco)
    grow = len(stco) - len(marker)
    moov = fix_sizes(moov, grow)
    chunk_offset = len(ftyp) + len(moov) + 8
    moov = moov.replace(stco, box(b"stco", struct.pack(">III", 0, 1, chunk_offset)))
    with open(target, "wb") as out:
        out.write(ftyp + moov + struct.pack(">I4s", 8 + len(mdat), b"mdat") + mdat)
    return {"samples": len(samples), "seconds": total / media_scale, "syncs": len(sync)}


def fix_sizes(moov, grow):
    """Enlarge the sizes of moov > trak > mdia > minf > stbl by ``grow`` bytes (the placeholder became a real stco)."""
    out = bytearray(moov)

    def bump(start, kinds):
        size = struct.unpack(">I", out[start:start + 4])[0]
        out[start:start + 4] = struct.pack(">I", size + grow)
        if not kinds:
            return
        pos = start + 8
        while pos < start + size:
            child = struct.unpack(">I", out[pos:pos + 4])[0]
            if bytes(out[pos + 4:pos + 8]) == kinds[0]:
                bump(pos, kinds[1:])
                return
            pos += child
    bump(0, [b"trak", b"mdia", b"minf", b"stbl"])
    return bytes(out)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(remux(sys.argv[1], sys.argv[2]))
