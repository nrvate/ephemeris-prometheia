# Engine: positions API and apparent place

`prometheia::Engine` (`include/prometheia/engine.hpp`, `src/engine.cpp`)
is the query surface: one planetary ephemeris in, `calc(body, time,
options)` out. The correction formulas live in
`include/prometheia/apparent.hpp` as pure functions; the frame chain is
[FRAMES.md](FRAMES.md); the ephemeris readers are [DE.md](DE.md) and
[SPK.md](SPK.md). C callers and bindings use the same engine through
[C_API.md](C_API.md).

```cpp
auto engine = prometheia::Engine::open("ephe/linux_p1550p2650.440").value();
auto moon = engine.calc(prometheia::body::kMoon, jd_tt);        // apparent, ecliptic of date
auto mars = engine.calc_ut(prometheia::body::kMars, jd_ut1, {    // any preset or field
    .center = prometheia::Center::Topocentric,
    .site = {lon_rad, lat_rad, height_m}});
```

## Contract

- **Ephemeris:** a JPL DE binary or a DAF/SPK kernel, detected by content;
  `add_ephemeris(path)` puts further files behind the first, each read
  going to the first whose span holds the instant (DE440 then DE441:
  [DE.md](DE.md), "DE441"); `ephemeris_spans()` lists the files with
  their spans in that order
  (`DAF/SPK ` identification word), not extension. Both give identical
  answers for the same DE (DE440 binary vs `de440s.bsp`: ≤ 4 µas through
  the whole pipeline).
- **Bodies** are NAIF IDs, the same key the catalog uses: 10 Sun, 301
  Moon, 199 Mercury, 299 Venus, 399 Earth, 3 Earth-Moon barycentre, 0
  solar-system barycentre, and 4–9 for Mars…Pluto. JPL's planetary files
  carry only *system barycentres* beyond Venus; the planet-centre IDs
  (499…999) are answered by an ephemeris that has them and are otherwise
  `NotFound` — never substituted. Bodies the ephemeris does not know are
  looked up in the catalogs added with `add_catalog()` (below).
- **Pluto has two ids,** 9 and its SBDB SPK-ID 20134340 (minor planet
  134340), and both are the ephemeris's body 9 (`body::ephemeris_id`): as the
  target, the observer or an orbit point's body. `lookup("134340")` still
  returns 20134340, whose catalog record gives the names, H and G. The
  catalog orbit is the system barycentre's, 17 km from DE440's at its epoch
  (2016-07-19), and is never integrated: Pluto is itself a perturbing mass, so
  the body would start on top of it and be thrown off (573 AU away at J2000,
  through 1.0.0). No other record of the 1,581,053 in the 2026-11-02 catalog
  is a planet, the Moon or an asteroid perturber under a second id.
- **Time:** `calc` takes JD(TT); `calc_ut` takes JD(UT1) and converts with
  the engine's `DeltaTModel` (observed USNO ΔT, `time::ObservedDeltaT`,
  unless set; [TIME.md](TIME.md)). TDB for the
  ephemeris argument comes from `time::tdb_from_tt`.
- **Output** (`Position`): longitude/latitude (ecliptic) or right
  ascension/declination (equatorial) in degrees, distance in AU (IAU 2012
  AU, 149,597,870.7 km), their daily rates, and the same vector in
  rectangular form. `Provenance` names the ephemeris, DE number and the
  light time applied. `sigma_arcsec` is empty for planets — the DE files
  publish no per-epoch covariance — and is filled by the catalog overlay
  for small bodies whose records carry a full covariance (below).
  `ayanamsa_deg` carries the longitude shift applied for a sidereal
  request (absent for a tropical one).
- **Threading:** what an engine reads is a `Corpus`, which a frozen corpus
  shares among engines, one per thread (below, "Threads"). An `Engine`
  caches records, frames and trajectories of its own and is used by one
  thread at a time. There is no global state.

## Options

