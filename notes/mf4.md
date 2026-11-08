# MF4 support (ASAM MDF4)

What was measured on the reference recording
`D:\Recorder_2026-09-08_08-40-37.MF4` and how the app uses it.

## File facts

| property | value |
| --- | --- |
| MDF version | 4.10 |
| start time | 2026-09-08T08:40:54.000032+03:30 |
| duration | 88.051 s |
| channels | 5240 in 50 root groups |
| sample rate | 828 samples / 88 s ≈ 9.4 Hz (all channels share the timebase) |
| header comment | `13 kph`, `dstop dist 24 cm`, `par default` |
| value-to-text tables | **none** — channel comments are empty, conversions are absent |

`asammdf` API notes for 8.8.x:

* `MDF.channels` does not exist — use `MDF.channels_db` (dict name → [(group, index)]).
* `MDF.append()` takes `Signal` objects or a DataFrame, not `(samples, timestamps, name)`.
* `Signal.timestamps` / `Signal.samples` are numpy arrays; `MDF.get(name)` may return None.
* `load_all()` (one `get` per channel) takes ≈ 25 s; `Signal` caching afterwards is instant.

## Channel groups (largest first)

| channels | group |
| --- | --- |
| 1370 | `fusion_pro_object_list` |
| 1370 | `lasd_req_object_list` |
| 930 | `fusion_req_j3_obstacle` |
| 323 | `sd_int_safety_targets` |
| 276 | `fusion_req_radar_obstacle` |
| 146 | `fusion_req_j3_lane` |
| 114 | `reg_req_j3_traffic_signs` |
| 68 | `sm_req_ego_motion` |
| 66 | `sm_req_ldw_lane_model` |
| 50 | `sm_req_can_in_chassis` |
| 38 | `sm_pro_state_machine_can_out` |
| 17 | `sm_req_safety_decision` |

## Object list

Per object index `N` (0–15), `fusion_pro_object_list.objects._N_.*`:

| field | content | observed |
| --- | --- | --- |
| `general.id` | track id | 11, 15, 17, 28 |
| `attribute.classification` | numeric class | 0, 1, 3, 4, 5 |
| `geometry.length` / `geometry.width` | box size (m) | see class table |
| `kinematic.dist_x.value` | longitudinal distance (m) | 5.8 … 68 |
| `kinematic.dist_y.value` | lateral offset (m) | -1.5 … 50 |
| `kinematic.heading.value` | yaw (rad) | -0.03 … 2.5 |
| `geometry.shape_points._K_.pos_x/pos_y` | corners relative to the box centre | ±length/2, ±width/2 |
| `qualifier.aeb_quality` / `fcw_quality` | per-object safety qualifiers | 0/1 |

`object_list_header.num_of_used_objects` is 0–5 in the reference file, so the number
of live boxes changes per sample.

### Class labels (inferred)

There is no value table, so the labels come from the measured geometry:

| class | median length × width | label used |
| --- | --- | --- |
| 1 | 4.20–5.25 m × 1.80–2.08 m | `car` |
| 4 | 3.80 m × 1.80 m | `large-veh` |
| 5 | 1.40–1.55 m × 0.46 m | `ped/bike` |
| 3 | 0 × 0 (no geometry reported) | `unknown` |

Treat the names as hints; the class number is always shown next to them.

## Ego motion and lanes

| quantity | signal | notes |
| --- | --- | --- |
| ego speed | `sm_req_ego_motion.velocity.x.value` | m/s (4.97 → 17.9 km/h); `.y` is lateral |
| ego accel | `sm_req_ego_motion.acceleration.x.value`, fallback `sm_req_can_in_chassis.lng_accel_val` | m/s² |
| lane boundaries | `sm_req_ldw_lane_model.left_boundary.*` / `right_boundary.*` | ISO 11270 polynomial |
| j3 fallback lanes | `fusion_req_j3_lane.lka_left_lane_b.*` / `lka_right_lane_b.*` | `lane_model_c0..c3` (same convention) |

Lane polynomial: `y(x) = c0 + c1·x + c2·x² + c3·x³`, `x` = distance ahead (m),
`y` = lateral offset (m, positive to the left). Each boundary also carries
`confidence` (0–100), `general.long_start_dist` and `general.long_end_dist`
(the drawn range), so a boundary is skipped when confidence < 20, the polynomial
is all zeros, or the range is shorter than 5 m.

Reference sample at 26.7 s: left `c0 = 1.575`, right `c0 = -1.898`
(lane ≈ 3.47 m wide), confidence 83, end 37.5 m, ego 17.9 km/h.
LD margin = `c0 - 0.9 m` (ego half width); left 0.67 m / right 1.00 m.

## Events

| kind | primary signal | observed |
| --- | --- | --- |
| AEB | `sm_pro_state_machine_can_out.aeb_aeb_act` (0/1) | 28.10 – 30.70 s |
| FCW | `sm_req_safety_decision.warning_decision` (0/1) | 27.25 – 29.25 s |
| LDW | `sm_req_lateral_decision.ldw_trigger_side` (!= 0) | none (all 0) |

Related signals for context: `aeb_pre_fill`, `aeb_dec_val` (m/s²), `aeb_war_lamp`,
`aeb_txt_war`, `aeb_aud_war`, `cam2_st_aebstatus`, `cam2_st_fcwstatus`,
`cam2_st_ldwstatus`, `camera_ldw_lamp`, `sm_req_emergency_target.*`,
`sd_int_safety_targets.*`, `sm_req_ego_motion.*`, `sm_req_ldw_lane_model.*`.

Detection = boolean mask on the signal, consecutive samples merged when the gap is
< 0.4 s, one event per run with start/end/peak.

## Clocks and alignment

| | pack | MF4 |
| --- | --- | --- |
| clock field | protobuf `7.4.3.2.22` (µs), `4.4` (ms) | `fusion_int_time.system_timestamp` (µs) |
| first value | 511 839 722 µs | 75 753 512 µs |
| step | ≈ 40 ms → 25 fps | ≈ 106 ms → 9.4 Hz |
| span | 12.486 s, 314 frames | 88.051 s, 828 samples |

The two clocks are unrelated (different boards / boot epochs), and the pack
filename time (08:48:10) is later than the whole MF4 (ends 08:42:22), so wall
time does not align them either. The app therefore exposes one number:

```
mf4_time = offset + pack_time
```

`offset` = MF4 time of pack frame 0. Default: place the first detected event in
the middle of the pack (`event.start - pack_duration / 2`), clamped to
`[0, mf4_duration - pack_duration]`. The user can nudge it or use **Align to
frame** to bind the current picture to a known MF4 time.

In the reference pair the default is 21.01 s, which maps FCW → frame 156 and
AEB → frame 177.

## Cost

| operation | time |
| --- | --- |
| open MF4 | ≈ 1 s (first import of asammdf ≈ 2–6 s) |
| `objects_at(t)` first call | ≈ 0.7 s (channel loads) |
| `objects_at(t)` cached | ≈ 2 ms |
| `detect_events()` | ≈ 0.02 s |
| `load_all()` (5240 channels) | ≈ 25 s |
| Signals tab (first open) | background load, paused while the video plays |
| export of 2 events (with load_all) | ≈ 27 s |
