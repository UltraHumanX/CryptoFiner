// GPL-3.0-or-later
// Safety contract for all exports: the caller retains ownership and keeps each
// aligned allocation alive for the call, readable/writable for the declared
// element count, with exclusive non-overlapping outputs. Addresses and actual
// allocation capacities cannot be authenticated here. Never pass foreign strides.
// clip reads 4*n floats, typical reads n RGBA tuples per image and writes 6
// floats, panel_layout writes 5. scatter requires k planes of n floats each.
fn valid<T>(p: *const T, n: usize) -> bool {
    let bytes = n.checked_mul(std::mem::size_of::<T>());
    !p.is_null()
        && p.is_aligned()
        && n > 0
        && bytes.is_some_and(|b| b <= isize::MAX as usize && (p as usize).checked_add(b).is_some())
}
// The caller remains responsible for allocation capacity.
fn span<T>(p: *const T, n: usize) -> (usize, usize) {
    (p as usize, p as usize + n * std::mem::size_of::<T>())
}
fn overlaps(a: (usize, usize), b: (usize, usize)) -> bool {
    a.0 < b.1 && b.0 < a.1
}
fn separate(reads: &[(usize, usize)], writes: &mut [(usize, usize)]) -> bool {
    writes.sort_unstable();
    !writes.windows(2).any(|w| overlaps(w[0], w[1]))
        && !writes
            .iter()
            .any(|&w| reads.iter().any(|&r| overlaps(r, w)))
}
use std::slice::{from_raw_parts as read, from_raw_parts_mut as write};

// SSE2 is baseline on x86-64. The caller validates both disjoint n-byte spans.
#[cfg(target_arch = "x86_64")]
unsafe fn undo_zip_sse2(p: *const u8, q: *mut u8, n: usize) {
    use std::arch::x86_64::*;
    #[inline]
    unsafe fn scan(p: *const u8, carry: &mut __m128i) -> __m128i {
        let mut v = _mm_loadu_si128(p.cast());
        v = _mm_add_epi8(v, _mm_slli_si128::<1>(v));
        v = _mm_add_epi8(v, _mm_slli_si128::<2>(v));
        v = _mm_add_epi8(v, _mm_slli_si128::<4>(v));
        v = _mm_add_epi8(v, _mm_slli_si128::<8>(v));
        // Subtracting 128 per delta affects only odd-length prefixes modulo 256.
        v = _mm_xor_si128(v, _mm_set1_epi16(128));
        v = _mm_add_epi8(v, *carry);
        let last = _mm_shufflehi_epi16::<255>(_mm_unpackhi_epi8(v, v));
        *carry = _mm_shuffle_epi32::<255>(last);
        v
    }

    let pairs = n / 2;
    let half = n - pairs;
    // The odd stream continues the same predictor. Its initial value depends
    // on the sum of all even-stream deltas, including a possible extra byte.
    let mut sums = _mm_setzero_si128();
    let mut i = 0;
    while i + 16 <= half {
        sums = _mm_add_epi8(sums, _mm_loadu_si128(p.add(i).cast()));
        i += 16;
    }
    let sums = _mm_sad_epu8(sums, _mm_setzero_si128());
    let mut seed = _mm_cvtsi128_si32(_mm_add_epi64(sums, _mm_srli_si128::<8>(sums))) as u8;
    if half % 2 == 0 {
        seed ^= 128;
    }
    for j in i..half {
        seed = seed.wrapping_add(*p.add(j));
    }
    let mut even = _mm_set1_epi8(-128);
    let mut odd = _mm_set1_epi8(seed as i8);
    i = 0;
    while i + 16 <= pairs {
        let a = scan(p.add(i), &mut even);
        let b = scan(p.add(half + i), &mut odd);
        _mm_storeu_si128(q.add(2 * i).cast(), _mm_unpacklo_epi8(a, b));
        _mm_storeu_si128(q.add(2 * i + 16).cast(), _mm_unpackhi_epi8(a, b));
        i += 16;
    }
    let mut a = _mm_cvtsi128_si32(even) as u8;
    let mut b = _mm_cvtsi128_si32(odd) as u8;
    for j in i..pairs {
        a = a.wrapping_add(*p.add(j)).wrapping_sub(128);
        b = b.wrapping_add(*p.add(half + j)).wrapping_sub(128);
        *q.add(2 * j) = a;
        *q.add(2 * j + 1) = b;
    }
    if half != pairs {
        *q.add(n - 1) = seed;
    }
}

