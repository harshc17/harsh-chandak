#!/usr/bin/env python3
"""Unit tests for checker.py using a synthetic multi-station data pack."""

import csv
import math
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path


def make_synthetic_pack(root: Path):
    """Create a 4-station, 15-day synthetic data pack with known injected faults."""
    (root / "data").mkdir(parents=True)
    (root / "gps").mkdir(parents=True)

    stations = [
        ("S01", "Alpha", 40.000, -105.000, 1600),
        ("S02", "Beta", 40.100, -105.100, 1600),
        ("S03", "Gamma", 39.900, -105.200, 1600),
        ("S04", "Delta", 40.250, -105.050, 1600),  # metadata lat will be wrong
    ]
    with open(root / "stations.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["station_id", "name", "lat", "lon", "elevation_m", "installed", "logger_interval_min"])
        for sid, name, lat, lon, elev in stations:
            written_lat = 39.500 if sid == "S04" else lat
            w.writerow([sid, name, written_lat, lon, elev, "2024-01-01", 10])

    start = datetime(2025, 3, 1, 0, 0)
    n_steps = 15 * 144  # 15 days at 10-min intervals

    for sid, _, lat, lon, elev in stations:
        csv_rows = []
        gps_lines = []
        for i in range(n_steps):
            dt = start + timedelta(minutes=10 * i)
            hour = dt.hour + dt.minute / 60.0
            # Diurnal curves
            temp = 5.0 + 8.0 * math.sin((hour - 13.0) * math.pi / 12.0)
            rh = 50.0 - 15.0 * math.sin((hour - 13.0) * math.pi / 12.0)
            pres = 835.0 + 3.0 * math.sin(i / 200.0)
            wind = 10.0 + 2.0 * math.sin(i / 50.0)
            wdir = (180 + (i * 7) % 90) % 360
            rain = 0.0
            ghi = max(0.0, 800.0 * math.sin((hour - 13.0) * math.pi / 12.0))

            # Inject faults
            if sid == "S01":
                # Stuck wind vane for 30 intervals (5 hours)
                if 300 <= i < 330:
                    wdir = 225
                # Contextual 1-sample pressure spike (+12 hPa)
                if i == 500:
                    pres += 12.0
            elif sid == "S02":
                # Barometer step offset (+7.0 hPa) from day 6 onward
                if i >= 6 * 144:
                    pres += 7.0
                # Daytime GHI blackout for 12 intervals on day 4
                if 4 * 144 + 90 <= i < 4 * 144 + 102:
                    ghi = 0.0
            elif sid == "S03":
                # Stuck temp flatline for 36 intervals (6 hours)
                if 200 <= i < 236:
                    temp = 4.2
                # Sentinel spike
                if i == 700:
                    temp = -40.0

            ts_out = dt
            if sid == "S04" and i >= 8 * 144:
                # -6h clock jump on S04 from day 8 onward
                ts_out = dt - timedelta(hours=6)

            csv_rows.append([
                ts_out.strftime("%Y-%m-%d %H:%M"),
                f"{temp:.1f}", f"{rh:.1f}", f"{pres:.1f}",
                f"{wind:.1f}", f"{wdir}", f"{rain:.1f}", f"{ghi:.0f}",
            ])

            if i % 6 == 0:
                lat_d = int(abs(lat))
                lat_m = (abs(lat) - lat_d) * 60.0
                lon_d = int(abs(lon))
                lon_m = (abs(lon) - lon_d) * 60.0
                lat_str = f"{lat_d:02d}{lat_m:07.4f}"
                lon_str = f"{lon_d:03d}{lon_m:07.4f}"
                gps_lines.append(
                    f"{ts_out.strftime('%Y-%m-%d %H:%M:%S')},$GPRMC,{dt.strftime('%H%M%S')}.00,A,"
                    f"{lat_str},N,{lon_str},W,0.0,0.0,{dt.strftime('%d%m%y')},,,A*00"
                )

        with open(root / "data" / f"{sid}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp_utc", "temp_c", "rh_pct", "pressure_hpa", "wind_kmh", "wind_dir_deg", "rain_mm", "ghi_wm2"])
            w.writerows(csv_rows)

        with open(root / "gps" / f"{sid}.nmea", "w", encoding="utf-8") as f:
            f.write("\n".join(gps_lines) + "\n")


