//! The count drawn into the icon. Linux only needs it: KDE shows no text beside an indicator's icon.

/// The digits and `+`, three pixels wide and five high, one row in three bits.
const GLYPHS: [[u8; 5]; 11] = [
    [7, 5, 5, 5, 7],
    [2, 6, 2, 2, 7],
    [7, 1, 7, 4, 7],
    [7, 1, 7, 1, 7],
    [5, 5, 7, 1, 1],
    [7, 4, 7, 1, 7],
    [7, 4, 7, 5, 7],
    [7, 1, 1, 1, 1],
    [7, 5, 7, 5, 7],
    [7, 5, 7, 1, 7],
    [0, 2, 7, 2, 0],
];
const PLUS: usize = 10;
const SCALE: u32 = 2;
const PAD: u32 = 2;
const RED: [u8; 4] = [0xd9, 0x2d, 0x20, 0xff];
const WHITE: [u8; 4] = [0xff; 4];

/// The RGBA picture with COUNT on a red plate in its lower right corner. At 0 it stays as it is.
pub fn with_count(rgba: &[u8], width: u32, height: u32, count: usize) -> Vec<u8> {
    let mut picture = rgba.to_vec();
    let glyphs: &[usize] = match count {
        0 => return picture,
        1..=9 => &[count],
        _ => &[9, PLUS],
    };
    let digits = glyphs.len() as u32;
    let plate_width = digits * 4 * SCALE - SCALE + 2 * PAD;
    let plate_height = 5 * SCALE + 2 * PAD;
    let (left, top) = (width - plate_width, height - plate_height);
    let mut paint = |x: u32, y: u32, colour: [u8; 4]| {
        let at = ((y * width + x) * 4) as usize;
        picture[at..at + 4].copy_from_slice(&colour);
    };
    for y in top..height {
        for x in left..width {
            paint(x, y, RED);
        }
    }
    for (place, glyph) in glyphs.iter().enumerate() {
        let start = left + PAD + place as u32 * 4 * SCALE;
        for y in 0..5 * SCALE {
            let bits = GLYPHS[*glyph][(y / SCALE) as usize];
            for x in 0..3 * SCALE {
                if bits & (4 >> (x / SCALE)) != 0 {
                    paint(start + x, top + PAD + y, WHITE);
                }
            }
        }
    }
    picture
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pixel(picture: &[u8], x: usize, y: usize) -> &[u8] {
        &picture[(y * 32 + x) * 4..][..4]
    }

    #[test]
    fn no_count_leaves_the_icon_alone() {
        let plain = vec![0; 32 * 32 * 4];
        assert_eq!(with_count(&plain, 32, 32, 0), plain);
    }

    #[test]
    fn the_count_sits_in_the_lower_right_corner() {
        let plain = vec![0; 32 * 32 * 4];
        let one = with_count(&plain, 32, 32, 1);
        assert_eq!(pixel(&one, 31, 31), RED);
        assert_eq!(pixel(&one, 0, 0), [0; 4]);
        // The plate of one digit is 10 by 14, and the top of a 1 is its middle column.
        assert_eq!(pixel(&one, 22 + 2 + 2, 18 + 2), WHITE);
        assert_eq!(
            with_count(&plain, 32, 32, 10),
            with_count(&plain, 32, 32, 250)
        );
    }
}
