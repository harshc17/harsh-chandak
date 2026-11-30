Harsh Chandak

harsh.chandak@mitwpu.edu.in


Video link - https://drive.google.com/uc?id=1sMoGrHFkjFU4cLJEt8oYVgJ1nOnmkfDL&export=download


# Ridgeline Weather Network — Data Quality Checker

Zero-dependency Python 3 checker that inspects a station data pack (`stations.csv`, `data/Sxx.csv`, `gps/Sxx.nmea`) and writes `flags.csv` into the current working directory.

## How to run

```bash
python checker.py "ridgeline_data_pack (2)"
```

Output is written to `./flags.csv` with columns:
`station_id, channel, start_utc, end_utc, issue, action, note`.

## Dependencies

- Python 3.10+ standard library only (see `requirements.txt`). No third-party packages required.

## What each check does

1. **Metadata vs. GPS (`metadata`):** Compares `stations.csv` coordinates and elevation against median valid (`A`) `$GPRMC`/`$GPGGA` fixes; flags mismatches > 0.5 km or > 30 m (`correct`).
2. **Logger Clock vs. GPS (`all`):** Compares logger timestamps against `$GPRMC` UTC time to detect sustained forward or backward clock jumps > 5 min (`correct`) and applies the offset before cross-station checks.
3. **Timestamp Integrity (`all`):** Detects out-of-order exact duplicate blocks (`exclude`) and missing telemetry gaps > 2× logging interval (`exclude`).
4. **Physical Bounds, Spikes & Flatlines (`temp_c`, `rh_pct`, `pressure_hpa`, `wind_dir_deg`, `rain_mm`):** Flags sentinel spikes (`<= -35 °C` or `>= 45 °C`), contextual single-sample spikes, out-of-range wind directions or negative rain, stuck constant runs (`>= 4 hours`, including stuck wind vanes when wind >= 5 km/h), and relative humidity saturation > 100% (`exclude`).
5. **Cross-Station Step & Bias Checks (`pressure_hpa`, `wind_kmh`, `temp_c`, `rain_mm`, `ghi_wm2`):**
   - Elevation-debiased barometer step offsets > 3.5 hPa (`correct`).
   - Sustained anemometer scaling shifts >= 2× (`correct`).
   - Daytime-only (`GHI > 400`) radiative heating bias > 1.8 °C (`exclude`).
   - Multi-day zero-rain streaks during network storms and isolated funnel-dump spikes (`exclude`).
   - Daytime GHI sensor blackouts and nighttime positive GHI offsets (`exclude`).
6. **Extreme-but-Real Verification (`keep`):** Flags genuine alpine cold snaps (`<= -15 °C`) and regional high-wind events (`>= 55 km/h`) as `keep` so they are not mistaken for sensor faults.

## Assumptions & Limitations

- Assumes stations share a broadly similar synoptic weather regime across the network (requires at least 3 stations for cross-station median checks).
- Assumes the first baseline window (`144–1,008` samples) is representative when debiasing station pressure and temperature offsets.
- Did not implement automated detection of constant 180° wind-vane mounting offsets or gradual linear clock drift without a reboot jump.

## Tests

Run the synthetic-pack unit test suite:

```bash
python -m unittest discover -s tests -v
```
