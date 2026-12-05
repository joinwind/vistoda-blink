//! Tidy a recording's MPEG-TS while it is written; pictures are never re-encoded.
//!
//! - Only the first audio track is kept (Blink repeats it).
//! - A video picture with lost or flagged packets is left out, together with
//!   what follows up to the next key frame.
//! - The picture still being received when the recording stops is not written.
//!
//! Packets are held until the program map is known, then video is held back one
//! picture at a time. A stream whose map is never understood passes unchanged.

#[path = "ts_packet.rs"]
mod ts_packet;

use std::collections::HashMap;

use ts_packet::{PACKET, Packet, is_key_picture, pes_is_complete, rewrite_pmt, tables};

/// A picture larger than this is not a picture: give up on it.
const MAX_PICTURE_BYTES: usize = 4 * 1024 * 1024;
/// A live view may start in the middle: wait this long for the program map.
const MAX_WAITING: usize = 8 * 1024;

#[derive(Default)]
#[allow(clippy::struct_excessive_bools)] // Independent facts about the stream.
pub struct TsCleaner {
    partial: Vec<u8>,
    /// Packets received before the program map; `mapped` ends the wait.
    waiting: Vec<[u8; PACKET]>,
    mapped: bool,
    pmt_pid: Option<u16>,
    video_pid: Option<u16>,
    dropped_pids: Vec<u16>,
    /// Last continuity counter received and written, per PID.
    received: HashMap<u16, u8>,
    written: HashMap<u16, u8>,
    picture: Vec<[u8; PACKET]>,
    hevc: bool,
    left_out: u32,
    damaged: bool,
    need_key: bool,
}

impl TsCleaner {
    /// Feed received bytes; returns what is ready to be written.
    pub fn push(&mut self, chunk: &[u8]) -> Vec<u8> {
        self.partial.extend_from_slice(chunk);
        let buffer = std::mem::take(&mut self.partial);
        let mut output = Vec::with_capacity(buffer.len());
        let mut rest = buffer.as_slice();
        while let Some((raw, tail)) = rest.split_first_chunk::<PACKET>() {
            if raw[0] == 0x47 {
                self.receive(*raw, &mut output);
                rest = tail;
            } else {
                rest = &rest[1..]; // Resynchronise on the next sync byte.
            }
        }
        self.partial = rest.to_vec();
        output
    }

    /// The recording stopped: write the held picture only if it is complete.
    pub fn finish(mut self) -> Vec<u8> {
        let mut output = Vec::new();
        if self.video_pid.is_none() {
            output.extend(self.waiting.iter().flatten());
            output.append(&mut self.partial);
        } else if pes_is_complete(&self.picture) == Some(true) {
            self.flush(&mut output);
        }
        if self.left_out > 0 || !self.dropped_pids.is_empty() {
            tracing::info!(
                damaged_pictures = self.left_out,
                extra_audio_tracks = self.dropped_pids.len(),
                "recording tidied"
            );
        }
        output
    }

    fn receive(&mut self, raw: [u8; PACKET], output: &mut Vec<u8>) {
        if self.mapped {
            return self.packet(raw, output);
        }
        self.waiting.push(raw);
        let packet = Packet::read(&raw);
        if packet.starts && packet.pid == 0 {
            self.pmt_pid = tables::program_map_pid(packet.payload(&raw)).or(self.pmt_pid);
        }
        let found = packet.starts
            && Some(packet.pid) == self.pmt_pid
            && rewrite_pmt(&mut { raw }).is_some_and(|streams| {
                self.video_pid = streams.video;
                self.hevc = streams.hevc;
                self.dropped_pids = streams.dropped;
                self.video_pid.is_some()
            });
        if found || self.waiting.len() >= MAX_WAITING {
            self.mapped = true;
            for held in std::mem::take(&mut self.waiting) {
                self.packet(held, output);
            }
        }
    }

    fn packet(&mut self, mut raw: [u8; PACKET], output: &mut Vec<u8>) {
        let packet = Packet::read(&raw);
        let pid = packet.pid;
        if self.dropped_pids.contains(&pid) {
            return;
        }
        if packet.starts && pid == 0 {
            self.pmt_pid = tables::program_map_pid(packet.payload(&raw)).or(self.pmt_pid);
        } else if packet.starts
            && Some(pid) == self.pmt_pid
            && let Some(streams) = rewrite_pmt(&mut raw)
        {
            self.video_pid = streams.video;
            self.hevc = streams.hevc;
            self.dropped_pids = streams.dropped;
        }
        if Some(pid) == self.video_pid {
            self.video(raw, &packet, output);
        } else if !packet.error {
            self.write(raw, output);
        }
    }

    fn video(&mut self, raw: [u8; PACKET], packet: &Packet, output: &mut Vec<u8>) {
        let mut lost = packet.error;
        if packet.has_payload
            && let Some(last) = self.received.insert(packet.pid, packet.counter)
            && !packet.discontinuity
        {
            if last == packet.counter {
                return; // A repeated packet, allowed by MPEG-TS.
            }
            lost |= packet.counter != (last + 1) & 0x0f;
        }
        // A gap right before a new picture may be the end of the held one.
        self.damaged |= lost;
        if packet.starts {
            self.flush(output);
            self.damaged = packet.error;
        } else if self.picture.is_empty() {
            return; // The tail of a picture whose start is not here.
        }
        self.picture.push(raw);
        if self.picture.len() * PACKET > MAX_PICTURE_BYTES {
            self.picture.clear();
            self.need_key = true;
        }
    }

    fn flush(&mut self, output: &mut Vec<u8>) {
        let picture = std::mem::take(&mut self.picture);
        if picture.is_empty() {
            return;
        }
        if self.damaged || pes_is_complete(&picture) == Some(false) {
            self.need_key = true;
            self.left_out += 1;
            return;
        }
        if self.need_key && !is_key_picture(&picture, self.hevc) {
            self.left_out += 1;
            return;
        }
        self.need_key = false;
        for raw in picture {
            self.write(raw, output);
        }
    }

    /// Renumber continuity counters so what was left out does not read as loss.
    fn write(&mut self, mut raw: [u8; PACKET], output: &mut Vec<u8>) {
        let packet = Packet::read(&raw);
        if packet.pid != 0x1fff {
            let next = match self.written.get(&packet.pid) {
                Some(last) if packet.has_payload => (last + 1) & 0x0f,
                Some(last) => *last,
                None => packet.counter,
            };
            self.written.insert(packet.pid, next);
            raw[3] = (raw[3] & 0xf0) | next;
        }
        output.extend_from_slice(&raw);
    }
}

#[cfg(test)]
#[path = "ts_clean_tests.rs"]
mod tests;
