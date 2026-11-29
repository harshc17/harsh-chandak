# Decisions

## 01 The visit
Send the technician to **S04 (Foothills Community Garden)**.

First thing they should check is the passive radiation shield on the post the garden committee painted on March 15. Look at the louvers and plates closely: if paint got onto the shield or sealed the airflow gaps, clean or swap the shield plates, then verify the temperature probe is centered inside and compare it against a shaded handheld thermometer. With the remaining time, check the rain-gauge funnel (cleaned on April 2) to make sure no debris is left around the tipping bucket, pour a small known volume of water to verify 0.2 mm tips register, and put a coarse mesh screen over the funnel.

I picked S04 over the second-best option, **S07 (Riverbend Farm)**, because S07's anemometer issue is a clean scaling mismatch (`×3.63` after the March 26 swap) that we can patch in software for the spring summary. S04's daytime warm bias (`+2.4 °C` when `GHI > 400 W/m²`) depends on sun angle, cloud cover, and wind speed, so it cannot be reliably corrected in software and is actively spoiling current temperature readings.

## 02 Your least certain call
The call I am least sure about in `flags.csv` is marking S07's post-March 26 `wind_kmh` as `correct` (`×3.63`) instead of `exclude`.

The case for `correct` is that across 16 days after the swap, S07 tracks nearby stations smoothly and the station-to-network wind ratio drops cleanly from `1.03` to `0.28`, which looks like a simple pulse-per-revolution mismatch from plugging in a different-brand anemometer. The case for `exclude` is that a different-brand cup anemometer also has its own mechanical starting threshold and friction curve—at low wind speeds (`< 3 km/h`), the new cups may sit at `0.0` while the old ones turned, so a single linear multiplier won't fix calm-wind counts.

One piece of information would settle it: the model number or datasheet of the spare anemometer (its calibration slope in `km/h per Hz` and starting threshold).

## 03 Where the AI was wrong
1. **Comparing raw station pressure across elevations.** In the first version of `checker.py`, the barometer check subtracted the raw network median (`p - other_median(sid, dt, "pressure_hpa")`) without removing each station's elevation offset or requiring a sharp local step:
   > *"S01,pressure_hpa,2025-03-02 15:00,...,Subtract -0.3 hPa..."*
   > *"S02,pressure_hpa,2025-03-18 01:40,...,Subtract +6.5 hPa..."*
   I spotted it right away when healthy stations showed `-0.2` and `-0.3 hPa` "step offsets" and S02's real March 21 jump was misdated to March 18 (when S08's data gap shifted the network median). Subtracting each station's baseline first and requiring a `> 4.0 hPa` 1-hour jump fixed it.

2. **Matching the wrong side of S06's clock jump.** To find the post-reboot row in `S06.csv`, the generated code compared the *pre-reboot* UTC row (`16:00`) against the *shifted* GPS timestamp (`11:00` MDT) within a 2-hour window:
   > *"if abs((rows[k - 1]["dt"] - offsets[first_bad][0]).total_seconds()) < 7200:"*
   Because `16:00` and `11:00` are 5 hours apart, `jump_row_idx` stayed `None`, S06 was never shifted `+6h`, and the checker falsely flagged S06 for a `+15.5 °C` daytime heating bias. Matching `rows[k]["dt"]` (the post-reboot `10:10` row, 50 minutes from `11:00`) fixed both.

## 04 Next year
If this runs unattended on 500 stations, I would **change** the cross-station reference from an all-network median to the 5 nearest neighbors within ~30 km and ±300 m elevation, and process data in daily streaming batches instead of loading everything into memory. I would **drop** automatic `correct` multipliers/offsets for uncalibrated hardware swaps (like S02's `-6.8 hPa` or S07's `×3.63`), because silent auto-fixes hide broken hardware and break if a neighbor drifts. And I would **refuse to automate** root-cause diagnosis (why a sensor drifted), overwriting `stations.csv` metadata, or permanently discarding extreme weather (`keep` vs. `exclude`) without a human review queue.

## 05 By hand
S04 is at longitude **105.146° W**. Since the Earth turns `360° / 24 h = 15°/hour` (4 minutes per degree):
- Mean solar noon delay from Greenwich (`0°`): `105.146° / 15°/h = 7.0097 h` ≈ **7 hours 1 minute** after `12:00 UTC` = **19:01 UTC**.
- On 20 March (vernal equinox), the Equation of Time is roughly **−7.5 minutes** (apparent solar noon is ~7.5 minutes *later* than mean solar noon).
- So the sun is highest at S04 at roughly **19:08 UTC** (around `19:05–19:10 UTC`).

This is useful here because clear-sky `ghi_wm2` peaks at apparent solar noon—checking when peak irradiance happens lets us catch logger clock shifts (like S06 jumping to `13:00 UTC`) directly from the weather data, even without GPS logs.