class TestChecker(unittest.TestCase):
    def test_synthetic_pack_faults(self):
        checker_path = Path(__file__).resolve().parent / "checker.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pack_dir = tmp_path / "pack"
            make_synthetic_pack(pack_dir)

            res = subprocess.run(
                [sys.executable, str(checker_path), str(pack_dir)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                check=True,
            )
            flags_file = tmp_path / "flags.csv"
            self.assertTrue(flags_file.exists(), "flags.csv was not created")

            with open(flags_file, newline="", encoding="utf-8") as f:
                flags = list(csv.DictReader(f))

            keys = {(fl["station_id"], fl["channel"], fl["action"]) for fl in flags}
            expected = {
                ("S01", "wind_dir_deg", "exclude"),
                ("S01", "pressure_hpa", "exclude"),
                ("S02", "pressure_hpa", "correct"),
                ("S02", "ghi_wm2", "exclude"),
                ("S03", "temp_c", "exclude"),
                ("S04", "metadata", "correct"),
                ("S04", "all", "correct"),
            }
            for item in expected:
                self.assertIn(item, keys, f"Missing expected flag {item} in {keys}")

            # Validate strict schema on every emitted row
            valid_actions = {"exclude", "correct", "keep"}
            for fl in flags:
                self.assertIn(fl["action"], valid_actions)
                datetime.strptime(fl["start_utc"], "%Y-%m-%d %H:%M")
                datetime.strptime(fl["end_utc"], "%Y-%m-%d %H:%M")
                self.assertTrue(len(fl["issue"].strip()) > 0)
                self.assertTrue(len(fl["note"].strip()) > 0)

    def test_three_station_forward_jump_and_missing_gps(self):
        """Verify 3-station pack, missing GPS file, and forward (+6h) clock jump."""
        checker_path = Path(__file__).resolve().parent / "checker.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pack_dir = tmp_path / "pack3"
            (pack_dir / "data").mkdir(parents=True)
            (pack_dir / "gps").mkdir(parents=True)

            stations = [
                ("S01", "Alpha", 40.0, -105.0, 1600),
                ("S02", "Beta", 40.1, -105.1, 1600),
                ("S03", "Gamma", 39.9, -105.2, 1600),
            ]
            with open(pack_dir / "stations.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["station_id", "name", "lat", "lon", "elevation_m", "installed", "logger_interval_min"])
                for sid, name, lat, lon, elev in stations:
                    w.writerow([sid, name, lat, lon, elev, "2024-01-01", 10])

            start = datetime(2025, 3, 1, 0, 0)
            n_steps = 10 * 144
            for sid, _, lat, lon, elev in stations:
                csv_rows = []
                gps_lines = []
                for i in range(n_steps):
                    dt = start + timedelta(minutes=10 * i)
                    hour = dt.hour + dt.minute / 60.0
                    temp = 5.0 + 7.0 * math.sin((hour - 13.0) * math.pi / 12.0)
                    rh = 50.0
                    pres = 835.0
                    wind = 8.0
                    wdir = (100 + i * 5) % 360
                    rain = 0.0
                    ghi = max(0.0, 750.0 * math.sin((hour - 13.0) * math.pi / 12.0))
                    if sid == "S02" and i == 300:
                        rh = 104.0  # >100% RH fault
                    ts_out = dt + timedelta(hours=6) if (sid == "S01" and i >= 5 * 144) else dt
                    csv_rows.append([
                        ts_out.strftime("%Y-%m-%d %H:%M"),
                        f"{temp:.1f}", f"{rh:.1f}", f"{pres:.1f}",
                        f"{wind:.1f}", f"{wdir}", f"{rain:.1f}", f"{ghi:.0f}",
                    ])
                    if sid != "S03" and i % 6 == 0:
                        gps_lines.append(
                            f"{ts_out.strftime('%Y-%m-%d %H:%M:%S')},$GPRMC,{dt.strftime('%H%M%S')}.00,A,"
                            f"4000.0000,N,10500.0000,W,0.0,0.0,{dt.strftime('%d%m%y')},,,A*00"
                        )
                with open(pack_dir / "data" / f"{sid}.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["timestamp_utc", "temp_c", "rh_pct", "pressure_hpa", "wind_kmh", "wind_dir_deg", "rain_mm", "ghi_wm2"])
                    w.writerows(csv_rows)
                if sid != "S03":
                    with open(pack_dir / "gps" / f"{sid}.nmea", "w", encoding="utf-8") as f:
                        f.write("\n".join(gps_lines) + "\n")

            subprocess.run(
                [sys.executable, str(checker_path), str(pack_dir)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                check=True,
            )
            with open(tmp_path / "flags.csv", newline="", encoding="utf-8") as f:
                flags = list(csv.DictReader(f))
            keys = {(fl["station_id"], fl["channel"], fl["action"]) for fl in flags}
            self.assertIn(("S01", "all", "correct"), keys)
            self.assertIn(("S02", "rh_pct", "exclude"), keys)
            # Forward +6h clock jump should NOT be falsely flagged as a missing telemetry gap
            issues = [fl["issue"] for fl in flags if fl["station_id"] == "S01"]
            self.assertNotIn("Missing telemetry gap", issues)


if __name__ == "__main__":
    unittest.main()
