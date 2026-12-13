// Each RID can have several outbound reports. Compare adjacent polls only,
// keyed by peer connection + RTCStats.id; neither RID nor SSRC alone is unique.
export function intervals(rows) {
  const polls = [];
  const legacy = rows.every(r => !("pc" in r || "reportId" in r || "tick" in r));
  for (const r of rows) {
    if (polls.at(-1)?.tr !== r.tr) polls.push({ tr: r.tr, tick: r.tick, count: 0, index: new Map() });
    const poll = polls.at(-1);
    poll.count++;
    if (!legacy && (r.pc == null || r.pc === "" || !r.reportId)) continue;
    const key = legacy ? "legacy" : JSON.stringify([r.pc, r.reportId]);
    // Duplicate reports in a poll are ambiguous. Do not select by array order.
    poll.index.set(key, poll.index.has(key) ? null : r);
  }
  const spans = [];
  for (let i = 1; i < polls.length; i++) {
    const a = polls[i - 1], b = polls[i], dt = b.tr - a.tr;
    if (!Number.isFinite(dt) || dt <= 0) continue;
    const pairs = [];
    if ((a.tick == null && b.tick == null) || (Number.isInteger(a.tick) && b.tick === a.tick + 1)) {
      for (const [key, prev] of a.index) {
        const cur = b.index.get(key);
        if (prev && cur && prev.ssrc != null && prev.ssrc !== "" && prev.ssrc === cur.ssrc) pairs.push([prev, cur]);
      }
    }
    spans.push({ dt, width: Math.max(a.count, b.count), pairs });
  }
  return spans;
}

export function delta(a, b, field) {
  if (a.ssrc == null || a.ssrc === "" || a.ssrc !== b.ssrc || !(b.tr > a.tr)) return null;
  const x = a[field], y = b[field];
  return Number.isFinite(x) && x >= 0 && Number.isFinite(y) && y >= x ? y - x : null;
}

export function summarizeCounters(rows, spans = intervals(rows)) {
  const keys = ["none", "cpu", "bandwidth", "other"];
  const sums = Object.fromEntries(keys.map(k => [k, 0]));
  let observed = 0, unknown = 0, measuredStreams = 0, unknownStreams = 0;
  let changes = null, keyFrames = null;
  for (const { dt, width, pairs } of spans) {
    let measured = 0;
    for (const [a, b] of pairs) {
      const change = delta(a, b, "qlrResChanges"), frame = delta(a, b, "keyFramesEncoded");
      if (change !== null) changes = (changes ?? 0) + change;
      if (frame !== null) keyFrames = (keyFrames ?? 0) + frame;
      const before = a.qlrDurations, after = b.qlrDurations;
      if (!keys.every(k => Number.isFinite(before?.[k]) && before[k] >= 0 &&
          Number.isFinite(after?.[k]) && after[k] >= before[k])) continue;
      measured++;
      for (const k of keys) sums[k] += after[k] - before[k];
    }
    // Wall time with any coverage vs summed stream-seconds. Count an unmatched
    // replacement just once, using the larger number of reports at either end.
    if (measured) observed += dt; else unknown += dt;
    measuredStreams += measured * dt;
    unknownStreams += (width - measured) * dt;
  }
  const round = x => Math.round(x * 10) / 10;
  return { qlrDurations_delta_s: Object.fromEntries(keys.map(k => [k, observed ? round(sums[k]) : null])),
           qlrDurations_observed_s: round(observed), qlrDurations_unknown_s: round(unknown),
           qlrDurations_observed_stream_s: round(measuredStreams), qlrDurations_unknown_stream_s: round(unknownStreams),
           qlrResChanges_delta: changes, keyFrames_delta: keyFrames };
}
