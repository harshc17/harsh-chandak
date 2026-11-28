# Decisions & Reasoning

## 01 The visit
Send the volunteer technician to **S04 (Foothills Community Garden)** for the one-hour visit next week.

- **First 25 minutes — Radiation shield (priority #1):** Inspect the passive radiation shield on the newly painted post. Check whether paint was applied to the shield plates or sealed the airflow louvers. Strip/replace any painted plates or clear blocked louvers so air can circulate freely.
- **Next 15 minutes — Temperature verification:** Check that the temperature probe sits centered inside the shield and compare its live reading against a shaded handheld reference thermometer.
- **Next 15 minutes — Rain gauge:** Inspect the tipping-bucket funnel cleaned on April 2 for lingering debris, test a measured water pour (confirming 0.2 mm tips register), and fit a coarse mesh screen to prevent future leaf/nest clogs.
- **Last 5 minutes:** Record the serial/before-after readings in the maintenance notebook.

**Why S04 and not the second-best candidate (S07, Riverbend Farm)?**
S07's replacement anemometer (installed March 26) has a clean, consistent multiplicative scaling offset (`×3.63` relative to neighboring stations) that can be corrected in software for the spring summary. By contrast, S04's daytime radiative heating bias (`+2.4 °C` when `GHI > 400 W/m²`) depends nonlinearly on solar angle, cloud cover, and wind speed, so it cannot be reliably inverted in software—and it is actively corrupting spring temperature data right now.

---

## 02 Your least certain call
The decision in `flags.csv` I am least sure about is **correcting S07's post-March 26 `wind_kmh` by `×3.63` (`action=correct`) rather than excluding it (`action=exclude`)**.

- **Evidence for `correct`:** Across 16 days after the March 26 swap, S07's wind speed tracks neighboring stations smoothly in time, with a tight station-to-network ratio drop from `1.03` before the swap to `0.28` after. That looks like a pure pulse-per-revolution constant mismatch from plugging a different-brand anemometer into the same logger port.
- **Evidence for `exclude`:** Different-brand cup anemometers also have different mechanical starting thresholds and bearings. At low wind speeds (`< 3 km/h`), the new cups may stall at `0.0 km/h` while the old ones spun, meaning a single linear multiplier (`×3.63`) would still under-estimate calm/light winds and distort wind-rose distributions.
- **Single piece of information that would settle it:** The datasheet or model number of the spare anemometer installed on March 26 (specifically its calibration slope in `km/h per Hz` and its starting threshold).

---

## 03 Where the AI was wrong
1. **Unnormalized cross-station pressure comparison (false positives on 6 stations):**
   When drafting the barometer step-change check, the AI initially wrote `p - other_median(sid, dt, "pressure_hpa")` using *raw* station pressure across stations at different elevations (1,437 m to 2,913 m) without checking for a sharp local 1-hour jump:
   > *"S01,pressure_hpa,2025-03-02 15:00,...,Subtract -0.3 hPa..."*
   > *"S02,pressure_hpa,2025-03-18 01:40,...,Subtract +6.5 hPa..."*
   I noticed immediately because `flags.csv` flagged `-0.2` and `-0.3 hPa` "jumps" on healthy stations whenever S08 went offline (`03-16..03-18`), shifting the raw network median, and misdated S02's real `03-21 17:20` jump to `03-18`. Subtracting each station's first-week baseline and requiring a `> 4.0 hPa` local 1-hour step fixed it.

2. **Clock-jump timestamp matching bug on S06:**
   To locate the exact post-reboot row in `S06.csv`, the AI compared `rows[k-1]["dt"]` (pre-reboot, still in UTC: `16:00`) against the first shifted GPS timestamp (`11:00` MDT, `-6h` shifted) with a 2-hour tolerance:
   > *"if abs((rows[k - 1]["dt"] - offsets[first_bad][0]).total_seconds()) < 7200:"*
   Because `16:00` vs `11:00` is 5 hours apart, `jump_row_idx` stayed `None`, S06 was never shifted `+6h` in `build_clean_series`, and `flags.csv` falsely flagged S06 for a `+15.5 °C` "daytime radiative heating bias." Matching against `rows[k]["dt"]` (the post-reboot `10:10` row, 50 min from `11:00`) resolved both.

---

## 04 Next year (500 stations unattended)
- **What I would change:** Replace all-network medians with **spatial k-nearest-neighbor baselines** (e.g., 5 closest stations within 30 km and ±300 m elevation) so regional fronts don't look like station faults, and replace full-file in-memory dictionaries with streaming/vectorized daily checks.
- **What I would drop:** Automatic `correct` factors for hardware swaps (like S02's `-6.8 hPa` or S07's `×3.63`). Unattended auto-corrections silently mask broken hardware and can propagate errors if a reference neighbor drifts.
- **What I would refuse to automate:** Root-cause attribution (e.g., deciding whether a daytime warm bias is a painted shield vs. vegetation shading), overwriting `stations.csv` metadata without confirmation, and permanently discarding extreme weather (`keep` vs `exclude`) without human review.

---

## 05 By hand: Solar noon at S04 on 20 March 2025
- Station S04 longitude: **105.146° W**.
- Earth rotates `360° / 24 h = 15°/hour` (4 minutes per degree).
- Mean solar noon offset from Greenwich (`0°`):
  `105.146° / 15°/h = 7.0097 h` = **7 h 00 min 35 s** after `12:00 UTC` = **19:00:35 UTC**.
- Equation of Time on 20 March (vernal equinox): the sun is ~7.5 minutes **slow** (apparent solar noon occurs ~7.5 min *later* than mean solar noon).
- **Result:** The sun is highest at S04 at roughly **19:08 UTC** (19:05–19:10 UTC).
- **Why it is useful here:** Clear-sky `ghi_wm2` peaks at apparent solar noon. Checking the UTC time of peak irradiance lets us detect logger clock offsets (such as S06's `-6h` shift to `13:00 UTC`) directly from the weather data, even if GPS NMEA logs are missing or corrupted.
