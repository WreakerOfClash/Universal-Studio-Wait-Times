# Universal Orlando posted wait times

Collects the **posted** wait times for rides at Universal Studios Florida (and optionally
Islands of Adventure and Epic Universe) every few minutes, so they can be analyzed later
with SQL, R and a dashboard. Public data only.

Powered by [Queue-Times.com](https://queue-times.com/). Their free API asks that any
app or page using it show "Powered by Queue-Times.com" with a link, so keep that line
here and on your dashboard.

## Quick start (any computer with Python 3.9+)

```bash
python collect_waits.py --db waits.db                  # Universal Studios Florida only
python collect_waits.py --parks 65 64 334 --db waits.db # all three Orlando theme parks
python -m unittest discover tests                       # offline tests
```

No packages to install. Each run takes one snapshot. Queue-Times refreshes about every
5 minutes, so polling every 10 minutes is plenty, and the same reading is never saved twice.

Park ids: 65 Universal Studios Florida, 64 Islands of Adventure, 334 Epic Universe,
67 Volcano Bay (from https://queue-times.com/parks.json).

## Running it on a schedule

**Option A: GitHub Actions (free, your computer can stay off).**
1. Make a new **public** GitHub repository and upload these files, keeping the
   `.github/workflows/collect.yml` path. Public repos run Actions for free; a private repo
   on the free plan would use up its monthly minutes with this schedule.
2. In the repo, open the Actions tab, enable workflows if asked, and press
   "Run workflow" once to check it works.
3. It then runs every 10 minutes during park hours and saves one CSV per day in `data/`.
4. To analyze, download the repo and build the database:
   `python collect_waits.py --load-csv data --db waits.db`

Good to know: GitHub can start scheduled runs late or skip a few, so expect small gaps.
Scheduled workflows in a public repo switch off after 60 days with no activity, but the
daily data commits count as activity.

**Option B: a computer you leave on.**
- Mac or Linux: run `crontab -e` and add
  `*/10 * * * * cd /path/to/wait-time-project && /usr/bin/python3 collect_waits.py --parks 65 64 334 --db waits.db`
- Windows: in Task Scheduler, create a task that runs
  `python C:\path\to\collect_waits.py --parks 65 64 334 --db C:\path\to\waits.db`
  every 10 minutes. If times come out blank, run `pip install tzdata` once.

## The data (table `waits`, or the CSV columns)

| column | meaning |
|---|---|
| fetched_at_utc / fetched_at_local | when the script asked (UTC / Orlando time) |
| park_id, park_name, land_name | where the ride is |
| ride_id, ride_name | the ride |
| is_open | 1 if Queue-Times says it's open |
| posted_wait | clean posted wait in minutes; empty unless status is `open` |
| raw_wait | the number exactly as the API sent it |
| status | `open`, `closed` (closed rides report 0, which isn't a wait), `suspect` (missing, negative or over 300 minutes), `stale` (reading over an hour old) |
| last_updated_utc | when Queue-Times last refreshed that ride |

A posted wait of 0 on an open ride is kept, since it can mean a walk-on; check it before
reading too much into it. By default nothing is saved while no ride in a park is open.

## Analysis plan, once a few weeks of data build up

**SQL questions**
- Average and 90th-percentile posted wait by ride and hour of day; which rides peak when.
- Weekday versus weekend versus holiday weeks.
- How often each ride is down during operating hours (open readings dropping to closed).
- Which rides' posted waits move together, and how Epic Universe's busy days relate to
  the other two parks.

**Extra context to join in**
- Hourly weather for the resort, pulled afterwards from Open-Meteo's free historical
  weather API (https://archive-api.open-meteo.com/v1/archive), so it needn't be collected live.
- A small hand-entered calendar: park hours, holidays, school breaks, special events.

**Model in R**
- Predict a ride's posted wait from hour, day of week, holiday flag, temperature and rain,
  for example a linear model on log wait or a gradient-boosted model, and compare against
  a simple "same hour last week" baseline. Report the error in minutes.

**Dashboard**
- Tableau Public (free) or an R Shiny or Quarto page: a ride-by-hour heatmap, a
  "best time to ride" view, and downtime by ride. Keep the "Powered by Queue-Times.com" line.

## Résumé line (use once the work is done, with your real numbers)

> Built an automated Python pipeline that collected X,XXX+ posted ride wait times across
> Universal Orlando's theme parks from public data into SQLite; analyzed peak times and
> ride downtime with SQL and modeled posted waits in R using weather and calendar features
> (error of N minutes versus a same-hour-last-week baseline); published findings in a
> Tableau Public dashboard.

Describe the numbers as posted waits from public data, not actual waits or internal figures.
