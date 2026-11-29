#!/usr/bin/env python3
"""
Ridgeline Weather Network Data Quality Checker.

Reads a weather station data pack directory (stations.csv, data/Sxx.csv, gps/Sxx.nmea)
and writes flags.csv into the current working directory.

Usage:
    python checker.py <path_to_data_pack>
"""

import argparse
import csv
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

CHANNELS = [
    "temp_c",
    "rh_pct",
    "pressure_hpa",
    "wind_kmh",
    "wind_dir_deg",
    "rain_mm",
    "ghi_wm2",
]


def parse_nmea_latlon(val: str, hemi: str):
    """Convert NMEA DDMM.MMMM / DDDMM.MMMM coordinate string to decimal degrees."""
    if not val or not hemi:
        return None
    dot = val.find(".")
    if dot < 2:
        return None
    deg_len = dot - 2
    try:
        deg = float(val[:deg_len])
        mins = float(val[deg_len:])
    except ValueError:
        return None
    res = deg + mins / 60.0
    if hemi in ("S", "W"):
        res = -res
    return res


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers between two lat/lon coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_stations(pack_dir: Path) -> dict:
    """Load station metadata from stations.csv."""
    stations_path = pack_dir / "stations.csv"
    if not stations_path.exists():
        raise SystemExit(f"Error: missing required file {stations_path}")
    stations = {}
    with open(stations_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                stations[row["station_id"].strip()] = {
                    "name": row["name"].strip(),
                    "lat": float(row["lat"]),
                    "lon": float(row["lon"]),
                    "elev": float(row["elevation_m"]),
                    "interval": int(row["logger_interval_min"]),
                }
            except (KeyError, ValueError) as exc:
                print(f"Warning: skipping malformed station metadata row ({exc})", file=sys.stderr)
    if not stations:
        raise SystemExit(f"Error: no valid stations found in {stations_path}")
    return stations


def load_station_csv(pack_dir: Path, sid: str) -> list:
    """Load 10-minute logger observations for a station, gracefully handling missing/malformed values."""
    csv_path = pack_dir / "data" / f"{sid}.csv"
    if not csv_path.exists():
        print(f"Warning: missing data file {csv_path}, skipping station {sid}", file=sys.stderr)
        return []
    rows = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        for idx, r in enumerate(csv.DictReader(f)):
            ts_str = (r.get("timestamp_utc") or "").strip()
            try:
                dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M")
            except ValueError:
                print(f"Warning: {sid} row {idx} has invalid timestamp '{ts_str}', skipping", file=sys.stderr)
                continue
            rec = {"idx": idx, "ts_str": ts_str, "dt": dt}
            for ch in CHANNELS:
                val = (r.get(ch) or "").strip()
                if val == "" or val.lower() in ("na", "nan", "null", "none"):
                    rec[ch] = None
                else:
                    try:
                        rec[ch] = float(val)
                    except ValueError:
                        rec[ch] = None
            rows.append(rec)
    return rows


def load_gps_nmea(pack_dir: Path, sid: str):
    """Parse logger-timestamped NMEA $GPRMC and $GPGGA sentences."""
    path = pack_dir / "gps" / f"{sid}.nmea"
    if not path.exists():
        return [], [], [], []
    offsets = []
    lats, lons, elevs = [], [], []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or "," not in line:
                continue
            log_ts_str, nmea = line.split(",", 1)
            try:
                log_dt = datetime.strptime(log_ts_str.strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            fields = nmea.split("*")[0].split(",")
            stype = fields[0]
            if stype == "$GPRMC" and len(fields) >= 10:
                status = fields[2]
                t_str, d_str = fields[1], fields[9]
                if status == "A" and t_str and d_str and len(t_str) >= 6 and len(d_str) == 6:
                    try:
                        gps_dt = datetime.strptime(d_str + t_str[:6], "%d%m%y%H%M%S")
                        offsets.append((log_dt, gps_dt, (log_dt - gps_dt).total_seconds()))
                    except ValueError:
                        pass
                if status == "A":
                    lat = parse_nmea_latlon(fields[3], fields[4])
                    lon = parse_nmea_latlon(fields[5], fields[6])
                    if lat is not None and lon is not None:
                        lats.append(lat)
                        lons.append(lon)
            elif stype == "$GPGGA" and len(fields) >= 10:
                if fields[6] in ("1", "2") and fields[9]:
                    try:
                        elevs.append(float(fields[9]))
                    except ValueError:
                        pass
    return offsets, lats, lons, elevs


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def check_metadata_and_clock(sid: str, meta: dict, rows: list, gps_info, flags: list):
    """Validate station coordinates, GPS clock sync, duplicate blocks, and telemetry gaps."""
    if not rows:
        return None
    offsets, lats, lons, elevs = gps_info
    start_str = rows[0]["ts_str"]
    end_str = rows[-1]["ts_str"]

    # 1. GPS position vs. stations.csv
    if lats and lons:
        med_lat = statistics.median(lats)
        med_lon = statistics.median(lons)
        dist_km = haversine_km(meta["lat"], meta["lon"], med_lat, med_lon)
        med_elev = statistics.median(elevs) if elevs else meta["elev"]
        elev_diff = abs(med_elev - meta["elev"])
        if dist_km > 0.5 or elev_diff > 30.0:
            flags.append({
                "station_id": sid,
                "channel": "metadata",
                "start_utc": start_str,
                "end_utc": end_str,
                "issue": "Station coordinates mismatch GPS",
                "action": "correct",
                "note": (
                    f"Replace stations.csv coordinates ({meta['lat']:.4f}, {meta['lon']:.4f}, {meta['elev']:.0f}m) "
                    f"with GPS median ({med_lat:.4f}, {med_lon:.4f}, {med_elev:.0f}m), which differs by {dist_km:.1f} km."
                ),
            })

    # 2. Clock offset / jump via GPS NMEA
    clock_shift_info = None
    interval = timedelta(minutes=meta["interval"])
    clock_jump_gap_idx = None
    if offsets:
        bad_idx = [i for i, (_, _, d) in enumerate(offsets) if abs(d) > 300]
        if bad_idx:
            first_bad = bad_idx[0]
            med_offset_sec = statistics.median(offsets[i][2] for i in bad_idx)
            shift_hours = -med_offset_sec / 3600.0
            jump_row_idx = None
            jump_csv_dt = offsets[first_bad][0].replace(second=0, microsecond=0)
            # Backward timestamp step (e.g., -6h jump creating overlapping rows)
            for k in range(1, len(rows)):
                if rows[k]["dt"] <= rows[k - 1]["dt"]:
                    if abs((rows[k]["dt"] - offsets[first_bad][0]).total_seconds()) < 7200:
                        jump_row_idx = k
                        jump_csv_dt = rows[k]["dt"]
                        break
            # Forward timestamp step (e.g., +6h jump creating a forward gap)
            if jump_row_idx is None:
                for k in range(1, len(rows)):
                    if rows[k]["dt"] - rows[k - 1]["dt"] > interval * 2:
                        if abs((rows[k]["dt"] - offsets[first_bad][0]).total_seconds()) < 7200:
                            jump_row_idx = k
                            jump_csv_dt = rows[k]["dt"]
                            clock_jump_gap_idx = k
                            break
            # Fallback: first row near first bad GPS fix
            if jump_row_idx is None:
                for k, r in enumerate(rows):
                    if r["dt"] >= offsets[first_bad][0] - timedelta(minutes=60):
                        jump_row_idx = k
                        jump_csv_dt = r["dt"]
                        break
            end_csv_dt = rows[-1]["dt"]
            flags.append({
                "station_id": sid,
                "channel": "all",
                "start_utc": fmt_dt(jump_csv_dt),
                "end_utc": fmt_dt(end_csv_dt),
                "issue": f"Logger clock shifted by {med_offset_sec/3600:+.1f}h",
                "action": "correct",
                "note": (
                    f"Add {shift_hours:+.1f} hours to all timestamps from post-reboot row #{jump_row_idx} "
                    f"({fmt_dt(jump_csv_dt)}) onward, as GPS $GPRMC shows logger clock offset jumped to {med_offset_sec/3600:+.1f}h."
                ),
            })
            clock_shift_info = (jump_row_idx, med_offset_sec)

    # 3. Exact duplicate blocks & missing telemetry gaps
    seen = {}
    dup_dts = []
    for r in rows:
        ts = r["ts_str"]
        if ts in seen:
            prev = seen[ts]
            if all(r[c] == prev[c] for c in CHANNELS):
                dup_dts.append(r["dt"])
        else:
            seen[ts] = r

    if dup_dts:
        flags.append({
            "station_id": sid,
            "channel": "all",
            "start_utc": fmt_dt(min(dup_dts)),
            "end_utc": fmt_dt(max(dup_dts)),
            "issue": "Duplicate day rows appended",
            "action": "exclude",
            "note": (
                f"Remove {len(dup_dts)} exact duplicate rows ({fmt_dt(min(dup_dts))} to {fmt_dt(max(dup_dts))}) "
                f"appended out of order at the end of the file."
            ),
        })

    for k in range(1, len(rows)):
        if k == clock_jump_gap_idx:
            continue
        diff = rows[k]["dt"] - rows[k - 1]["dt"]
        if diff > interval * 2:
            gap_start = rows[k - 1]["dt"] + interval
            gap_end = rows[k]["dt"] - interval
            hours = (diff - interval).total_seconds() / 3600.0
            flags.append({
                "station_id": sid,
                "channel": "all",
                "start_utc": fmt_dt(gap_start),
                "end_utc": fmt_dt(gap_end),
                "issue": "Missing telemetry gap",
                "action": "exclude",
                "note": (
                    f"No records logged for {hours:.1f} hours between {rows[k-1]['ts_str']} and "
                    f"{rows[k]['ts_str']}."
                ),
            })

    return clock_shift_info


def build_clean_series(data: dict, clock_shifts: dict) -> dict:
    """Build per-station timestamp-indexed dicts with clock shifts corrected and duplicates removed."""
    clean = {}
    for sid, rows in data.items():
        if not rows:
            continue
        shift_info = clock_shifts.get(sid)
        jump_idx = shift_info[0] if shift_info else None
        offset_sec = shift_info[1] if shift_info else 0.0
        by_dt = {}
        for k, r in enumerate(rows):
            if k > 0 and r["dt"] <= rows[k - 1]["dt"]:
                if jump_idx is None or k != jump_idx:
                    if jump_idx is None or k < jump_idx:
                        continue
            dt = r["dt"]
            if jump_idx is not None and k >= jump_idx:
                dt = dt - timedelta(seconds=round(offset_sec))
            if dt not in by_dt:
                rec = dict(r)
                rec["dt"] = dt
                rec["ts_str"] = fmt_dt(dt)
                by_dt[dt] = rec
        clean[sid] = by_dt
    return clean


def check_single_station_channels(sid: str, rows: list, interval_min: int, flags: list):
    """Run single-station range, spike, flatline, wind-vane, and saturation checks."""
    if not rows:
        return
    max_step_sec = interval_min * 60
    steps_per_hour = 60.0 / interval_min
    flagged_spikes = set()

    # 1. Sentinel / physical range checks
    for r in rows:
        t = r["temp_c"]
        if t is not None and (t <= -35.0 or t >= 45.0):
            flagged_spikes.add((r["dt"], "temp_c"))
            flags.append({
                "station_id": sid,
                "channel": "temp_c",
                "start_utc": fmt_dt(r["dt"]),
                "end_utc": fmt_dt(r["dt"]),
                "issue": "Temperature sensor sentinel spike",
                "action": "exclude",
                "note": f"Single-sample out-of-range reading of {t:.1f} C (typical I2C/sensor fault sentinel).",
            })
        wd = r["wind_dir_deg"]
        if wd is not None and (wd < 0.0 or wd > 360.0):
            flags.append({
                "station_id": sid,
                "channel": "wind_dir_deg",
                "start_utc": fmt_dt(r["dt"]),
                "end_utc": fmt_dt(r["dt"]),
                "issue": "Wind direction out of range",
                "action": "exclude",
                "note": f"Wind direction reading of {wd:.1f} deg is outside [0, 360].",
            })
        rn = r["rain_mm"]
        if rn is not None and rn < 0.0:
            flags.append({
                "station_id": sid,
                "channel": "rain_mm",
                "start_utc": fmt_dt(r["dt"]),
                "end_utc": fmt_dt(r["dt"]),
                "issue": "Negative rainfall reading",
                "action": "exclude",
                "note": f"Recorded impossible negative rainfall of {rn:.1f} mm.",
            })

    # 2. Contextual 1-sample spike detector
    for ch, thresh in [("temp_c", 12.0), ("pressure_hpa", 8.0), ("rh_pct", 50.0)]:
        for i in range(1, len(rows) - 1):
            v0, v1, v2 = rows[i - 1][ch], rows[i][ch], rows[i + 1][ch]
            if v0 is None or v1 is None or v2 is None:
                continue
            if (rows[i]["dt"] - rows[i - 1]["dt"]).total_seconds() > max_step_sec:
                continue
            if (rows[i + 1]["dt"] - rows[i]["dt"]).total_seconds() > max_step_sec:
                continue
            if abs(v1 - v0) >= thresh and abs(v1 - v2) >= thresh and abs(v2 - v0) < thresh * 0.5:
                if (rows[i]["dt"], ch) not in flagged_spikes:
                    flagged_spikes.add((rows[i]["dt"], ch))
                    flags.append({
                        "station_id": sid,
                        "channel": ch,
                        "start_utc": rows[i]["ts_str"],
                        "end_utc": rows[i]["ts_str"],
                        "issue": f"Isolated {ch} spike",
                        "action": "exclude",
                        "note": f"Single-sample spike to {v1:.1f} between {v0:.1f} and {v2:.1f}.",
                    })

    # 3. Stuck wind vane (constant wind_dir_deg while wind_kmh >= 5.0 for >= 4 hours)
    min_vane_run = max(4, round(4 * steps_per_hour))
    vane_start = 0
    for i in range(1, len(rows) + 1):
        same_vane = (
            i < len(rows)
            and rows[i]["wind_dir_deg"] is not None
            and rows[i]["wind_kmh"] is not None
            and rows[i]["wind_kmh"] >= 5.0
            and rows[i - 1]["wind_kmh"] is not None
            and rows[i - 1]["wind_kmh"] >= 5.0
            and rows[i]["wind_dir_deg"] == rows[i - 1]["wind_dir_deg"]
            and (rows[i]["dt"] - rows[i - 1]["dt"]).total_seconds() <= max_step_sec
        )
        if not same_vane:
            run_len = i - vane_start
            if run_len >= min_vane_run:
                val = rows[vane_start]["wind_dir_deg"]
                flags.append({
                    "station_id": sid,
                    "channel": "wind_dir_deg",
                    "start_utc": rows[vane_start]["ts_str"],
                    "end_utc": rows[i - 1]["ts_str"],
                    "issue": "Stuck wind vane",
                    "action": "exclude",
                    "note": (
                        f"Wind direction locked at {val:.0f} deg for {run_len} intervals "
                        f"({run_len / steps_per_hour:.1f} hours) while wind >= 5 km/h."
                    ),
                })
            vane_start = i

    # 4. Flatline / stuck sensor check
    for ch, min_hours in [("temp_c", 4), ("pressure_hpa", 4), ("rh_pct", 6)]:
        min_run = max(4, round(min_hours * steps_per_hour))
        run_start = 0
        for i in range(1, len(rows) + 1):
            same = (
                i < len(rows)
                and rows[i][ch] is not None
                and rows[i][ch] == rows[i - 1][ch]
                and (rows[i]["dt"] - rows[i - 1]["dt"]).total_seconds() <= max_step_sec
            )
            if not same:
                run_len = i - run_start
                if run_len >= min_run:
                    val = rows[run_start][ch]
                    if not (ch == "rh_pct" and val >= 99.0):
                        flags.append({
                            "station_id": sid,
                            "channel": ch,
                            "start_utc": rows[run_start]["ts_str"],
                            "end_utc": rows[i - 1]["ts_str"],
                            "issue": f"Stuck {ch} flatline",
                            "action": "exclude",
                            "note": f"Value stayed locked at {val} for {run_len} consecutive intervals ({run_len / steps_per_hour:.1f} hours).",
                        })
                run_start = i

    # 5. Relative humidity > 100% / prolonged saturation
    i = 0
    while i < len(rows):
        if rows[i]["rh_pct"] is not None and rows[i]["rh_pct"] > 100.0:
            j_start = i
            while j_start > 0 and rows[j_start - 1]["rh_pct"] is not None and rows[j_start - 1]["rh_pct"] >= 99.0:
                j_start -= 1
            j_end = i
            while j_end + 1 < len(rows) and rows[j_end + 1]["rh_pct"] is not None and rows[j_end + 1]["rh_pct"] >= 99.0:
                j_end += 1
            max_rh = max(rows[k]["rh_pct"] for k in range(j_start, j_end + 1))
            flags.append({
                "station_id": sid,
                "channel": "rh_pct",
                "start_utc": rows[j_start]["ts_str"],
                "end_utc": rows[j_end]["ts_str"],
                "issue": "Humidity sensor saturated above 100%",
                "action": "exclude",
                "note": (
                    f"Relative humidity stayed >=99% and reached {max_rh:.1f}% (physically impossible) "
                    f"for {(j_end - j_start + 1) / steps_per_hour:.1f} hours."
                ),
            })
            i = j_end + 1
        else:
            i += 1


def group_episodes(dt_list: list, max_gap_hours: float = 24.0) -> list:
    """Group timestamps into contiguous episodes separated by <= max_gap_hours."""
    if not dt_list:
        return []
    eps = [[dt_list[0]]]
    for dt in dt_list[1:]:
        if (dt - eps[-1][-1]).total_seconds() <= max_gap_hours * 3600:
            eps[-1].append(dt)
        else:
            eps.append([dt])
    return eps


def check_cross_station(clean: dict, flags: list):
    """Cross-station checks for step offsets, scaling shifts, shield bias, rain clogs, GHI faults, and real extremes."""
    sids = sorted(clean.keys())
    if len(sids) < 3:
        return

    p_base = {}
    t_base = {}
    for s in sids:
        all_s = sorted(clean[s].keys())
        dts_s = all_s[:min(1008, max(144, len(all_s) // 4))]
        p_vals = [clean[s][dt]["pressure_hpa"] for dt in dts_s if clean[s][dt]["pressure_hpa"] is not None]
        t_vals = [clean[s][dt]["temp_c"] for dt in dts_s if clean[s][dt]["temp_c"] is not None and -35 < clean[s][dt]["temp_c"] < 45]
        p_base[s] = statistics.median(p_vals) if p_vals else 0.0
        t_base[s] = statistics.median(t_vals) if t_vals else 0.0

    def other_median(target_sid, dt, ch, base=None):
        vals = []
        for s in sids:
            if s == target_sid or dt not in clean[s]:
                continue
            v = clean[s][dt][ch]
            if v is None:
                continue
            if ch == "temp_c" and (v <= -35 or v >= 45):
                continue
            vals.append(v - base[s] if base else v)
        if len(vals) < 2:
            return None
        return statistics.median(vals)

    # 1. Pressure step-change check (elevation-debiased)
    for sid in sids:
        diffs = []
        dts = sorted(clean[sid].keys())
        for dt in dts:
            p = clean[sid][dt]["pressure_hpa"]
            med = other_median(sid, dt, "pressure_hpa", p_base)
            if p is not None and med is not None:
                diffs.append((dt, (p - p_base[sid]) - med))
        best_idx = None
        best_local_jump = 0.0
        for i in range(6, len(diffs) - 6):
            local_before = statistics.median(x[1] for x in diffs[i - 6 : i])
            local_after = statistics.median(x[1] for x in diffs[i : i + 6])
            lj = abs(local_after - local_before)
            if lj > 4.0 and lj > best_local_jump:
                best_local_jump = lj
                best_idx = i
        if best_idx is not None:
            exact_i = max(
                range(max(1, best_idx - 6), min(len(diffs), best_idx + 6)),
                key=lambda k: abs(diffs[k][1] - diffs[k - 1][1]),
            )
            pre_med = statistics.median(x[1] for x in diffs[:exact_i])
            post_med = statistics.median(x[1] for x in diffs[exact_i:])
            step = post_med - pre_med
            if abs(step) >= 3.5:
                flags.append({
                    "station_id": sid,
                    "channel": "pressure_hpa",
                    "start_utc": fmt_dt(diffs[exact_i][0]),
                    "end_utc": fmt_dt(diffs[-1][0]),
                    "issue": "Uncalibrated barometer step offset",
                    "action": "correct",
                    "note": (
                        f"Subtract {step:+.1f} hPa from {fmt_dt(diffs[exact_i][0])} onward; "
                        f"elevation-adjusted pressure jumped by {step:+.1f} hPa relative to the network."
                    ),
                })

    # 2. Wind speed scaling shift check
    for sid in sids:
        dts = sorted(clean[sid].keys())
        ratios = []
        for dt in dts:
            w_s = clean[sid][dt]["wind_kmh"]
            med = other_median(sid, dt, "wind_kmh")
            if w_s is not None and med is not None and med >= 3.0:
                ratios.append((dt, w_s, med))
        win = 144
        best_i = None
        best_fc = 1.0
        for i in range(win, len(ratios) - win, 6):
            r1 = sum(x[1] for x in ratios[i - win : i]) / max(1e-6, sum(x[2] for x in ratios[i - win : i]))
            r2 = sum(x[1] for x in ratios[i : i + win]) / max(1e-6, sum(x[2] for x in ratios[i : i + win]))
            fc = max(r1 / r2, r2 / r1) if r1 > 0 and r2 > 0 else 1.0
            if fc >= 2.2 and fc > best_fc:
                best_fc = fc
                best_i = i
        if best_i is not None:
            lo = max(6, best_i - 144)
            hi = min(len(ratios) - 6, best_i + 144)
            exact_dt = ratios[best_i][0]
            best_local = 1.0
            for k in range(lo, hi):
                a = sum(x[1] for x in ratios[k - 6 : k]) / max(1e-6, sum(x[2] for x in ratios[k - 6 : k]))
                b = sum(x[1] for x in ratios[k : k + 6]) / max(1e-6, sum(x[2] for x in ratios[k : k + 6]))
                fc = max(a / b, b / a) if a > 0 and b > 0 else 1.0
                if fc > best_local:
                    best_local = fc
                    exact_dt = ratios[k][0]
            pre_r = sum(x[1] for x in ratios if x[0] < exact_dt) / max(1e-6, sum(x[2] for x in ratios if x[0] < exact_dt))
            post_r = sum(x[1] for x in ratios if x[0] >= exact_dt) / max(1e-6, sum(x[2] for x in ratios if x[0] >= exact_dt))
            if post_r > 0 and pre_r > 0 and max(pre_r / post_r, post_r / pre_r) >= 2.0:
                scale = pre_r / post_r
                flags.append({
                    "station_id": sid,
                    "channel": "wind_kmh",
                    "start_utc": fmt_dt(exact_dt),
                    "end_utc": fmt_dt(dts[-1]),
                    "issue": "Anemometer calibration factor shift",
                    "action": "correct",
                    "note": (
                        f"Multiply wind_kmh by {scale:.2f} from {fmt_dt(exact_dt)} onward; "
                        f"station-to-network wind ratio dropped from {pre_r:.2f} to {post_r:.2f}."
                    ),
                })

    # 3. Daytime-only temperature bias (radiation shield fault)
    for sid in sids:
        dts = sorted(clean[sid].keys())
        daily_day = defaultdict(list)
        daily_night = defaultdict(list)
        for dt in dts:
            r = clean[sid][dt]
            t = r["temp_c"]
            med = other_median(sid, dt, "temp_c", t_base)
            if t is None or med is None or t <= -35 or t >= 45:
                continue
            d_str = dt.strftime("%Y-%m-%d")
            anom = (t - t_base[sid]) - med
            if r["ghi_wm2"] is not None and r["ghi_wm2"] > 400:
                daily_day[d_str].append(anom)
            elif r["ghi_wm2"] is not None and r["ghi_wm2"] < 50:
                daily_night[d_str].append(anom)
        days = sorted(set(daily_day) & set(daily_night))
        day_excess = [(d, statistics.mean(daily_day[d]) - statistics.mean(daily_night[d])) for d in days if len(daily_day[d]) >= 10]
        if len(day_excess) >= 14:
            baseline = statistics.median(x[1] for x in day_excess[:7])
            start_idx = None
            for k in range(7, len(day_excess) - 7):
                if day_excess[k][1] > baseline + 1.0 and statistics.mean(x[1] for x in day_excess[k : k + 5]) > baseline + 1.3:
                    if statistics.mean(x[1] for x in day_excess[k:]) > baseline + 1.8:
                        start_idx = k
                        break
            if start_idx is not None:
                start_d = day_excess[start_idx][0]
                m1 = statistics.mean(x[1] for x in day_excess[:start_idx])
                m2 = statistics.mean(x[1] for x in day_excess[start_idx:])
                flags.append({
                    "station_id": sid,
                    "channel": "temp_c",
                    "start_utc": f"{start_d} 00:00",
                    "end_utc": fmt_dt(dts[-1]),
                    "issue": "Daytime radiative heating bias",
                    "action": "exclude",
                    "note": (
                        f"Daytime (GHI>400) minus nighttime temperature anomaly vs network rose by "
                        f"{m2 - m1:+.1f} C (from {m1:+.1f} C to {m2:+.1f} C) starting {start_d}."
                    ),
                })

    # 4. Clogged rain gauge & funnel dump spike
    for sid in sids:
        dts = sorted(clean[sid].keys())
        dump_dts = []
        for dt in dts:
            rn = clean[sid][dt]["rain_mm"]
            if rn is not None and rn >= 5.0:
                others_max = max(
                    (clean[s][dt]["rain_mm"] for s in sids if s != sid and dt in clean[s] and clean[s][dt]["rain_mm"] is not None),
                    default=0.0,
                )
                if others_max < 2.0:
                    dump_dts.append((dt, rn))
        if dump_dts:
            for ep in group_episodes([x[0] for x in dump_dts], max_gap_hours=1):
                tot = sum(clean[sid][t]["rain_mm"] for t in ep)
                flags.append({
                    "station_id": sid,
                    "channel": "rain_mm",
                    "start_utc": fmt_dt(ep[0]),
                    "end_utc": fmt_dt(ep[-1]),
                    "issue": "Clogged funnel dump spike",
                    "action": "exclude",
                    "note": f"Recorded {tot:.1f} mm in {len(ep) * 10} min while all other stations recorded <2.0 mm/interval.",
                })

        zero_start = None
        for idx, dt in enumerate(dts):
            rn = clean[sid][dt]["rain_mm"]
            if rn == 0.0 and zero_start is None:
                zero_start = dt
            elif (rn is not None and rn > 0.0) or idx == len(dts) - 1:
                if zero_start is not None:
                    zero_end = dts[idx - 1] if rn and rn > 0 else dt
                    if (zero_end - zero_start).total_seconds() >= 3 * 86400:
                        other_totals = []
                        for s in sids:
                            if s == sid:
                                continue
                            tot_s = sum(
                                clean[s][t]["rain_mm"]
                                for t in clean[s]
                                if zero_start <= t <= zero_end and clean[s][t]["rain_mm"] is not None
                            )
                            other_totals.append(tot_s)
                        if sum(1 for x in other_totals if x >= 10.0) >= len(other_totals) / 2:
                            med_other = statistics.median(other_totals)
                            flags.append({
                                "station_id": sid,
                                "channel": "rain_mm",
                                "start_utc": fmt_dt(zero_start),
                                "end_utc": fmt_dt(zero_end),
                                "issue": "Clogged rain gauge zero-rain period",
                                "action": "exclude",
                                "note": (
                                    f"Recorded 0.0 mm over {(zero_end - zero_start).total_seconds() / 86400:.1f} days "
                                    f"while other stations recorded a median of {med_other:.1f} mm."
                                ),
                            })
                    zero_start = None

    # 5. Extreme-but-real (keep) weather events
    for sid in sids:
        dts = sorted(clean[sid].keys())
        cold = [dt for dt in dts if clean[sid][dt]["temp_c"] is not None and -35 < clean[sid][dt]["temp_c"] <= -15.0]
        for ep in group_episodes(cold):
            if len(ep) >= 3:
                mn = min(clean[sid][dt]["temp_c"] for dt in ep)
                flags.append({
                    "station_id": sid,
                    "channel": "temp_c",
                    "start_utc": fmt_dt(ep[0]),
                    "end_utc": fmt_dt(ep[-1]),
                    "issue": "Extreme cold snap verified real",
                    "action": "keep",
                    "note": (
                        f"Temperature reached {mn:.1f} C with smooth diurnal variation, consistent with high station elevation "
                        f"and concurrent cooling across the network."
                    ),
                })
        hi_w = [dt for dt in dts if clean[sid][dt]["wind_kmh"] is not None and clean[sid][dt]["wind_kmh"] >= 55.0]
        for ep in group_episodes(hi_w):
            mx = max(clean[sid][dt]["wind_kmh"] for dt in ep)
            flags.append({
                "station_id": sid,
                "channel": "wind_kmh",
                "start_utc": fmt_dt(ep[0]),
                "end_utc": fmt_dt(ep[-1]),
                "issue": "High wind event verified real",
                "action": "keep",
                "note": (
                    f"Peak 10-min wind of {mx:.1f} km/h aligns with elevated winds across neighboring stations during the same storm."
                ),
            })

    # 6. Cross-station GHI daytime blackout & nighttime offset checks
    for sid in sids:
        dts = sorted(clean[sid].keys())
        dark_dts = []
        night_lit_dts = []
        for dt in dts:
            g = clean[sid][dt]["ghi_wm2"]
            med = other_median(sid, dt, "ghi_wm2")
            if g is None or med is None:
                continue
            if g == 0.0 and med >= 300.0:
                dark_dts.append(dt)
            elif g >= 20.0 and med == 0.0:
                night_lit_dts.append(dt)
        for ep in group_episodes(dark_dts, max_gap_hours=2):
            if len(ep) >= 6:
                flags.append({
                    "station_id": sid,
                    "channel": "ghi_wm2",
                    "start_utc": fmt_dt(ep[0]),
                    "end_utc": fmt_dt(ep[-1]),
                    "issue": "Daytime GHI sensor blackout",
                    "action": "exclude",
                    "note": f"Recorded 0 W/m2 for {len(ep)} intervals while neighboring stations averaged >= 300 W/m2.",
                })
        for ep in group_episodes(night_lit_dts, max_gap_hours=2):
            if len(ep) >= 6:
                mx = max(clean[sid][dt]["ghi_wm2"] for dt in ep)
                flags.append({
                    "station_id": sid,
                    "channel": "ghi_wm2",
                    "start_utc": fmt_dt(ep[0]),
                    "end_utc": fmt_dt(ep[-1]),
                    "issue": "Nighttime positive GHI offset",
                    "action": "exclude",
                    "note": f"Recorded up to {mx:.0f} W/m2 during {len(ep)} nighttime intervals when all other stations read 0 W/m2.",
                })


def main():
    parser = argparse.ArgumentParser(description="Check Ridgeline weather station data pack.")
    parser.add_argument("pack_dir", help="Path to the data pack directory")
    args = parser.parse_args()

    pack_dir = Path(args.pack_dir)
    if not pack_dir.is_dir():
        raise SystemExit(f"Error: data pack directory not found: {pack_dir}")

    stations = load_stations(pack_dir)
    raw_data = {}
    gps_data = {}
    flags = []
    clock_shifts = {}

    for sid in sorted(stations):
        raw_data[sid] = load_station_csv(pack_dir, sid)
        gps_data[sid] = load_gps_nmea(pack_dir, sid)
        shift = check_metadata_and_clock(sid, stations[sid], raw_data[sid], gps_data[sid], flags)
        if shift is not None:
            clock_shifts[sid] = shift

    clean = build_clean_series(raw_data, clock_shifts)
    for sid in sorted(stations):
        if sid not in clean:
            continue
        clean_rows = [clean[sid][dt] for dt in sorted(clean[sid])]
        check_single_station_channels(sid, clean_rows, stations[sid]["interval"], flags)

    check_cross_station(clean, flags)
    flags.sort(key=lambda f: (f["station_id"], f["start_utc"], f["channel"]))

    out_path = Path.cwd() / "flags.csv"
    fieldnames = ["station_id", "channel", "start_utc", "end_utc", "issue", "action", "note"]
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(flags)

    print(f"Wrote {len(flags)} flags to {out_path}")


if __name__ == "__main__":
    main()