| field | values | default |
|-------|--------|---------|
| `center` | `Geocentric`, `Topocentric` (+ `site`, WGS84), `Heliocentric`, `Barycentric`, `Body` (+ `center_body`: planet-centred) | geocentric |
| `frame` | `ICRF`, `J2000` (ICRF + frame bias), `MeanOfDate` (+ precession, the `precession` option's model), `TrueOfDate` (+ IAU 2000A nutation) | true of date |
| `coords` | `Ecliptic`, `Equatorial` | ecliptic |
| `sidereal` | `Tropical`, `FaganBradley`, `Lahiri`, `Raman`, `User` (+ `sidereal_epoch_jtdb`, `sidereal_ayanamsa_deg`), and eleven zodiacs defined at the instant: `TrueCitra` … `GalacticEquatorMula` ([FRAMES.md](FRAMES.md), "Zodiacs defined at the instant") | tropical |
| `sidereal_plane` | `EclipticOfDate`, `EclipticOfAnchor`, `Invariable` (fixed planes: [FRAMES.md](FRAMES.md), "Sidereal planes") | ecliptic of date |
| `precession` | `Vondrak2011`, `IAU2006` ([FRAMES.md](FRAMES.md)) | Vondrák 2011 (IAU 2006 before 2026-09-29) |
| `light_time`, `deflection`, `aberration` | independent switches | all on |
| `speed` | rates by central difference (3× the work) | on |
| `sigma` | catalog bodies' `sigma_arcsec` (12 extra integrations per body) | on |

Presets: `CalcOptions::apparent()` (the defaults), `astrometric()` (light
time only), `geometric()` (no corrections).

Ecliptic output in `ICRF` and `J2000` uses the J2000 mean obliquity
(84381.406″); in the date frames the mean obliquity of date. The true
ecliptic of date is the mean ecliptic plane with the true equinox — the
ecliptic does not nutate, only the equinox slides by Δψ ([FRAMES.md](FRAMES.md)).

## Sidereal output (ayanamshas)

`CalcOptions::sidereal` selects a sidereal zodiac for the output:
`FaganBradley`, `Lahiri` and `Raman` (protocol v4's A.11 numbers), or
`User`, anchored at `sidereal_epoch_jtdb` / `sidereal_ayanamsa_deg` —
the **mean** ayanamsha at that TT epoch, the same convention as
swetest's `-sidudef`. The ayanamsha at the query epoch is the anchor
value plus the general precession in longitude (the `precession`
option's model: Vondrák 2011 by default, IAU 2006 selectable) accumulated
since (mean), plus the nutation in longitude (true), measured on the
ecliptic of date — the traditional realization
([FRAMES.md](FRAMES.md)).

Applied to the output:

- the **of-date frames** rotate the ecliptic longitude zero point west
  by the ayanamsha — the true ayanamsha in the true frames, the mean in
  the mean frames. Latitude and distance are untouched; the daily rates
  carry the ayanamsha motion (~50.3″/yr).
- **ICRF / J2000** output places the zodiac's zero point at its fixed
  longitude on the mean ecliptic of J2000: one constant offset from the
  tropical output at every epoch.
- **equatorial** output is the same longitude rotation about the
  ecliptic pole: (λ − ayanamsha, β) converted through the frame's
  obliquity.

`CalcResult::ayanamsa_deg` reports the shift that was applied. Two
deliberate differences from the Swiss Ephemeris, both measured on its
output: its sidereal right ascension/declination columns are not
shifted at all (the ayanamsha reaches only the ecliptic longitude, and
the positions drop nutation — they are mean-of-date tropical), and its
sidereal J2000 output subtracts ayanamsha(t) + p_A(t), the of-date
ayanamsha inside a J2000 frame; ours keeps the fixed zero point.

The anchor instants are the published definitions — Fagan/Bradley,
1 Jan 1950; Lahiri, 21 Mar 1956 0h TD (the Calendar Reform Committee
epoch, IAE 1985). The tabulated anchor *values* are the Swiss Ephemeris
output at those instants: the constants quoted in the literature for
the same instants (24°02′31.36″ and 23°15′00″.658) differ from its own
output by 3.7″ and 0.14″ — more than any model difference over ±200 yr.

**Raman** (added 2026-10-27; the maintainer's D2) is his own linear rule,
not an anchor carried by the precession:
- **The rule.** The mean ayanamsha is (Y − 397) × 50⅓″, Y the Julian year
  in TT (B. V. Raman, *Hindu Predictive Astrology*, 1938, App. A p. 445;
  the rate, ch. X p. 84). The true ayanamsha adds the nutation in
  longitude, as for every zodiac. The formula is the definition: the book's
  own worked examples differ from it by up to 34″.
- **Measured** (`raman_ayanamsa_is_his_linear_rule`). The formula's values
  are reproduced to 0.001″ at 1912, 1938 and 2000.
  - At J2000 the mean value is 22°24′44.33″, and `swetest` prints
    22°24′24.92″ for its Raman. The 19″ is a different definition, recorded
    rather than hidden.
  - Against the general precession (Vondrák 2011) since 1938, the linear
    rule runs +4.34″ ahead by 2026, −1.70″ behind by 2500, and −152.40″
    behind by 1000. Its rate stays 50⅓″ a year while the precession's
    changes.
- **Its anchor** is Julian year 397.0, where the rule gives 0. So
  `SiderealPlane::EclipticOfAnchor` is the ecliptic and equinox of 397,
  with A0 = 0.

## Pipeline

For a TT epoch *t*:

1. **Observer** barycentric state at TDB(*t*): the Earth, the Sun, the
   barycentre (zero), any body (`Center::Body` with
   `CalcOptions::center_body`: a planet-centred observer, from the
   ephemeris or a catalog, moving with the body; the Sun's gravitational
   deflection is skipped only when that body is the Sun), or for topocentric the Earth plus the WGS84 site
   rotated by GAST (UT1 from the ΔT model) into the true equator of date
   and carried to ICRF by (N·P·B)ᵀ, with site velocity ω × r (ω = the ERA
   rate, 2π · 1.00273781191135448 rad/day). Polar motion is neglected
   (≤ 0.3″ in the site, sub-mas at the Moon).
2. **Light time:** the body's barycentric position at *t* − τ with
   τ = |x_body(t − τ) − x_obs(t)| / c, solved by Newton's method (the
   derivative from the body's velocity) to |Δτ| < 10⁻¹⁵ day, usually in
   2–3 ephemeris reads. The retarded epoch
   `jd − τ` is formed with its exact rounding error recovered (TwoSum) and
   applied through the body's velocity: a JD double near the present
   resolves only ~40 µs, which would otherwise put metre-class noise into
   the differenced rates. Orbit points do the same through their focus
   (ORBIT-POINTS.md, "How it is computed").
3. **Gravitational deflection** by the Sun (skipped when the body or the
   observer is the Sun; the barycentre, ~0.005 AU from the Sun's centre,
   is deflected from): with unit vectors p (observer→body), q (Sun→body),
   e (Sun→observer) and E = |Sun→observer|,

   p₁ = p + (2GM/(c²E)) / (1 + q·e) · ((p·q) e − (e·p) q)

   GM/c² = 1.476625 km (DE440 GM☉). Checks: 4.07 mas at 90° elongation,
   1.75″ at the limb.

   **Inside the solar disc** the point-mass term grows without bound as
   the line of sight nears the Sun's centre (1 + q·e → 0). Before
   2026-10-28 that put a jump of 0.05° into Uranus at its 2029-06-04
   conjunction, and made fits through such conjunctions fail. Where the body
   lies beyond the Sun and the line of sight passes within its radius
   (R = 695,700 km, IAU 2015 nominal) at impact parameter b, the term is
   now scaled by

   s = 1 − v⁴ (20 − 48.5 v + 42.5 v² − 13 v³),  v = 1 − (b/R)²

   (from 2026-10-28 to 2026-11-09 it was s = 1 − v⁴)

   - **At the limb** s is 1, with its first three derivatives 0, so the
     place joins the untapered formula smoothly.
   - **At the centre** s goes as b², so the deflection falls to 0 linearly
     and the place is continuous through the conjunction.
   - **Outside the disc** nothing changes, to the bit.
   - **No faster than at the limb.** The deflection points away from the
     Sun, so as a body passes behind the disc it swings round, and how fast
     it swings is the rate it adds. Just outside the limb that is 1.75″
     per solar radius of relative motion, about 6.6″/day. With
     s = 1 − v⁴ it reached 4 times that near the centre, and turned
     Leleakuhonua's 17″/day backwards for 6 hours in January 1711 (astromcp
     found it: two false stations, the only case among 56 bodies over
     1550–2650). Among the tapers with the same join at the limb, this
     degree-6 one comes near the least possible: 1.51 times the limb's
     rate at most, in any direction (`light_deflection_limb_taper`; the
     least is 1.48 with unrounded coefficients). Leleakuhonua's rate now dips
     to +0.0019°/day behind the disc, against −0.0012°/day before. A body
     slower than about 10″/day at conjunction can still turn there, and one
     slower than 6.6″/day already turns at the limb, as physics has it.
   - **A convention, not physics:** the body is hidden behind the Sun, so
     no observation is at stake; the taper only keeps the position, and a
     fit through it, smooth.
     - **What physics would give.** A ray through a transparent Sun would
       be bent by 4GM_cyl(b)/(c²b), M_cyl being the mass inside the
       cylinder of radius b. The Sun is centrally concentrated, so that
       stays near the limb value well inside the disc and peaks deeper,
       where the taper has already fallen.
     - **How far apart.** Astrolog's review estimated, from a published
       solar-model profile, that the two part by up to about 3″ inside the
       disc. That figure is an estimate and was not measured here.
     - **Why the convention.** Neither can be checked against an
       observation, and the convention needs no solar model.
   - **The rate** has no step either: through both limb crossings of that
     conjunction (Uranus passes 0.002° from the Sun's centre), it moves by
     at most 5.1e-5°/day from one minute to the next, and stays within
     0.0566–0.0606°/day. Before the taper, it read −6.6°/day.
   - **Measured** (`light_deflection_limb_taper`,
     `c_segments_through_a_solar_conjunction`):
     - Uranus's 10-minute second differences through that conjunction fell
       from 229″ to 0.013″ (0.009″ with s = 1 − v⁴).
     - Monthly fits at 0.001″ over 1950–2050 used to refuse 3 months of
       Mercury, 1 of Jupiter, 2 of Uranus and 105 of Jupiter's mean node
       (the Sun crosses it every June). With the taper, none of 13,200
       is refused (measured again with the present form, 2026-11-09), across the Sun, Moon, planets, Pluto and that node.
   - **Stars** follow the same rule. Before, they skipped deflection
     outright inside the disc, a step at the limb. The catalog has 54
     stars within 0.27° of the ecliptic (Astrolog counted them). Two of
     them were checked minute by minute through their 2026 solar
     conjunctions:
     - HR 5838, which passes 0.024° from the Sun's centre;
     - HR 7182, which passes 0.015°.

     Their longitude's second differences fell from up to 0.10″ to
     0.00016″, and the rate's steps from up to 0.04°/day to 6.4e-5°/day.
4. **Aberration**, relativistic, with the observer's barycentric velocity
   V = v/c and β⁻¹ = √(1 − V²):

   p′ = (β⁻¹ p + (1 + p·V / (1 + β⁻¹)) V) / (1 + p·V)

   Topocentric velocity includes the diurnal term (≤ 0.32″). For a
   heliocentric observer the Sun's own barycentric velocity applies
   (~0.01″); barycentric has none.
5. **Frame:** ICRF → B (frame bias) → P (the `precession` option's model,
   Vondrák 2011 by default) → N (IAU 2000A) as the
   frame requires, then R1(ε) for ecliptic coordinates.
6. **Rates:** the whole pipeline at *t* ± 1/4096 day (21 s); the vector
   difference over the actual rounded step gives the rectangular
   velocity, from which the spherical rates follow analytically. Rates
   therefore describe the *apparent* coordinates (aberration and nutation
   changes included) and are consistent with differencing positions.
   - **Measured** against a five-point difference of the engine's own
     positions (2026-09-18; Sun, Moon, Mercury, Mars, Jupiter; four epochs,
     hourly over a day). Geocentric: 3.4e-8 °/day for the Moon, 2e-10 or
     better for the others. Topocentric: 2.9e-6 °/day for the Moon, 1e-8
     for the others.
   - **Why this step:** a topocentric Moon's diurnal parallax sets the
     three-point truncation. At 0.001 day it was 2.6e-5 °/day; smaller
     steps than 1/4096 lose to roundoff. The cross-test's `rates` leg
     checks this through the server.
   - **The TDB offset is held fixed across a stencil** (2026-11-09). A JD
     double near the present holds 40 µs, so `tdb_from_tt` rounds TDB to
     that grid, and the rounding steps by one ulp each time TDB−TT crosses
     a rounding boundary, about 160 times a year. Each point of the ±1/4096
     stencil converted on its own, so a stencil straddling a step differenced
     a 3–4 cm jump of the Moon (21 µas) over 42 s: a rate off by up to
     0.05″/day (DE440 itself, evaluated at exact TDB instants, is smooth to
     0.09 mm). Counted against this fix on the Sun through `calc_ut`, daily
     over 1901–2099, a step fell in the stencil at 1 instant in 4,846 at
     0:00 UT, 4,276 at 6:00, 3,825 at 13:37, and 4,276 at random instants.
     Round civil times are not more exposed: whether a stencil straddles a
     step depends on the TT instant alone. The stencil now converts the
     centre once and maps every other TT instant *t* in it to
     `tdb_c + (t − tt_c)`, which is exact (`TdbInterpolator::Pin`; the
     light-time solve, the observer and the Sun for deflection all go through
     it). The difference is then per TDB day; it is multiplied by
     1 + d(TDB−TT)/dTT, from the interpolant's own derivative, to make it per
     TT day. That factor is 1 ± 3.4e-10, which is 1.6e-5″/day on the Moon;
     it is applied because it is free. The centre's position does not go
     through the pin and is bit-identical to before. **Measured**
     (2026-11-09, DE440, 20,000 random 1/4096-day instants in 1800–1804)
     against a five-point difference at step 1/64 day with exactly spaced
     TDB instants, in ″/day:

     | | median | 99% | max |
     |---|---|---|---|
     | apparent Moon, before | 4.4e-05 | 1.3e-04 | 4.9e-02 |
     | apparent Moon, after | 4.3e-05 | 1.3e-04 | 2.1e-04 |
     | geometric Moon (ICRF), before | 2.6e-05 | 5.6e-05 | 4.9e-02 |
     | geometric Moon (ICRF), after | 2.6e-05 | 4.9e-05 | 6.3e-05 |
     | apparent Mars, before | 5.5e-07 | 1.0e-06 | 2.6e-03 |
     | apparent Mars, after | 1.4e-07 | 5.0e-07 | 9.5e-07 |

     What remains on the Moon is the three-point truncation. Away from a
     step the rate changed by at most 1.9e-5″/day (Moon; the factor), over
     4,000 mixed calls.
   - **A fixed star's distance rate is the exception, and is computed in
     closed form** (2026-09-29). The reported distance is |star − observer|
     — deflection, aberration and the frame rotation all keep a vector's
     length — so its rate is that vector's direction dotted with the star's
     straight-line velocity less the observer's. A binary's orbit offset
     ("Binary stars", STARS.md) adds its own rate, differenced over ±1 day,
     where a period of decades leaves nothing to truncate. Only the radial
     part of the velocity vector is replaced, so the angular rates and every
     position are what they were. The diagnosis that led here:
   - **It was quantisation, not truncation** (2026-09-20). The measurement above
     covered the Sun, Moon, Mercury, Mars and Jupiter; no star was in it,
     and "consistent with differencing positions" was stated without one.
     A star's distance rate is not: Polaris misses a five-point difference
     of its own distance column by **1.45e-05 AU/day**, 0.18% of the rate.
     - **It is not a correction.** The miss is the same size with
       `corrections 0`: 1.92e-05 geometric against 1.69e-05 with all three.
       Light time, deflection and aberration are all ruled out.
     - **It is not the checking step.** Sweeping the five-point difference
       over h = 1/256 … 1/2048 leaves it at 1.43, 1.48, 1.92, 1.44e-05 —
       stable while the check's own floor moves 8×, which is what a real
       disagreement looks like and a noise floor does not.
     - **It is one f64 ulp of the star's position, differenced over 42 s.**
       Polaris sits at 2.7356e7 AU = 4.093e15 km, where one ulp is 0.50 km.
       The engine's stencil spans 2/4096 day, so a single ulp of position
       becomes `ulp / (2h · kAuKm)` = **6.8e-06 AU/day** of rate. Every star
       measured lands within a factor of three of its own such floor, over a
       hundredfold range of distance:

       | star | distance (AU) | ulp (km) | predicted | observed |
       |---|---|---|---|---|
       | Rigil Kentaurus | 273,562 | 0.0078 | 1.07e-07 | 4.92e-08 |
       | Sirius | 544,038 | 0.0156 | 2.14e-07 | 1.62e-08 |
       | Vega | 1,584,111 | 0.0312 | 4.28e-07 | 1.21e-06 |
       | Aldebaran | 4,213,599 | 0.1250 | 1.71e-06 | 2.83e-06 |
       | Polaris | 27,356,391 | 0.5000 | 6.85e-06 | 1.48e-05 |

     - **The longitude channel is not cleaner, it is divided by the
       distance.** The same quantisation gives a transverse velocity error
       of the same size, and a longitude rate is that divided by *r*: at
       2.7e7 AU it comes out at 1.9e-11 °/day, and Polaris's measured
       longitude miss is 3.7e-12 to 9.5e-12. One mechanism, two channels,
       and the angular one only *looks* clean. Reading the two misses as
       comparable numbers is a mistake either side can make.
     - **What fixed it** was not a smaller step — a smaller step makes it
       worse, linearly — but the closed form above (maintainer, 2026-09-29;
       it changes a value on the wire).
     - **Measured after the fix** (DE440, `ephem`, apparent), against a
       five-point difference of the reported distances at h = 1/32 day,
       AU/day:

       | star, observer | miss before | miss after | the check's floor |
       |---|---|---|---|
       | Polaris, geocentric, 1900 | 1.30e-05 | 6.8e-08 | ~1.8e-07 |
       | Polaris, Quito, 1900, ΔT 69.2 | 2.28e-05 | 2.7e-07 | ~1.8e-07 |
       | Polaris, Quito, 2026, ΔT 0 | 1.40e-05 | 3.2e-07 | ~1.8e-07 |
       | Polaris, Zurich, 2026, ΔT 140 | 6.61e-06 | 2.8e-07 | ~1.8e-07 |
       | Vega, geocentric, J2000 | 1.10e-07 | 2.7e-08 | ~1.1e-08 |
       | Sirius (binary), geocentric | 1.21e-07 | 2.0e-10 | ~5.6e-09 |
       | Rigil Kentaurus (binary) | 2.74e-07 | 2.3e-09 | ~2.8e-09 |

       What is left is the check's own floor, not the rate: sweeping the
       checking step from 1/256 to 1/4 day moves the "after" miss down with
       the floor (Polaris 6e-07 → 4e-08), where "before" stayed at 2.3e-05
       for every step. At h = 1/1024, the step `ratesweep.py` and the §3.5a
       comparison use, the floor for Polaris is ~5.7e-06 AU/day, so no
       difference of f64 positions at that step can show a star's rate to
       be better than that.
     - **Held by** `stars_distance_rate_matches_differenced_distance`
       (tests/test_stars.cpp, synthetic kernel, in the gate): six stars
       including three binaries, geocentric and topocentric, within four of
       the check's floors. Without the closed form all twelve rows fail;
       without the binaries' orbit rate, five of their six.

Cost (`-O2`, DE440, measured 2026-09-17 on ten bodies × 10,000 hourly
instants):
- **Per position:** 1.9 µs without rates, 4.0 µs with rates when each
  body is swept over the window in turn. Evaluating every body at one
  instant before the next brings it to 2.95 µs, which is what prometheiad
  does. It was 53 and 55 µs before the changes below.
- **Nutation** is interpolated from nodes on a fixed half-day grid
  (`frames::NutationInterpolator`). Each node holds the 1365-term series
  and its analytic first and second derivatives, and an epoch takes the
  quintic Hermite polynomial through the two surrounding nodes. The error
  is 0.004 µas. The value depends only on the epoch. The engine keeps 4,096
  nodes (about 5.6 years) and its corpus keeps every node any engine has
  summed (below, "Threads"), so a sweep of many bodies over any window, or
  from many threads, sums the series once per half day in total.
  - The previous scheme, a Taylor step from a 0.05-day grid, was 0.68 µas.
    It re-summed the series almost every hourly row, which was 92% of the
    cost.
- **Light time** is solved by Newton's method (step 2). The rate stencil
  starts from the centre's τ and holds the TDB offset of the centre
  (step 6).
- **Per-instant memos:** the observer's state and the Sun's state are kept
  for the last three instants, keyed exactly (topocentric entries also on
  ΔT), so bodies at one instant and its stencil read them once.
- **The output rotation:** every place is formed in ICRF, then rotated into
  the options' frame, coordinates and zodiac. `Engine::output_rotation(opts,
  jd_tt, m)` gives that rotation, so a position in any options is m times the
  position in ICRF equatorial tropical with the same observer and
  corrections (`engine_output_rotation`, 72 combinations of observer, frame,
  coordinates and zodiac). A rate is not, since the frame turns. Fitters use
  it to fit a place once in ICRF and rotate it cheaply.
- **Precession from day nodes:** P·B and the mean obliquity are interpolated
  from nodes one day apart, within 4e-10″ of the direct series
  (FRAMES.md, "Precession nodes"). An instant the memos have not seen, which
  is every sample of a fit, pays 0.024 µs for them instead of 0.64 µs.

## Nodes and apsides

`calc_orbit_point(body, point, elements, jd_tt, opts)` (and `_ut`) answers
a node or apsis of a body's orbit as a point in space. It is seen by the
options' observer in the options' frame and zodiac, with rates by the same
central differences as `calc`.

- **The orbit.**
  - For planets (system barycentres for Mars–Pluto), the Earth, the
    Earth–Moon barycentre and catalog bodies: heliocentric.
  - For the Moon: geocentric.
  - For the Sun: geocentric, the Earth's heliocentric orbit reflected
    through the focus. Osculating elements are the Earth's own (399), not
    the Earth–Moon barycentre's: the geocentre's monthly wobble moves the
    osculating perihelion by up to 3.1° and the node, on an orbit inclined
    a few arcseconds to the ecliptic of date, anywhere (DE440, 2026, daily).
    Mean elements are the barycentre's fit, as for the Earth. The focus is the geocentre, so seen geocentrically with
    the corrections off each point is the Earth's heliocentric one turned
    through 180°, at the same distance; the nodes trade places (the Sun
    goes north where the Earth goes south). With corrections on, the point
    gets the Sun's own, light time and aberration with no deflection, and
    they cancel, as on the Moon's points, because the point moves with the
    Earth. Measured on DE440 over 2026, every five days: the apparent mean
    perigee and apogee lie within 0.002″ of the Earth's heliocentric
    points turned through 180°, and the geometric ones match them exactly.
    Protocol v4 serves it under methods 0 and 1 (§3.5a as amended
    2026-10-27); methods 2-4 for the Sun are error 2.
  - `OrbitElements::Interpolated` is the Moon's natural apogee and perigee,
    interpolated between its actual passages
    ([ORBIT-POINTS.md](ORBIT-POINTS.md), "The natural apsides").
  - The solar-system barycentre has none (ArgumentError).
- **The reference plane:** the mean ecliptic of date, in every frame. A
  node is where the orbit crosses it; the output frame gives only the
  coordinates the point is expressed in. This is protocol v4 §3.5a as
  amended on 2026-09-18, approved by both maintainers. Before that, a node
  asked in J2000 or ICRF lay on the J2000 ecliptic, a different point: up
  to 680″ away on the Moon's mean node at 1800 and 2100. For an astrologer
  the node of date is the one that matters, because it is where eclipses
  fall.
- **The corrections apply as sent, exactly as to a body.** Light time (the
  point's slow fixed-point), deflection (Sun-observer skip) and aberration
  mean the same here as in `calc`, and `CalcOptions::geometric()` answers
  the bare point, unchanged to the bit. A point exists to be compared with
  apparent positions, so it answers in the frame those are in; see
  [ORBIT-POINTS.md](ORBIT-POINTS.md) for the rule, the measured magnitudes
  (the observer-velocity term is 21″ on Jupiter's node where light time is
  0.0003″) and the joint version-4 settlement. `sigma_arcsec` is never set.
- **Points:**
  - ascending node, the northward crossing;
  - descending node;
  - perihelion (perigee for the Moon);
  - aphelion (apogee).
- **Errors (ArgumentError):**
  - nodes of an orbit lying in the ecliptic;
  - apsides of a circular orbit;
  - the aphelion of an open orbit;
  - a node an open orbit never reaches.

**Osculating** (`OrbitElements::Osculating`): the conic through the body's
geometric state at the instant, relative to the Sun (Earth for the Moon).
- **Mass:** μ is the sum of the two masses (the ephemeris' GMs, else
  built-in values).
- **Method:** with the state rotated into the reference ecliptic, h = r × v
  and the eccentricity vector e = v × h / μ − r̂. The ascending node lies
  along ẑ × h and the perihelion along e. A point in direction û is at
  distance p / (1 + e·û), with p = |h|² / μ.
- **Validation:**
  - Ceres at its catalog element epoch reproduces its SBDB elements: node
    0.16″ (the output frame's J2000 ecliptic is 0.04″ from JPL's),
    perihelion direction 0.012″, perihelion distance 1e-9 AU.
  - Synthetic-kernel tests check the conic's own relations: nodes on the
    ecliptic and opposite, apsides opposite, (q + Q)/2 equal to vis-viva's a.
  - Mars on DE440 at 2026-09-17: node 49.48°, perihelion longitude 336.12°,
    q 1.3813 AU, Q 1.6660 AU (J2000 ecliptic).
- **Behaviour:** the Moon's osculating perigee swings by degrees a day,
  which is the physical orbit's behaviour; the mean elements smooth it.

**Mean** (`OrbitElements::Mean`): the orbit without its periodic terms.
It is available for the Moon and the major planets (NotFound otherwise).
- **Moon.**
  - The node is the fundamental argument Ω and the perigee's longitude is
    ϖ = L − l, with L = F + Ω. These are the Simon et al. (1994) expressions
    in USNO Circular 179, the same ones the nutation series uses, referred to
    the mean ecliptic and equinox of date.
  - Inclination 5.1453964°, eccentricity 0.0549006 and mean distance
    384,399 km are fixed values; they only set the points' distances and
    latitudes.
  - On the mean ecliptic of date the mean node's longitude equals Ω to
    1e-6″. Its rate is −0.05295° a day.
- **Planets** (Mercury, Venus, the Earth–Moon barycentre also answering for
  the Earth, and the Mars–Pluto systems; planet-centre IDs share their
  system's elements).
  - The fit: a quadratic in T for each element, fitted by
    `prometheia-gen-mean-elements` (`tools/gen/gen_mean_elements.cpp`) to
    DE440's own osculating heliocentric elements every 4 days over
    1550–2650. The coefficients are compiled in as `src/mean_elements.inc`.
  - The elements fitted are a and the non-singular h = e sin ϖ,
    k = e cos ϖ, p = sin i sin Ω, q = sin i cos Ω. These stay well defined
    for the Earth–Moon barycentre's near-zero inclination to the J2000
    ecliptic and for small eccentricities.
  - Short-period terms average out over 1,100 years, and what is left is
    the secular trend. The table header and the generator's output record
    each fit's residual rms.
  - At J2000 the fit gives the familiar mean elements: Mercury a 0.387098
    AU, e 0.205632, i 7.00498°, Ω 48.3309°, ϖ 77.4561°; the EMB's ϖ
    102.9371°; Mars Ω 49.5581°; Pluto ϖ 224.08°. Jupiter's ϖ is about 0.2°
    from classical values: the 900-year great inequality leaks into a fit
    this short.
  - The elements are referred to the J2000 ecliptic. For output in the date
    frames the orbit is carried to the ecliptic of date before its nodes are
    taken.
  - The Earth's own orbit defines the ecliptic, so its nodes on the ecliptic
    of date are nearly degenerate and move quickly.
  - Regenerate the table with `prometheia-gen-mean-elements DE_FILE
    src/mean_elements.inc` (2.7 s) when the planetary ephemeris changes.
  - **Outside the fit's span (1550–2650) a planet's mean points are
    refused** (`CoverageError`) rather than extrapolated: the quadratics'
    T² terms would be multiplied some 700-fold at ±13,000 years, and nothing
    measures them there. The Moon's mean points come from the fundamental
    arguments and are served wherever the ephemeris is.

## Fixed stars

`calc_star(index, jd_tt, opts)` computes an object of the compiled-in
fixed-star and Messier catalog (`prometheia/stars.hpp`: lookup by any name
or designation). Space motion, parallax, the Sun's deflection and aberration
lead into the same output frames and zodiacs as bodies. The details and the
validation against ERFA (0.34 mas) are in [STARS.md](STARS.md).

## Phenomena and magnitudes

`phenomena(object, jd_tt, opts)` (and `_ut`) gives an object's phase
angle, illuminated fraction, elongation, apparent diameter and V magnitude,
as the options' observer sees it. [PHENOMENA.md](PHENOMENA.md) has the
definitions, the published formulas and the validation.

## Rise, set and transit

`Engine::rise_set_ut(object, event, jd_ut1_start, site, options)`, the C
API's `prometheia_rise_set_ut` and the binding's `Context.rise_set` (added
2026-10-27). The object is an `Engine::ObjectRef`: a body (NAIF id or
catalog SPK-ID), a star, a hypothetical body or an orbit point. The same
reference goes to `calc_object(_ut)`, which answers it by the call that
computes it, and the object registry gives every object's
([REGISTRY.md](REGISTRY.md)). An orbit point rises as a point, with no
disc. The event is a rise, a set, or an upper or lower transit.
The answer is the first event strictly after the start (or the last before
it), within a window of days.

- **The position** is the topocentric apparent one from the site, the
  Moon's parallax included. The site's height gives that parallax.
  - An orbit point is the exception: it is seen from the Earth's centre, as
    a direction with no parallax. A node or apsis has no body at its
    distance, and a lunar point's parallax at the horizon, up to a degree,
    moved its rise by minutes: 233 s for the true node at 19°N on
    1968-06-21, measured by astromcp against libswe (2026-10-28).
    `calc_object` with a topocentric observer still re-centres the point
    on the site ([ORBIT-POINTS.md](ORBIT-POINTS.md), "From any observer"). The
  local apparent hour angle is GAST plus the east longitude, with TT from
  the engine's ΔT ([FRAMES.md](FRAMES.md), "The horizon").
- **Rise and set** are where the limb's true altitude is h0 = −dip −
  R(−dip). The apparent limb is then on the observer's horizon.
  - R is Bennett's refraction at the atmosphere given. Without refraction,
    h0 = −dip.
  - The dip comes from `dip_height_m`, the eye's height above a sea
    horizon. By default it is 0, the mathematical horizon, whatever the
    site's height: a mountain observer has no sea horizon.
  - The limb is the centre, or the centre plus or minus the semi-diameter
    asin(radius/distance). The radii are the Sun's IAU 2015 B3 nominal
    695,700 km and the mean radii of Archinal et al. 2018 for the Moon and
    the planets. Mars to Pluto are answered as system barycentres, and the
    disc is the planet's. A star, catalog body or hypothetical has no disc.
- **Transits** are where the hour angle is 0° (upper) or 180° (lower).
- **The search** walks the transits from the start and stops at the first
  event.
  - **Transits.** The hour angle advances monotonically, about 361° a day
    (the Moon's 346°). Each next crossing of 0° or 180° is predicted from
    that rate, stepped to by half hours if the prediction falls short, and
    solved for. None is missed.
  - **Where an event can be.** A rise lies between a lower transit and the
    next upper one, where the altitude climbs from its minimum to its
    maximum. A set lies between an upper transit and the next lower one.
    Each is there exactly when the minimum is at or below h0 and the
    maximum above it.
  - **The extremum, when it matters.** The altitude at a transit settles
    most cases without it. Below h0 at a lower transit, the minimum is
    below too; above h0 at an upper transit, so is the maximum. Otherwise
    the extremum is found by golden-section search over two hours either
    side, since the declination drifts between transits, the Moon's most.
    That happens only near a polar day or night.
  - **The event** is solved for by Illinois' regula falsi in that
    bracket, to under 0.0001 s, like a transit asked for.
  - **Grazes.** A Sun that clears the horizon for seconds is found. An
    earlier design scanned altitude at 10-minute steps, and the Astrolog
    side showed in review that it would step over such a day (2026-10-27).
  - **Where the walk starts.** It begins two transits behind the start,
    because near a graze an extremum can lie past its transit, and the event
    between them past the start.
  - `de440_rise_set_finds_a_sun_up_for_minutes` finds the latitude where
    the Sun just reaches the horizon on 2026-01-15 (69.757°N at 19°E). A
    hair south of it the Sun is up for 1.8 s, and the day before it is
    always below.
- **No event in the window** is not an error. The outcome says whether the
  limb stayed above or below the horizon throughout, read from the window's
  own extrema and its two ends, or whether only the other event fell there.
  The time is then NaN, never a plausible date.
- **Against `swetest`.** The oracle is the printed times recorded in the
  astromcp port plan's research runs, at 47°N 8°E, sea level, 1013.25 hPa
  and 15 °C (`de440_rise_set_and_transit_match_swetest`).
  - Transits, and the unrefracted disc centre, agree to **0.03 s**.
  - The refracted upper limb of the Sun, Moon, Venus and Sirius sits
    2.1–2.8 s from `swetest`, earlier at rise and later at set on every
    body. That is a constant difference of about 22″ in the refraction
    taken at the horizon (ours is Bennett for an apparent altitude of 0,
    33.97′ at standard air), not the geometry or the time scale.
  - The polar cases agree: at 75°N no rise or set on 20 June, 20 December
    or 1 May; at 70°N a rise and a set on 1 May and none on 20 May; at 66°N
    a Moon that rises on 22 March and does not set.
- **Cost:** about 2 ms a call with a two-day window (24 calls in 53 ms).

## Small bodies: the catalog overlay

**Samples go where the trajectory needs them (2026-11-01).** A window holds
128 cubic Hermite segments a year, which holds a main-belt orbit to about 15 m.
It cannot hold a deep perihelion or a close encounter, which happen inside one
segment: Apophis's 2029 flyby came out 78,000 km wrong and Icarus 30,000 km at
an ordinary perihelion (VALIDATION.md, "Between the stored samples").
- **Finding them costs nothing.** The acceleration at each sample is already
  computed. For a span h with fourth derivative k, the cubic's second derivative
  at each end misses the acceleration by k h²/12, and its position by k h⁴/384,
  so one gives the other.
- **Only what needs it moves.** A segment over the trigger, 1e-8 AU (1.5 km),
  is integrated again as one chain of finer samples, down to 1e-12 AU, halved
  at most 12 times. Its end state stays the one the coarse pass reached, so
  every later window, and every answer outside that segment, is unchanged to
  the bit. A 1e-9 AU trigger flagged ten times as many bodies and changed
  neither case above.
- **One chain, not independent pieces.** Sub-intervals that each started from a
  coarser state met at their ends within the integrator's tolerance, about
  15 cm, and at 50,000 km that is a milliarcsecond of wiggle.
- **Cost:** a flagged body's first use is 5–9 times slower (Icarus's 20 years,
  70 to 364 ms, measured 2026-11-01). Other bodies pay nothing measurable. The
  windows are shared, so this is once per dataset.


`add_catalog(path)` stacks EPM1 containers ([FORMAT.md](FORMAT.md));
`calc` resolves a body the planetary ephemeris does not know (by
SPK-ID, the catalog's key) through on-demand integration. Several
catalogs may be stacked; the newest wins for a given body, and adding
one invalidates the memoized trajectories.

Loading a catalog streams and CRC-verifies the whole container (0.56 s,
17 MB for the 1.57M-body catalog). Its primary designations and proper
names are indexed on the first `lookup()` (0.7 s, ~25 MB: sorted 64-bit
name hashes, each hit confirmed against the record's own names, so hash
collisions cannot answer a wrong body):
`Engine::lookup(name)` — `lookup("Ceres")`, `lookup("1")`,
`lookup("ceres")`, ASCII-case-insensitive — returns the SPK-ID to feed
`calc`. A number of up to seven digits is checked against the record at
its numbered SPK-ID first, so a numbered body needs no name index; any
other name, and a body not found there, goes through the index. A shared name is answered by the newest catalog; planets are
not indexed (address those by their NAIF IDs).

- **Seed:** the record's osculating elements (heliocentric, JPL's
  ecliptic and equinox of J2000, TDB epoch) become a Cartesian state,
  rotated to ICRF by R1(84381.448″)ᵀ and translated by the Sun's
  barycentric state at the epoch. JPL's J2000 ecliptic (SBDB, Horizons,
  SPICE `ECLIPJ2000`) is the ICRF rotated by the IAU 1976 obliquity
  with no frame bias — not the IAU 2006 mean ecliptic of the engine's
  `J2000` output; using the latter misplaced seeds by ~50 km
  ([VALIDATION.md](VALIDATION.md)).
- **Force model** (`include/prometheia/forces.hpp`,
  `BarycentricForce`): barycentric point masses — the Sun, Mercury…
  Pluto at their *system barycentres* (where the DE GMs live), Earth and
  Moon split from the Earth-Moon barycentre by EMRAT. States are
  sampled from the engine's own ephemeris onto cubic-Hermite tables,
  128 samples per 365.25-day block, extended lazily as integration
  windows march. Every sample sits on one fixed grid, J2000 + j·365.25/128
  days (a dyadic step, so each epoch is exact), cut to the files' span
  with a sample at each edge, and which masses act is probed once at a
  fixed epoch (J2000, or the span's middle when the span lacks it). Masses
  the opened ephemeris does not carry are skipped (a kernel without the
  Moon perturbs without it). GMs come from the
  ephemeris's own constants when it publishes them (DE headers carry
  GM1…GM9, GMB, GMS in AU³/day²), else the DE440 values in `forces.hpp`
  (relative differences ~1e-9). The Sun also contributes its
  post-Newtonian (Schwarzschild, PPN β = γ = 1) term in test-particle form,
  μ/(c²r³)[(4μ/r − v²) **r** + 4(**r**·**v**) **v**], relative to the Sun:
  the relativistic perihelion advance (tested against the closed form
  6πμ/(c²a(1−e²)) per orbit to 1 part in 10⁴).
- **Asteroid perturbers** (`add_perturbers(path)`, optional, but required
  past 100 years): without a kernel a catalog body is served within 100
  years (and a day) of its element epoch, where the integration is measured
  within 8.7″ of Horizons, and refused beyond with a coverage error that
  says how to get one (maintainer, 2026-09-29). With the kernel it is served
  as far as the kernel spans (docs/VALIDATION.md, "Small bodies"). The kernel
  is an SPK
  kernel of heliocentric numbered-asteroid segments (JPL's
  `sb441-n16.bsp`: Ceres, Pallas, Juno, Vesta, Iris, Hygiea, Eunomia,
  Psyche, Euphrosyne, Europa, Cybele, Sylvia, Thisbe, Camilla, Davida,
  Interamnia — what Horizons integrates with). Each body with a known mass
  (the DE file's `MAnnnn` constant, else the DE440 values built in) is
  sampled into the perturber tables like a planet, its barycentric state
  being the kernel's heliocentric one plus the ephemeris's Sun. A catalog
  body never perturbs itself (its SBDB SPK-ID 20000000 + n matches the
  kernel's 2000000 + n). The kernel's own trajectories are not used as
  answers: they come from 2021 orbit solutions and measured 1–125 km off
  Horizons' current ones near the present, while integrating the current
  catalog elements with the kernel as perturbers stays within ~5 km there
  and gains 20–500× at ±100 yr ([VALIDATION.md](VALIDATION.md)). Twelve
  more perturbers make integration ~2× slower.
- **Memo:** one M2 `WindowMemo` per body — year windows of integrated
  samples, warm evaluations are spline reads.
  - **Windows end where the files end.** A window that would cross the
    span the planetary ephemeris and perturber kernel reach stops at its
    edge, and so do the perturber tables' blocks. An instant inside that
    span is answered however the window grid falls, and one outside it,
    including a light-time instant, is a coverage error naming the span.
  - **An answer does not depend on history.** The perturber tables'
    samples sit on the fixed grid above, so which body or instant an
    engine met first changes nothing: two engines asked in different
    orders agree bit for bit (`engine_catalog_answers_independent_of_history`).
    Until 2026-10-27 the tables were anchored at the first instant asked
    for, and on the refreshed catalog, whose records carry many epochs,
    asking for a comet first moved Eros by up to 159 m, Vesta 30 m and
    Ceres 21 m (1900–2100, measured 2026-10-27). Pinning the grid
    moved every catalog answer once, by rounding-level differences that
    the dynamics amplify: 0–6 m in 2026 and up to 301 m (Eros) between
    1600 and 2600, all below 0.001″ for the asteroids measured. Bodies whose
    orbits magnify any difference moved more: Comet Encke up to 150 km
    (0.011″), and Apophis, past its 2029 Earth encounter, by degrees.
    Apophis's answer far from its epoch was already set by the order of
    requests and is not determined by its elements there. (VALIDATION.md,
    "Small bodies", has the measurement.)
  - **A failure is one request's.** If the perturber tables fail (a
    kernel whose bodies end at different instants), that request is
    refused, the body's trajectory and uncertainty tracks are discarded,
    and the tables recover; the next request integrates afresh.
  - **Before 2026-10-25,** in both respects, a request within a window of
    DE440's first epoch was refused 115 days inside the file. The failure
    then stayed for the engine's life and refused every catalog body at
    every later instant. Astrolog found it; `de440_catalog_edge_*` and
    `engine_perturber_failure_*` in `test_engine_catalog` hold both fixes. The integration error is
  ~1e-8 AU over ±26 yr (0.001″); practical accuracy is set by the
  catalog's elements. Each force evaluation reads all perturber tables through one
  interval lookup: the tables share uniformly spaced epochs, so the
  sample index is computed rather than searched and one set of Hermite
  weights serves every mass (2.75× faster than per-body binary searches,
  bit-identical results). Within a window, each of the 128 sample
  segments starts the step-size controller at the full segment span
  rather than a hundredth of it, which removes the step ramp-up at every
  sample: 2.4× fewer seconds for the same ±100-year arcs, with the memo's
  closed-form error falling from 1.1e-9 to 8.9e-11 AU over 1000 days. Keplerian singulars (e = 1) are rejected at the
  container, so the engine never sees them.
- **Non-gravitational terms** (since 1.1.0). A record that carries them (EPM1
  1.3 `kNonGrav`) is integrated with the thrust its orbit was fitted with
  (`include/prometheia/nongrav.hpp`), the model JPL's solutions use:
  - a = g(r)·(A1 r̂ + A2 t̂ + A3 n̂), radial, transverse (in the orbit plane,
    forward) and normal, relative to the Sun;
  - g(r) = ALN·(r/R0)^−NM·(1 + (r/R0)^NN)^−NK. For comets it is water ice's
    sublimation, 1 at 1 AU and all but nothing past 3. For asteroids it is the
    inverse square, and A2 is the Yarkovsky drift;
  - with DT, g is taken at the distance the body had DT days earlier on its
    osculating orbit (a comet brightest after perihelion).

  About 1,000 bodies have them, nearly all near-Earth asteroids and comets
  (INGESTION.md, "Non-gravitational terms"). Every other body's answer is
  unchanged to the bit. The perturbed tracks behind `sigma_arcsec` are
  integrated with the terms too, but the terms' own uncertainty is not in it.
  What it is worth, and what is left, is in VALIDATION.md, "Non-gravitational
  terms". Until 1.1.0 the terms were missing: Hermes was 100° off in 1850, and
  Comet Wirtanen 38° in 1900.
- **Uncertainty (`sigma_arcsec`):** records carrying the orbit
  solution's full covariance (EPM1 `kCovariance`: JPL's 6×6 in cometary
  elements e, q, tp, Ω, ω, i at its own epoch; [FORMAT.md](FORMAT.md))
  give `CalcResult::sigma_arcsec`: the square root of the larger
  eigenvalue of the position covariance projected on the sky plane
  (perpendicular to the observer→body line), divided by the
  observer→body distance.
  - *Propagation:* the covariance is scaled to a correlation matrix
    (element variances span ~20 decades), decomposed into principal
    axes (Jacobi), and each axis scaled to one sigma becomes a pair of
    seeds at the covariance epoch, x₀ ± s·v_k, integrated in their own
    windowed memos beside the nominal one. The central differences'
    outer products sum to J·C·Jᵀ exactly in the linear regime. s = 1
    (the one-sigma points), raised when that moves the seed by less than
    1e-7 AU (double and integrator noise) and lowered to keep e on its
    side of 0 and 1 and q positive.
  - *Absent* for records without a covariance — per-element sigmas
    (`kSigmas`) are uncorrelated summaries that measured 10–1000× too
    large against Horizons, so they are not used — and for planetary
    bodies; zero for an all-zero covariance; absent, with the position
    intact, when a perturbed track cannot reach the epoch.
  - Eigenvalues are rotation-invariant, so the value is frame-independent
    and the light-optics corrections never enter. It costs up to twelve
    extra integrations per body; `CalcOptions::sigma = false` skips
    them.
- **Provenance:** catalog answers name the overlay
  ("… + EPM1 catalog(s) […]").
- A query epoch outside the planetary ephemeris's coverage (or the
  perturber kernel's) is an error, `ErrorCode::CoverageError`, and a body
  absent everywhere is `NotFound` — never extrapolations.

## Threads

The loaded files are a `Corpus`: the planetary ephemerides, the catalogs
with their name indexes, the asteroid perturber kernel, the hypothetical
bodies, the star maps and the provenance strings. `Corpus::open` and its
`add_*` calls build one. `freeze()` then makes it read-only, and
`Engine::open_context(corpus)` opens any number of engines on it, one per
thread:

```cpp
auto corpus = Corpus::open("de440.bin").value();
corpus->add_catalog("sbdb.epm");
corpus->freeze();                              // add_* refused from here on
Engine e = Engine::open_context(corpus).value(); // one per thread
```

- **Shared, read-only:** the files, which the readers read at explicit
  offsets into the engine's own cursors (A-12, A-13), and everything else
  the Corpus holds. A catalog's name indexes and the count of distinct
  bodies are built on first use, under the Corpus's lock, once for every
  engine. The indexes are the hashed names `lookup()` reads and the folded
  proper names the registry reads. They are built in one pass over the
  catalog's names: about 0.5 s and 41 MB for the full catalogue of 1.58M
  bodies (2026-10-28).
- **Shared, built once (A-15):** the perturber tables a catalog body is
  integrated through, one block per year of the fixed grid, and the Moon's
  apsis passages behind the interpolated apsides, one block per 50 days.
  Whichever engine first needs a block builds it, through its own read
  cursors and outside the lock; it never changes after. Two engines that
  build the same block at once get the same values, and the first kept
  serves both. Each engine keeps the run of perturber blocks it has
  reached and the block it last read from, so its coverage, and so its
  answers, are what they were with tables of its own: 3,728 catalog-body
  and apsis answers, marching backward, forward and at random, were
  identical bit for bit before and after the change (2026-10-28).
- **Shared, kept as they are made (2026-11-01):** the small-body windows,
  a year of a body's trajectory each, its sigma tracks included, and the
  decoded catalog records they start from.
  - **Why they can be.** A window is a function of the body and the
    corpus, so one integrated by any engine is the same doubles for all.
  - **Finding one.** An engine looks for a window before integrating it,
    and keeps what it integrates. It copies a window it finds into its own
    run, so a position inside its coverage comes nowhere near the store.
  - **No waiting.** The lock covers the map alone, and nothing is
    integrated under it. Two engines that reach a new window at once both
    integrate it, and the first kept stands.
  - **Failures.** A window that ran on a failed perturber read is never
    kept. The states it saw were zeros, and the request that met it is
    refused (`engine_perturber_failure_refuses_one_request_and_does_not_stick`).
  - **Limits.** Past 256 MB the windows are dropped whole, and past 65,536
    the records are; anything dropped is integrated or decoded again, to
    the same doubles. A year of one body is 7 KB, so 11 bodies across all
    of DE440 would take 85 MB.
  - **Dropped** when any file is added, the records only when a catalog is.
- **Shared, kept as they are made (2026-11-09):** the nutation nodes, one
  per half day (`frames::NutationNodeStore`, docs/FRAMES.md).
  - **Why they can be.** A node is the series at its index times 0.5 day,
    so whichever engine sums it gets the same doubles. Each engine keeps its
    direct-mapped cache in front, so a node it has used comes nowhere near
    the store.
  - **No waiting and no lock.** Blocks of 1,024 nodes are found through a
    fixed directory of atomic pointers and each node is published once with
    a release store. An engine that finds a node taken by another thread
    uses its own sum, the same doubles, and drops its copy. A reader never
    waits for a writer.
  - **Limits.** 128 MB of blocks (about 3,600 years of contiguous nodes, 35 KB
    a year; scattered instants take a 48 KB block per 512 days touched); past
    it nothing is dropped, nodes beyond the blocks are summed privately by each
    engine. Nothing in it goes stale, so no `add_*` drops it.
- **Per engine:** the read cursors, the frame, observer and Sun memos, the
  nutation cache (4,096 nodes) and the TDB interpolator, and each engine's own run of the
  small-body windows it has reached, with its sigma tracks.
- **`Engine::open`** builds a private Corpus as before. Its `add_*` calls
  add to that Corpus and drop the engine's caches. An engine from
  `open_context` refuses `add_*` (ArgumentError), as does the frozen Corpus;
  `open_context` refuses a Corpus not frozen.

**Memory per engine** (measured 2026-10-28, 200 engines on one frozen corpus
of DE440, sample-100.epm and the DE440-span SB441 kernel, RSS growth divided
by 200; "before" is the engine as A-14 left it, with perturber tables of its
own):

| | before | after |
|---|---:|---:|
| just opened | 8.1 KB | 8.5 KB |
| after the planets at one instant | 241 KB | 242 KB |
| after a catalog body too | 650 KB | 263 KB |
| after the same body 11 years on | 2,848 KB | 354 KB |

The table leaves out what an engine shares. The full catalogue's name
indexes, for one, take 41 MB once, however many engines read them: 40 MB of
hashed names and 1.2 MB of folded proper names. Before 2026-10-28 each
engine's registry kept its own folded names.

Most of the 241 KB is the nutation interpolator's private node cache (4096
x 56 bytes), which is allocated on first use: until 2026-10-28 every engine paid
it at open. What a catalog body adds now is its own trajectory; the
perturber tables it was integrated through (about 200 KB per year of
coverage with SB441's sixteen masses) are the corpus's.

**A new engine's first use of a catalog body** (measured 2026-11-01, DE440,
the 1.58M-body catalog and the DE440-span kernel, the median over fresh
contexts of 11 bodies asked once each, by registry id, sigma off, load
average about 13). An engine reaches an instant by the years between it and
the body's element epoch, so "before" grew with that distance. "After" is
for windows another engine has already integrated:

| instant | before | after |
|---|---:|---:|
| 2026 | 10.6 ms | 0.2 ms |
| 2050 | 90 ms | 1.1 ms |
| J2000 | 108 ms | 0.5 ms |
| 1950 | 331 ms | 1.5 ms |

- **The first engine** to reach a window still integrates it, about 0.4 ms
  a year for a body. Engines racing to the same new window each do.
- **An engine with nothing to share** pays nothing measurable: 3,000 bodies
  first used on one engine took 1.61–1.96 s against 1.83–1.90 s, best of
  five, at that load.
- **Answers are unchanged.** 4,800 answers, across 10 bodies of that
  catalog, a sample and the covariance catalog, with and without the
  kernel, were identical bit for bit to the previous commit, through three
  contexts in turn with the windows shared. 2,400 of them carried sigma
  values, and 108 were refusals.

**Checked:** `engine_contexts_share_small_body_windows` holds a second context
to integrating nothing and to the first's answers, in reverse order and after
`release_small_bodies`, and six threads on new years to a lone engine's
answers, sigma tracks included. Left out of the key, the sigma tracks fail it
at once. `engine_files_drop_the_kept_windows` holds the three `add_*` calls to
dropping them.
`tools/tsan.sh` was clean on 2026-11-01, and with the windows' map read
without its lock (fault-injected) it reported a data race.

`test_engine_threads` opens six engines on one frozen corpus and
asks 1200 seeded questions at once across six threads: planets, catalog
bodies, sigma, orbit points with the natural apsides, stars, houses and name
lookups. Every answer must be bit for bit the one a single engine gives to
the same questions asked in reverse order. With one read scratch shared
between the engines (fault-injected), the test fails on every run. It runs
in 0.8 s, and in the gate. `test_c_dataset` does the same through the C
API (C_API.md, "Datasets and threads"). `tools/tsan.sh` builds
`build-tsan/` and runs the file readers' tests, both of these and
`test_registry` under ThreadSanitizer. It is outside the gate.
- **Clean on 2026-10-28,** after the shared tables. With the block map read
  without its lock (fault-injected), it reported a data race.
- **`test_registry`'s `registry_contexts_share_names`** runs four contexts'
  first lookups at once, on threads. They race to build the shared name
  indexes, and every answer must match an engine of its own. It ran clean
  on 2026-10-28. With the name indexes' lock taken out (fault-injected),
  it reported a data race in `name_index`.

**Single-thread cost:** `prometheia-engine-bench`, planets apparent, five
alternating runs on one pinned core, median 3.83 us per call before the
split and 4.05 after (+6 %), inside the bench's run-to-run spread of about
20 %.
The shared tables (A-15) cost nothing measurable on one thread. Whole
`prometheia-engine-bench` runs, best of five in CPU cycles on one pinned
core: planets apparent −2 %, the Moon's natural apogee +1 %. A run of
3,728 catalog-body and apsis answers is 4 % faster (16.8 against 17.5
billion cycles): the engine's first cut was 14 % slower until the block
last read was kept and the Row was no longer zeroed before being filled.

## Performance

`prometheia-engine-bench DE_FILE [CATALOG.epm] [--only NAME]` times the
public calls, per call, over 200 instants scrambled across 1900–2100, as the
median of five runs. The small-body scenario is 20 instants. Measured on
this machine (i7-8700K) with DE440 and the full SBDB catalogue, 2026-09-19.
Runs vary by about 20% with the CPU's clock, so compare within one sitting.

| scenario | µs per call, before | after |
|---|---:|---:|
| planets, apparent (rates on) | 5.3 | 3.0 |
| planets, rates off | 3.4 | 1.9 |
| planets, geometric / heliocentric | 3.8 / 4.2 | 2.1 / 2.6 |
| planets, topocentric / Lahiri / true Citra | 5.7 / 5.4 / 6.8 | 3.3 / 3.2 / 4.0 |
| ten stars, apparent | 4.2 | 2.4 |
| the Moon's mean or osculating node and apogee | 24 | 13–14 |
| the Moon's natural apogee | 306 | 26 |
| the eight Hamburg points | 10 | 6.7 |
| Ceres, Eris, Sedna (after their first integration) | 2,712 | 7.1 |

"Before" is the first run of 2026-09-19, "after" the median of three runs
pinned to one core (`taskset`) at the end of that day's work; unpinned runs
vary by about 20%.

At a fresh instant most of a chart's cost is nutation. The interpolator
evaluates the full 1365-term series, with rates, at the two half-day nodes
around the instant, now both at once: 19.8 µs the pair (FRAMES.md, "How
the series is summed"). Under `prometheia-load` it was 43% of the server's
CPU before that (2026-09-19).

`add_catalog` of the full catalogue (137 MB) takes 235 ms: it decompresses
and CRC-checks every chunk, so a corrupt file fails there. The first lookup
by name then builds both name indexes in one pass, about 520 ms
(2026-10-28, with a load average of about 10). Of that, 325–370 ms is the
pass, mostly decompressing the catalogue again, and 180–195 ms is sorting
its 2.5M name hashes.
- **Faster sorts, both measured.** Placing the hashes in buckets by their
  top 16 bits sorted them in 105 ms instead of std::sort's 215 ms. It needs
  a second 40 MB buffer while the index is built, and a server or an
  embedder feels memory more than a one-off 110 ms, so std::sort stays.
- **In-place buckets** saved nothing: 280–320 ms, its swaps missing the
  cache. A small body's first integration costs about 0.2–0.4 ms
for each year between its elements' epoch and the instant: forty numbered
asteroids integrated to 1600 took 3.8 s together, about 95 ms each.

**Found and fixed, 2026-09-19** (the same outputs, byte for byte):
- **A small body's record was decoded on every call.** The record cache
  hit looked the record up again to learn its catalogue. Ceres, Eris and
  Sedna went from 2,712 µs a call to 14.
- **Walking backward in time was quadratic.** The trajectory memo and the
  perturbers' table both kept one ascending array and inserted each
  earlier window at its front, moving everything already built. A memo now
  keeps two runs that meet at its seed, and the table keeps headroom at
  its front.
- **CRC-32 went a byte at a time.** Slicing-by-8 halves `add_catalog`
  (634 → 315 ms).
- Together: one JSON call for three distant small bodies at 1,000 instants
  over 1,000 years went from 19.2 s to 4.4 s after these three, and to 1.8 s
  after the integration changes below, with the same 2.2 MB answer.
- **The perturbers' table read the ephemeris a body at a time**, so each
  of the eleven bodies walked the same dozen 32-day records of a year, with
  only one record kept decoded. Reading an epoch at a time loads each
  record once: a small body's first integration is 2.3× faster (Ceres to
  1600: 519 → 227 ms), with the same samples.
- **`add_catalog` decoded every record** to verify the file, though the CRC
  covers the raw chunk: `Reader::verify()` checks the chunks alone, 315 →
  235 ms. The name index reads only each record's SPK-ID and names
  (`for_each_name`).
- **The force model interpolated all eleven perturbers' velocities** at
  every evaluation, though it uses only the Sun's (for the relativistic
  term). `PerturberStates::positions` interpolates a velocity only where
  asked: forty asteroids integrated to 1600 in 3.8 s (was 5.3 s), with the
  same values.
- **A DE record was read into a string and decoded a double at a time.**
  It is read straight into the cache and byte-swapped in place only for a
  file whose byte order is not the machine's: the same doubles, bit for
  bit.
- **A DE state evaluated its Chebyshev recurrences three times,** once for
  each of x, y and z, which share tau. `chebyshev_eval3` computes them once:
  81 → 55 ns a state, bit-identical over 3.9 million states and all fifteen
  columns (the SPK reader likewise). This dominated the segments path: a
  DE state was 32% of `prometheiad`'s CPU while fitting segments.
- **The natural apsides' passages** are scanned in fixed blocks and kept
  (ORBIT-POINTS.md): 266 → 33 µs at scattered instants.
- **The nutation series with rates** reuses each term's value and
  quadrature for its derivatives, and reads signed multiples without a
  branch: 22.6 → 18.4 µs a node. The values and first derivatives are
  bit-identical, and the second derivatives agree to 2e-22 rad/day².
- **Both nutation nodes of a fresh instant in one pass,** a lane each of a
  two-double vector, bit-identical to the scalar node: 36–42 → 19.8 µs for
  the pair.

## Validation

`tests/test_engine.cpp`.

**Synthetic, everywhere (no data files):** closed-form checks of the primitives
(20.49″ aberration perpendicular to 29.79 km/s, none along it; 4.07 mas
and 1.75″ deflection; frame-bias matrix orthogonal with the published
offsets), then the full engine on a synthetic SPK kernel whose bodies
move linearly, where every answer is exact: geometric vectors and rates,
the light-time equation |x(t − τ) − x_obs(t)| = cτ, the apparent vector
rebuilt from the astrometric one through the primitives (< 10⁻⁷″),
J2000 = B·ICRF, true − mean ecliptic longitude = Δψ with equal latitudes,
equatorial of date = ecliptic of date rotated by the true obliquity,
heliocentric/barycentric/topocentric centres, ΔT handling in `calc_ut`,
and the error paths (observer as body, unknown body, coverage, non-finite
time, unopened engine, missing and non-ephemeris files).

**DE440 against the Swiss Ephemeris** (output-only oracle,
`tests/engine_fixtures.inc` from `tools/gen/gen_engine_fixtures.py`):
`swetest` runs on the *same* DE440 binary (`-ejpl<file>`), so residuals
are model differences alone. Ten bodies at 1800, 2000, 2026 and 2100,
sexagesimal output resolved to 0.0001″:

| mode | Sun & planets | Moon |
|------|--------------:|-----:|
| apparent, J2000 ecliptic | 0.0001″ | 0.0011″ |
| geometric, J2000 | 0.0001″ | 0.0007″ |
| barycentric geometric, J2000 | 0.0002″ | 0.0001″ |
| heliocentric geometric, J2000 | 0.0001″ | 0.0001″ |
| apparent, true ecliptic of date | 0.0017″ | 0.0013″ |
| apparent, true equator of date | 0.0018″ | 0.0019″ |
| topocentric apparent (SWE's ΔT) | 0.0020″ | 0.134″ |

Distances agree to ≤ 5.5 × 10⁻¹⁰ AU (SWE prints 10⁻⁹ AU), topocentric to
2.2 × 10⁻⁹ AU. Rates match differenced SWE positions to 2 × 10⁻⁶ °/day
(the fixtures' resolution).

Understood differences — ours follows the published definitions in each
case:

- **Date frames, ≤ 2 mas on the equator, to 17 mas on the ecliptic:**
  both use Vondrák 2011 precession (our default since 2026-09-29; under
  IAU 2006 these rows read 2.4–3.1 mas). Swept 1560–2640 on the Sun, Moon,
  Mars and Jupiter, the equator of date agrees to ≤ 1.8 mas throughout. The
  ecliptic of date parts by 4.7 mas at 1560 and 16 mas at 2640, and that
  is the obliquity alone: SWE's printed mean obliquity is the paper's
  separately fitted ε_A series to its 0.0001″ print, ours is the angle
  between the model's own two poles, which puts the ecliptic pole of date
  at latitude 90° exactly ([FRAMES.md](FRAMES.md);
  `swetest_mean_obliquity_is_the_epsilon_a_series`). The two fits drift
  apart outside DE440's span — 46″ at −13000, 65″ at +15000 — so across
  DE441's range an ecliptic of date built on the series differs from ours
  by up to that. The ~1.5 mas left at J2000 itself is attributed: the
  Moon's ~0.9 mas, which is the time argument below, plus SWE's nutation
  angles, which differ from our full IAU 2000A by ≤ 0.5 mas. Planets at J2000 are ≤ 0.5 mas in
  ecliptic of date. On the equator, SWE prints RA to 0.0001 s, which is
  1.5 mas, so a residual under ~0.8 mas there is its rounding.
- **The Moon, ~1 mas in every frame, is SWE's time argument** (measured
  2026-09-29, `swetest_takes_tt_as_the_ephemeris_argument`). It appears
  down to ICRF, while barycentric positions agree to 0.1 mas: the Moon's
  ~1 km/s geocentric speed times the 1.66 ms annual TDB−TT term. swetest
  evaluates the JPL ephemeris at the TT it is given, where the file's
  argument is TDB. Over 48 instants 1800–2100 our geometric J2000 Moon
  sits 0.04–1.06 mas from swetest's, tracking |TDB−TT| exactly. Evaluated
  with TDB set to the given JD it is ≤ 0.067 mas, swetest's print. Ours
  converts, as JPL defines the argument; Horizons agrees with ours (the
  Moon to 31 µas beyond DE440's span).
- **Topocentric Moon, ≤ 0.13″:** SWE's site is offset from ours by about
  the nutation angle at the poles (±0.27 km in the Moon distance at
  latitude ±90°), i.e. it rotates the site about the mean rather than the
  true pole. Planets are unaffected (0.003″).
- **Printed rates:** SWE's own speed columns disagree with differences of
  its own positions (Sun latitude rate −0.0021″/day printed vs −0.025″/day
  differenced at J2000; Uranus distance rate off by 3 × 10⁻⁵ AU/day, the
  Earth's acceleration times Uranus' light time). The gate therefore
  differences SWE *positions*.
- **Heliocentric apparent, up to 0.8″ (Mercury):** SWE's heliocentric
  light time is ~1% larger than the Sun→body distance gives. Geometric
  heliocentric positions agree to 0.0001″. JPL Horizons agrees with ours
  (Sun-centred astrometric to 6 µas), so the difference is SWE's.
- **ΔT:** SWE's ΔT differs from ours outside the observed era (68.82 vs
  69.12 s in 2026-09, 93 vs 203 s at 2100; see [TIME.md](TIME.md)).
  The topocentric fixtures therefore run with SWE's values through a
  fixed `DeltaTModel`.

JPL Horizons is the independent referee
([VALIDATION.md](VALIDATION.md)): astrometric positions agree to 6 µas
(topocentric 11 µas), apparent place of date to ~1 mas once Horizons'
documented IAU 1976/80 equinox offset is removed, and the topocentric
Moon to 0.008″ — the SWE differences above are SWE's.

**Sidereal ayanamshas** (`tests/sidereal_fixtures.inc`, from
`tools/gen/gen_sidereal_fixtures.py`; swetest `-ay<mode>` and
`-sid<mode>` on the same DE440, output-only oracle): the ayanamshas
themselves agree to **0.0026″** over 1800–2200 (0.001″ since 1900 —
the residual is SWE's long-term precession model against IAU 2006, a
time-only difference identical for both modes), and apparent sidereal
positions of the Sun, Moon and planets to **0.0034″**. The synthetic
tests additionally pin the conventions: sidereal longitude is the
tropical minus the ayanamsha exactly, the mean frames shift by the mean
value, equatorial sidereal output is the same rotation about the
ecliptic pole, and J2000 sidereal keeps one fixed offset from J2000
tropical.

**Catalog overlay, DE440 against the Swiss Ephemeris asteroid file**
(`tests/test_engine_catalog.cpp`, `PROMETHEIA_DE440`; fixtures from
`tools/gen/gen_catalog_fixtures.py`, which runs swetest on the same
DE440 with SWE's independent `seas_18.se1` Ceres — an output-only
oracle, offline): Ceres from `tests/data/sample-100.epm` at J2000,
the catalog epoch, 2026-09, and ±11 yr:

| quantity | residual |
|----------|----------|
| apparent, ecliptic of date | 0.19″ |
| geometric, ecliptic J2000 | 0.19″ |
| distance | 2.2 × 10⁻⁶ AU |

The residual is dominated by the difference between SBDB's osculating
elements (our seed) and SWE's stored integration (their source); the
engine's own integration contributes ~0.001″ over the same span. The
synthetic tests (same file, no data files needed) gate the force
model against the closed-form two-body solution and the whole overlay
pipeline against an independent integration of the same force model to
10⁻⁸ AU, in both time directions.

**sigma_arcsec** (same file), on the synthetic kernel:
- a tp-only covariance reproduces the closed form σ_tp·|u × v|/|r_bary|
  at the covariance epoch (1.153272″ both, 1e-4 gate);
- a fully correlated covariance published 300 days before the element
  epoch matches an independent oracle that never decomposes it — J built
  by per-element finite differences (free-running dp54 against the kernel
  read per evaluation), then J·C·Jᵀ explicitly — to all printed digits
  at 0, +700 and −900 d (2e-3 gate);
- anticorrelated node and argument of perihelion on a nearly coplanar
  orbit (their sum well known) shrink the answer from 29.4″ to 0.09″,
  the effect the per-element sigmas miss;
- a q-only covariance grows along-track near-symmetrically in time; a
  100× covariance rescales the answer by 9.999999;
- element sigmas without a covariance stay absent; a zero covariance
  gives exactly zero.