#[no_mangle]
pub unsafe extern "C" fn undo(p: *const u8, q: *mut u8, n: usize) {
    std::panic::catch_unwind(move || {
        if !(valid(p, n) && valid(q, n) && separate(&[span(p, n)], &mut [span(q, n)])) {
            return ();
        }

        #[cfg(target_arch = "x86_64")]
        if n >= 32 {
            return undo_zip_sse2(p, q, n);
        }
        let mut sum = 128u8;
        for (i, &v) in read(p, n).iter().enumerate() {
            sum = sum.wrapping_add(v).wrapping_sub(128);
            let half = (n + 1) / 2;
            *q.add(if i < half { i * 2 } else { (i - half) * 2 + 1 }) = sum;
        }
    })
    .unwrap_or(())
}
#[no_mangle]
pub unsafe extern "C" fn quant(p: *const f32, q: *mut u8, n: usize, bits: usize) {
    std::panic::catch_unwind(move || {
        if !(valid(p, n)
            && ((bits == 8 && valid(q, n)) || (bits == 16 && valid(q.cast::<u16>(), n))))
        {
            return ();
        }

        let dst = if bits == 16 {
            span(q.cast::<u16>(), n)
        } else {
            span(q, n)
        };
        if !separate(&[span(p, n)], &mut [dst]) {
            return;
        }
        let src = read(p, n);
        if bits == 16 {
            for (x, y) in src.iter().zip(write(q.cast::<u16>(), n)) {
                *y = (x.clamp(0., 1.) * 65535. + 0.5) as u16
            }
        } else {
            for (x, y) in src.iter().zip(write(q, n)) {
                *y = (x.clamp(0., 1.) * 255. + 0.5) as u8
            }
        }
    })
    .unwrap_or(())
}
#[no_mangle]
pub unsafe extern "C" fn clip(p: *const f32, q: *mut f32, n: usize) {
    std::panic::catch_unwind(move || {
        if !(n.checked_mul(4).is_some_and(|size| {
            valid(p, size) && valid(q, n) && separate(&[span(p, size)], &mut [span(q, n)])
        })) {
            return ();
        }

        for (x, y) in read(p, n * 4).chunks_exact(4).zip(write(q, n)) {
            let v = x[0].max(x[1]).max(x[2]);
            *y = if x[3] > 0.5 && !x[..3].iter().any(|a| a.is_nan()) {
                if v >= 0.995 {
                    1.
                } else if v <= 0.005 {
                    2.
                } else {
                    0.
                }
            } else {
                0.
            };
        }
    })
    .unwrap_or(())
}
#[no_mangle]
pub unsafe extern "C" fn owner(p: *const f32, b: *mut f32, q: *mut u8, n: usize, id: u8) {
    std::panic::catch_unwind(move || {
        if !(valid(p, n)
            && valid(b, n)
            && valid(q, n)
            && separate(&[span(p, n)], &mut [span(b, n), span(q, n)]))
        {
            return ();
        }

        for ((&v, best), out) in read(p, n).iter().zip(write(b, n)).zip(write(q, n)) {
            if v > *best && v >= 0.05 {
                *best = v;
                *out = id
            }
        }
    })
    .unwrap_or(())
}
use std::collections::HashMap;
// Group equal IDs within a row. Only covered pixels extend the half-open box.
#[no_mangle]
pub unsafe extern "C" fn scatter(
    ids: *const u32,
    cov: *const f32,
    n: usize,
    width: usize,
    keys: *const u32,
    planes: *const *mut f32,
    boxes: *mut [usize; 4],
    k: usize,
) {
    std::panic::catch_unwind(move || {
        if !(width > 0
            && n % width == 0
            && valid(ids, n)
            && valid(cov, n)
            && valid(keys, k)
            && valid(planes, k)
            && valid(boxes, k)
            && read(planes, k).iter().all(|&p| valid(p, n)))
        {
            return ();
        }

        let mut writes: Vec<_> = read(planes, k).iter().map(|&p| span(p, n)).collect();
        writes.push(span(boxes, k));
        if !separate(
            &[span(ids, n), span(cov, n), span(keys, k), span(planes, k)],
            &mut writes,
        ) {
            return;
        }
        let index: HashMap<u32, usize> = read(keys, k)
            .iter()
            .copied()
            .enumerate()
            .map(|(i, h)| (h, i))
            .collect();
        let out = read(planes, k);
        let bounds = write(boxes, k);
        let rows = read(ids, n)
            .chunks_exact(width)
            .zip(read(cov, n).chunks_exact(width));
        for (y, (row, coverage)) in rows.enumerate() {
            let start = y * width;
            let mut x = 0;
            while x < width {
                let v = coverage[x];
                if v <= 0. || !v.is_finite() || row[x] == 0 {
                    x += 1;
                    continue;
                }
                let id = row[x];
                let left = x;
                x += 1;
                while x < width && row[x] == id {
                    x += 1;
                }
                let Some(&i) = index.get(&id) else {
                    continue;
                };
                let dst = out[i].add(start);
                *dst.add(left) += v;
                let mut end = left + 1;
                for (j, &v) in coverage[left + 1..x].iter().enumerate() {
                    if v > 0. && v.is_finite() {
                        let col = left + 1 + j;
                        *dst.add(col) += v;
                        end = col + 1;
                    }
                }
                let b = &mut bounds[i];
                b[0] = b[0].min(y);
                b[1] = b[1].max(y + 1);
                b[2] = b[2].min(left);
                b[3] = b[3].max(end);
            }
        }
    })
    .unwrap_or(())
}
#[no_mangle]
pub unsafe extern "C" fn murmur(data: *const u8, n: usize, mut h: u32) -> u32 {
    std::panic::catch_unwind(move || {
        if n > u32::MAX as usize || (n != 0 && !valid(data, n)) {
            return 0;
        }

        let mix = |v: u32| {
            v.wrapping_mul(0xcc9e2d51)
                .rotate_left(15)
                .wrapping_mul(0x1b873593)
        };
        let bytes = if n == 0 { &[] } else { read(data, n) };
        let mut chunks = bytes.chunks_exact(4);
        for block in &mut chunks {
            h = (h ^ mix(u32::from_le_bytes(block.try_into().unwrap())))
                .rotate_left(13)
                .wrapping_mul(5)
                .wrapping_add(0xe6546b64);
        }
        let mut tail = 0;
        for &b in chunks.remainder().iter().rev() {
            tail = (tail << 8) | b as u32;
        }
        h ^= mix(tail) ^ n as u32;
        h = (h ^ (h >> 16)).wrapping_mul(0x85ebca6b);
        h = (h ^ (h >> 13)).wrapping_mul(0xc2b2ae35);
        h ^ (h >> 16)
    })
    .unwrap_or(0)
}
fn median(v: &mut [f32]) -> f32 {
    let n = v.len();
    let (low, m, _) = v.select_nth_unstable_by(n / 2, f32::total_cmp);
    if n % 2 == 1 {
        *m
    } else {
        ((*m as f64 + *low.iter().max_by(|a, b| a.total_cmp(b)).unwrap() as f64) * 0.5) as f32
    }
}
// Reuse one buffer for the six channel medians. Return false for nonfinite EXRs.
#[no_mangle]
pub unsafe extern "C" fn typical(
    mask: *const f32,
    raw: *const [f32; 4],
    rgb: *const [f32; 4],
    n: usize,
    dst: *mut f32,
) -> u8 {
    std::panic::catch_unwind(move || {
        if !(valid(mask, n)
            && valid(raw, n)
            && valid(rgb, n)
            && valid(dst, 6)
            && separate(
                &[span(mask, n), span(raw, n), span(rgb, n)],
                &mut [span(dst, 6)],
            ))
        {
            return 0;
        }

        let (mask, raw, rgb) = (read(mask, n), read(raw, n), read(rgb, n));
        if !mask
            .iter()
            .chain(raw.iter().flatten())
            .chain(rgb.iter().flatten())
            .all(|v| v.is_finite())
        {
            return 0;
        }
        let solid = |i: usize| raw[i][3] > 0. && mask[i] / raw[i][3].max(1e-5) > 0.9;
        let strict = (0..n).filter(|&i| solid(i)).take(16).count() == 16;
        let indices: Vec<_> = (0..n)
            .filter(|&i| {
                if strict {
                    solid(i)
                } else {
                    mask[i] > 0. && raw[i][3] > 0.
                }
            })
            .collect();
        if indices.is_empty() {
            return 0;
        }
        let mut tmp = Vec::with_capacity(indices.len());
        let mut result = [0.; 6];
        for c in 0..6 {
            tmp.clear();
            for &i in &indices {
                let x = rgb[i];
                let value = if c < 3 {
                    raw[i][c] / raw[i][3].max(1e-5)
                } else {
                    x[c - 3] - (0.3 * x[0] + 0.59 * x[1] + 0.11 * x[2])
                };
                if !value.is_finite() {
                    return 0;
                }
                tmp.push(value);
            }
            result[c] = median(&mut tmp);
        }
        write(dst, 6).copy_from_slice(&result);
        1
    })
    .unwrap_or(0)
}

