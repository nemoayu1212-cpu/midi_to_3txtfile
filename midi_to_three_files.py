import math
import os
import sys


def read_var_len(data: bytes, pos: int):
    value = 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        value = (value << 7) | (b & 0x7F)
        if (b & 0x80) == 0:
            break
    return value, pos


def load_midi_bytes(file_path: str) -> bytes:
    with open(file_path, "rb") as f:
        raw = f.read()

    if raw.startswith(b"MThd"):
        return raw

    for enc in ("utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            if "MThd" in text:
                out = bytearray()
                for ch in text:
                    code = ord(ch)
                    if code <= 0xFF:
                        out.append(code)
                    else:
                        out.extend(ch.encode("utf-8"))
                b = bytes(out)
                if b.startswith(b"MThd"):
                    return b
        except Exception:
            continue

    raise ValueError("有効なMIDIデータ（MThd）として読み込めませんでした。")


def parse_midi_all(data: bytes):
    if data[0:4] != b"MThd":
        raise ValueError("有効なMIDIファイル（MThdヘッダ）ではありません。")

    hdr_len = int.from_bytes(data[4:8], "big")
    num_tracks = int.from_bytes(data[10:12], "big")
    division = int.from_bytes(data[12:14], "big")
    ticks_per_beat = 480 if (division & 0x8000) else (division or 480)

    pos = 8 + hdr_len
    tempo_changes = [(0, 500000)]
    raw_notes = []

    for _ in range(num_tracks):
        if pos + 8 > len(data):
            break
        chunk_id = data[pos : pos + 4]
        chunk_len = int.from_bytes(data[pos + 4 : pos + 8], "big")
        pos += 8
        track_end = min(len(data), pos + chunk_len)

        if chunk_id != b"MTrk":
            pos = track_end
            continue

        tick = 0
        running_status = 0
        active_notes = {}

        while pos < track_end:
            delta, pos = read_var_len(data, pos)
            tick += delta
            if pos >= track_end:
                break

            status = data[pos]
            if status >= 0x80:
                pos += 1
                if status < 0xF0:
                    running_status = status
            else:
                status = running_status

            if status == 0xFF:
                if pos >= track_end:
                    break
                meta_type = data[pos]
                pos += 1
                length, pos = read_var_len(data, pos)
                if meta_type == 0x51 and length == 3 and pos + 3 <= track_end:
                    uspb = int.from_bytes(data[pos : pos + 3], "big")
                    tempo_changes.append((tick, uspb))
                pos += length
            elif status in (0xF0, 0xF7):
                length, pos = read_var_len(data, pos)
                pos += length
            else:
                cmd = status & 0xF0
                ch = status & 0x0F
                d1 = data[pos] if pos < track_end else 0
                pos += 1
                if cmd in (0xC0, 0xD0):
                    d2 = 0
                else:
                    d2 = data[pos] if pos < track_end else 0
                    pos += 1

                if cmd == 0x90 and d2 > 0:
                    active_notes[(ch, d1)] = tick
                elif cmd == 0x80 or (cmd == 0x90 and d2 == 0):
                    start_t = active_notes.pop((ch, d1), None)
                    if start_t is not None:
                        raw_notes.append((d1, start_t, max(start_t + 1, tick)))

        pos = track_end

    tempo_changes.sort(key=lambda x: x[0])

    def tick_to_sec(target_tick: int) -> float:
        sec = 0.0
        last_tick = 0
        cur_uspb = tempo_changes[0][1]
        for tc_tick, tc_uspb in tempo_changes:
            if tc_tick >= target_tick:
                break
            sec += ((tc_tick - last_tick) / ticks_per_beat) * (cur_uspb / 1_000_000.0)
            last_tick = tc_tick
            cur_uspb = tc_uspb
        sec += ((target_tick - last_tick) / ticks_per_beat) * (cur_uspb / 1_000_000.0)
        return sec

    items = []
    for midi_note, s_tick, e_tick in raw_notes:
        freq = 440.0 * (2.0 ** ((midi_note - 69) / 12.0))
        midi_approx = round(69.0 + 12.0 * math.log2(freq / 440.0))
        key_index = (midi_approx - 23) + 24
        start_sec = tick_to_sec(s_tick)
        end_sec = max(start_sec + 0.03, tick_to_sec(e_tick))
        items.append((s_tick, freq, key_index, start_sec, end_sec))

    items.sort(key=lambda x: (x[0], x[1]))

    pitches = [x[2] for x in items]
    starts = [x[3] for x in items]
    ends = [x[4] for x in items]
    return pitches, starts, ends


def pick_file_via_dialog() -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="変換するMIDIファイルを選択してください",
            filetypes=[
                ("MIDI / Text files", "*.mid *.midi *.txt"),
                ("MIDI files", "*.mid *.midi"),
                ("Text files", "*.txt"),
                ("All files", "*.*"),
            ],
        )
        root.destroy()
        return path or ""
    except Exception:
        return ""


