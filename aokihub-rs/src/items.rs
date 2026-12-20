//! Decoder for the Growtopia ``items.dat`` file.
//!
//! Byte layout (little-endian), see the Python reference ``items_dat.py``:
//!   i16 version, i32 item_count, then item_count records (partial decode is
//!   allowed for truncated files).

#[derive(Clone)]
pub struct Item {
    pub id: i32,
    pub name: String,
    pub texture: String,
    pub flags: u16,
    pub item_type: u8,
    pub material: u8,
    pub texture_hash: i32,
    pub visual_effect: u8,
    pub cooking_time: i32,
    pub texture_x: u8,
    pub texture_y: u8,
    pub storage: u8,
    pub stripey: u8,
    pub collision: u8,
    pub break_hits: u8,
    pub reset_state: i32,
    pub body_part: u8,
    pub rarity: i16,
    pub max_amount: u8,
    pub extra_file: String,
    pub audio_volume: i32,
    pub ingredient: i32,
    pub grow_time: i32,
    pub fx_flags: i32,
    pub tile_range: i32,
    pub vault_capacity: i32,
    pub punch_options: Option<String>,
    pub flags3: Option<i32>,
    pub light_range: Option<i32>,
    pub unknown_int3: Option<i32>,
    pub can_sit: Option<u8>,
    pub player_offset_x: Option<i32>,
    pub player_offset_y: Option<i32>,
    pub chair_texture: Option<String>,
    pub item_renderer: Option<String>,
    pub extra_flags1: Option<i32>,
    pub item_renderer_hash: Option<i32>,
    pub info: Option<String>,
    pub recipe: Option<(u16, u16)>,
}

const KEY: [u8; 16] = *b"PBG892FXX982ABC*";
const SUPPORTED_MAX_VERSION: i32 = 27;

struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn new(data: &'a [u8]) -> Self {
        Reader { data, pos: 0 }
    }

    fn remaining(&self) -> usize {
        self.data.len() - self.pos
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        if self.pos + n > self.data.len() {
            return Err("unexpected end of items.dat".to_string());
        }
        let chunk = &self.data[self.pos..self.pos + n];
        self.pos += n;
        Ok(chunk)
    }

    fn u8(&mut self) -> Result<u8, String> {
        Ok(self.take(1)?[0])
    }

    fn u16(&mut self) -> Result<u16, String> {
        let b = self.take(2)?;
        Ok(u16::from_le_bytes([b[0], b[1]]))
    }

    fn i16(&mut self) -> Result<i16, String> {
        Ok(self.u16()? as i16)
    }

    fn i32(&mut self) -> Result<i32, String> {
        let b = self.take(4)?;
        Ok(i32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }

    fn string(&mut self, item_id: Option<i32>) -> Result<String, String> {
        let len = self.i16()?;
        let len = if len < 0 { 0 } else { len as usize };
        let len = if len > 65535 { 65535 } else { len };
        let raw = self.take(len)?;
        if let Some(id) = item_id {
            let mut out = Vec::with_capacity(raw.len());
            for (i, &b) in raw.iter().enumerate() {
                let idx = ((id as i64 + i as i64).rem_euclid(KEY.len() as i64)) as usize;
                out.push(b ^ KEY[idx]);
            }
            return Ok(String::from_utf8_lossy(&out).into_owned());
        }
        Ok(String::from_utf8_lossy(raw).into_owned())
    }
}