// Region coordinates, with a sticky action card and a scrollable viewport.
#[no_mangle]
pub unsafe extern "C" fn panel_layout(
    out: *mut f32,
    scale: f32,
    top: f32,
    full: f32,
    foot: f32,
    head: f32,
    scroll: f32,
    fold: f32,
) {
    std::panic::catch_unwind(move || {
        if !(valid(out, 5)
            && scale > 0.
            && [scale, top, full, foot, head, scroll, fold]
                .iter()
                .all(|x| x.is_finite() && x.abs() < 1e12))
        {
            return ();
        }

        let h = (full + foot + head).min(top - 12. * scale).max(0.);
        let room = (h - foot - head).max(3.);
        let offset = scroll.max(0.).min((full - room).max(0.));
        let t = fold.clamp(0., 1.);
        write(out, 5).copy_from_slice(&[
            h,
            room,
            offset,
            (360. - 288. * t) * scale,
            (h - foot + (40. * scale - h + foot) * t).max(0.),
        ]);
    })
    .unwrap_or(())
}
#[no_mangle]
pub extern "C" fn panel_motion(t: f64) -> f64 {
    let t = t.clamp(0., 1.);
    1. - (1. - t).powi(4) * (1. + 4. * t)
}

// Distance in logical track pixels. Keep the release gradual outside the grip.
#[no_mangle]
pub extern "C" fn cf_drag(value: f64, lo: f64, hi: f64, width: f64, fine: u8) -> f64 {
    if ![value, lo, hi, width].iter().all(|v| v.is_finite()) || lo > hi || width < 0. {
        return 0.;
    }
    let x = value.clamp(lo, hi);
    if fine != 0 || lo >= 0. || hi <= 0. || (hi + lo).abs() > 1e-6 {
        return x;
    }
    let d = x.abs() * width / (hi - lo);
    let t = ((d - 4.) / 5.).clamp(0., 1.);
    x * t * t * (3. - 2. * t)
}
// Damped travel for the segmented control. Never used for color or opacity.
#[no_mangle]
pub extern "C" fn cf_spring(t: f64) -> f64 {
    let t = t.clamp(0., 1.);
    if t == 1. {
        return 1.;
    }
    let u = 6.6 * t;
    1. - (-5.1 * t).exp() * (u.cos() + (5.1 / 6.6) * u.sin()) * (1. - t * t).powi(2)
}

