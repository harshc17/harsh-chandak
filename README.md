Harsh Chandak
[your.email@example.com]
[Unlisted YouTube / Google Drive 3-minute video link]
Run: python checker.py <path_to_data_pack>

# Ridgeline Weather Network — Data Quality Checker

Zero-dependency Python 3 checker that inspects a station data pack (`stations.csv`, `data/Sxx.csv`, `gps/Sxx.nmea`) and writes `flags.csv` into the current working directory.

## How to run

```bash
python checker.py "ridgeline_data_pack (2)"
```

Output is written to `./flags.csv` with columns:
`station_id, channel, start_utc, end_utc, issue, action, note`.

## What each check does

1. **Metadata vs. GPS (`metadata`):** Compares `stations.csv` coordinates and elevation against median valid (`A`) `$GPRMC`/`$GPGGA` fixes; flags mismatches > 0.5 km or > 30 m (`correct`).
2. **Logger Clock vs. GPS (`all`):** Compares logger timestamps against `$GPRMC` UTC time to detect sustained clock jumps > 5 min (`correct`) and applies the offset before cross-station checks.
3. **Timestamp Integrity (`all`):** Detects out-of-order exact duplicate blocks (`exclude`) and missing telemetry gaps > 2× logging interval (`exclude`).
4. **Physical Bounds & Flatlines (`temp_c`, `rh_pct`):** Flags sentinel spikes (`<= -35 °C` or `>= 45 °C`), stuck constant runs (`>= 4 hours`), and relative humidity saturation > 100% (`exclude`).
5. **Cross-Station Step & Bias Checks (`pressure_hpa`, `wind_kmh`, `temp_c`, `rain_mm`):**
   - Elevation-debiased barometer step offsets > 3.5 hPa (`correct`).
   - Sustained anemometer scaling shifts >= 2× (`correct`).
   - Daytime-only (`GHI > 400`) radiative heating bias > 1.8 °C (`exclude`).
   - Multi-day zero-rain streaks during network storms and isolated funnel-dump spikes (`exclude`).
6. **Extreme-but-Real Verification (`keep`):** Flags genuine alpine cold snaps (`<= -15 °C`) and regional high-wind events (`>= 55 km/h`) as `keep` so they are not mistaken for sensor faults.

## What I did not get to

- Checking `wind_dir_deg` for stuck vanes or 180° mounting offsets during windy periods.
- Automated unit tests against a synthetic test pack with injected faults.
