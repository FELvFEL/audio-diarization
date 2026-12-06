"""Calculate discussion participation from a diarization JSON and recording duration."""

import argparse
from collections import defaultdict
from itertools import groupby
import json
from math import isfinite
from pathlib import Path
from statistics import median
import tempfile
import wave


def seconds(value):
    return round(value, 6)


def merged(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def calculate(data, duration, gap=1.0, exclusive=False, min_segment_ms=0):
    if not isfinite(duration) or duration <= 0 or not isfinite(gap) or gap < 0:
        raise ValueError("Expected positive recording duration and nonnegative turn gap")
    intervals = defaultdict(list)
    retained = defaultdict(list)
    if not isfinite(min_segment_ms) or min_segment_ms < 0:
        raise ValueError("Expected a nonnegative minimum segment length")
    for row in data["segments"]:
        start, end = float(row["start"]), float(row["end"])
        if not isfinite(start) or not isfinite(end) or end < start:
            raise ValueError(f"Invalid interval: {start}, {end}")
        start, end = max(0, start), min(duration, end)
        if start < end:
            intervals[str(row["speaker"])].append((start, end))
            if (end - start) * 1000 + 1e-9 >= min_segment_ms:
                retained[str(row["speaker"])].append((start, end))

    by_speaker = {s: merged(intervals[s]) for s in sorted(intervals)}
    speech = merged(pair for pairs in by_speaker.values() for pair in pairs)
    # A gap between two intervals of one speaker may be bridged only if
    # it is also a gap in the union of all speakers' intervals.
    turn_speech = merged(pair for pairs in retained.values() for pair in pairs)
    silence = {(left[1], right[0]) for left, right in zip(turn_speech, turn_speech[1:])}
    voiced = sum(end - start for start, end in speech)
    starts, ends = defaultdict(set), defaultdict(set)
    all_turns = []
    participants = []
    for speaker, pairs in by_speaker.items():
        turns = []
        for start, end in pairs:
            starts[start].add(speaker)
            ends[end].add(speaker)
        for start, end in merged(retained[speaker]):
            previous = turns[-1]["end"] if turns else None
            if (previous, start) in silence and start - previous <= gap + 1e-10:
                turns[-1]["end"] = end
                turns[-1]["speech_seconds"] += end - start
            else:
                turns.append(dict(speaker=speaker, start=start, end=end, speech_seconds=end-start))
        lengths = [t["speech_seconds"] for t in turns]
        participants.append(dict(speaker=speaker, speech_seconds=seconds(sum(end-start for start, end in pairs)),
                                 turn_count=len(turns), turns_per_10_min=seconds(600*len(turns)/duration),
                                 median_turn_seconds=seconds(median(lengths)) if lengths else None))
        for turn in turns:
            turn["speech_seconds"] = seconds(turn["speech_seconds"])
        all_turns.extend(turns)
    total = sum(end-start for pairs in by_speaker.values() for start, end in pairs)
    for p in participants:
        p["speech_share_percent"] = seconds(100*p["speech_seconds"]/total)

    active = set()
    simultaneous = []
    overlap_starts = set()
    times = sorted(starts.keys() | ends.keys())
    for i, time in enumerate(times):
        active.difference_update(ends[time])
        if active and starts[time]:
            overlap_starts.add(time)
        active.update(starts[time])
        if len(active) >= 2:
            simultaneous.append((time, times[i+1]))
    if exclusive and simultaneous:
        raise ValueError("Exclusive annotation contains overlapping speakers")
    episodes = merged(simultaneous)
    overlap = sum(end-start for start, end in episodes)

    matrix = {s: dict.fromkeys(by_speaker, 0) for s in by_speaker}
    previous = None
    transitions = []
    all_turns.sort(key=lambda t: (t["start"], t["speaker"]))
    for time, group in groupby(all_turns, key=lambda t: t["start"]):
        batch = list(group)
        for t in batch:
            t["overlap_at_start"] = None if exclusive else time in overlap_starts or len(batch) > 1
        if len(batch) > 1:
            previous = None
            continue
        current = batch[0]["speaker"]
        if previous is not None and current != previous:
            matrix[previous][current] += 1
            transitions.append({"from": previous, "to": current, "start": time,
                                "overlap_at_start": batch[0]["overlap_at_start"]})
        previous = current
    return dict(audio_file=data["audio_file"], duration_seconds=duration, turn_gap_seconds=gap,
                min_segment_ms=min_segment_ms,
                participants=participants, total_speaker_seconds=seconds(total),
                voiced_seconds=seconds(voiced), turns=all_turns, transition_matrix=matrix,
                transitions=transitions, overlap_seconds=None if exclusive else seconds(overlap),
                overlap_percent=seconds(100*overlap/voiced) if voiced and not exclusive else None,
                overlap_intervals=None if exclusive else [dict(start=a, end=b) for a, b in episodes])


def write_json(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diarization", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--wav", type=Path)
    source.add_argument("--duration", type=float, help="Full recording duration in seconds, including silence")
    parser.add_argument("--turn-gap", type=float, default=1)
    parser.add_argument("--exclusive", action="store_true", help="Input format suppresses overlap")
    args = parser.parse_args()
    data = json.loads(args.diarization.read_text(encoding="utf-8-sig"))
    duration = data.get("duration_seconds", args.duration)
    if duration is None and args.wav:
        with wave.open(str(args.wav)) as wav:
            duration = wav.getnframes() / wav.getframerate()
    if duration is None:
        parser.error("Legacy JSON without duration_seconds: supply --wav or --duration")
    report = calculate(data, duration, args.turn_gap, args.exclusive)
    output = args.diarization.with_suffix(".participation.json")
    write_json(output, report)
    print(output)


if __name__ == "__main__":
    main()