// ROI pass 0 measures global bounds. Pass 1 receives k disjoint cropped
// arrays, each with (y1-y0)*(x1-x0) elements. n covers complete rows.
#[no_mangle]
pub unsafe extern "C" fn roi(
    ids: *const u32,
    cov: *const f32,
    n: usize,
    width: usize,
    keys: *const u32,
    planes: *const *mut f32,
    boxes: *mut [usize; 4],
    k: usize,
    base: usize,
    mode: u8,
) -> u8 {
    std::panic::catch_unwind(move || {
        if !(width > 0
            && n % width == 0
            && base.checked_add(n / width).is_some()
            && mode <= 1
            && valid(ids, n)
            && valid(cov, n)
            && valid(keys, k)
            && valid(boxes, k)
            && (mode == 0 || valid(planes, k)))
        {
            return 0;
        }

        let mut reads = vec![span(ids, n), span(cov, n), span(keys, k)];
        let mut writes = vec![span(boxes, k)];
        if mode == 1 {
            reads.push(span(planes, k));
        }
        if !separate(&reads, &mut writes) {
            return 0;
        }
        let keys = read(keys, k);
        if keys[0] == 0 || keys.windows(2).any(|w| w[0] >= w[1]) {
            return 0;
        }
        let rows = read(ids, n)
            .chunks_exact(width)
            .zip(read(cov, n).chunks_exact(width));
        let outputs = if mode == 1 { read(planes, k) } else { &[] };
        if mode == 1 {
            let bounds = read(boxes, k);
            for (b, &ptr) in bounds.iter().zip(outputs) {
                let [a, z, l, r] = *b;
                if a >= z || l >= r || r > width {
                    return 0;
                }
                let Some(size) = (z - a).checked_mul(r - l) else {
                    return 0;
                };
                if !valid(ptr, size) {
                    return 0;
                }
                writes.push(span(ptr, size));
            }
            if !separate(&reads, &mut writes) {
                return 0;
            }
            // Validate every covered pixel before any writes.
            let mut last = 0;
            let mut index = None;
            for (dy, (row, coverage)) in rows.clone().enumerate() {
                let y = base + dy;
                // Solid regions dominate production mattes. Check spans in bulk;
                // at an edge only positive finite coverage requires a destination.
                for (block, ids) in row.chunks(16).enumerate() {
                    let x = block * 16;
                    let first = ids[0];
                    if ids.len() == 16 && ids.iter().all(|&id| id == first) {
                        if first == 0 {
                            continue;
                        }
                        if first != last {
                            last = first;
                            index = keys.binary_search(&first).ok();
                        }
                        let Some(j) = index else { continue };
                        let [a, z, l, r] = bounds[j];
                        if y >= a && y < z && x >= l && x + 16 <= r {
                            continue;
                        }
                    }
                    for (dx, &key) in ids.iter().enumerate() {
                        let v = coverage[x + dx];
                        if key == 0 || v <= 0. || !v.is_finite() {
                            continue;
                        }
                        if key != last {
                            last = key;
                            index = keys.binary_search(&key).ok();
                        }
                        if let Some(j) = index {
                            let [a, z, l, r] = bounds[j];
                            if y < a || y >= z || x + dx < l || x + dx >= r {
                                return 0;
                            }
                        }
                    }
                }
            }
        }
        let bounds = write(boxes, k);
        let mut last = 0;
        let mut index = None;
        for (dy, (row, coverage)) in rows.enumerate() {
            let y = base + dy;
            for (x, (&key, &v)) in row.iter().zip(coverage).enumerate() {
                if key == 0 || v <= 0. || !v.is_finite() {
                    continue;
                }
                if last != key {
                    last = key;
                    index = keys.binary_search(&key).ok();
                }
                if let Some(j) = index {
                    let b = &mut bounds[j];
                    if mode == 0 {
                        b[0] = b[0].min(y);
                        b[1] = b[1].max(y + 1);
                        b[2] = b[2].min(x);
                        b[3] = b[3].max(x + 1);
                    } else {
                        *outputs[j].add((y - b[0]) * (b[3] - b[2]) + x - b[2]) += v;
                    }
                }
            }
        }
        1
    })
    .unwrap_or(0)
}

