"""Read-only decoder for Growtopia ``items.dat``.

This module only *reads* a file the user picks. Nothing is executed, and the
decoded result is plain Python data. It is deliberately dependency-free so it
works inside the packaged ``aokihub`` executable.

File layout (little-endian)
---------------------------
::

    i16 version
    i32 item_count
    item_count x item record

Every string is ``u16 length`` followed by raw bytes. Item *names* are XOR
encrypted with :data:`KEY` using ``KEY[(id + i) % len(KEY)]``; every other
string is plain text.

Fields were added over time, so most of the record is read conditionally on the
format version. Byte-exact against the community documentation (version 27):

* ``>= 11`` ``punch_options``
* ``>= 12`` ``flags3``, then a fixed 9-byte block
* ``>= 13`` ``light_range``
* ``>= 14`` ``unknown_int3``
* ``>= 15`` chair/sit block
* ``>= 16`` ``item_renderer``
* ``>= 17`` ``extra_flags1``
* ``>= 18`` ``item_renderer_hash``
* ``>= 19`` a fixed 9-byte block, read *after* ``info``
* ``>= 21`` ``unknown_short1``
* ``>= 22`` ``info``
* ``>= 23`` two ``u16`` recipe entries
* ``>= 24`` one trailing byte, then a final 9-byte block
"""

import struct

KEY = b"PBG892FXX982ABC*"
SUPPORTED_MAX_VERSION = 27


class ItemsDatError(ValueError):
    """Raised when the file is not a readable items.dat."""


class Item:
    """One decoded item. Attributes not present in the format version stay ``None``."""

    __slots__ = ("id", "name", "texture", "flags", "type", "material",
                 "texture_hash", "visual_effect", "cooking_time", "texture_x",
                 "texture_y", "storage", "stripey", "collision", "break_hits",
                 "reset_state", "body_part", "rarity", "max_amount",
                 "extra_file", "audio_volume", "grow_time", "ingredient",
                 "tile_range", "vault_capacity", "can_sit", "light_range",
                 "item_renderer", "info", "recipe")

    def __init__(self):
        for slot in self.__slots__:
            setattr(self, slot, None)

    def __repr__(self):
        return "Item(id=%d, name=%r)" % (self.id, self.name)


