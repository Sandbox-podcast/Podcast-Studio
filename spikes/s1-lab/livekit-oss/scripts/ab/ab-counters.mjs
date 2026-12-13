// Per RID, counters belong to an SSRC, not to the layer name.
// Never interpolate across replacements, absent samples or counter resets.
export function delta(a, b, field) {
  if (a.ssrc == null || a.ssrc === "" || a.ssrc !== b.ssrc || !(b.tr > a.tr)) return null;
  const x = a[field], y = b[field];
  return Number.isFinite(x) && x >= 0 && Number.isFinite(y) && y >= x ? y - x : null;
}

export function summarizeCounters(rows) {
  const keys = ["none", "cpu", "bandwidth", "other"];
  const sums = Object.fromEntries(keys.map(k => [k, 0]));
  let observed = 0, unknown = 0, changes = null, keyFrames = null;
  for (let i = 1; i < rows.length; i++) {
    const a = rows[i - 1], b = rows[i];
    const change = delta(a, b, "qlrResChanges"), frame = delta(a, b, "keyFramesEncoded");
    if (change !== null) changes = (changes ?? 0) + change;
    if (frame !== null) keyFrames = (keyFrames ?? 0) + frame;
    const dt = b.tr - a.tr;
    if (!Number.isFinite(dt) || dt <= 0) continue;
    const before = a.qlrDurations, after = b.qlrDurations;
    if (a.ssrc == null || a.ssrc === "" || a.ssrc !== b.ssrc ||
        !keys.every(k => Number.isFinite(before?.[k]) && before[k] >= 0 &&
          Number.isFinite(after?.[k]) && after[k] >= before[k])) {
      unknown += dt;
      continue;
    }
    observed += dt;
    for (const k of keys) sums[k] += after[k] - before[k];
  }
  const round = x => Math.round(x * 10) / 10;
  return { qlrDurations_delta_s: Object.fromEntries(keys.map(k => [k, observed ? round(sums[k]) : null])),
           qlrDurations_observed_s: round(observed), qlrDurations_unknown_s: round(unknown),
           qlrResChanges_delta: changes, keyFrames_delta: keyFrames };
}