// Six doubles (x,y,vx,vy,target x,target y), last timestamp, sample count,
// followed by the 16 triples (time,x,y). The caller owns all 56 doubles.
// 0 advances the oscillator, 1 samples input, 2 releases with velocity.
#[no_mangle]
pub unsafe extern "C" fn cf_gesture(
    p: *mut f64,
    len: usize,
    now: f64,
    x: f64,
    y: f64,
    action: u8,
) -> u8 {
    std::panic::catch_unwind(move || {
        if len != 56
            || !valid(p, len)
            || action > 2
            || !now.is_finite()
            || !x.is_finite()
            || !y.is_finite()
        {
            return 0;
        }
        let mut state = [0.; 56];
        state.copy_from_slice(read(p, len));
        if !state.iter().all(|v| v.is_finite()) || state[7] < 0. || state[7].fract() != 0. {
            return 0;
        }
        let s = &mut state;
        let dt = (now - s[6]).clamp(0., 2.);
        s[6] = now;
        // MOT.044: only a live capture rebases at the last displayed position.
        // A released oscillator has no samples and continues through the gap.
        if dt > 0.25 && s[7] > 0. {
            s[2..6].fill(0.);
            s[7] = 0.;
        } else {
            let damp = (-28. * dt).exp();
            let co = damp * (22. * dt).cos();
            let si = damp * (22. * dt).sin() / 22.;
            for i in 0..2 {
                let d = s[i] - s[i + 4];
                let v = s[i + 2];
                s[i] = s[i + 4] + co * d + si * (v + 28. * d);
                s[i + 2] = co * v - si * (28. * v + 1268. * d);
            }
        }
        if action == 0 {
            if !s.iter().all(|v| v.is_finite()) {
                return 0;
            }
            write(p, len).copy_from_slice(s);
            return 1;
        }
        let count = s[7] as usize;
        let idx = 8 + 3 * (count % 16);
        s[idx..idx + 3].copy_from_slice(&[now, x, y]);
        let count = count.saturating_add(1);
        s[7] = count as f64;
        let (mut n, mut st, mut ss) = (0., 0., 0.);
        let mut sums = [0.; 2];
        let mut weighted = [0.; 2];
        for point in s[8..].chunks_exact(3).take(count.min(16)) {
            let t = point[0] - now;
            if t < -0.1 {
                continue;
            }
            n += 1.;
            st += t;
            ss += t * t;
            for i in 0..2 {
                sums[i] += point[1 + i];
                weighted[i] += point[1 + i] * t;
            }
        }
        let den = n * ss - st * st;
        for i in 0..2 {
            if den > 1e-7 {
                let d = (n * weighted[i] - st * sums[i]) / den * 0.009;
                s[i + 4] = 6. * 0.55 * d / (6. + 0.55 * d.abs());
            }
            if action == 2 {
                s[i + 2] += s[i + 4] * 10.;
                s[i + 4] = 0.;
                s[7] = 0.;
            }
        }
        if !s.iter().all(|v| v.is_finite()) {
            return 0;
        }
        write(p, len).copy_from_slice(s);
        1
    })
    .unwrap_or(0)
}
