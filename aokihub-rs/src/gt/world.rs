//! Growtopia world-map decoding for the headless client.
//!
//! `SendMapData` contains the authoritative map dimensions and tile ids.  The
//! desktop world view consumes this snapshot directly; it is not a fake arena
//! when a live session has supplied map data.

#[derive(Clone, Debug, PartialEq)]
pub struct MapTile {
    pub fg: u16,
    pub bg: u16,
}

#[derive(Clone, Debug, PartialEq)]
pub struct WorldSnapshot {
    pub name: String,
    pub width: i32,
    pub height: i32,
    pub tiles: Vec<MapTile>,
}

const HAS_EXTRA_DATA: u16 = 0x0001;
const HAS_PARENT: u16 = 0x0002;
const CBOR_TILE_IDS: &[u16] = &[
    15376, 15546, 3548, 14662, 14666, 8624, 8630, 8636, 8642, 8648, 8654, 8660, 8666, 8672, 8678,
    8684, 8690, 8696, 8702, 8708, 8714,
];

/// Parse the payload after the 56-byte game-packet header.
pub fn parse(data: &[u8]) -> Option<WorldSnapshot> {
    let mut r = Reader { data, pos: 0 };
    let _version = r.u16()?;
    let _flags = r.u32()?;
    let name = r.string()?;
    let width = r.u32()?;
    let height = r.u32()?;
    let count = r.u32()?;
    if width == 0 || height == 0 || count != width.checked_mul(height)? || count >= 65_026 {
        return None;
    }
    r.skip(5)?;

    let mut tiles = Vec::with_capacity(count as usize);
    for _ in 0..count {
        let fg = r.u16()?;
        let bg = r.u16()?;
        let _parent = r.u16()?;
        let flags = r.u16()?;
        if flags & HAS_PARENT != 0 {
            r.skip(2)?;
        }
        if flags & HAS_EXTRA_DATA != 0 {
            let kind = r.u8()?;
            skip_extra(&mut r, kind, fg)?;
        }
        if CBOR_TILE_IDS.contains(&fg) {
            let len = r.u32()? as usize;
            r.skip(len)?;
        }
        tiles.push(MapTile { fg, bg });
    }

    Some(WorldSnapshot {
        name,
        width: width as i32,
        height: height as i32,
        tiles,
    })
}

/// Decode only the fixed tile header from a `SendTileUpdateData` payload.
/// The packet carries the same tile representation as a map entry.
pub fn parse_tile_update(data: &[u8]) -> Option<(u16, u16)> {
    let mut r = Reader { data, pos: 0 };
    let fg = r.u16()?;
    let bg = r.u16()?;
    Some((fg, bg))
}