def find_local_candidates():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    search_dirs = [script_dir]
    cwd = os.getcwd()
    if os.path.abspath(cwd) not in search_dirs:
        search_dirs.append(cwd)

    candidates = []
    for d in search_dirs:
        try:
            for name in sorted(os.listdir(d)):
                if name in ("notes.txt", "pitch.txt", "start.txt", "end.txt"):
                    continue
                if name.lower().endswith((".mid", ".midi", ".txt")):
                    candidates.append(os.path.join(d, name))
        except Exception:
            pass
    return candidates


def resolve_input_file() -> str:
    if len(sys.argv) >= 2 and sys.argv[1].strip():
        arg_path = sys.argv[1].strip().strip('"').strip("'")
        if os.path.isfile(arg_path):
            return arg_path
        script_rel = os.path.join(os.path.dirname(os.path.abspath(__file__)), arg_path)
        if os.path.isfile(script_rel):
            return script_rel

    picked = pick_file_via_dialog()
    if picked and os.path.isfile(picked):
        return picked

    candidates = find_local_candidates()
    if candidates:
        print("同じフォルダで見つかった候補ファイル:")
        for idx, p in enumerate(candidates, 1):
            print(f"  [{idx}] {p}")
        choice = input("番号を入力するか、ファイルパスを貼り付けてEnterを押してください: ").strip().strip('"').strip("'")
        if choice.isdigit():
            i = int(choice) - 1
            if 0 <= i < len(candidates):
                return candidates[i]
        if choice and os.path.isfile(choice):
            return choice

    while True:
        entered = input("変換するMIDIファイルのパスを入力してください（終了は q）: ").strip().strip('"').strip("'")
        if entered.lower() == "q":
            return ""
        if entered and os.path.isfile(entered):
            return entered
        print("そのパスにはファイルが見つかりませんでした。もう一度入力してください。")


def main():
    input_file = resolve_input_file()
    if not input_file:
        print("処理をキャンセルしました。")
        sys.exit(0)

    midi_bytes = load_midi_bytes(input_file)
    pitches, starts, ends = parse_midi_all(midi_bytes)

    out_dir = os.path.dirname(os.path.abspath(input_file))
    pitch_path = os.path.join(out_dir, "pitch.txt")
    start_path = os.path.join(out_dir, "start.txt")
    end_path = os.path.join(out_dir, "end.txt")

    with open(pitch_path, "w", encoding="utf-8") as f:
        for p in pitches:
            f.write(f"{p}\n")

    with open(start_path, "w", encoding="utf-8") as f:
        for s in starts:
            f.write(f"{s:.2f}\n")

    with open(end_path, "w", encoding="utf-8") as f:
        for e in ends:
            f.write(f"{e:.2f}\n")

    print(f"完了: {len(pitches)} 音分のデータを出力しました。")
    print(f"  - {pitch_path}")
    print(f"  - {start_path}")
    print(f"  - {end_path}")


if __name__ == "__main__":
    main()
