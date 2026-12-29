# What the receiver accepts

Every request needs `Authorization: Bearer <token>`. The body may be gzip-compressed (`Content-Encoding: gzip`). To keep
several people apart, send `X-User-ID: <uuid>`, a different one for each; without it, everything goes to one default
person.

| Answer | Meaning |
|---|---|
| 200 | stored, with counts: `accepted`, `duplicates`, `deleted`, `aggregateSamples`, `ignored`... |
| 400 | malformed; `{"error": "..."}` says where. Nothing from that request was stored. |
| 401 | wrong or missing token |
| 413 | too big |
| 503 | couldn't store it right now; send it again |

## Simple JSON: `POST /v1/records`

```json
{
  "timezone": "Europe/Berlin",
  "records": [
    {"type": "sleep", "id": "night-1", "start": "2026-01-05T23:10", "end": "2026-01-06T01:00", "stage": "core", "source": "My script"},
    {"type": "heart_rate", "start": "2026-01-06T08:00:00Z", "value": 62},
    {"type": "steps", "start": "2026-01-06T09:00", "end": "2026-01-06T09:10", "value": 840},
    {"type": "workout", "activity": "running", "start": "2026-01-06T17:00", "end": "2026-01-06T17:40", "distance_m": 7000},
    {"type": "daily_total", "metric": "steps", "day": "2026-01-05", "value": 8123}
  ],
  "delete": ["night-0"]
}
```

* `timezone` (optional): an IANA name. It names the days, and is used for times without an offset.
* Times are ISO 8601. `end` may be left out for a reading at one moment.
* `id` (optional): your own name for the record, up to 200 characters. Sending the same `id` again **replaces** the
  record. Without one, a record with the same type, times, source and stage counts as the same.
* `delete` (optional): ids to remove. Deletions happen before `records` are stored.
* Up to 50,000 entries per request. If one is wrong, nothing is stored.

| `type` | Fields |
|---|---|
| `sleep` | `start`, `end`, `stage`: `in_bed`, `asleep` (the default), `awake`, `core`, `deep`, `rem` |
| `heart_rate`, `resting_heart_rate` | `value` in beats per minute |
| `hrv_ms` | `value` in milliseconds (SDNN) |
| `weight_kg` | `value` in kilograms |
| `steps`, `flights`, `distance_m`, `active_energy_kcal` | `value` for the time from `start` to `end` |
| `workout` | `start`, `end`; optional `activity`, `duration_s`, `distance_m`, `energy_kcal`, `avg_heart_rate` |
| `daily_total` | `metric`: one of the row with `steps`; `day`, `value`. Beats samples from the same day. |

All types except `daily_total` take `source`, a free text name.

## PulsHealth: `POST /v1/batches`

The receiver follows the **Puls Sync Protocol v1**, published by the PulsHealth project:
<https://github.com/PulsHealth/pulshealth/tree/main/docs/protocol>. It was checked against that description and its
sample uploads as of commit `0430c9a` (26 December 2026). No upload from the real app was available.

An upload is gzip-compressed text with one JSON object per line: a header with the number of lines of each kind, then
those lines in a fixed order. What happens to each:

| Line | Here |
|---|---|
| Sample: sleep analysis | stored |
| Sample: steps, distance, active energy, flights, heart rate, resting heart rate, HRV (SDNN), body mass | stored |
| Sample: workout | type, times, duration, energy, distance and average heart rate are stored |
| Sample: anything else (ECG, mood, medication, other types) | checked, counted, dropped |
| `deleted` | applied after the samples; a late copy of a deleted sample stays out |
| `aggregate` for the stored types | stored; `null` clears it, and an older upload never overwrites a newer one |
| `route`, `series`, `activitySummary`, `profile` | counted, dropped |

Differences from the project's own server, all on purpose:

* `accepted` counts only samples that are really stored here, so it's lower when an upload has kinds this receiver
  drops. An extra field, `ignored`, says how many.
* A sample with a time before 1970 or after 2100, a negative value, or an end before its start is dropped, not refused.
* Limits are lower: 32 MB as sent and 64 MB unzipped (both can be changed), 4 MB per line, 200,000 lines.

`GET /v1/capabilities` answers the app's connection test.

## Which time zone a sample gets

The first of these that is a real zone: `HKTimeZone` in the sample's metadata, the zone the app noted on the sample, the
zone in the upload's header, `AHR_TIMEZONE`. The app may note the zone the phone was in when it *sent* the sample, so old
nights abroad can show the wrong clock time. Their length is still right.

## Getting data out

`GET /export/<kind>.csv` or `.json`, with the same `Authorization` header or while signed in. Kinds: `sleep`,
`sleep-samples`, `daily`, `samples`, `workouts`. Add `?user=<uuid>` for a certain person; otherwise it's the one who
uploaded last.