class _Reader:
    __slots__ = ("data", "pos")

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def _need(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise EOFError("unexpected end of items.dat at offset 0x%x" % self.pos)

    def take(self, n):
        self._need(n)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u8(self):
        self._need(1)
        value = self.data[self.pos]
        self.pos += 1
        return value

    def u16(self):
        self._need(2)
        value = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return value

    def i16(self):
        self._need(2)
        value = struct.unpack_from("<h", self.data, self.pos)[0]
        self.pos += 2
        return value

    def i32(self):
        self._need(4)
        value = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return value

    def string(self, item_id=None):
        length = self.i16()
        if length < 0:
            length = 0
        # Guard against corrupt lengths producing absurd allocations.
        length = min(length, 65535)
        raw = self.take(length)
        if item_id is not None:
            raw = bytes(
                byte ^ KEY[(item_id + index) % len(KEY)]
                for index, byte in enumerate(raw)
            )
        return raw.decode("utf-8", "replace")


def _read_item(reader, version):
    item = Item()
    item.id = reader.i32()
    item.flags = reader.u16()
    item.type = reader.u8()
    item.material = reader.u8()

    item.name = reader.string(item.id)
    item.texture = reader.string()

    item.texture_hash = reader.i32()
    item.visual_effect = reader.u8()
    item.cooking_time = reader.i32()

    item.texture_x = reader.u8()
    item.texture_y = reader.u8()
    item.storage = reader.u8()
    item.stripey = reader.u8()
    item.collision = reader.u8()
    item.break_hits = reader.u8() // 6

    item.reset_state = reader.i32()
    item.body_part = reader.u8()
    item.rarity = reader.i16()
    item.max_amount = reader.u8()

    item.extra_file = reader.string()
    reader.i32()                      # extra_file_hash
    reader.i32()                      # audio_volume

    for _ in range(4):                # pet name / prefix / suffix / ability
        reader.string()

    for _ in range(4):                # seed base, overlay, tree base, leaves
        reader.u8()

    reader.i32()                      # seed_color
    reader.i32()                      # seed_overlay_color
    item.ingredient = reader.i32()
    item.grow_time = reader.i32()
    reader.i32()                      # fx_flags

    for _ in range(3):                # extra_options, texture2, extra_options2
        reader.string()

    reader.i32()                      # unknown_int1
    reader.i32()                      # unknown_int2
    reader.i32()                      # flags2

    reader.take(60)                   # extra_bytes

    item.tile_range = reader.i32()
    item.vault_capacity = reader.i32()

    if version >= 11:
        reader.string()               # punch_options
    if version >= 12:
        reader.i32()                  # flags3
        reader.take(9)                # body_part block
    if version >= 13:
        item.light_range = reader.i32()
    if version >= 14:
        reader.i32()                  # unknown_int3
    if version >= 15:
        item.can_sit = reader.u8()
        reader.i32()                  # player_offset_x
        reader.i32()                  # player_offset_y
        reader.i32()                  # chair_texture_x
        reader.i32()                  # chair_texture_y
        reader.i32()                  # chair_leg_offset_x
        reader.i32()                  # chair_leg_offset_y
        reader.string()               # chair_texture
    if version >= 16:
        item.item_renderer = reader.string()
    if version >= 17:
        reader.i32()                  # extra_flags1
    if version >= 18:
        reader.i32()                  # item_renderer_hash
    if version >= 19:
        reader.take(9)                # fixed block read before the short
    if version >= 21:
        reader.i16()                  # unknown_short1
    if version >= 22:
        item.info = reader.string()
    if version >= 23:
        item.recipe = (reader.u16(), reader.u16())
    if version >= 24:
        reader.u8()                   # trailing byte
        reader.take(9)                # fixed trailing block

    return item


def parse(data, partial=True):
    """Decode raw ``items.dat`` bytes.

    Returns ``(version, declared_count, items)``.

    Many copies of ``items.dat`` floating around are truncated: the header
    claims more items than the file actually holds. With ``partial=True``
    (the default) decoding stops cleanly at the last complete record instead of
    raising, so a truncated file still yields every item it contains.
    """
    if len(data) < 6:
        raise ItemsDatError("file is too small to be an items.dat")

    reader = _Reader(data)
    version = reader.i16()
    declared = reader.i32()

    if not 1 <= version <= SUPPORTED_MAX_VERSION:
        raise ItemsDatError(
            "unsupported items.dat version %d (expected 1..%d)"
            % (version, SUPPORTED_MAX_VERSION)
        )
    if declared <= 0 or declared > 500000:
        raise ItemsDatError("implausible item count: %d" % declared)

    items = []
    # A record needs far more than 16 bytes, so stop before the last stub.
    while len(items) < declared and reader.pos + 16 <= len(data):
        try:
            item = _read_item(reader, version)
        except EOFError:
            if not partial:
                raise ItemsDatError(
                    "file ends after %d of %d items" % (len(items), declared)
                )
            break
        # Records are stored in ID order. A mismatch means the remaining bytes
        # are padding or corruption, so keep only the items decoded so far.
        if item.id != len(items):
            break
        items.append(item)

    return version, declared, items


def load(path, partial=True):
    """Read and decode an ``items.dat`` file from disk (read-only)."""
    with open(path, "rb") as handle:
        data = handle.read()
    return parse(data, partial=partial)


def to_dict(item):
    """Convert an :class:`Item` into a plain dict of its known fields."""
    return {
        slot: getattr(item, slot)
        for slot in Item.__slots__
        if getattr(item, slot) is not None
    }
