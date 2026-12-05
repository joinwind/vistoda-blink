//! The few parts of MPEG-TS the recording cleaner reads.

pub const PACKET: usize = 188;
const HEVC: u8 = 0x24;
const VIDEO_TYPES: [u8; 2] = [0x1b, HEVC];
const AUDIO_TYPES: [u8; 4] = [0x03, 0x04, 0x0f, 0x11];

#[allow(clippy::struct_excessive_bools)] // One field per header flag.
pub struct Packet {
    pub pid: u16,
    pub counter: u8,
    pub error: bool,
    pub starts: bool,
    pub has_payload: bool,
    pub discontinuity: bool,
    pub random_access: bool,
    offset: usize,
}

impl Packet {
    pub fn read(raw: &[u8; PACKET]) -> Self {
        let adaptation = raw[3] & 0x20 != 0;
        let length = if adaptation { usize::from(raw[4]) } else { 0 };
        let flags = if length > 0 { raw[5] } else { 0 };
        let offset = if adaptation { 5 + length } else { 4 };
        Self {
            pid: u16::from_be_bytes([raw[1] & 0x1f, raw[2]]),
            counter: raw[3] & 0x0f,
            error: raw[1] & 0x80 != 0,
            starts: raw[1] & 0x40 != 0,
            has_payload: raw[3] & 0x10 != 0 && offset < PACKET,
            discontinuity: flags & 0x80 != 0,
            random_access: flags & 0x40 != 0,
            offset: offset.min(PACKET),
        }
    }

    pub fn payload<'a>(&self, raw: &'a [u8; PACKET]) -> &'a [u8] {
        if self.has_payload {
            &raw[self.offset..]
        } else {
            &[]
        }
    }
}

fn picture_bytes(picture: &[[u8; PACKET]]) -> Vec<u8> {
    picture
        .iter()
        .flat_map(|raw| Packet::read(raw).payload(raw).to_vec())
        .collect()
}

/// `None` when the PES header declares no length (usual for video).
pub fn pes_is_complete(picture: &[[u8; PACKET]]) -> Option<bool> {
    let first = picture.first()?;
    let header = Packet::read(first).payload(first);
    let declared = usize::from(u16::from_be_bytes([*header.get(4)?, *header.get(5)?]));
    (declared != 0).then(|| picture_bytes(picture).len() >= declared + 6)
}

/// A flagged random access point, an H.264 IDR slice or an HEVC IRAP slice.
pub fn is_key_picture(picture: &[[u8; PACKET]], hevc: bool) -> bool {
    picture
        .first()
        .is_some_and(|raw| Packet::read(raw).random_access)
        || picture_bytes(picture)
            .windows(4)
            .any(|bytes| bytes[..3] == [0, 0, 1] && is_key_unit(bytes[3], hevc))
}

/// The first byte of a NAL unit header, forbidden bit clear.
fn is_key_unit(header: u8, hevc: bool) -> bool {
    if hevc {
        header & 0x80 == 0 && (16..=21).contains(&(header >> 1))
    } else {
        header & 0x9f == 5
    }
}

pub struct Streams {
    pub video: Option<u16>,
    pub hevc: bool,
    pub dropped: Vec<u16>,
}

pub mod tables {
    /// The program map PID named by a program association section.
    pub fn program_map_pid(payload: &[u8]) -> Option<u16> {
        let section = section(payload, 0x00)?;
        section
            .get(8..section.len().checked_sub(4)?)?
            .as_chunks::<4>()
            .0
            .iter()
            .find(|entry| entry[..2] != [0, 0])
            .map(|entry| u16::from_be_bytes([entry[2] & 0x1f, entry[3]]))
    }

    /// A whole section held by one packet.
    pub(super) fn section(payload: &[u8], table: u8) -> Option<&[u8]> {
        let start = 1 + usize::from(*payload.first()?);
        let head = payload.get(start..start + 3)?;
        let length = usize::from(u16::from_be_bytes([head[1] & 0x0f, head[2]]));
        (head[0] == table)
            .then(|| payload.get(start..start + 3 + length))
            .flatten()
    }
}

/// Read a program map and remove every audio entry after the first from it.
pub fn rewrite_pmt(raw: &mut [u8; PACKET]) -> Option<Streams> {
    let packet = Packet::read(raw);
    let payload = packet.payload(raw);
    let section = tables::section(payload, 0x02)?;
    let body = section.len().checked_sub(4)?;
    let info = usize::from(u16::from_be_bytes([
        section.get(10)? & 0x0f,
        *section.get(11)?,
    ]));
    let mut kept = section.get(..12 + info)?.to_vec();
    let mut streams = Streams {
        video: None,
        hevc: false,
        dropped: Vec::new(),
    };
    let mut audio = false;
    let mut at = 12 + info;
    while at + 5 <= body {
        let pid = u16::from_be_bytes([section[at + 1] & 0x1f, section[at + 2]]);
        let extra = usize::from(u16::from_be_bytes([
            section[at + 3] & 0x0f,
            section[at + 4],
        ]));
        let entry = section.get(at..at + 5 + extra)?;
        if VIDEO_TYPES.contains(&entry[0]) && streams.video.is_none() {
            streams.video = Some(pid);
            streams.hevc = entry[0] == HEVC;
        }
        if AUDIO_TYPES.contains(&entry[0]) && std::mem::replace(&mut audio, true) {
            streams.dropped.push(pid);
        } else {
            kept.extend_from_slice(entry);
        }
        at += 5 + extra;
    }
    if !streams.dropped.is_empty() {
        let start = PACKET - payload.len() + 1 + usize::from(payload[0]);
        write_section(raw, start, kept)?;
    }
    Some(streams)
}

fn write_section(raw: &mut [u8; PACKET], start: usize, mut section: Vec<u8>) -> Option<()> {
    // The length counts everything after it, the checksum included.
    let length = u16::try_from(section.len() - 3 + 4).ok()?.to_be_bytes();
    section[1] = (section[1] & 0xf0) | length[0];
    section[2] = length[1];
    section.extend_from_slice(&crc32(&section).to_be_bytes());
    let tail = raw.get_mut(start..)?;
    tail.fill(0xff);
    tail.get_mut(..section.len())?.copy_from_slice(&section);
    Some(())
}

/// CRC-32/MPEG-2, as used by program tables.
pub fn crc32(data: &[u8]) -> u32 {
    data.iter().fold(u32::MAX, |crc, byte| {
        (0..8).fold(crc ^ (u32::from(*byte) << 24), |value, _| {
            if value & 0x8000_0000 == 0 {
                value << 1
            } else {
                (value << 1) ^ 0x04c1_1db7
            }
        })
    })
}
