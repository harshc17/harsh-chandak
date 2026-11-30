# Decisions

## 01 The visit
Send the technician to S04 (Foothills Community Garden).

First, they should check the passive radiation shield on the post that was painted on March 15. If paint got onto the louvers or blocked airflow, clean or swap the plates, then make sure the temperature sensor is centered inside and compare it with a shaded reference thermometer. After that, check the rain gauge funnel (cleaned on April 2) for any leftover debris, pour a measured cup of water to verify 0.2 mm tips register, and put a mesh screen over the top.

I picked S04 over S07 (Riverbend Farm) because S07's wind issue is just a constant scaling shift (×3.63 after the March 26 swap) that we can patch in software for the spring summary. S04's daytime warm bias (+2.4 °C when GHI > 400 W/m², worse in calm wind) depends on sunlight and wind speed, so it cannot be fixed cleanly in software.

## 02 Your least certain call
I am least sure about marking S07's post-March 26 `wind_kmh` as `correct` (×3.63) instead of `exclude`.

For `correct`: over 16 days after the swap, S07 tracks nearby stations smoothly, and its wind ratio to the network drops cleanly from 1.03 to 0.28, which looks like a pulse-per-revolution mismatch from a different brand of anemometer. For `exclude`: a different anemometer also has its own starting threshold, so in light winds below ~3 km/h the new cups may stall at 0.0 km/h while the old ones spun, and multiplying 0.0 by 3.63 stays 0.0.

The model number or datasheet of the spare anemometer (calibration factor and stall threshold) would settle it.

## 03 Where the AI was wrong
1. In the first barometer check, the AI subtracted the raw network pressure median without accounting for station elevation:
   > *"S01,pressure_hpa,2025-03-02 15:00,...,Subtract -0.3 hPa..."*
   I caught this because healthy stations showed 0.2–0.3 hPa "jumps" when S08 went offline, and S02's March 21 jump was misdated to March 18. Subtracting each station's baseline first and requiring a 4 hPa 1-hour step fixed it.

2. To find S06's clock jump in the CSV, the AI compared the pre-reboot UTC row (`16:00`) against the shifted GPS timestamp (`11:00`) with a 2-hour window:
   > *"if abs((rows[k - 1]["dt"] - offsets[first_bad][0]).total_seconds()) < 7200:"*
   Since 16:00 and 11:00 are 5 hours apart, S06 was never shifted +6h, which caused a fake +15.5 °C daytime heating flag on S06. Matching `rows[k]["dt"]` (the post-reboot `10:10` row) fixed both.

## 04 Next year
At 500 unattended stations, I would change the cross-station reference from an all-network median to the 5 closest stations within ~30 km and ±300 m elevation, and run daily streaming batches instead of loading whole files into memory. I would drop automatic `correct` offsets/multipliers for hardware swaps, since silent auto-fixes hide broken sensors. I would refuse to automate root-cause diagnosis, editing `stations.csv` metadata, or throwing out extreme weather (`keep` vs `exclude`) without human review.

## 05 By hand
S04 is at 105.146° W. The Earth turns 15° per hour (4 minutes per degree):
- Mean solar noon delay from 0°: 105.146 / 15 = 7.01 hours ≈ 7 h 01 min after 12:00 UTC = **19:01 UTC**.
- Around 20 March, the Equation of Time is roughly −7.5 minutes (true sun runs ~7.5 minutes late).
- Highest sun at S04 is around **19:08 UTC** (roughly 19:05–19:10 UTC).

This is useful because clear-sky `ghi_wm2` peaks at apparent solar noon, so checking when peak sunlight occurs lets us spot clock offsets (like S06 shifting to 13:00 UTC) directly from the weather data even without GPS logs.