fn skip_extra(r: &mut Reader<'_>, kind: u8, fg: u16) -> Option<()> {
    match kind {
        1 => {
            r.string()?;
            r.skip(1)?;
        }
        2 => {
            r.string()?;
            r.skip(4)?;
        }
        3 => {
            r.skip(1)?;
            let _owner = r.u32()?;
            let users = r.u32()? as usize;
            r.skip(users.checked_mul(4)?)?;
            r.skip(8)?;
            if fg == 5814 {
                r.skip(16)?;
            }
        }
        4 => r.skip(5)?,
        8 => r.skip(1)?,
        9 => {
            r.skip(4)?;
            if fg == 10656 {
                r.skip(4)?;
            }
        }
        10 => r.skip(5)?,
        11 => {
            r.skip(4)?;
            r.string()?;
        }
        14 => {
            r.string()?;
            r.skip(1 + 2 + 2 + 18)?;
        }
        15 => r.skip(4)?,
        16 => r.skip(1)?,
        17 | 22 | 34 | 45 | 51 | 52 | 58 | 59 | 74 => {}
        18 => r.skip(5)?,
        19 => r.skip(18)?,
        20 => {
            let len = r.u16()? as usize;
            r.skip(len)?;
        }
        21 => {
            r.string()?;
            r.skip(5)?;
        }
        23 => r.skip(4)?,
        24 => r.skip(8)?,
        25 => {
            r.skip(1)?;
            let n = r.u32()? as usize;
            r.skip(n.checked_div(2)?.checked_mul(8)?)?;
        }
        26 => r.skip(5)?,
        27 => r.skip(4)?,
        28 => r.skip(6)?,
        30 => r.skip(5)?,
        31 => {
            r.skip(1)?;
            r.string()?;
            r.skip(4 + 4 + 4 + 1 + 4 + 4 + 4 + 4)?;
        }
        32 => {
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        33 => {
            if fg == 3394 {
                r.string()?;
            }
        }
        35 => {
            r.skip(4)?;
            r.string()?;
        }
        36 => {
            r.string()?;
            r.skip(12)?;
        }
        37 => {
            r.string()?;
            let n = r.u32()? as usize;
            r.skip(4 + n.checked_mul(4)?)?;
        }
        38 | 39 | 40 | 41 | 50 | 57 | 73 | 79 => r.skip(4)?,
        42 => r.skip(21)?,
        43 => r.skip(16)?,
        44 => {
            r.skip(1)?;
            r.skip(4)?;
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        47 => {
            r.string()?;
            r.skip(5)?;
        }
        48 => {
            r.string()?;
            r.skip(4 + 4 + 5 + 1 + 2 + 2)?;
            r.skip(2)?;
            r.skip(2 + 4)?;
        }
        49 => r.skip(9)?,
        53 => r.skip(8)?,
        54 => {
            let len = r.u16()? as usize;
            for _ in 0..len / 13 {
                r.skip(3)?;
                r.u32()?;
                r.skip(2)?;
                r.u32()?;
            }
        }
        55 => {
            r.skip(4)?;
            let n = r.u32()? as usize;
            r.skip(n.checked_div(2)?.checked_mul(8)?.checked_add(12)?)?;
        }
        56 => {
            r.string()?;
            r.skip(4)?;
        }
        60 => r.skip(5)?,
        61 => r.skip(35)?,
        62 => r.skip(14)?,
        63 => {
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(15)?.checked_add(8)?)?;
        }
        65 => r.skip(17)?,
        66 => r.skip(1)?,
        67 => {
            r.skip(4)?;
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        68 => {
            r.skip(4)?;
            r.string()?;
            r.string()?;
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        69 => r.skip(16)?,
        72 => {
            r.skip(4)?;
            r.u32()?;
            r.skip(4)?;
        }
        75 => {
            let state = r.u32()?;
            r.skip(2)?;
            if state == 2 {
                r.skip(1)?;
            }
        }
        77 => {
            r.skip(4)?;
            let n = r.u32()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        78 => r.skip(4)?,
        80 => r.skip(8)?,
        81 => {
            r.u32()?;
            r.skip(2)?;
            let n = r.u16()? as usize;
            r.skip(n.checked_mul(4)?)?;
        }
        _ => return None,
    }
    Some(())
}

struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let end = self.pos.checked_add(n)?;
        let bytes = self.data.get(self.pos..end)?;
        self.pos = end;
        Some(bytes)
    }

    fn skip(&mut self, n: usize) -> Option<()> {
        self.take(n).map(|_| ())
    }

    fn u8(&mut self) -> Option<u8> {
        Some(*self.take(1)?.first()?)
    }

    fn u16(&mut self) -> Option<u16> {
        Some(u16::from_le_bytes(self.take(2)?.try_into().ok()?))
    }

    fn u32(&mut self) -> Option<u32> {
        Some(u32::from_le_bytes(self.take(4)?.try_into().ok()?))
    }

    fn string(&mut self) -> Option<String> {
        let len = self.u16()? as usize;
        String::from_utf8(self.take(len)?.to_vec()).ok()
    }
}