fn read_item(reader: &mut Reader, version: i32) -> Result<Item, String> {
    let id = reader.i32()?;
    let flags = reader.u16()?;
    let item_type = reader.u8()?;
    let material = reader.u8()?;

    let name = reader.string(Some(id))?;
    let texture = reader.string(None)?;

    let texture_hash = reader.i32()?;
    let visual_effect = reader.u8()?;
    let cooking_time = reader.i32()?;

    let texture_x = reader.u8()?;
    let texture_y = reader.u8()?;
    let storage = reader.u8()?;
    let stripey = reader.u8()?;
    let collision = reader.u8()?;
    let break_hits = reader.u8()? / 6;

    let reset_state = reader.i32()?;
    let body_part = reader.u8()?;
    let rarity = reader.i16()?;
    let max_amount = reader.u8()?;

    let extra_file = reader.string(None)?;
    let _extra_file_hash = reader.i32()?;
    let audio_volume = reader.i32()?;

    // pet name / prefix / suffix / ability
    for _ in 0..4 {
        reader.string(None)?;
    }
    // seed base, overlay, tree base, leaves
    for _ in 0..4 {
        reader.u8()?;
    }
    let _seed_color = reader.i32()?;
    let _seed_overlay_color = reader.i32()?;
    let ingredient = reader.i32()?;
    let grow_time = reader.i32()?;
    let fx_flags = reader.i32()?;

    // extra_options, texture2, extra_options2
    for _ in 0..3 {
        reader.string(None)?;
    }
    let _unknown_int1 = reader.i32()?;
    let _unknown_int2 = reader.i32()?;
    let _flags2 = reader.i32()?;
    reader.take(60)?; // extra bytes

    let tile_range = reader.i32()?;
    let vault_capacity = reader.i32()?;

    let mut item = Item {
        id,
        name,
        texture,
        flags,
        item_type,
        material,
        texture_hash,
        visual_effect,
        cooking_time,
        texture_x,
        texture_y,
        storage,
        stripey,
        collision,
        break_hits,
        reset_state,
        body_part,
        rarity,
        max_amount,
        extra_file,
        audio_volume,
        ingredient,
        grow_time,
        fx_flags,
        tile_range,
        vault_capacity,
        punch_options: None,
        flags3: None,
        light_range: None,
        unknown_int3: None,
        can_sit: None,
        player_offset_x: None,
        player_offset_y: None,
        chair_texture: None,
        item_renderer: None,
        extra_flags1: None,
        item_renderer_hash: None,
        info: None,
        recipe: None,
    };

    if version >= 11 {
        item.punch_options = Some(reader.string(None)?);
    }
    if version >= 12 {
        item.flags3 = Some(reader.i32()?);
        reader.take(9)?;
    }
    if version >= 13 {
        item.light_range = Some(reader.i32()?);
    }
    if version >= 14 {
        item.unknown_int3 = Some(reader.i32()?);
    }
    if version >= 15 {
        item.can_sit = Some(reader.u8()?);
        item.player_offset_x = Some(reader.i32()?);
        item.player_offset_y = Some(reader.i32()?);
        let _ = reader.i32()?; // chair_texture_x
        let _ = reader.i32()?; // chair_texture_y
        let _ = reader.i32()?; // chair_leg_offset_x
        let _ = reader.i32()?; // chair_leg_offset_y
        item.chair_texture = Some(reader.string(None)?);
    }
    if version >= 16 {
        item.item_renderer = Some(reader.string(None)?);
    }
    if version >= 17 {
        item.extra_flags1 = Some(reader.i32()?);
    }
    if version >= 18 {
        item.item_renderer_hash = Some(reader.i32()?);
    }
    if version >= 19 {
        reader.take(9)?;
    }
    if version >= 21 {
        let _ = reader.i16()?; // unknown_short1
    }
    if version >= 22 {
        item.info = Some(reader.string(None)?);
    }
    if version >= 23 {
        item.recipe = Some((reader.u16()?, reader.u16()?));
    }
    if version >= 24 {
        reader.u8()?; // trailing byte
        reader.take(9)?;
    }

    Ok(item)
}

/// Decode the raw ``items.dat`` bytes.
///
/// Returns ``(version, items)``. Truncated files decode partially: decoding
/// stops at the last complete record.
pub fn parse_items(data: &[u8]) -> Result<(u16, Vec<Item>), String> {
    if data.len() < 6 {
        return Err("file is too small to be an items.dat".to_string());
    }
    let mut reader = Reader::new(data);
    let version = reader.i16()? as i32;
    if version < 1 || version > SUPPORTED_MAX_VERSION {
        return Err(format!(
            "unsupported items.dat version {} (expected 1..{})",
            version, SUPPORTED_MAX_VERSION
        ));
    }
    let declared = reader.i32()?;
    if declared <= 0 || declared > 500000 {
        return Err(format!("implausible item count: {}", declared));
    }

    let mut items: Vec<Item> = Vec::new();
    while items.len() < declared as usize && reader.remaining() >= 16 {
        match read_item(&mut reader, version) {
            Ok(item) => {
                // Records are stored in ID order.
                if item.id != items.len() as i32 {
                    break;
                }
                items.push(item);
            }
            Err(_) => break,
        }
    }
    Ok((version as u16, items))
}
