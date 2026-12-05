use super::{
    TsCleaner,
    ts_packet::{PACKET, Packet, crc32},
};

const PMT: u16 = 0x1000;
const VIDEO: u16 = 0x100;
const AUDIO: u16 = 0x101;
const SECOND_AUDIO: u16 = 0x102;
const KEY: u8 = 0x65;
const DELTA: u8 = 0x41;

fn packet(pid: u16, counter: u8, starts: bool, payload: &[u8]) -> Vec<u8> {
    let [high, low] = pid.to_be_bytes();
    let mut raw = vec![0x47, high | if starts { 0x40 } else { 0 }, low];
    raw.push(0x10 | (counter & 0x0f));
    raw.extend_from_slice(payload);
    raw.resize(PACKET, 0xff);
    raw
}

fn table(pid: u16, id: u8, body: &[u8]) -> Vec<u8> {
    let length = u8::try_from(body.len() + 9).unwrap_or(0);
    let mut section = vec![id, 0xb0, length, 0, 1, 0xc1, 0, 0];
    section.extend_from_slice(body);
    section.extend_from_slice(&crc32(&section).to_be_bytes());
    section.insert(0, 0);
    packet(pid, 0, true, &section)
}

fn entry(kind: u8, pid: u16) -> [u8; 5] {
    let [high, low] = pid.to_be_bytes();
    [kind, 0xe0 | high, low, 0xf0, 0]
}

fn header() -> Vec<u8> {
    header_of(0x1b)
}

fn header_of(video: u8) -> Vec<u8> {
    let mut stream = table(0, 0x00, &[0, 1, 0xf0, 0x00]);
    let mut body = vec![0xe1, 0x00, 0xf0, 0];
    for item in [
        entry(video, VIDEO),
        entry(0x0f, AUDIO),
        entry(0x0f, SECOND_AUDIO),
    ] {
        body.extend_from_slice(&item);
    }
    stream.extend(table(PMT, 0x02, &body));
    stream
}

/// The first packet of a video picture; `mark` identifies it in the output.
fn picture(counter: u8, nal: u8, mark: u8) -> Vec<u8> {
    packet(
        VIDEO,
        counter,
        true,
        &[0, 0, 1, 0xe0, 0, 0, 0x80, 0, 0, 0, 0, 1, nal, mark],
    )
}

fn packets(output: &[u8]) -> Vec<[u8; PACKET]> {
    output.as_chunks::<PACKET>().0.to_vec()
}

fn marks(output: &[u8]) -> Vec<u8> {
    packets(output)
        .iter()
        .filter(|raw| Packet::read(raw).pid == VIDEO && Packet::read(raw).starts)
        .map(|raw| raw[17])
        .collect()
}

fn clean(stream: &[u8], chunk: usize) -> Vec<u8> {
    let mut cleaner = TsCleaner::default();
    let mut output: Vec<u8> = stream
        .chunks(chunk)
        .flat_map(|part| cleaner.push(part))
        .collect();
    output.extend(cleaner.finish());
    output
}

#[test]
fn keeps_one_audio_track_and_a_valid_program_map() {
    let mut stream = header();
    stream.extend(packet(AUDIO, 0, true, &[1]));
    stream.extend(packet(SECOND_AUDIO, 0, true, &[2]));
    // The recording may start before the first program map.
    let mut early = packet(SECOND_AUDIO, 15, false, &[3]);
    early.extend(stream);
    let stream = early;
    let output = clean(&stream, 100);
    let pids: Vec<u16> = packets(&output)
        .iter()
        .map(|raw| Packet::read(raw).pid)
        .collect();
    assert_eq!(pids, [0, PMT, AUDIO]);
    let map = packets(&output)[1];
    let length = 3 + usize::from(map[7]);
    assert_eq!(length, 12 + 2 * 5 + 4, "two streams are listed");
    assert_eq!(
        crc32(&map[5..5 + length]),
        0,
        "the checksum covers the table"
    );
}

#[test]
fn a_lost_packet_drops_pictures_up_to_the_next_key_frame() {
    let mut stream = header();
    stream.extend(picture(0, KEY, 1));
    stream.extend(picture(1, DELTA, 2));
    // Counter 2 never arrives: picture 2 may be cut short.
    stream.extend(picture(3, DELTA, 3));
    stream.extend(picture(4, DELTA, 4));
    stream.extend(picture(5, KEY, 5));
    stream.extend(picture(6, DELTA, 6));
    stream.extend(picture(7, DELTA, 7));
    let output = clean(&stream, 333);
    assert_eq!(marks(&output), [1, 5, 6], "the last picture is not written");
    let counters: Vec<u8> = packets(&output)
        .iter()
        .filter(|raw| Packet::read(raw).pid == VIDEO)
        .map(|raw| Packet::read(raw).counter)
        .collect();
    assert_eq!(counters, [0, 1, 2], "no gap is left behind");
}

#[test]
fn unknown_data_passes_through_unchanged() {
    assert_eq!(clean(&[0x47, 42], 2), [0x47, 42]);
    let other = packet(0x30, 5, false, &[9]);
    assert_eq!(clean(&other, 50), other);
}

#[test]
fn hevc_recovers_at_an_irap_picture() {
    // NAL headers: 0x26 is IDR_W_RADL, 0x02 a trailing picture.
    let mut stream = header_of(0x24);
    stream.extend(picture(0, 0x26, 1));
    stream.extend(picture(2, 0x02, 2));
    stream.extend(picture(3, 0x02, 3));
    stream.extend(picture(4, 0x26, 4));
    stream.extend(picture(5, 0x02, 5));
    assert_eq!(marks(&clean(&stream, 188)), [4]);
}
