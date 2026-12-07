"""Real speaker names.

1. apply_names: gives Deepgram's "Speaker 1/2/..." the real names read from
   Meet's captions (speakers.json, sent by the extension).
2. apply_user_name: replaces "You" (the mic track) with the user's own name.

Matching rules:
- If the captions only ever showed ONE other person, every voice on the tab
  track is that person (Deepgram sometimes splits one voice into two speakers).
- Otherwise each Deepgram speaker is matched one-to-one to the caption name it
  overlaps with most. A speaker left over is merged into a name only if most
  of its speaking time overlaps that name. Weak matches stay "Speaker N", so a
  wrong name is never forced.
"""
import json
from pathlib import Path

CAP = 3.0  # a caption name counts for at most 3 s after it was last seen
SELF_NAMES = {"you", "आप"}  # your own lines come from the mic track


def _intervals(events: list[dict]) -> list[tuple[float, float, str]]:
    ev = sorted(
        (e for e in events if str(e.get("name", "")).strip().lower() not in SELF_NAMES
         and str(e.get("name", "")).strip()),
        key=lambda e: e["t"],
    )
    out = []
    for i, e in enumerate(ev):
        end = e["t"] + CAP
        if i + 1 < len(ev):
            end = min(end, ev[i + 1]["t"])
        out.append((e["t"], end, e["name"].strip()))
    return out


def match_names(lines: list[dict], events: list[dict], min_overlap: float = 2.0) -> dict[str, str]:
    intervals = _intervals(events)
    scores: dict[tuple[str, str], float] = {}
    spoken: dict[str, float] = {}  # total speaking time per Deepgram speaker
    for line in lines:
        if line.get("source") != "tab":
            continue
        spoken[line["speaker"]] = spoken.get(line["speaker"], 0.0) + (line["end"] - line["start"])
        for a, b, name in intervals:
            overlap = min(line["end"], b) - max(line["start"], a)
            if overlap > 0:
                key = (line["speaker"], name)
                scores[key] = scores.get(key, 0.0) + overlap

    names = {name for _, _, name in intervals}
    # Only one other person in the captions: all tab voices are them.
    if len(names) == 1 and spoken and sum(scores.values()) >= min_overlap:
        only = next(iter(names))
        return {speaker: only for speaker in spoken}

    mapping: dict[str, str] = {}
    used: set[str] = set()
    for (speaker, name), score in sorted(scores.items(), key=lambda kv: -kv[1]):
        if score < min_overlap or speaker in mapping or name in used:
            continue
        mapping[speaker] = name
        used.add(name)

    # Leftover speaker whose time mostly overlaps one name = same person, split.
    for speaker, total in spoken.items():
        if speaker in mapping or total <= 0:
            continue
        best = max(((s, n) for (sp, n), s in scores.items() if sp == speaker), default=None)
        if best and best[0] >= 0.5 * total:
            mapping[speaker] = best[1]
    return mapping


def apply_names(directory: Path) -> dict[str, str]:
    spk = directory / "speakers.json"
    tpath = directory / "transcript.json"
    if not spk.exists() or not tpath.exists():
        return {}
    events = json.loads(spk.read_text(encoding="utf-8")).get("events", [])
    transcript = json.loads(tpath.read_text(encoding="utf-8"))
    mapping = match_names(transcript["lines"], events)
    if mapping:
        for line in transcript["lines"]:
            if line.get("source") == "tab" and line["speaker"] in mapping:
                line.setdefault("speakerOriginal", line["speaker"])
                line["speaker"] = mapping[line["speaker"]]
        transcript["speakerNames"] = mapping
        tpath.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")
    return mapping


def apply_user_name(directory: Path, name: str | None) -> None:
    """Replace "You" (mic track) with the user's own name."""
    name = (name or "").strip()[:80]
    tpath = directory / "transcript.json"
    if not name or not tpath.exists():
        return
    transcript = json.loads(tpath.read_text(encoding="utf-8"))
    for line in transcript["lines"]:
        if line.get("source") == "mic":
            line["speaker"] = name
    transcript["userName"] = name
    tpath.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")